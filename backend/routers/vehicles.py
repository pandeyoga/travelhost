"""routers/vehicles.py — master armada: CRUD penuh (Phase 2).

List/detail: semua role login (driver read-only). Mutasi: owner/ops_admin.
DELETE diblokir bila armada masih terkait booking (guard RC-13, jaga FK).
"""
from fastapi import APIRouter, Depends, HTTPException, Query

from core_utils import new_id, now_iso, safe_doc
from db import get_db
from dependencies import require_role, require_section
from schemas import VehicleCreate, VehicleUpdate
from services.audit import record
from services.availability import vehicle_lock
from services.master_data import ref_counts, refs_text
from services.ops_integrity import biz_dates_or_400, refresh_active_snapshot
from services.availability import BLOCKED_VEHICLE_STATUSES
from services.refs import (VEHICLE_OWNERSHIPS, VEHICLE_STATUSES, must_be_choice,
                           vehicle_type_or_400)
from services.trips import vehicle_stats

router = APIRouter(prefix="/api", tags=["vehicles"])
MANAGER = require_role("owner", "ops_admin")
# RBAC-SECT-01: permukaan BACA modul ini WAJIB lewat pintu section, bukan sekadar "sudah login".
# Sebelum perbaikan ini `marketing_admin` mendapat HTTP 200 di seluruh GET di bawah (nama
# pelanggan, nominal booking, telepon sopir, posisi GPS) padahal menunya memang tidak
# pernah ditampilkan untuk peran itu — SSOT `permissions_config.SECTION_ACCESS` + FE
# `ROLE_MENU_ALLOWLIST` sama-sama mengecualikannya. Kelas bug BUG-0107 terulang: peran BARU
# (marketing_admin, lahir di FASE F) tidak pernah diuji ulang terhadap endpoint BACA LAMA.
VEHICLES = require_section("vehicles")


async def _next_code(db):
    codes = set(await db.vehicles.distinct("code"))
    n = 1
    while f"V-{n:02d}" in codes:
        n += 1
    return f"V-{n:02d}"


@router.get("/vehicles")
async def list_vehicles(status: str = Query(default=None), limit: int = Query(default=200, le=500),
                        skip: int = Query(default=0, ge=0), user=Depends(VEHICLES)):
    db = get_db()
    query = {}
    if status:
        query["status"] = status
    docs = await db.vehicles.find(query, {"_id": 0}).sort("code", 1).skip(skip).to_list(limit)
    # Tabel Armada menampilkan pemilik unit mitra. Tanpa penambahan NAMA di sini, kolomnya
    # hanya bisa menulis "Mitra" tanpa menyebut siapa — informasi yang justru dibutuhkan saat
    # menagih/meminjam unit. Satu query untuk semua (bukan N+1).
    partner_ids = [d.get("partner_id") for d in docs if d.get("partner_id")]
    names = {}
    if partner_ids:
        for p in await db.partners.find({"id": {"$in": list(set(partner_ids))}},
                                       {"_id": 0, "id": 1, "name": 1}).to_list(200):
            names[p["id"]] = p.get("name") or ""
    for d in docs:
        if d.get("partner_id"):
            d["partner_name"] = names.get(d["partner_id"], "")
    return safe_doc(docs)


