"""routers/maintenance.py — Maintenance armada (Phase 6).

Dokumen & servis: jadwal/riwayat servis + window perawatan yang MEMBLOK availability
(INV-21) + reminder KIR/pajak/servis (H-30/14/7/overdue).
List/detail: semua role login (driver read-only). Mutasi: owner/ops_admin.
Urutan rute: literal (/reminders, /summary) sebelum /{maintenance_id}.
"""
from fastapi import APIRouter, Depends, HTTPException, Query

from core_utils import money, new_id, now_iso, safe_doc
from db import get_db
from dependencies import require_role, require_section
from schemas_ops import MaintenanceComplete, MaintenanceCreate, MaintenanceUpdate
from services.audit import record
from services.finance_automation import realized_date
from services.finance_controls import assert_open
from services.geo import window_bounds
from services.refs import must_exist
from services.availability import (
    BLOCKED_VEHICLE_STATUSES,
    MAINT_BLOCKING_STATUSES,
    find_conflicts,
    vehicle_lock,
)
from services.ops_integrity import biz_dates_or_400
from services.maintenance import (
    MAINT_STATUSES,
    MAINT_TYPES,
    build_doc_reminders,
    strip_costs,
    summary,
)
from services import preventive as preventive_svc

router = APIRouter(prefix="/api", tags=["maintenance"])
MANAGER = require_role("owner", "ops_admin")
# RBAC-SECT-01: permukaan BACA modul ini WAJIB lewat pintu section, bukan sekadar "sudah login".
# Sebelum perbaikan ini `marketing_admin` mendapat HTTP 200 di seluruh GET di bawah (nama
# pelanggan, nominal booking, telepon sopir, posisi GPS) padahal menunya memang tidak
# pernah ditampilkan untuk peran itu — SSOT `permissions_config.SECTION_ACCESS` + FE
# `ROLE_MENU_ALLOWLIST` sama-sama mengecualikannya. Kelas bug BUG-0107 terulang: peran BARU
# (marketing_admin, lahir di FASE F) tidak pernah diuji ulang terhadap endpoint BACA LAMA.
MAINT = require_section("maintenance")


async def _vehicle_or_400(db, vehicle_id):
    v = await db.vehicles.find_one({"id": vehicle_id}, {"_id": 0})
    if not v:
        raise HTTPException(status_code=400, detail="Armada tidak ditemukan")
    return v


async def _restore_vehicle_if_free(db, vehicle_id, exclude_id=None):
    """Kembalikan armada 'available' HANYA bila tak ada perawatan in_progress LAIN.

    Cacat logic lama: selesai/hapus/ubah SATU catatan langsung memulihkan armada padahal
    catatan in_progress lain utk armada yang sama masih berjalan → status armada tidak
    sinkron dgn kenyataan bengkel (armada 'available' padahal masih dibongkar)."""
    q = {"vehicle_id": vehicle_id, "status": "in_progress"}
    if exclude_id:
        q["id"] = {"$ne": exclude_id}
    if await db.maintenance_records.find_one(q, {"_id": 0, "id": 1}):
        return False
    # L-41/R2-06: status operasional DITURUNKAN — unit yang tripnya sedang berjalan kembali 'on_trip'
    # (dulu selalu 'available' walau masih di jalan). Hanya dari 'maintenance' (lifecycle tak disentuh).
    from services.trips import STARTED_TRIP_STATUSES
    busy = await db.trips.find_one({"vehicle_id": vehicle_id, "status": {"$in": list(STARTED_TRIP_STATUSES)}},
                                   {"_id": 0, "id": 1})
    await db.vehicles.update_one({"id": vehicle_id, "status": "maintenance"},
                                 {"$set": {"status": "on_trip" if busy else "available"}})
    return True


async def _mark_in_maintenance(db, vehicle_id):
    """L-41: perawatan berjalan → 'maintenance', KECUALI unit nonaktif/terjual (lifecycle master tak ditimpa)."""
    await db.vehicles.update_one({"id": vehicle_id, "status": {"$nin": list(BLOCKED_VEHICLE_STATUSES)}},
                                 {"$set": {"status": "maintenance"}})


def _blocking_window(status, start_date, end_date) -> bool:
    """True bila window perawatan ini MEMBLOK ketersediaan armada (INV-21)."""
    return bool(status in MAINT_BLOCKING_STATUSES and start_date and end_date)


