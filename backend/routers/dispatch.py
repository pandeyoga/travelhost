"""routers/dispatch.py — E3 Dispatch & Komunikasi Operasi.

Ops Cockpit "Hari Ini" + Assign & Jadwalkan Trip (driver+unit+geocode tujuan -> perbaiki G1)
+ konfirmasi keberangkatan (WA) + status driver->customer (enroute/arrived, WA) + POD lokal.
Section RBAC 'dispatch' (owner/ops_admin). WA dipancarkan via Event Bus E1 (provider MOCK).

Kontrak rute (semua /api):
  GET  /dispatch/today?date=YYYY-MM-DD         -> {date, summary, departures[]}
  POST /dispatch/{booking_id}/assign           <- {driver_id, vehicle_id} -> trip standby + geocode + trip.assigned
  POST /dispatch/{booking_id}/confirm-departure -> booking.departure_confirmed (WA)
  POST /dispatch/trips/{trip_id}/enroute        -> trip to_pickup + trip.enroute (WA)
  POST /dispatch/trips/{trip_id}/arrived        -> trip arrived_at + trip.arrived (WA)
  POST /dispatch/trips/{trip_id}/pod            <- multipart(photo,recipient_name,note) -> trip.pod (lokal)
Urutan rute: literal/sub-path sebelum /{id} berparameter.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pymongo.errors import DuplicateKeyError

from core_utils import money, new_id, now_iso, safe_doc
from db import get_db
from dependencies import require_section
from schemas import AssignTripRequest
from services import availability
from services.booking_search import BLOCKED_VEHICLE_STATUS
from services.trips import (STARTED_TRIP_STATUSES, _booking_lock, apply_trip_status, assert_trip_state,
                            mark_trip_arrived, release_vehicle, save_pod)
from services.audit import record
from services.events import emit
from services.geo import BUSINESS_TZ, business_date
from services.geocode import geocode
from services.maps import route_eta

router = APIRouter(prefix="/api", tags=["dispatch"])
DISPATCH = require_section("dispatch")

UPLOAD_DIR = Path(os.environ.get("UPLOAD_DIR", str(Path(__file__).resolve().parent.parent / "uploads")))
POD_DIR = UPLOAD_DIR / "pod"
POD_DIR.mkdir(parents=True, exist_ok=True)
ALLOWED_IMG = {"image/jpeg": ".jpg", "image/jpg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
MAX_POD_BYTES = 6 * 1024 * 1024  # 6 MB


def _day_range(date_str=None):
    if date_str:
        try:
            d = datetime.fromisoformat(date_str).date()
        except Exception:
            raise HTTPException(status_code=400, detail="Format tanggal tidak valid (YYYY-MM-DD)")
    else:
        d = business_date()
    # Hari operasional = 00.00–24.00 WIB (E-45: dulu hari UTC → jemputan 05.00 WIB tampil di papan kemarin).
    start = datetime(d.year, d.month, d.day, tzinfo=BUSINESS_TZ).astimezone(timezone.utc)
    return d.isoformat(), start.isoformat(), (start + timedelta(days=1)).isoformat()


async def _customer_phone(db, booking):
    # SSOT dipindah ke services.wa_payload (dipakai bersama dispatch & driver).
    from services.wa_payload import customer_phone
    return await customer_phone(db, booking)


async def _wa_payload(db, booking, trip=None):
    from services.wa_payload import build_wa_payload
    return await build_wa_payload(db, booking, trip)


async def _trip_for(db, booking_id):
    """Trip AKTIF booking (trip lama yg dibatalkan tidak menutupi trip pengganti)."""
    return await db.trips.find_one({"booking_id": booking_id, "status": {"$ne": "cancelled"}}, {"_id": 0}) \
        or await db.trips.find_one({"booking_id": booking_id}, {"_id": 0})


DISPATCHABLE = ("confirmed", "ongoing")  # hanya booking pasti yang dijadwalkan sopir/WA keberangkatan


def _fee_days(bk):
    """Jumlah hari keberangkatan (pembulatan ke atas, min 1) utk fee driver per hari."""
    try:
        s = datetime.fromisoformat(str(bk.get("start_datetime")).replace("Z", "+00:00"))
        e = datetime.fromisoformat(str(bk.get("end_datetime")).replace("Z", "+00:00"))
        secs = (e - s).total_seconds()
        return max(1, int(-(-secs // 86400)))
    except Exception:  # noqa: BLE001
        return 1


async def _enrich(db, bk):
    trip = await _trip_for(db, bk["id"])
    drv = None
    if bk.get("driver_id"):
        drv = await db.drivers.find_one({"id": bk["driver_id"]}, {"_id": 0, "name": 1, "phone": 1})
    return {
        "id": bk["id"], "code": bk.get("code"), "customer_id": bk.get("customer_id"),
        "customer_name": bk.get("customer_name"), "origin": bk.get("origin"),
        "destination": bk.get("destination"), "start_datetime": bk.get("start_datetime"),
        "end_datetime": bk.get("end_datetime"), "status": bk.get("status"),
        "payment_status": bk.get("payment_status"),
        "vehicle_id": bk.get("vehicle_id"), "vehicle_name": bk.get("vehicle_name"),
        "driver_id": bk.get("driver_id"), "driver_name": bk.get("driver_name"),
        "driver_phone": (drv or {}).get("phone"),
        "assigned": bool(bk.get("driver_id") and bk.get("vehicle_id")),
        "departure_confirmed": bool(bk.get("departure_confirmed_at")),
        "trip_id": (trip or {}).get("id"), "trip_status": (trip or {}).get("status"),
        "dest_geocoded": (trip or {}).get("dest_lat") is not None,
        "pod": bool((trip or {}).get("pod")),
        # Update sopir yang harus terlihat di papan ops (dulu hanya di timeline detail).
        "driver_ack_at": (trip or {}).get("driver_ack_at"),
        "enroute_at": (trip or {}).get("enroute_at"),
        "trip_started_at": (trip or {}).get("start_at"),
        "arrived_at": (trip or {}).get("arrived_at"),
        "can_dispatch": bk.get("status") in DISPATCHABLE,
    }


@router.get("/dispatch/today")
async def dispatch_today(date: str = Query(default=None), user=Depends(DISPATCH)):
    db = get_db()
    d, start, end = _day_range(date)
    q = {"start_datetime": {"$gte": start, "$lt": end}, "status": {"$nin": ["cancelled"]}}
    docs = await db.bookings.find(q, {"_id": 0}).sort("start_datetime", 1).to_list(500)
    rows = [await _enrich(db, b) for b in docs]
    summary = {
        "date": d, "total": len(rows),
        "to_assign": sum(1 for r in rows if not r["assigned"]),
        "to_confirm": sum(1 for r in rows if r["assigned"] and not r["departure_confirmed"]),
        "ongoing": sum(1 for r in rows if r["status"] == "ongoing"),
        "completed": sum(1 for r in rows if r["status"] == "completed"),
    }
    return {"date": d, "summary": summary, "departures": safe_doc(rows)}


@router.get("/dispatch/{booking_id}/detail")
async def dispatch_detail(booking_id: str, user=Depends(DISPATCH)):
    """Detail satu keberangkatan utk papan operasi: booking + trip + kontak + timeline
    kronologis (sinkron dgn aksi driver — kedua sisi menulis dokumen trip yang SAMA)."""
    db = get_db()
    bk = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not bk:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    trip = await _trip_for(db, booking_id) or {}
    drv = None
    if bk.get("driver_id"):
        drv = await db.drivers.find_one({"id": bk["driver_id"]}, {"_id": 0, "name": 1, "phone": 1, "status": 1})
    cust = None
    if bk.get("customer_id"):
        cust = await db.customers.find_one({"id": bk["customer_id"]}, {"_id": 0, "name": 1, "phone": 1})
    pairs = [
        ("Booking dibuat", bk.get("created_at"), "system"),
        ("Driver & unit di-assign", trip.get("assigned_at"), "ops"),
        ("Keberangkatan dikonfirmasi (WA ke pelanggan)", bk.get("departure_confirmed_at"), "ops"),
        ("Sopir menerima tugas", trip.get("driver_ack_at"), "driver"),
        ("Berangkat menjemput", trip.get("enroute_at"), "driver"),
        ("Penumpang naik — perjalanan dimulai", trip.get("start_at"), "driver"),
        ("Tiba di tujuan", trip.get("arrived_at"), "driver"),
        ("Trip selesai", trip.get("end_at"), "driver"),
        ("Bukti layanan (POD) diunggah", (trip.get("pod") or {}).get("at"), "driver"),
    ]
    timeline = [{"label": lbl, "at": at, "actor": act} for lbl, at, act in pairs if at]
    timeline.sort(key=lambda x: x["at"])
    return {"booking": safe_doc(bk), "trip": safe_doc(trip or None),
            "driver": safe_doc(drv), "customer": safe_doc(cust), "timeline": timeline}


@router.post("/dispatch/{booking_id}/assign")
async def assign_trip(booking_id: str, body: AssignTripRequest, user=Depends(DISPATCH)):
    db = get_db()
    bk = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not bk:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    if bk.get("status") in ("cancelled", "completed"):
        raise HTTPException(status_code=400, detail="Booking sudah selesai/dibatalkan, tidak bisa di-assign")
    if bk.get("status") not in DISPATCHABLE:
        raise HTTPException(status_code=400, detail="Booking masih menunggu persetujuan/DP — konfirmasi dulu sebelum assign sopir")
    drv = await db.drivers.find_one({"id": body.driver_id}, {"_id": 0})
    if not drv:
        raise HTTPException(status_code=404, detail="Driver tidak ditemukan")
    veh = await db.vehicles.find_one({"id": body.vehicle_id}, {"_id": 0})
    if not veh:
        raise HTTPException(status_code=404, detail="Armada tidak ditemukan")
    if veh.get("status") in BLOCKED_VEHICLE_STATUS:
        raise HTTPException(status_code=400, detail=f"Armada {veh.get('name')} berstatus '{veh.get('status')}' — tidak bisa di-assign")
    # Geocode tujuan (perbaiki G1) — best effort, di LUAR lock (I/O jaringan; jangan tahan mutex)
    geo = await geocode(db, bk.get("destination"))
    # E9: estimasi jarak rute (OSRM) origin->dest sebagai fallback distance_km — best effort
    est_km, origin_geo = None, None
    try:
        origin_geo = await geocode(db, bk.get("origin"))
        if origin_geo and geo:
            r = await route_eta(origin_geo["lat"], origin_geo["lng"], geo["lat"], geo["lng"])
            if r and r.get("distance_km"):
                est_km = round(float(r["distance_km"]), 1)
    except Exception:  # noqa: BLE001
        est_km = None
    # RC-16 (anti-TOCTOU): cek-final bentrok + tulis assignment HARUS serial per armada.
    # (Celah lama: assign tak dibungkus vehicle_lock → 2 assign paralel ke armada+waktu sama
    #  bisa sama-sama lolos find_conflicts lalu sama-sama menulis → double-book.)
    # R4-09: sopir ikut dikunci (armada → sopir) — dispatch paralel dulu memberi 1 sopir 2 trip bertumpuk.
    # L-45/L-43: urutan kunci booking → armada → sopir; status booking & trip dibaca ulang DI DALAM kunci
    # (dulu dicek sebelum kunci → batal bersamaan meninggalkan trip standby utk booking batal; dua assign
    # paralel beda armada membuat dua trip untuk satu booking).
    async with _booking_lock(db, booking_id), \
            availability.vehicle_lock(db, body.vehicle_id) as vlock, availability.driver_lock(db, body.driver_id):
        bk = await db.bookings.find_one({"id": booking_id}, {"_id": 0}) or {}
        if bk.get("status") not in DISPATCHABLE:
            raise HTTPException(status_code=400, detail="Booking sudah berubah status (batal/selesai) — muat ulang")
        prev_vehicle_id = bk.get("vehicle_id")  # utk bebaskan unit lama bila re-assign ganti armada
        trip = await _trip_for(db, booking_id)
        if trip and trip.get("status") == "completed":
            raise HTTPException(status_code=400, detail=(
                "Trip booking ini sudah selesai — tutup bookingnya (Selesaikan), bukan menugaskan ulang"))
        if trip and trip.get("status") in STARTED_TRIP_STATUSES:
            # L-42/E-32: trip yang SUDAH berjalan tidak diganti diam-diam (dulu sopir/armada trip on_trip
            # ditimpa tanpa penjaga → booking & trip berbeda, fee ke sopir yang salah).
            if trip.get("vehicle_id") and trip.get("vehicle_id") != veh["id"]:
                raise HTTPException(status_code=400, detail="Perjalanan sudah dimulai — armada tidak bisa diganti")
            if trip.get("status") == "on_trip" and trip.get("driver_id") and trip.get("driver_id") != drv["id"]:
                raise HTTPException(status_code=400, detail="Perjalanan sedang berlangsung — sopir tidak bisa diganti")
        # INV-4: cek bentrok armada (kecuali booking ini sendiri)
        conflicts = await availability.find_conflicts(
            db, body.vehicle_id, bk.get("start_datetime"), bk.get("end_datetime"), exclude_id=booking_id)
        if conflicts:
            raise HTTPException(status_code=400, detail=f"Armada bentrok dengan booking {conflicts[0].get('code')}")
        # INV-21: konsisten dgn create/confirm/reschedule — unit dalam jadwal perawatan ditolak.
        maint = await availability.find_maintenance_conflicts(
            db, body.vehicle_id, bk.get("start_datetime"), bk.get("end_datetime"))
        if maint:
            titles = ", ".join((m.get("title") or m.get("type") or "perawatan") for m in maint)
            raise HTTPException(status_code=400, detail=f"Armada dalam masa perawatan: {titles}")
        # RC-07: cek bentrok DRIVER (1 sopir tak boleh di 2 trip tumpang-tindih waktu).
        dconf = await availability.find_driver_conflicts(
            db, body.driver_id, bk.get("start_datetime"), bk.get("end_datetime"), exclude_booking_id=booking_id)
        if dconf:
            raise HTTPException(status_code=400,
                                detail=f"Driver {drv.get('name')} bentrok dengan booking {dconf[0].get('code')}")
        await vlock.verify()  # L-46: kunci masih milik kita sebelum tulis penugasan
        # Update booking (driver+unit+nama snapshot) — CAS status (L-45)
        res = await db.bookings.update_one({"id": booking_id, "status": {"$in": list(DISPATCHABLE)}}, {"$set": {
            "driver_id": drv["id"], "driver_name": drv.get("name"),
            "vehicle_id": veh["id"], "vehicle_name": veh.get("name"),
        }})
        if not res.matched_count:
            raise HTTPException(status_code=409, detail="Status booking baru saja berubah — muat ulang")
        # Upsert trip terjadwal (standby) dgn koordinat tujuan
        trip_set = {
            "vehicle_id": veh["id"], "driver_id": drv["id"],
            "dest_name": bk.get("destination"),
            "dest_lat": (geo or {}).get("lat"), "dest_lng": (geo or {}).get("lng"),
            "dest_display": (geo or {}).get("display_name"),
            # Titik jemput utk geofence pickup (dulu dihitung tapi tak disimpan → tak pernah aktif).
            "origin_lat": (origin_geo or {}).get("lat"), "origin_lng": (origin_geo or {}).get("lng"),
            "est_distance_km": est_km,
            "assigned_at": now_iso(),
        }
        # Fee driver PER KEBERANGKATAN: rate /hari bisa beda tiap assign; snapshot di trip
        # (dikreditkan ke saldo driver saat trip selesai — services.trips).
        # Semantik eksplisit: None = tidak diubah; 0 = HAPUS fee; >0 = set/ganti rate.
        if body.driver_fee_rate is not None:
            if float(body.driver_fee_rate) > 0:
                fee_days = _fee_days(bk)
                trip_set.update({
                    "driver_fee_rate": money(body.driver_fee_rate),
                    "driver_fee_days": fee_days,
                    "driver_fee_total": money(float(body.driver_fee_rate) * fee_days),
                })
            else:
                trip_set.update({"driver_fee_rate": None, "driver_fee_days": None,
                                 "driver_fee_total": None})
        if trip and trip.get("status") == "cancelled":
            trip = None  # trip lama yang dibatalkan tidak dihidupkan lagi — buat trip pengganti
        if not trip:
            trip_doc = {
                "id": new_id("trp"), "booking_id": booking_id, "status": "standby",
                "start_at": None, "end_at": None,
                "revenue": money(bk.get("total_amount", 0)), "profit": None,
                "distance_km": 0.0, "created_at": now_iso(), **trip_set,
            }
            try:  # L-43: unik parsial trip AKTIF per booking (check-in sopir paralel membuat trip sendiri)
                await db.trips.insert_one(trip_doc)
            except DuplicateKeyError:
                trip = await db.trips.find_one({"booking_id": booking_id,
                                                "status": {"$in": ["standby", "to_pickup", "on_trip"]}}, {"_id": 0})
                if not trip:
                    raise HTTPException(status_code=409, detail="Trip booking ini baru saja berubah — muat ulang")
            else:
                trip_id = trip_doc["id"]
        if trip:
            await db.trips.update_one({"id": trip["id"]}, {"$set": trip_set})
            trip_id = trip["id"]
        # Armada BARU dianggap 'on_trip' saat sopir berangkat (services.trips._on_trip_started),
        # bukan saat di-assign — dulu unit utk trip bulan depan tampak sibuk sejak sekarang.
        # Re-assign ganti armada: bebaskan unit LAMA bila tak dipakai TRIP aktif lain
        # (celah lama: unit lama tetap 'on_trip' selamanya → tampak sibuk padahal bebas).
        # Selaras dgn _release_booking_resources: status 'on_trip' hanya ditimbulkan oleh dispatch/trip
        # aktif — booking 'confirmed' yg BELUM di-dispatch tidak membuat armada on_trip, jadi TIDAK
        # dijadikan alasan menahan (dulu cek other_bk terlalu ketat → unit lama tak pernah dibebaskan).
        if prev_vehicle_id and prev_vehicle_id != veh["id"]:
            await release_vehicle(db, prev_vehicle_id, exclude_trip_id=trip_id)
    bk = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    payload = await _wa_payload(db, bk)
    await emit(db, "trip.assigned", payload, source="dispatch", ref_type="booking",
              ref_id=booking_id, dedupe_key=f"trip.assigned:{booking_id}:{drv['id']}")
    await record(db, actor=user, action="assign", entity_type="booking", entity_id=booking_id,
                 summary=f"Assign driver {drv.get('name')} + unit {veh.get('name')} → trip terjadwal")
    out = await db.trips.find_one({"id": trip_id}, {"_id": 0})
    return {"trip": safe_doc(out), "geocode": geo, "booking": safe_doc(bk)}


@router.post("/dispatch/{booking_id}/confirm-departure")
async def confirm_departure(booking_id: str, user=Depends(DISPATCH)):
    db = get_db()
    bk = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not bk:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    if bk.get("status") not in DISPATCHABLE:
        raise HTTPException(status_code=400, detail="Booking belum terkonfirmasi — WA keberangkatan belum bisa dikirim")
    if not (bk.get("driver_id") and bk.get("vehicle_id")):
        raise HTTPException(status_code=400, detail="Assign driver & unit dulu sebelum konfirmasi keberangkatan")
    await db.bookings.update_one({"id": booking_id}, {"$set": {"departure_confirmed_at": now_iso()}})
    bk = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    payload = await _wa_payload(db, bk)
    # L-55: kunci menyertakan JADWAL + penugasan — dulu `…:{booking_id}` saja, sehingga konfirmasi
    # ulang setelah jadwal ulang/ganti sopir/unit tidak pernah mengirim WA. Klik ganda pada keadaan
    # yang sama tetap satu WA.
    await emit(db, "booking.departure_confirmed", payload, source="dispatch", ref_type="booking",
              ref_id=booking_id, dedupe_key=(f"booking.departure_confirmed:{booking_id}:{bk.get('start_datetime')}"
                                             f":{bk.get('driver_id')}:{bk.get('vehicle_id')}"
                                             f":{bk.get('rescheduled_at') or ''}"))
    await record(db, actor=user, action="confirm_departure", entity_type="booking",
                 entity_id=booking_id, summary=f"Konfirmasi keberangkatan {bk.get('code')} (WA)")
    return {"ok": True, "booking": safe_doc(bk)}


async def _trip_or_404(db, trip_id):
    trip = await db.trips.find_one({"id": trip_id}, {"_id": 0})
    if not trip:
        raise HTTPException(status_code=404, detail="Trip tidak ditemukan")
    return trip


@router.post("/dispatch/trips/{trip_id}/enroute")
async def trip_enroute(trip_id: str, user=Depends(DISPATCH)):
    db = get_db()
    trip = await _trip_or_404(db, trip_id)
    if trip.get("status") not in ("standby", "to_pickup"):
        raise HTTPException(status_code=400, detail=f"Trip berstatus '{trip.get('status')}' — tidak bisa berangkat menjemput")
    # SSOT transisi: guard + armada dipakai + driver online + booking ongoing + WA trip.enroute.
    await apply_trip_status(db, trip, "to_pickup", user)
    await record(db, actor=user, action="trip_enroute", entity_type="trip", entity_id=trip_id,
                 summary="Driver dalam perjalanan menjemput (WA ke pelanggan)")
    return safe_doc(await db.trips.find_one({"id": trip_id}, {"_id": 0}))


@router.post("/dispatch/trips/{trip_id}/arrived")
async def trip_arrived(trip_id: str, user=Depends(DISPATCH)):
    db = get_db()
    trip = await _trip_or_404(db, trip_id)
    doc = await mark_trip_arrived(db, trip, user, source="dispatch")  # SSOT services/trips
    await record(db, actor=user, action="trip_arrived", entity_type="trip", entity_id=trip_id,
                 summary="Tiba di tujuan (WA ke pelanggan)")
    return doc


@router.post("/dispatch/trips/{trip_id}/pod")
async def upload_pod(trip_id: str, photo: UploadFile = File(default=None),
                     recipient_name: str = Form(default=""), note: str = Form(default=""),
                     user=Depends(DISPATCH)):
    db = get_db()
    trip = await _trip_or_404(db, trip_id)
    await assert_trip_state(trip, ("on_trip", "completed"), "menerima POD (penumpang belum naik)")
    photo_url = None
    if photo is not None:
        ext = ALLOWED_IMG.get((photo.content_type or "").lower())
        if not ext:
            raise HTTPException(status_code=400, detail="Format foto harus JPG/PNG/WebP")
        data = await photo.read(MAX_POD_BYTES + 1)  # S-18: jangan muat berkas raksasa ke memori
        if len(data) > MAX_POD_BYTES:
            raise HTTPException(status_code=400, detail="Ukuran foto maksimal 6 MB")
        # R3-11: /api/uploads tersaji tanpa login → nama berkas tak boleh bisa ditebak (dulu trip_id+detik).
        fname = f"{trip_id}_{int(datetime.now(timezone.utc).timestamp())}_{uuid.uuid4().hex}{ext}"
        (POD_DIR / fname).write_bytes(data)
        photo_url = f"/api/uploads/pod/{fname}"
    if not photo_url and not recipient_name and not note:
        raise HTTPException(status_code=400, detail="Sertakan foto, nama penerima, atau catatan POD")
    pod = {"photo_url": photo_url, "recipient_name": recipient_name or None,
           "note": note or None, "at": now_iso(), "by": user.get("id")}
    # POD = bukti layanan saja (keputusan 2026-10-28). Dulu POD dari Dispatch menyelesaikan trip
    # diam-diam (dari standby pun) → fee terkredit & WA ulasan terkirim padahal ops hanya melihat
    # "POD tersimpan". Penyelesaian kini eksplisit: tombol "Selesaikan" (POST /trips/{id}/status).
    doc = await save_pod(db, trip, pod, user)
    await record(db, actor=user, action="pod_upload", entity_type="trip", entity_id=trip_id,
                 summary=f"Bukti layanan (POD) diunggah—penerima {recipient_name or '-'}")
    return doc