@router.post("/vehicles")
async def create_vehicle(body: VehicleCreate, user=Depends(MANAGER)):
    db = get_db()
    biz_dates_or_400(kir_expiry=body.kir_expiry, tax_expiry=body.tax_expiry,  # L-49
                     last_service_date=body.last_service_date, next_service_date=body.next_service_date)
    plate = (body.plate_number or "").strip()
    if plate and await db.vehicles.find_one({"plate_number": plate}):
        raise HTTPException(status_code=400, detail="Nomor plat sudah terdaftar")
    if body.partner_id and not await db.partners.find_one({"id": body.partner_id}, {"_id": 1}):
        raise HTTPException(status_code=400, detail="Mitra tidak ditemukan")
    # INV-REF-01: pilihan WAJIB dari daftar yang benar-benar dipakai runtime. `type` diambil
    # dari SSOT mesin harga (VEHICLE_TYPE_LABELS) — tipe di luar daftar membuat unit tak punya
    # tarif; `ownership` di luar daftar membuat unit HILANG dari katalog publik tanpa pesan.
    vtype = vehicle_type_or_400(body.type, default="hiace")
    vstatus = must_be_choice(body.status, VEHICLE_STATUSES, field_label="Status armada",
                             default="available")
    vown = must_be_choice(body.ownership, VEHICLE_OWNERSHIPS, field_label="Kepemilikan",
                          default="owned")
    if vown == "partner" and not body.partner_id:
        raise HTTPException(status_code=400,
                            detail="Unit milik mitra wajib memilih mitranya (partner_id)")
    doc = {
        "id": new_id("veh"), "code": (body.code or "").strip() or await _next_code(db),
        "name": body.name.strip(), "plate_number": plate, "type": vtype,
        "capacity": int(body.capacity or 0), "status": vstatus,
        "kir_expiry": body.kir_expiry, "tax_expiry": body.tax_expiry,
        "last_service_date": body.last_service_date, "next_service_date": body.next_service_date,
        "odometer": float(body.odometer or 0), "features": body.features or [],
        # L-44: konfigurasi servis preventif dari form dulu tak tersimpan saat armada DIBUAT (hanya PATCH).
        "service_interval_km": body.service_interval_km, "service_interval_days": body.service_interval_days,
        "last_service_odometer": body.last_service_odometer,
        "photos": body.photos or [], "gallery": body.gallery or [],
        "tour_scenes": body.tour_scenes or [], "specs": body.specs or [],
        "highlights": body.highlights or [], "year": body.year, "color": body.color,
        # RC-B (INV-PRICE-02): tarif per unit TIDAK ditulis dari form armada.
        # Unit baru lahir tanpa override (0 = pakai tarif tipe); ubah via Master Harga.
        "price_from": None,
        "day_rate": 0,
        "publish_to_web": bool(body.publish_to_web is not False),
        "ownership": vown,
        "partner_id": body.partner_id or None,
        "notes": body.notes or "", "created_at": now_iso(),
    }
    await db.vehicles.insert_one(doc)
    await record(db, actor=user, action="create", entity_type="vehicle", entity_id=doc["id"],
                 after=doc, summary=f"Tambah armada {doc.get('name')} ({doc.get('code')})")
    return safe_doc(doc)


