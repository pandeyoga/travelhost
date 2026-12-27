"""routers/bookings.py — booking: list/calendar/detail + availability + create + edit + transisi.

Anti double-booking (INV-4) via services.availability.find_conflicts.
INV-1 total=base+Σaddons; INV-3 payment_status derivasi; INV-10 snapshot nama.
Urutan rute: literal (/calendar, /availability) sebelum /{booking_id}.
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from contextlib import nullcontext
from io import BytesIO
from typing import Optional

from core_utils import money, new_id, now_iso, safe_doc
from db import get_db
from dependencies import require_role, require_section
from schemas import BookingCreate, BookingReschedule, BookingUpdate, CancelBooking, CompletedDriverCorrection, GroupBookingCreate
from services.availability import assert_vehicle_bookable, find_conflicts, find_driver_conflicts, find_maintenance_conflicts, vehicle_lock, driver_lock
from services.rbac_scope import can_view_booking, scope_bookings_query
from services.audit import record
from services.counters import next_booking_code
from services.events import emit
from services.geo import parse_input_dt
from services.finance import derive_payment_status
from services.revenue import with_finance_log
from services.pricing import compute_quote, dp_amount_for, get_dp_percent, get_pricing_rules, span_days
from services.refs import destination_or_400, origin_or_400
from services.documents import OPEN_STATUS as OPEN_INVOICE
from services import booking_flow as bf
from services import booking_search as bs

router = APIRouter(prefix="/api", tags=["bookings"])
# RBAC: mutasi booking hanya untuk manajemen (owner/ops_admin). Driver read-only.
MANAGER = require_role("owner", "ops_admin")
OWNER_ONLY = require_role("owner")  # L-27: koreksi sopir booking selesai (fee dipindah)
# RBAC-SECT-01: permukaan BACA modul ini WAJIB lewat pintu section, bukan sekadar "sudah login".
# Sebelum perbaikan ini `marketing_admin` mendapat HTTP 200 di seluruh GET di bawah (nama
# pelanggan, nominal booking, telepon sopir, posisi GPS) padahal menunya memang tidak
# pernah ditampilkan untuk peran itu — SSOT `permissions_config.SECTION_ACCESS` + FE
# `ROLE_MENU_ALLOWLIST` sama-sama mengecualikannya. Kelas bug BUG-0107 terulang: peran BARU
# (marketing_admin, lahir di FASE F) tidak pernah diuji ulang terhadap endpoint BACA LAMA.
BOOKINGS = require_section("bookings")
# RBAC-CAL-01: endpoint kalender keberangkatan (grid + ekspor) = section "calendar" (owner/ops_admin).
CALENDAR = require_section("calendar")


def _slim_conflict(c):
    return {"id": c.get("id"), "code": c.get("code"), "status": c.get("status"),
            "start_datetime": c.get("start_datetime"), "end_datetime": c.get("end_datetime")}


def _slim_maint(m):
    return {"id": m.get("id"), "type": m.get("type"), "title": m.get("title"),
            "status": m.get("status"), "start_date": m.get("start_date"), "end_date": m.get("end_date")}


async def _next_code(db):
    """Kode booking atomik (A2) — anti-balapan via counters ($inc)."""
    return await next_booking_code(db)


@router.get("/bookings")
async def list_bookings(status: str = Query(default=None), vehicle_id: str = Query(default=None),
                        customer_id: str = Query(default=None), limit: int = Query(default=500, le=1000),
                        skip: int = Query(default=0, ge=0), user=Depends(BOOKINGS)):
    query = {}
    if status:
        query["status"] = status
    if vehicle_id:
        query["vehicle_id"] = vehicle_id
    if customer_id:
        query["customer_id"] = customer_id
    # INV-RBAC-05: driver hanya melihat trip miliknya (SSOT docs/05_NAVIGATION_MAP.md §3).
    query = await scope_bookings_query(get_db(), user, query)
    db = get_db()
    # S-12: `public_token` (kredensial halaman status pelanggan) tidak pernah ikut daftar — juga dibuang safe_doc.
    docs = await db.bookings.find(query, {"_id": 0, "public_token": 0}).sort("start_datetime", -1).skip(skip).to_list(limit)
    # UI: ikon "Kirim invoice WA" hanya utk booking yang punya invoice (dulu → 404 di klik).
    # Booking batal: hanya bila masih ada tagihan terbuka (denda belum lunas) — selaras
    # POST /bookings/{id}/send-invoice-wa yang memilih tagihan itu.
    ids = [d["id"] for d in docs]
    with_inv = set(await db.invoices.distinct("booking_id", {"booking_id": {"$in": ids}, "status": {"$ne": "void"}}))
    with_open = set(await db.invoices.distinct("booking_id", {"booking_id": {"$in": ids}, "status": {"$in": list(OPEN_INVOICE)}}))
    # H-07: anak grup ditagih lewat invoice GRUP (booking_ids) — ikon kirim invoice tetap muncul.
    with_inv |= set(await db.invoices.distinct("booking_ids", {"scope": "group", "booking_ids": {"$in": ids},
                                                               "status": {"$ne": "void"}}))
    return safe_doc([{**d, "has_invoice": d["id"] in (with_open if d.get("status") == "cancelled" else with_inv)}
                     for d in docs])


def _period_query(month=None, start=None, end=None) -> dict:
    """Booking yang MEMAKAI unit di bulan/rentang (hari WIB, SSOT schedule_share.period_bounds):
    mulai sebelum akhir periode DAN selesai setelah awal periode. Dulu hanya yang BERANGKAT di periode
    — sewa 28 Nov–3 Des hilang dari kalender & ekspor Desember (permintaan klien 16-12-2026)."""
    from services.schedule_share import overlap_filter, period_bounds
    if start and end:
        scope = {"type": "range", "start": start[:10], "end": end[:10]}
    elif month:
        scope = {"type": "month", "month": month}
    else:
        return {}
    try:
        lo, hi = period_bounds(scope)
    except ValueError:
        raise HTTPException(status_code=400, detail="Periode tidak valid (bulan YYYY-MM / tanggal YYYY-MM-DD)")
    return overlap_filter(lo, hi)


@router.get("/bookings/calendar")
async def bookings_calendar(month: str = Query(default=None), user=Depends(CALENDAR)):
    query = _period_query(month=month)
    docs = await get_db().bookings.find(
        query,
        {"_id": 0, "id": 1, "code": 1, "customer_name": 1, "vehicle_id": 1, "vehicle_name": 1,
         "driver_id": 1, "driver_name": 1, "start_datetime": 1, "end_datetime": 1,
         "payment_status": 1, "status": 1, "hold_expires_at": 1, "source": 1,
         "requested_vehicle_type": 1, "pax": 1},
    ).sort("start_datetime", 1).to_list(1000)
    return safe_doc(docs)


@router.get("/bookings/calendar/export")
async def bookings_calendar_export(month: str = Query(default=None), start: str = Query(default=None),
                                   end: str = Query(default=None), format: str = Query(default="excel"),
                                   group: str = Query(default=None), user=Depends(CALENDAR)):
    """Ekspor jadwal keberangkatan ke PDF / Excel (siap cetak & dibagikan).

    Cakupan: `month=YYYY-MM` ATAU rentang `start=YYYY-MM-DD&end=YYYY-MM-DD`.
    `group=vehicle` -> dikelompokkan per armada (bagian/sheet terpisah).
    """
    from services.calendar_export import calendar_pdf, calendar_xlsx, period_label
    from services.documents import org_name
    query = _period_query(month=month, start=start, end=end)
    rows = await get_db().bookings.find(query, {"_id": 0}).sort("start_datetime", 1).to_list(3000)
    rows = safe_doc(rows)
    label = period_label(month=month, start=start, end=end)
    grouped = (group or "").lower() == "vehicle"
    tag = (start or month or "semua")
    if (format or "").lower() == "pdf":
        blob = calendar_pdf(label, rows, grouped=grouped, org=await org_name(get_db()))
        return StreamingResponse(
            BytesIO(blob), media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="kalender-keberangkatan-{tag}.pdf"'},
        )
    blob = calendar_xlsx(label, rows, grouped=grouped, org=await org_name(get_db()))
    return StreamingResponse(
        BytesIO(blob),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="kalender-keberangkatan-{tag}.xlsx"'},
    )


@router.get("/bookings/availability")
async def check_availability(vehicle_id: str = Query(default=None), start: str = Query(default=None),
                             end: str = Query(default=None), exclude_id: str = Query(default=None),
                             user=Depends(BOOKINGS)):
    if not vehicle_id or not start or not end:
        return {"available": None, "conflicts": [], "maintenance": [], "reason": "Lengkapi vehicle_id, start, end"}
    s_dt, e_dt = parse_input_dt(start), parse_input_dt(end)  # L-50: tafsir sama dgn saat menyimpan
    if not s_dt or not e_dt:
        return {"available": None, "conflicts": [], "maintenance": [], "reason": "Format tanggal tidak valid"}
    start, end = s_dt.isoformat(), e_dt.isoformat()
    conflicts = await find_conflicts(get_db(), vehicle_id, start, end, exclude_id)
    maint = await find_maintenance_conflicts(get_db(), vehicle_id, start, end)
    return {"available": len(conflicts) == 0 and len(maint) == 0,
            "conflicts": [_slim_conflict(c) for c in conflicts],
            "maintenance": [_slim_maint(m) for m in maint]}


@router.post("/bookings")
async def create_booking(body: BookingCreate, user=Depends(MANAGER)):
    db = get_db()
    customer = await db.customers.find_one({"id": body.customer_id}, {"_id": 0})
    if not customer:
        raise HTTPException(status_code=400, detail="Customer tidak ditemukan")
    vehicle = await db.vehicles.find_one({"id": body.vehicle_id}, {"_id": 0})
    if not vehicle:
        raise HTTPException(status_code=400, detail="Armada tidak ditemukan")
    assert_vehicle_bookable(vehicle)  # R2-06
    driver = None
    if body.driver_id:
        driver = await db.drivers.find_one({"id": body.driver_id}, {"_id": 0})
        if not driver:
            raise HTTPException(status_code=400, detail="Driver tidak ditemukan")
    if not body.start_datetime or not body.end_datetime:
        raise HTTPException(status_code=400, detail="Tanggal mulai & selesai wajib diisi")
    # INV-REF-02 (RC-E): destinasi & titik jemput WAJIB dari master — bukan teks bebas.
    destination = await destination_or_400(db, body.destination)
    origin = await origin_or_400(db, body.origin)
    # L-50: waktu tanpa zona = jam dinding WIB (eksplisit), bukan UTC diam-diam.
    start_dt = parse_input_dt(body.start_datetime)
    end_dt = parse_input_dt(body.end_datetime)
    if not start_dt or not end_dt:
        raise HTTPException(status_code=400, detail="Format tanggal tidak valid")
    if end_dt <= start_dt:
        raise HTTPException(status_code=400, detail="Tanggal selesai harus setelah tanggal mulai")
    # Normalkan ke ISO UTC kanonik (+00:00) agar konsisten dgn seed & gate INV-4.
    start_iso = start_dt.isoformat()
    end_iso = end_dt.isoformat()
    conflicts = await find_conflicts(db, body.vehicle_id, start_iso, end_iso)
    if conflicts:
        codes = ", ".join(c.get("code", c.get("id")) for c in conflicts)
        raise HTTPException(status_code=400, detail=f"Armada bentrok dengan booking aktif: {codes}")
    maint = await find_maintenance_conflicts(db, body.vehicle_id, start_iso, end_iso)
    if maint:
        titles = ", ".join((m.get("title") or m.get("type") or "perawatan") for m in maint)
        raise HTTPException(status_code=400, detail=f"Armada dalam masa perawatan: {titles}")
    # RC-07: bila driver ikut di-assign saat pembuatan, tolak bila bentrok jadwal driver.
    if body.driver_id:
        dconf = await find_driver_conflicts(db, body.driver_id, start_iso, end_iso)
        if dconf:
            raise HTTPException(status_code=400,
                                detail=f"Driver bentrok dengan booking aktif: {dconf[0].get('code')}")
    add_ons = [a.model_dump() if hasattr(a, "model_dump") else dict(a) for a in (body.add_ons or [])]
    base = money(body.base_price)
    # B1 Pricing Engine: bila harga dasar tak diisi (≤0), hitung otomatis dari pricing_rules
    # (tarif per tipe armada × durasi + surcharge akhir pekan/hari libur). Admin tetap bisa
    # override dengan mengisi base_price manual.
    if base <= 0:
        rules = await get_pricing_rules(db)
        op = await db.settings.find_one({"key": "operational"}, {"_id": 0})
        holidays = (op.get("value") or {}).get("holidays", []) if op else []
        quote = compute_quote(rules, vehicle_type=vehicle.get("type"),
                              days=span_days(start_iso, end_iso),
                              when=start_iso, holidays=holidays, include_travel=True,
                              day_rate=vehicle.get("day_rate"))
        base = money(quote["total"])
    total = money(base + sum(float(a.get("amount", 0) or 0) for a in add_ons))
    # E18: DP-gate — bila require_dp, buat sebagai 'hold' (reservasi menunggu DP) + auto-expire.
    status, hold_fields = "confirmed", {}
    _dp_pct = await get_dp_percent(db) if body.require_dp else 0
    if body.require_dp and _dp_pct > 0:  # E-35: DP 0% → tak ada yang ditunggu → langsung confirmed
        _flow = await bf.get_flow(db)
        status = "hold"
        hold_fields = bf.hold_fields(total=total, dp_percent=_dp_pct,
                                     hold_hours=body.hold_hours or _flow.get("approval_hold_hours") or 24,
                                     rounding=(await get_pricing_rules(db)).get("rounding"))
    doc = {
        "id": new_id("bk"), "code": await _next_code(db),
        "customer_id": body.customer_id, "vehicle_id": body.vehicle_id, "driver_id": body.driver_id,
        "origin": origin, "destination": destination,
        "start_datetime": start_iso, "end_datetime": end_iso,
        "base_price": base, "add_ons": add_ons, "total_amount": total, "paid_amount": 0,
        "payment_status": "belum_bayar", "status": status,
        "customer_name": customer.get("name"), "vehicle_name": vehicle.get("name"),
        "driver_name": driver.get("name") if driver else None,
        "notes": body.notes or "", "created_at": now_iso(), **hold_fields,
    }
    # RC-16 (anti-TOCTOU): cek-final + insert HARUS serial per armada. Tanpa mutex, N request
    # paralel utk armada+waktu sama bisa sama-sama lolos find_conflicts lalu sama-sama insert
    # (terbukti empiris: 13 dari 16 request paralel membuat double-booking). MongoDB standalone
    # (tanpa transaksi) → pakai mutex per-armada (booking_locks) supaya bagian kritis serial.
    # R4-09/E-24: sopir juga dikunci (urutan tetap: armada → sopir) & dicek ulang DI DALAM kunci —
    # dulu cek sopir hanya di luar kunci armada: 2 booking paralel (armada beda, sopir sama) lolos.
    async with vehicle_lock(db, body.vehicle_id) as vlock, \
            (driver_lock(db, body.driver_id) if body.driver_id else nullcontext()):
        conflicts = await find_conflicts(db, body.vehicle_id, start_iso, end_iso)
        if conflicts:
            codes = ", ".join(c.get("code", c.get("id")) for c in conflicts)
            raise HTTPException(status_code=400, detail=f"Armada bentrok dengan booking aktif: {codes}")
        maint = await find_maintenance_conflicts(db, body.vehicle_id, start_iso, end_iso)
        if maint:
            titles = ", ".join((m.get("title") or m.get("type") or "perawatan") for m in maint)
            raise HTTPException(status_code=400, detail=f"Armada dalam masa perawatan: {titles}")
        if body.driver_id:
            dconf = await find_driver_conflicts(db, body.driver_id, start_iso, end_iso)
            if dconf:
                raise HTTPException(status_code=400, detail=f"Driver bentrok dengan booking aktif: {dconf[0].get('code')}")
        await vlock.verify()  # L-46: kunci masih milik kita (token pagar) sebelum tulis reservasi
        await db.bookings.insert_one(doc)
    # Hold belum 'confirmed' → jangan emit booking.confirmed (WA konfirmasi menyusul saat DP masuk).
    if status == "confirmed":
        await bf.emit_booking_confirmed(db, doc)
    return safe_doc(doc)


@router.post("/bookings/group")
async def create_group_booking(body: GroupBookingCreate, user=Depends(MANAGER)):
    """E20 (kompatibel): kini memanggil SSOT services.booking_groups.create_group — grup GRP-xxxx,
    idempoten, saga semua-atau-tidak, cek sopir dobel antar-unit, DP & batas hold bersama.
    Bentuk respons lama dipertahankan (group_id, count, grand_total, require_dp, bookings)."""
    from services.booking_groups import create_group
    g = await create_group(get_db(), body, user)
    return {"group_id": g["id"], "group_code": g["code"], "count": len(g["bookings"]),
            "grand_total": g["summary"]["total_amount"], "require_dp": bool(g.get("require_dp")),
            "bookings": g["bookings"], "group": g}


@router.get("/bookings/destination-options")
async def booking_destination_options(user=Depends(BOOKINGS)):
    """INV-REF-02: pilihan destinasi utk form booking ERP — dari master `destinations`."""
    rows = await get_db().destinations.find(
        {"deleted": {"$ne": True}, "ops_active": {"$ne": False}},
        {"_id": 0, "name": 1, "slug": 1}).sort("name", 1).to_list(500)
    return [{"value": r.get("name"), "label": r.get("name"), "slug": r.get("slug")}
            for r in rows if r.get("name")]


@router.get("/bookings/{booking_id}")
async def get_booking(booking_id: str, user=Depends(BOOKINGS)):
    db = get_db()
    doc = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    # INV-RBAC-05: driver tak boleh membuka detail booking milik driver lain.
    if not await can_view_booking(db, user, doc):
        raise HTTPException(status_code=403, detail="Akses ditolak: booking ini bukan trip Anda")
    payments = await db.payments.find({"booking_id": booking_id}, {"_id": 0}).sort("paid_at", 1).to_list(500)
    out = safe_doc(doc)
    out["payments"] = safe_doc(payments)
    return out


@router.patch("/bookings/{booking_id}")
async def update_booking(booking_id: str, body: BookingUpdate, user=Depends(MANAGER)):
    db = get_db()
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    closed = booking.get("status") in ("cancelled", "completed")
    updates = {}
    if body.notes is not None:
        updates["notes"] = body.notes
    # INV-REF-02: origin/destinasi hanya divalidasi bila DIUBAH — booking lama (nilai warisan
    # pra-master) tetap bisa diedit field lain tanpa dipaksa ganti.
    if body.destination is not None and body.destination != booking.get("destination"):
        updates["destination"] = await destination_or_400(db, body.destination)
    if body.origin is not None and body.origin != booking.get("origin"):
        updates["origin"] = await origin_or_400(db, body.origin)
    route = {k: updates[k] for k in ("destination", "origin") if k in updates}
    if closed and route:  # riwayat & dokumen yang sudah terbit tidak ditulis ulang
        raise HTTPException(status_code=400, detail="Booking selesai/dibatalkan — rute tidak bisa diubah")
    new_driver = (body.driver_id or None) if body.driver_id is not None else booking.get("driver_id")
    if body.driver_id is not None and new_driver != (booking.get("driver_id") or None):
        # L-42/E-32: sopir booking & trip SATU penugasan. Dulu booking selesai/batal boleh ganti sopir
        # (trip & fee tetap atas sopir lama) dan "kosongkan sopir" tak menyentuh trip (sopir lama tetap
        # menjalankan tugas).
        if closed:
            raise HTTPException(status_code=400, detail=(
                "Booking selesai/dibatalkan — sopir tidak bisa diganti di sini (trip & fee sopir sudah tercatat). "
                "Owner: pakai Koreksi sopir booking selesai (fee ikut dipindah)"))
        if new_driver:
            driver = await db.drivers.find_one({"id": new_driver}, {"_id": 0})
            if not driver:
                raise HTTPException(status_code=400, detail="Driver tidak ditemukan")
            # RC-07 + RC-16 (dimensi driver): cek-lalu-tulis diserialkan per-sopir (driver_lock).
            async with driver_lock(db, new_driver):
                dconf = await find_driver_conflicts(
                    db, new_driver, booking.get("start_datetime"),
                    booking.get("end_datetime"), exclude_booking_id=booking_id)
                if dconf:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Driver bentrok dengan booking aktif: {dconf[0].get('code')}")
                # Trip yang belum selesai IKUT pindah ke sopir baru (dulu hanya booking).
                from services.trips import reassign_trip_driver
                await reassign_trip_driver(db, booking, driver, user)
                res = await db.bookings.update_one(
                    {"id": booking_id, "status": {"$nin": ["cancelled", "completed"]}},
                    {"$set": {**updates, "driver_id": new_driver, "driver_name": driver.get("name")}})
                if not res.matched_count:
                    raise HTTPException(status_code=409, detail="Status booking baru saja berubah — muat ulang")
                updates = {}
        else:
            from services.trips import unassign_trip_driver
            await unassign_trip_driver(db, booking)
            updates.update({"driver_id": None, "driver_name": None})
    if updates:
        await db.bookings.update_one({"id": booking_id}, {"$set": updates})
    if route:  # L-63: nama & koordinat tujuan trip aktif ikut rute booking
        from services.trips import refresh_trip_route
        await refresh_trip_route(db, booking_id, destination=route.get("destination"), origin=route.get("origin"))
    doc = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    return safe_doc(doc)


@router.post("/bookings/{booking_id}/driver-correction")
async def correct_completed_driver(booking_id: str, body: CompletedDriverCorrection, user=Depends(OWNER_ONLY)):
    """L-27 (R2-18): koreksi sopir booking SELESAI (owner, alasan wajib). Fee trip dipindah lewat entri:
    pembalik untuk sopir lama + entri baru untuk sopir baru (services.driver_fee_ledger). Fee yang sudah
    dicairkan / trip yang sudah masuk payroll → 409 kecuali `allow_settled` (penyesuaian eksplisit)."""
    from services.audit import record
    from services.driver_fee_ledger import transfer_completed_trip_fee
    db = get_db()
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    if booking.get("status") != "completed":
        raise HTTPException(status_code=400, detail="Koreksi ini hanya untuk booking SELESAI — booking aktif diganti lewat Ubah booking")
    driver = await db.drivers.find_one({"id": body.driver_id}, {"_id": 0})
    if not driver:
        raise HTTPException(status_code=400, detail="Driver tidak ditemukan")
    if driver.get("archived"):
        raise HTTPException(status_code=400, detail="Sopir ini sudah diarsipkan — pilih sopir lain")
    out = await transfer_completed_trip_fee(db, booking, driver, body.reason.strip(), user,
                                            allow_settled=bool(body.allow_settled))
    await record(db, actor=user, action="driver_correction", entity_type="booking", entity_id=booking_id, after=out,
                 summary=(f"Koreksi sopir booking selesai {booking.get('code')}: {booking.get('driver_name') or '-'} → "
                          f"{driver.get('name')} ({len(out['moved'])} entri fee dipindah): {body.reason.strip()[:80]}"))
    return {**out, "booking": safe_doc(await db.bookings.find_one({"id": booking_id}, {"_id": 0}))}


# Konfirmasi manual hanya dari status "menunggu". Dulu tanpa guard: booking batal/selesai/
# berjalan bisa di-"confirm" lagi → hidup kembali di kalender & dispatch (status zombie).
CONFIRMABLE = ("pending", "hold")


async def _set_status(booking_id, new_status, extra=None, only_from=None):
    db = get_db()
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    updates = {"status": new_status}
    if extra:
        updates.update(extra)
    query = {"id": booking_id}
    if only_from:  # CAS: status berubah di antara baca & tulis → tolak, jangan timpa
        query["status"] = {"$in": list(only_from)}
    res = await db.bookings.update_one(query, {"$set": updates})
    if not res.matched_count:
        raise HTTPException(status_code=409, detail="Status booking baru saja berubah — muat ulang")
    doc = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    return safe_doc(doc)


@router.post("/bookings/{booking_id}/confirm")
async def confirm_booking(booking_id: str, user=Depends(MANAGER)):
    db = get_db()
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    if booking.get("status") == "confirmed":  # idempotent — tanpa emit/WA ulang
        return safe_doc(booking)
    _group_redirect(booking, "dikonfirmasi serentak lewat gerbang DP grup (catat pembayaran grup)")
    if booking.get("status") not in CONFIRMABLE:
        raise HTTPException(status_code=400, detail=(
            f"Booking berstatus '{booking.get('status')}' tidak bisa dikonfirmasi"))
    # R2-02: prasyarat `confirmed` sama dgn /approve — permintaan web (pending) bisa tanpa armada &
    # Rp0; dulu lolos (cek bentrok dgn vehicle_id kosong = []) → booking confirmed tanpa unit/harga.
    if not booking.get("vehicle_id") or money(booking.get("total_amount")) <= 0:
        raise HTTPException(status_code=400, detail=(
            "Booking belum punya armada/harga — gunakan Setujui (pilih armada & harga) dulu"))
    assert_vehicle_bookable(await db.vehicles.find_one({"id": booking.get("vehicle_id")}, {"_id": 0}) or {})
    # RC-16 (anti-TOCTOU): cek-bentrok + set-status harus serial per armada — dua booking
    # BERBEDA utk armada sama bisa dikonfirmasi paralel (status pending tak saling memblok).
    # L-39: sopir ikut dikunci (armada → sopir) bila booking sudah bersopir.
    async with vehicle_lock(db, booking.get("vehicle_id")), \
            (driver_lock(db, booking["driver_id"]) if booking.get("driver_id") else nullcontext()):
        conflicts = await find_conflicts(db, booking.get("vehicle_id"), booking.get("start_datetime"),
                                         booking.get("end_datetime"), exclude_id=booking_id)
        if conflicts:
            codes = ", ".join(c.get("code", c.get("id")) for c in conflicts)
            raise HTTPException(status_code=400, detail=f"Tidak bisa konfirmasi — bentrok: {codes}")
        # Konsistensi dgn create/approve/reschedule: re-cek perawatan (INV-21) & driver (RC-07) juga.
        maint = await find_maintenance_conflicts(db, booking.get("vehicle_id"), booking.get("start_datetime"),
                                                 booking.get("end_datetime"))
        if maint:
            titles = ", ".join((m.get("title") or m.get("type") or "perawatan") for m in maint)
            raise HTTPException(status_code=400, detail=f"Tidak bisa konfirmasi — armada dalam perawatan: {titles}")
        if booking.get("driver_id"):
            dconf = await find_driver_conflicts(db, booking["driver_id"], booking.get("start_datetime"),
                                                booking.get("end_datetime"), exclude_booking_id=booking_id)
            if dconf:
                raise HTTPException(status_code=400,
                                    detail=f"Tidak bisa konfirmasi — driver bentrok: {dconf[0].get('code')}")
        res = await _set_status(booking_id, "confirmed", only_from=CONFIRMABLE)
    await record(db, actor=user, action="confirm", entity_type="booking", entity_id=booking_id,
                 summary=f"Konfirmasi booking {res.get('code')}")
    await bf.emit_booking_confirmed(db, res)
    return res


def _group_redirect(booking: dict, how: str) -> None:
    """H-10/H-14: anak grup ber-uang grup tidak diubah lewat jalur tunggal (memecah gerbang DP, uang &
    invoice grup) → 409 yang menunjuk halaman grup. Rombongan lama (per_unit_legacy) tetap per unit."""
    from services.booking_groups import is_group_finance
    if is_group_finance(booking):
        raise HTTPException(status_code=409, detail=(
            f"Booking ini bagian dari grup {booking.get('group_code')} — {how}"))


async def _release_booking_resources(db, booking):
    """RC-04 — delegasi ke SSOT services.trips.release_booking_resources (pindah demi batas ukuran file)."""
    from services.trips import release_booking_resources
    await release_booking_resources(db, booking)


@router.post("/bookings/{booking_id}/cancel")
async def cancel_booking(booking_id: str, body: Optional[CancelBooking] = None, user=Depends(MANAGER)):
    """E21: batalkan booking + simpan kebijakan denda/refund MANUAL (ops isi nominal).
    Body opsional; bila kosong → cancel tanpa denda/refund (kompat perilaku lama).
    L-45: diserialkan per booking dgn penyelesaian/mulai trip (kunci `booking:<id>`)."""
    from services.trips import _booking_lock
    db = get_db()
    if not await db.bookings.find_one({"id": booking_id}, {"_id": 1}):
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    async with _booking_lock(db, booking_id):
        return await _cancel_booking(db, booking_id, body, user)


async def _cancel_booking(db, booking_id: str, body, user):
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})  # dibaca ulang DI DALAM kunci
    if not booking:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    # State-machine guard: booking SELESAI tidak boleh dibatalkan (mencegah completed→cancelled
    # yang merusak pengakuan pendapatan/riwayat). Sudah cancelled → idempotent (tanpa refund ganda).
    if booking.get("status") == "completed":
        raise HTTPException(status_code=400, detail="Booking sudah selesai — tidak bisa dibatalkan")
    if booking.get("status") == "cancelled" and booking.get("group_op_id"):
        return safe_doc(booking)  # dibatalkan oleh operasi grup (pembukuannya dilanjutkan layanan grup)
    if booking.get("status") != "cancelled":
        _group_redirect(booking, "dibatalkan lewat Batalkan unit di halaman grup (pratinjau denda → realokasi → refund)")
    if booking.get("status") == "cancelled":
        if "paid_at_cancel" in booking and not booking.get("cancel_posted_at"):
            # L-14/R4-11: batal sebelumnya terputus (crash) setelah transisi status → lanjutkan pembukuan
            # (void invoice, refund, invoice denda, lepas armada) — semua langkah idempoten.
            await _finish_cancellation(db, booking, user)
            booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
        return safe_doc(booking)
    # R2-07: trip yang SEDANG di jalan tidak dibatalkan diam-diam (armada dilepas padahal masih membawa
    # penumpang; km & fee sopir hilang). Selesaikan trip dulu, lalu tagih/refund sesuai kesepakatan.
    on_road = await db.trips.find_one({"booking_id": booking_id, "status": {"$in": ["to_pickup", "on_trip"]}},
                                      {"_id": 0, "status": 1})
    if booking.get("status") == "ongoing" or on_road:
        raise HTTPException(status_code=400, detail=(
            "Perjalanan sedang berlangsung — selesaikan trip (Selesaikan booking) dulu, "
            "lalu catat refund/penyesuaian bila perlu"))
    # E21: normalisasi + validasi nilai denda/refund
    reason = ""
    cfee = 0.0
    refund = 0.0
    if body is not None:
        reason = (body.reason or "").strip()
        cfee = float(body.cancellation_fee or 0)
        refund = float(body.refund_amount or 0)
        if cfee < 0 or refund < 0:
            raise HTTPException(status_code=400, detail="Denda/refund tak boleh negatif")
    paid = float(booking.get("paid_amount") or 0)
    if refund > paid:
        raise HTTPException(status_code=400, detail=f"Refund melebihi terbayar (paid={paid:.0f})")
    # Uang yang TETAP ditahan (terbayar − refund) harus punya dasar = denda. Dulu terbayar 500rb,
    # denda 300rb, refund 100rb → 100rb tertahan tanpa catatan apa pun.
    if money(paid) - money(refund) > money(cfee):
        raise HTTPException(status_code=400, detail=(
            f"Uang tertahan Rp {money(paid) - money(refund):,} melebihi denda Rp {money(cfee):,} — "
            f"naikkan refund menjadi Rp {max(money(paid) - money(cfee), 0):,} atau naikkan denda").replace(",", "."))
    if await bf.pending_proof(db, booking_id):
        raise HTTPException(status_code=400, detail="Ada bukti transfer DP yang menunggu verifikasi — "
                            "verifikasi (catat pembayarannya) atau tolak buktinya dulu sebelum membatalkan")
    # Set status + simpan snapshot kebijakan pembatalan (L-68: bentuk seragam semua jalur batal).
    from services.ops_integrity import cancel_fields
    cancel_meta = {
        **cancel_fields("admin", reason, user=user),
        "cancellation_reason": reason,  # alasan admin boleh kosong (kompat perilaku lama)
        "cancellation_fee": cfee,
        "refund_amount": refund,
        "paid_at_cancel": paid,  # L-14: dasar status invoice denda saat pembukuan dilanjutkan
    }
    # CAS: hanya SATU permintaan cancel yang menang transisi → refund/denda diposting sekali
    # (dulu dua cancel paralel sama-sama lolos cek "sudah cancelled" lalu sama-sama refund).
    # R4-01: CAS juga pada `paid_amount` yang divalidasi — pembayaran yang masuk di sela validasi
    # (bayar ∥ batal) dulu membuat booking batal DENGAN uang tanpa refund/denda tercatat.
    # L-45: `ongoing` (trip baru saja dimulai di sela validasi) tidak boleh dibatalkan.
    won = await db.bookings.find_one_and_update(
        {"id": booking_id, "status": {"$nin": ["cancelled", "completed", "ongoing"]},
         "paid_amount": booking.get("paid_amount")}, {"$set": cancel_meta})
    if not won:
        cur = await db.bookings.find_one({"id": booking_id}, {"_id": 0}) or {}
        if cur.get("status") == "completed":
            raise HTTPException(status_code=400, detail="Booking sudah selesai — tidak bisa dibatalkan")
        if cur.get("status") == "ongoing":
            raise HTTPException(status_code=400, detail="Perjalanan baru saja dimulai — selesaikan trip dulu")
        if cur.get("status") != "cancelled":
            raise HTTPException(status_code=409, detail=(
                "Ada pembayaran baru masuk saat membatalkan — muat ulang lalu tentukan refund/denda lagi"))
        return safe_doc(cur)
    # Pembukuan pembatalan (void tagihan terbuka, refund, invoice denda) — oleh pemenang CAS; bila proses
    # mati di tengah, klik Batalkan lagi melanjutkannya (_finish_cancellation, idempoten).
    await _finish_cancellation(db, {**booking, **cancel_meta}, user)
    res = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    await record(db, actor=user, action="cancel", entity_type="booking", entity_id=booking_id,
                 summary=f"Batalkan booking {res.get('code')} (denda={cfee:.0f}, refund={refund:.0f})")
    return safe_doc(res)


async def _finish_cancellation(db, booking: dict, user) -> None:
    """Langkah sesudah transisi `cancelled` (L-14): pembukuan + pelepasan armada/trip, lalu penanda
    `cancel_posted_at`. Idempoten: refund (payment + `refund_posted`), invoice denda, void invoice."""
    from services.booking_cancel import post_cancellation
    await post_cancellation(db, booking, reason=booking.get("cancellation_reason") or "",
                            cfee=float(booking.get("cancellation_fee") or 0),
                            refund=float(booking.get("refund_amount") or 0),
                            paid=float(booking.get("paid_at_cancel") or 0),
                            ts=booking.get("cancelled_at") or now_iso(), user=user)
    await _release_booking_resources(db, booking)  # RC-04: bebaskan armada + batalkan trip yatim
    # G1/E21: beri tahu pelanggan via WA/CRM (dedupe per booking → aman saat dilanjutkan).
    from services.wa_payload import build_wa_payload
    payload = await build_wa_payload(db, booking)
    payload.update({"cancellation_reason": booking.get("cancellation_reason") or "",
                    "cancellation_fee": float(booking.get("cancellation_fee") or 0),
                    "refund_amount": float(booking.get("refund_amount") or 0)})
    await emit(db, "booking.cancelled", payload, source="bookings", ref_type="booking",
               ref_id=booking["id"], dedupe_key=f"booking.cancelled:{booking['id']}")
    await db.bookings.update_one({"id": booking["id"]}, {"$set": {"cancel_posted_at": now_iso()}})


@router.post("/bookings/{booking_id}/reschedule")
async def reschedule_booking(booking_id: str, body: BookingReschedule, user=Depends(MANAGER)):
    """E17: jadwal ulang booking (tanggal &/atau armada) dgn RE-CEK ketersediaan penuh
    (INV-4 armada + INV-21 perawatan + RC-07 driver). Emit `booking.rescheduled` → WA."""
    db = get_db()
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    if booking.get("status") in ("cancelled", "completed"):
        raise HTTPException(status_code=400, detail="Booking selesai/dibatalkan tidak bisa dijadwalkan ulang")
    _group_redirect(booking, "dijadwal ulang lewat Jadwal ulang di halaman grup (cek antar-unit & harga grup)")
    start_dt = parse_input_dt(body.start_datetime)  # L-50: tanpa zona = WIB
    end_dt = parse_input_dt(body.end_datetime)
    if not start_dt or not end_dt:
        raise HTTPException(status_code=400, detail="Format tanggal tidak valid")
    if end_dt <= start_dt:
        raise HTTPException(status_code=400, detail="Tanggal selesai harus setelah tanggal mulai")
    start_iso, end_iso = start_dt.isoformat(), end_dt.isoformat()
    vehicle_id = body.vehicle_id or booking.get("vehicle_id")
    if booking.get("status") == "ongoing":
        # L-42/E-32: perjalanan sudah berjalan — hanya PERPANJANGAN/pemendekan tanggal selesai yang sah.
        # Dulu jam mulai & armada booking bisa digeser sementara trip yang berjalan tetap unit/jam lama.
        same_start = parse_input_dt(booking.get("start_datetime")) == start_dt
        if not same_start or vehicle_id != booking.get("vehicle_id"):
            raise HTTPException(status_code=400, detail=(
                "Perjalanan sedang berlangsung — hanya tanggal selesai yang bisa diubah (perpanjangan); "
                "armada & jam mulai tetap"))
    vehicle = await db.vehicles.find_one({"id": vehicle_id}, {"_id": 0})
    if not vehicle:
        raise HTTPException(status_code=400, detail="Armada tidak ditemukan")
    if vehicle_id != booking.get("vehicle_id"):
        assert_vehicle_bookable(vehicle)  # R2-06 (unit baru saja; unit lama tetap boleh digeser)
    # RC-16 (anti-TOCTOU): re-cek + update jadwal harus serial per armada tujuan.
    # L-39: sopir booking ikut dikunci (armada → sopir) — jadwal baru bisa menabrak tugas lain sopir itu.
    async with vehicle_lock(db, vehicle_id), \
            (driver_lock(db, booking["driver_id"]) if booking.get("driver_id") else nullcontext()):
        conflicts = await find_conflicts(db, vehicle_id, start_iso, end_iso, exclude_id=booking_id)
        if conflicts:
            codes = ", ".join(c.get("code", c.get("id")) for c in conflicts)
            raise HTTPException(status_code=400, detail=f"Armada bentrok dengan booking aktif: {codes}")
        maint = await find_maintenance_conflicts(db, vehicle_id, start_iso, end_iso)
        if maint:
            titles = ", ".join((m.get("title") or m.get("type") or "perawatan") for m in maint)
            raise HTTPException(status_code=400, detail=f"Armada dalam masa perawatan: {titles}")
        if booking.get("driver_id"):
            dconf = await find_driver_conflicts(db, booking["driver_id"], start_iso, end_iso,
                                                exclude_booking_id=booking_id)
            if dconf:
                raise HTTPException(status_code=400,
                                    detail=f"Driver bentrok dengan booking aktif: {dconf[0].get('code')}")
        old_start, old_end = booking.get("start_datetime"), booking.get("end_datetime")
        updates = {"start_datetime": start_iso, "end_datetime": end_iso, "rescheduled_at": now_iso()}
        if vehicle_id != booking.get("vehicle_id"):
            updates["vehicle_id"] = vehicle_id
            updates["vehicle_name"] = vehicle.get("name")
        changed = (start_iso, end_iso, vehicle_id) != (old_start, old_end, booking.get("vehicle_id"))
        price, drop_promo = {}, ""
        if body.reprice is not False and changed:
            price, drop_promo = await bs.repriced_fields(db, booking, vehicle,
                                                         start_iso=start_iso, end_iso=end_iso)
        if price:
            paid = money(booking.get("paid_amount"))
            if price["total_amount"] < paid:
                raise HTTPException(status_code=400, detail=(
                    f"Harga baru Rp {price['total_amount']:,} lebih kecil dari yang sudah dibayar "
                    f"Rp {paid:,} — proses refund dulu atau pertahankan harga lama").replace(",", "."))
            price["payment_status"] = derive_payment_status(paid, price["total_amount"])
            if booking.get("status") == "hold":  # DP ikut total baru (SSOT dp_amount_for)
                pct = booking.get("dp_percent")
                price["dp_amount"] = dp_amount_for(price["total_amount"],
                                                   await get_dp_percent(db) if pct is None else pct,
                                                   (await get_pricing_rules(db)).get("rounding"))
            updates.update(price)
        # CAS: booking yg dibatalkan/diselesaikan di antara baca & tulis tidak dihidupkan lagi.
        cas = {"id": booking_id, "status": {"$nin": ["cancelled", "completed"]}}
        if price:  # L-28: CAS juga pada terbayar yang divalidasi (pembayaran di sela → harga baru < terbayar)
            cas["paid_amount"] = booking.get("paid_amount")
        done = await db.bookings.update_one(cas, with_finance_log(booking, updates))
        if not done.matched_count:
            raise HTTPException(status_code=409, detail="Status/pembayaran booking berubah — muat ulang")
    if drop_promo:
        from services import promos as promo_svc
        await promo_svc.release(db, drop_promo)
    # Sinkron trip terkait yang belum berjalan (standby/to_pickup): ikutkan armada baru.
    await db.trips.update_many(
        {"booking_id": booking_id, "status": {"$in": ["standby", "to_pickup"]}},
        {"$set": {"vehicle_id": vehicle_id, "dest_name": booking.get("destination")}})
    from services.trips import recompute_trip_fee
    await recompute_trip_fee(db, booking_id, start_iso, end_iso)  # fee /hari ikut tanggal baru
    res = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    old_total, new_total = money(booking.get("total_amount")), money(res.get("total_amount"))
    price_note = f"; harga Rp {old_total:,} → Rp {new_total:,}".replace(",", ".") if old_total != new_total else ""
    await record(db, actor=user, action="reschedule", entity_type="booking", entity_id=booking_id,
                 summary=f"Jadwal ulang booking {res.get('code')}: {(old_start or '')[:16]} → {start_iso[:16]}{price_note}")
    from services.wa_payload import build_wa_payload
    payload = await build_wa_payload(db, res)
    payload.update({
        # ISO → template merender WIB (dulu "2031-06-04 02:00" = jam UTC terbaca sbg jam lokal)
        "old_start": old_start or "", "old_end": old_end or "",
        "new_start": start_iso, "new_end": end_iso,
        "reason": body.reason or "",
    })
    # L-55: kunci = revisi jadwal SEBELUMNYA + jadwal baru. Dulu `…:{start_iso}` saja → jadwal ulang
    # yang kembali ke jam semula (A→B→A) tidak mengirim WA. Permintaan paralel identik (revisi
    # sebelumnya sama) tetap satu WA; jadwal ulang tanpa perubahan tidak memancarkan event.
    if changed:
        await emit(db, "booking.rescheduled", payload, source="bookings", ref_type="booking",
                   ref_id=booking_id,
                   dedupe_key=(f"booking.rescheduled:{booking_id}:{booking.get('rescheduled_at') or 'awal'}"
                               f":{start_iso}:{end_iso}:{vehicle_id}"))
    from services.trips import sync_trip_revenue  # R4-28: harga baru → pendapatan trip ikut
    await sync_trip_revenue(db, res)
    return safe_doc(res)