async def _assert_no_departure_clash(db, vehicle_id, start_date, end_date, veh_name=""):
    """INV-21 (arah sebaliknya): window perawatan TIDAK boleh menabrak keberangkatan AKTIF.

    Celah lama (terbukti di POC `test_core_conflict.py`): jalur booking sudah menolak armada
    yang sedang dirawat, tetapi jalur perawatan TIDAK memeriksa booking — sehingga ops bisa
    menjadwalkan perawatan di atas keberangkatan yang sudah dikonfirmasi (invariant INV-21
    jadi merah & armada dobel-pakai di lapangan). Sekarang ditolak keras (400).
    """
    ws, we = window_bounds(start_date, end_date)  # hari WIB utuh, sama dgn sisi booking (E-18)
    if not ws:
        raise HTTPException(status_code=400, detail="Tanggal perawatan tidak valid (format YYYY-MM-DD)")
    conflicts = await find_conflicts(db, vehicle_id, ws.isoformat(), we.isoformat())
    if conflicts:
        codes = ", ".join(c.get("code", c.get("id")) for c in conflicts[:5])
        raise HTTPException(
            status_code=400,
            detail=f"Perawatan bertabrakan dengan keberangkatan aktif: {codes}. "
                   f"Jadwalkan ulang keberangkatan tersebut dulu, atau ubah tanggal perawatan.")


@router.get("/maintenance")
async def list_maintenance(vehicle_id: str = Query(default=None), status: str = Query(default=None),
                           type: str = Query(default=None), limit: int = Query(default=300, le=1000),
                           skip: int = Query(default=0, ge=0), user=Depends(MAINT)):
    query = {}
    if vehicle_id:
        query["vehicle_id"] = vehicle_id
    if status:
        query["status"] = status
    if type:
        query["type"] = type
    docs = await get_db().maintenance_records.find(query, {"_id": 0}).sort(
        "scheduled_date", -1).skip(skip).to_list(limit)
    if user.get("role") == "driver":  # R3-02: biaya bengkel bukan data kerja sopir
        docs = strip_costs(docs)
    return safe_doc(docs)


@router.get("/maintenance/reminders")
async def maintenance_reminders(user=Depends(MAINT)):
    """Reminder dokumen armada (KIR/pajak/servis) due-soon + overdue dgn bucket urgensi."""
    reminders = await build_doc_reminders(get_db())
    return {
        "reminders": reminders,
        "total": len(reminders),
        "overdue": sum(1 for r in reminders if r.get("overdue")),
    }


@router.get("/maintenance/summary")
async def maintenance_summary(user=Depends(MAINT)):
    res = await summary(get_db())
    if user.get("role") == "driver":
        res.pop("total_service_cost", None)
    return res


@router.get("/maintenance/preventive")
async def preventive_list(user=Depends(MAINT)):
    """Servis preventif terjadwal — status jatuh tempo per armada (km + waktu)."""
    db = get_db()
    items = await preventive_svc.list_preventive(db)
    return {"items": items, "summary": await preventive_svc.summary(db)}


@router.post("/maintenance/preventive/{vehicle_id}/schedule")
async def preventive_schedule(vehicle_id: str, user=Depends(MANAGER)):
    """Buat catatan perawatan 'servis' terjadwal dari interval preventif armada."""
    db = get_db()
    veh = await _vehicle_or_400(db, vehicle_id)
    plan = preventive_svc.vehicle_preventive(veh)
    if not plan:
        raise HTTPException(status_code=400,
                            detail="Armada belum punya interval servis — atur interval dulu")
    sched = (plan.get("date") or {}).get("due_date") or now_iso()
    doc = {
        "id": new_id("mnt"), "vehicle_id": vehicle_id, "vehicle_name": veh.get("name"),
        "type": "servis", "title": "Servis preventif berkala",
        "description": "Dibuat otomatis dari modul Servis Preventif (interval km/waktu).",
        "scheduled_date": sched, "start_date": None, "end_date": None,
        "odometer": float(veh.get("odometer") or 0), "cost": 0,
        "workshop": "", "workshop_id": None, "status": "scheduled",
        "note": f"Status preventif saat dibuat: {plan.get('status')}.",
        "completed_at": None, "created_by": user["id"], "created_at": now_iso(),
    }
    await db.maintenance_records.insert_one(doc)
    await record(db, actor=user, action="create", entity_type="maintenance", entity_id=doc["id"],
                 after=doc, summary=f"Jadwalkan servis preventif {veh.get('name')}")
    return safe_doc(doc)