@router.get("/vehicles/{vehicle_id}")
async def get_vehicle(vehicle_id: str, user=Depends(VEHICLES)):
    doc = await get_db().vehicles.find_one({"id": vehicle_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Kendaraan tidak ditemukan")
    return safe_doc(doc)


@router.get("/vehicles/{vehicle_id}/trips")
async def vehicle_trips(vehicle_id: str, user=Depends(VEHICLES)):
    """E9: riwayat trip per armada + total (trip, km, revenue)."""
    db = get_db()
    if not await db.vehicles.find_one({"id": vehicle_id}, {"_id": 0}):
        raise HTTPException(status_code=404, detail="Kendaraan tidak ditemukan")
    totals, trips = await vehicle_stats(db, vehicle_id)
    if user.get("role") == "driver":
        # R3-02: sopir hanya melihat trip MILIKNYA di armada ini, tanpa pendapatan
        # (dulu: pelanggan, rute & revenue semua trip armada mana pun).
        from services.rbac_scope import own_driver_id
        me = await own_driver_id(db, user) or "__tanpa_driver__"
        trips = [{k: v for k, v in t.items() if k != "revenue"} for t in trips if t.get("driver_id") == me]
        totals = {"trips": len(trips), "completed": sum(1 for t in trips if t.get("status") == "completed"),
                  "distance_km": round(sum(float(t.get("distance_km") or 0) for t in trips), 1)}
    return {"totals": totals, "trips": safe_doc(trips)}


@router.get("/vehicles/{vehicle_id}/maintenance")
async def vehicle_maintenance(vehicle_id: str, user=Depends(VEHICLES)):
    """E10: riwayat service per armada + total biaya + jadwal servis berikutnya."""
    db = get_db()
    veh = await db.vehicles.find_one({"id": vehicle_id}, {"_id": 0})
    if not veh:
        raise HTTPException(status_code=404, detail="Kendaraan tidak ditemukan")
    recs = await db.maintenance_records.find({"vehicle_id": vehicle_id}, {"_id": 0}).sort("created_at", -1).to_list(500)
    done_cost = round(sum(float(m.get("cost") or 0) for m in recs if m.get("status") == "done"), 2)
    totals = {
        "count": len(recs), "total_cost": done_cost,
        "done": sum(1 for m in recs if m.get("status") == "done"),
        "next_service_date": veh.get("next_service_date"),
        "last_service_date": veh.get("last_service_date"),
    }
    if user.get("role") == "driver":  # R3-02: biaya bengkel bukan data kerja sopir
        from services.maintenance import strip_costs
        totals.pop("total_cost", None)
        recs = strip_costs(recs)
    return {"totals": totals, "records": safe_doc(recs)}


@router.patch("/vehicles/{vehicle_id}")
async def update_vehicle(vehicle_id: str, body: VehicleUpdate, user=Depends(MANAGER)):
    db = get_db()
    before = await db.vehicles.find_one({"id": vehicle_id}, {"_id": 0})
    if not before:
        raise HTTPException(status_code=404, detail="Kendaraan tidak ditemukan")
    updates = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    biz_dates_or_400(**{k: updates.get(k) for k in ("kir_expiry", "tax_expiry", "last_service_date",
                                                     "next_service_date")})  # L-49
    if "plate_number" in updates:
        plate = updates["plate_number"].strip()
        clash = await db.vehicles.find_one({"plate_number": plate, "id": {"$ne": vehicle_id}})
        if clash:
            raise HTTPException(status_code=400, detail="Nomor plat sudah dipakai armada lain")
        updates["plate_number"] = plate
    if updates.get("partner_id") and not await db.partners.find_one({"id": updates["partner_id"]}, {"_id": 1}):
        raise HTTPException(status_code=400, detail="Mitra tidak ditemukan")
    # INV-REF-01: jalur UBAH sama rawannya dengan jalur BUAT (audit menemukan PATCH menerima
    # type/status/ownership 'ngawur' walau POST-nya nanti dijaga).
    if "type" in updates:
        updates["type"] = vehicle_type_or_400(updates["type"], default=before.get("type"))
    if "status" in updates:
        # Status operasional dimiliki modul trip/maintenance — master data hanya lifecycle.
        if updates["status"] in ("on_trip", "maintenance"):
            raise HTTPException(status_code=400,
                                detail="Status 'on_trip'/'maintenance' diatur otomatis oleh trip & Maintenance, bukan dari master data")
        updates["status"] = must_be_choice(updates["status"], VEHICLE_STATUSES,
                                           field_label="Status armada",
                                           default=before.get("status"))
        # L-41/R2-06: lifecycle (master) ≠ status operasional. Form master yang mengirim 'available' tak
        # boleh menimpa 'on_trip'/'maintenance' yang dimiliki trip & perawatan (dulu unit di jalan/bengkel
        # tampil "Tersedia" setelah sekadar ganti nama).
        if updates["status"] == "available" and before.get("status") in ("on_trip", "maintenance"):
            updates.pop("status")
        elif updates["status"] in BLOCKED_VEHICLE_STATUSES and before.get("status") != updates["status"]:
            # E-57: unit dinonaktifkan/dijual padahal masih punya pesanan aktif → pesanan yatim di lapangan.
            live = await db.bookings.find(
                {"vehicle_id": vehicle_id, "status": {"$in": ["pending", "hold", "confirmed", "ongoing"]},
                 "end_datetime": {"$gte": now_iso()}}, {"_id": 0, "code": 1}).to_list(5)
            if live:
                raise HTTPException(status_code=400, detail=(
                    f"Armada masih punya pesanan aktif ({', '.join(b.get('code') or '-' for b in live)}) — "
                    "pindahkan/jadwal ulang dulu sebelum menonaktifkan/menjual"))
    if "ownership" in updates:
        updates["ownership"] = must_be_choice(updates["ownership"], VEHICLE_OWNERSHIPS,
                                               field_label="Kepemilikan",
                                               default=before.get("ownership"))
        if updates["ownership"] == "partner" and not (updates.get("partner_id")
                                                     or before.get("partner_id")):
            raise HTTPException(status_code=400,
                                detail="Unit milik mitra wajib memilih mitranya (partner_id)")
    if "capacity" in updates:
        updates["capacity"] = int(updates["capacity"])
    if "odometer" in updates:
        updates["odometer"] = float(updates["odometer"])
        # Odometer hanya naik; koreksi salah-ketik (turun) khusus owner & tercatat di audit.
        if updates["odometer"] < float(before.get("odometer") or 0) and user.get("role") != "owner":
            raise HTTPException(status_code=400, detail=(
                f"Odometer tidak boleh turun (sekarang {float(before.get('odometer') or 0):,.0f} km) — "
                "koreksi angka hanya oleh owner").replace(",", "."))
    # `publish_to_web` = False adalah nilai SAH (sembunyikan dari web); filter `is not None`
    # di atas sudah membuangnya, jadi ambil ulang dari body agar toggle "matikan" berfungsi.
    if body.publish_to_web is not None:
        updates["publish_to_web"] = bool(body.publish_to_web)
    if updates:
        await db.vehicles.update_one({"id": vehicle_id}, {"$set": updates})
    if updates.get("name") and updates["name"] != before.get("name"):  # L-63: pesanan aktif ikut nama baru
        await refresh_active_snapshot(db, "vehicle_id", vehicle_id, "vehicle_name", updates["name"])
    doc = await db.vehicles.find_one({"id": vehicle_id}, {"_id": 0})
    await record(db, actor=user, action="update", entity_type="vehicle", entity_id=vehicle_id,
                 before=before, after=doc, summary=f"Ubah armada {doc.get('name')} ({doc.get('code')})")
    return safe_doc(doc)


@router.delete("/vehicles/{vehicle_id}")
async def delete_vehicle(vehicle_id: str, user=Depends(MANAGER)):
    """L-61: hapus KERAS hanya armada tanpa riwayat; armada yang dirujuk booking, trip,
    perawatan, sub-charter atau biaya → DITOLAK (RESTRICT) dengan arahan ubah status ke
    Nonaktif/Terjual (siklus hidup armada = status, bukan hapus). Dulu hanya `bookings` yang dicek
    → trip/perawatan/sub-charter/lokasi yatim. Berjalan di `vehicle_lock` (kunci yang sama dengan
    pembuatan/jadwal ulang booking) → hapus ∥ booking baru tidak bisa saling menyalip."""
    db = get_db()
    before = await db.vehicles.find_one({"id": vehicle_id}, {"_id": 0})
    if not before:
        raise HTTPException(status_code=404, detail="Kendaraan tidak ditemukan")
    specs = [("booking", "bookings", {"vehicle_id": vehicle_id}),
             ("trip", "trips", {"vehicle_id": vehicle_id}),
             ("perawatan", "maintenance_records", {"vehicle_id": vehicle_id}),
             ("sub-charter", "subcharters", {"vehicle_id": vehicle_id}),
             ("biaya", "expenses", {"vehicle_id": vehicle_id})]
    async with vehicle_lock(db, vehicle_id):
        refs = await ref_counts(db, specs)
        if refs:
            raise HTTPException(status_code=400, detail=(
                f"Armada masih dirujuk {refs_text(refs)} — tidak bisa dihapus. "
                "Ubah status ke Nonaktif/Terjual agar riwayat tetap utuh"))
        await db.vehicles.delete_one({"id": vehicle_id})
        late = await ref_counts(db, specs)  # rujukan yang lahir bersamaan (jalur tanpa kunci armada)
        if late:
            await db.vehicles.insert_one(dict(before))
            raise HTTPException(status_code=409, detail=(
                f"Armada baru saja dirujuk {refs_text(late)} — penghapusan dibatalkan"))
    # Anak MILIK armada (riwayat GPS) ikut dihapus; tautan longgar dikosongkan (SET NULL).
    await db.locations.delete_many({"vehicle_id": vehicle_id})
    await db.drivers.update_many({"current_vehicle_id": vehicle_id}, {"$set": {"current_vehicle_id": None}})
    await db.schedule_shares.update_many({"vehicle_ids": vehicle_id}, {"$pull": {"vehicle_ids": vehicle_id}})
    await record(db, actor=user, action="delete", entity_type="vehicle", entity_id=vehicle_id,
                 before=before, summary=f"Hapus armada {before.get('name')} ({before.get('code')})")
    return {"deleted": True, "id": vehicle_id}