@router.post("/maintenance")
async def create_maintenance(body: MaintenanceCreate, user=Depends(MANAGER)):
    db = get_db()
    veh = await _vehicle_or_400(db, body.vehicle_id)
    biz_dates_or_400(scheduled_date=body.scheduled_date, start_date=body.start_date, end_date=body.end_date)  # L-49
    mtype = body.type if body.type in MAINT_TYPES else "lainnya"
    if body.type and body.type not in MAINT_TYPES:
        # E10: izinkan jenis service custom yang aktif (key terdaftar di service_types)
        if await db.service_types.find_one({"key": body.type, "active": True}, {"_id": 0, "key": 1}):
            mtype = body.type
    status = body.status if body.status in MAINT_STATUSES else "scheduled"
    workshop_name = (body.workshop or "").strip()
    # INV-REF-01: bengkel yang dipilih WAJIB ada di koleksi `workshops`. Audit menemukan
    # `workshop_id` hantu diterima (HTTP 200) → riwayat servis menunjuk bengkel yang tidak
    # pernah ada; nama bengkel di tabel & PDF kosong tanpa penjelasan.
    workshop_id = await must_exist(db, "workshops", body.workshop_id)
    if workshop_id and not workshop_name:
        w = await db.workshops.find_one({"id": workshop_id}, {"_id": 0, "name": 1})
        workshop_name = (w or {}).get("name", "")
    doc = {
        "id": new_id("mnt"), "vehicle_id": body.vehicle_id, "vehicle_name": veh.get("name"),
        "type": mtype, "title": (body.title or "").strip() or mtype.capitalize(),
        "description": body.description or "",
        "scheduled_date": body.scheduled_date, "start_date": body.start_date, "end_date": body.end_date,
        "odometer": float(body.odometer or 0), "cost": money(body.cost),
        "workshop": workshop_name, "workshop_id": workshop_id, "status": status, "note": body.note or "",
        "completed_at": None, "created_by": user["id"], "created_at": now_iso(),
    }
    # INV-21: window yang memblok ketersediaan wajib bebas dari keberangkatan aktif.
    # RC-16 (anti-TOCTOU): cek-final + insert diserialkan per armada (mutex sama dengan jalur
    # booking) agar tidak ada balapan "booking baru masuk tepat saat perawatan ditulis".
    if _blocking_window(status, body.start_date, body.end_date):
        async with vehicle_lock(db, body.vehicle_id):
            await _assert_no_departure_clash(db, body.vehicle_id, body.start_date, body.end_date,
                                             veh.get("name"))
            await db.maintenance_records.insert_one(doc)
    else:
        await db.maintenance_records.insert_one(doc)
    # Bila window in_progress aktif → tandai armada 'maintenance'.
    if status == "in_progress":
        await _mark_in_maintenance(db, body.vehicle_id)
    await record(db, actor=user, action="create", entity_type="maintenance", entity_id=doc["id"],
                 after=doc, summary=f"Tambah perawatan {doc.get('title')} ({veh.get('name')})")
    return safe_doc(doc)


@router.get("/maintenance/{maintenance_id}")
async def get_maintenance(maintenance_id: str, user=Depends(MAINT)):
    doc = await get_db().maintenance_records.find_one({"id": maintenance_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Catatan perawatan tidak ditemukan")
    if user.get("role") == "driver":
        doc = strip_costs([doc])[0]
    return safe_doc(doc)


@router.patch("/maintenance/{maintenance_id}")
async def update_maintenance(maintenance_id: str, body: MaintenanceUpdate, user=Depends(MANAGER)):
    db = get_db()
    rec = await db.maintenance_records.find_one({"id": maintenance_id}, {"_id": 0})
    if not rec:
        raise HTTPException(status_code=404, detail="Catatan perawatan tidak ditemukan")
    updates = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    biz_dates_or_400(**{k: updates.get(k) for k in ("scheduled_date", "start_date", "end_date")})  # L-49
    if "workshop_id" in updates:  # L-69/E-58: dulu PATCH menerima bengkel hantu (create sudah dijaga)
        updates["workshop_id"] = await must_exist(db, "workshops", updates["workshop_id"])
        if updates["workshop_id"] and not (updates.get("workshop") or "").strip():
            w = await db.workshops.find_one({"id": updates["workshop_id"]}, {"_id": 0, "name": 1})
            updates["workshop"] = (w or {}).get("name", "")
    if "type" in updates and updates["type"] not in MAINT_TYPES:
        updates["type"] = "lainnya"
    if "status" in updates and updates["status"] not in MAINT_STATUSES:
        raise HTTPException(status_code=400, detail="Status perawatan tidak valid")
    # R2-13: done/cancelled TERMINAL — dulu PATCH bisa `done → scheduled` / `cancelled → in_progress`
    # (biaya pindah periode/ganda, armada salah status). Koreksi = catatan baru.
    if rec.get("status") in ("done", "cancelled") and updates.get("status", rec.get("status")) != rec.get("status"):
        raise HTTPException(status_code=400, detail=(
            "Perawatan yang sudah selesai/dibatalkan tidak bisa diubah statusnya — buat catatan baru"))
    if "odometer" in updates:
        updates["odometer"] = float(updates["odometer"])
    if "cost" in updates and rec.get("status") == "done":
        await assert_open(db, realized_date(rec), "Biaya perawatan")
    if "cost" in updates:
        updates["cost"] = money(updates["cost"])
    # INV-21: re-validasi dgn NILAI EFEKTIF (gabungan rec + updates) — pola sama seperti
    # R6-1 di /subcharters: PATCH tak boleh jadi pintu belakang membuat tabrakan.
    eff_status = updates.get("status", rec.get("status"))
    eff_start = updates.get("start_date", rec.get("start_date"))
    eff_end = updates.get("end_date", rec.get("end_date"))
    if updates and _blocking_window(eff_status, eff_start, eff_end):
        async with vehicle_lock(db, rec["vehicle_id"]):
            await _assert_no_departure_clash(db, rec["vehicle_id"], eff_start, eff_end,
                                             rec.get("vehicle_name"))
            await db.maintenance_records.update_one({"id": maintenance_id}, {"$set": updates})
    elif updates:
        # CAS status: transisi paralel (mis. /complete) tak ditimpa diam-diam.
        res = await db.maintenance_records.update_one({"id": maintenance_id, "status": rec.get("status")},
                                                      {"$set": updates})
        if not res.matched_count:
            raise HTTPException(status_code=409, detail="Catatan perawatan baru saja berubah — muat ulang")
    doc = await db.maintenance_records.find_one({"id": maintenance_id}, {"_id": 0})
    # Sinkronkan status armada bila window berubah.
    if doc.get("status") == "in_progress":
        await _mark_in_maintenance(db, doc["vehicle_id"])
    elif doc.get("status") in ("done", "cancelled"):
        await _restore_vehicle_if_free(db, doc["vehicle_id"], exclude_id=maintenance_id)
    await record(db, actor=user, action="update", entity_type="maintenance", entity_id=maintenance_id,
                 before=rec, after=doc, summary=f"Ubah perawatan {doc.get('title')}")
    return safe_doc(doc)


@router.post("/maintenance/{maintenance_id}/complete")
async def complete_maintenance(maintenance_id: str, body: MaintenanceComplete, user=Depends(MANAGER)):
    db = get_db()
    rec = await db.maintenance_records.find_one({"id": maintenance_id}, {"_id": 0})
    if not rec:
        raise HTTPException(status_code=404, detail="Catatan perawatan tidak ditemukan")
    if rec.get("status") not in MAINT_BLOCKING_STATUSES:
        # E-14: dulu perawatan BATAL bisa "diselesaikan" dan yang sudah selesai diselesaikan ulang
        # (biaya/tanggal tertimpa → biaya pindah bulan di laba-rugi).
        raise HTTPException(status_code=400, detail="Hanya perawatan terjadwal/berjalan yang bisa diselesaikan")
    completed_at = now_iso()
    if body.completed_at:
        # B-06: "31/12/2026" dulu tersimpan apa adanya → biaya hilang dari laba-rugi & arus kas.
        ws, _we = window_bounds(body.completed_at, body.completed_at)
        if not ws:
            raise HTTPException(status_code=400, detail="Tanggal selesai tidak valid (format YYYY-MM-DD)")
        completed_at = body.completed_at if len(str(body.completed_at).strip()) > 10 else ws.isoformat()
        await assert_open(db, completed_at, "Tanggal selesai perawatan")
    if body.odometer is not None and rec.get("type") == "servis":
        veh = await db.vehicles.find_one({"id": rec["vehicle_id"]}, {"_id": 0, "odometer": 1}) or {}
        if float(body.odometer) < float(veh.get("odometer") or 0):
            raise HTTPException(status_code=400, detail=(
                f"Odometer servis {float(body.odometer):,.0f} km lebih kecil dari odometer armada "
                f"{float(veh.get('odometer') or 0):,.0f} km").replace(",", "."))
    updates = {"status": "done", "completed_at": completed_at}
    if body.cost is not None:
        updates["cost"] = money(body.cost)
    if body.note:
        updates["note"] = body.note
    res = await db.maintenance_records.update_one(
        {"id": maintenance_id, "status": rec.get("status")}, {"$set": updates})  # CAS (E-14)
    if not res.modified_count:
        raise HTTPException(status_code=409, detail="Perawatan sudah berubah status — muat ulang")
    # Update armada: kembalikan available (bila tak ada perawatan aktif lain) + catat servis terakhir.
    await _restore_vehicle_if_free(db, rec["vehicle_id"], exclude_id=maintenance_id)
    veh_updates = {}
    if rec.get("type") == "servis":
        veh_updates["last_service_date"] = completed_at
        # L-44/B-21: titik nol interval km ikut servis ini — dulu `last_service_odometer` tak pernah
        # diperbarui sehingga preventif langsung "overdue" sesaat setelah diservis. Odometer servis =
        # isian form, atau odometer armada saat ini, atau odometer di catatan perawatan.
        cur = await db.vehicles.find_one({"id": rec["vehicle_id"]}, {"_id": 0, "odometer": 1}) or {}
        odo = body.odometer if body.odometer is not None else (cur.get("odometer") if cur.get("odometer") is not None
                                                               else rec.get("odometer"))
        if body.odometer is not None:
            veh_updates["odometer"] = float(body.odometer)
        if odo is not None:
            veh_updates["last_service_odometer"] = float(odo)
        if body.odometer is not None:  # riwayat servis mencatat km saat diservis
            await db.maintenance_records.update_one({"id": maintenance_id}, {"$set": {"odometer": float(body.odometer)}})
    if veh_updates:
        await db.vehicles.update_one({"id": rec["vehicle_id"]}, {"$set": veh_updates})
    doc = await db.maintenance_records.find_one({"id": maintenance_id}, {"_id": 0})
    await record(db, actor=user, action="complete", entity_type="maintenance", entity_id=maintenance_id,
                 before={k: rec.get(k) for k in ("status", "cost", "completed_at")}, after=updates,
                 summary=f"Selesaikan perawatan {doc.get('title')} ({doc.get('vehicle_name')})")
    return safe_doc(doc)


@router.delete("/maintenance/{maintenance_id}")
async def delete_maintenance(maintenance_id: str, user=Depends(MANAGER)):
    db = get_db()
    rec = await db.maintenance_records.find_one({"id": maintenance_id}, {"_id": 0})
    if not rec:
        raise HTTPException(status_code=404, detail="Catatan perawatan tidak ditemukan")
    if rec.get("status") == "done":
        await assert_open(db, realized_date(rec), "Biaya perawatan")
    # L-30/E-13: catatan perawatan (berbiaya) tidak dihapus permanen — dipindah ke arsip lalu keluar dari
    # laporan (dulu laporan bulan lalu berubah tanpa jejak selain audit terpotong).
    from pymongo.errors import DuplicateKeyError
    try:
        await db.maintenance_archive.insert_one({**rec, "deleted_at": now_iso(), "deleted_by": user.get("id"),
                                                 "deleted_by_name": user.get("name")})
    except DuplicateKeyError:
        pass
    await db.maintenance_records.delete_one({"id": maintenance_id})
    # Bila armada masih 'maintenance' & tak ada perawatan in_progress lain → available.
    await _restore_vehicle_if_free(db, rec["vehicle_id"], exclude_id=maintenance_id)
    await record(db, actor=user, action="delete", entity_type="maintenance", entity_id=maintenance_id,
                 before=rec, summary=f"Hapus perawatan {rec.get('title')} ({rec.get('vehicle_name')})")
    return {"deleted": True, "id": maintenance_id}
