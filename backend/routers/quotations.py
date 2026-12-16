"""routers/quotations.py — Quotation Lifecycle (Phase 9 / B2).

Funnel: lead/website → penawaran (QUO-xxxx) → kirim → terima → konversi → booking.
Arsitektur 2a: penawaran terhubung CRM Leads → Bookings. Section RBAC 'crm'.
Harga ber-item dibangun Pricing Engine (B1). Nomor QUO via counters atomik.
INV-19: penawaran 'accepted' → 1 booking; tak boleh double-convert.

Urutan rute: literal & sub-path didefinisikan sebelum param generik /{quotation_id}.
"""
import re
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

import hashlib
from io import BytesIO

from core_utils import money, new_id, now_iso, safe_doc
from db import get_db
from dependencies import require_section
from schemas import QuotationConvert, QuotationDraftCreate, QuotationDraftUpdate
from services.availability import (assert_vehicle_bookable, driver_lock, find_conflicts, find_driver_conflicts,
                                   find_maintenance_conflicts, named_lock, vehicle_lock)
from services.audit import record
from services.counters import next_booking_code
from services.crm import STAGE_LABEL, log_activity
from services.refs import destination_or_400, origin_or_400
from services.events import emit
from services.exporter import quotation_pdf
from services.geo import parse_input_dt
from services.ops_integrity import biz_dates_or_400
from services.identity import ensure_customer
from services.pricing import compute_quote, get_pricing_rules
from services.quotations import (QUO_STATUS_LABEL, expire_due, is_past_valid, next_quotation_number,
                                 normalize_phone, normalize_valid_until, valid_until_iso)

router = APIRouter(prefix="/api", tags=["quotations"])
# Section SSOT untuk penawaran adalah `quotations` (owner/ops_admin), BUKAN `crm`
# (yang juga memuat marketing_admin). FE sudah memakai <RoleGuard section="quotations">,
# jadi backend yang menyimpang = pintu terbuka tanpa menu.
QUOT = require_section("quotations")


async def _holidays(db):
    op = await db.settings.find_one({"key": "operational"}, {"_id": 0})
    if op and isinstance(op.get("value"), dict):
        return op["value"].get("holidays", []) or []
    return []


def _items_total(items):
    return sum(int(round(float(i.get("amount", 0) or 0))) for i in items)


@router.get("/quotations")
async def list_quotations(status: str = Query(default=None), lead_id: str = Query(default=None),
                          q: str = Query(default=None), limit: int = Query(default=300, le=1000),
                          skip: int = Query(default=0, ge=0), user=Depends(QUOT)):
    db = get_db()
    await expire_due(db)  # L-37: lewat masa berlaku → 'expired' (dulu status ini tak pernah ditulis)
    query = {}
    if status:
        query["status"] = status
    if lead_id:
        query["lead_id"] = lead_id
    if q:
        query["$or"] = [{"customer_name": {"$regex": re.escape(str(q)), "$options": "i"}},
                        {"number": {"$regex": re.escape(str(q)), "$options": "i"}},
                        {"destination": {"$regex": re.escape(str(q)), "$options": "i"}}]
    docs = await db.quotations.find(query, {"_id": 0}).sort("created_at", -1).skip(skip).to_list(limit)
    return safe_doc(docs)


@router.post("/quotations")
async def create_quotation(body: QuotationDraftCreate, user=Depends(QUOT)):
    db = get_db()
    lead = customer = None
    if body.lead_id:
        lead = await db.leads.find_one({"id": body.lead_id}, {"_id": 0})
        if not lead:
            raise HTTPException(status_code=400, detail="Lead tidak ditemukan")
    if body.customer_id:
        customer = await db.customers.find_one({"id": body.customer_id}, {"_id": 0})
        if not customer:
            raise HTTPException(status_code=400, detail="Customer tidak ditemukan")

    name = (body.customer_name or (lead or {}).get("customer_name") or (customer or {}).get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Nama pelanggan wajib diisi")
    biz_dates_or_400(trip_date=body.trip_date)  # L-49
    origin = await origin_or_400(db, body.origin, field_label="Titik jemput penawaran")
    phone = body.phone or (lead or {}).get("phone") or (customer or {}).get("phone") or ""
    email = body.email or (lead or {}).get("email") or (customer or {}).get("email") or ""
    # INV-REF-02 batch 3: destinasi dari input divalidasi master; warisan dari lead dibiarkan.
    if body.destination:
        destination = await destination_or_400(db, body.destination, field_label="Destinasi penawaran")
    else:
        destination = (lead or {}).get("destination") or ""
    trip_date = body.trip_date or (lead or {}).get("trip_date")
    pax = int(body.pax or (lead or {}).get("pax") or 1)

    # Item: manual bila diisi; selain itu auto dari Pricing Engine (B1).
    if body.items:
        items = [{"label": i.label, "amount": int(round(float(i.amount or 0)))} for i in body.items]
    else:
        rules = await get_pricing_rules(db)
        q = compute_quote(rules, vehicle_type=body.vehicle_type, days=body.days,
                          distance_km=body.distance_km, when=trip_date,
                          holidays=await _holidays(db), include_travel=True)
        items = q["breakdown"]
        n_units = int(body.units or 1)
        if n_units > 1:  # L-66: harga mesin = per unit → rombongan N unit = N × (label menyebut jumlahnya)
            items = [{**i, "label": f"{i.get('label')} × {n_units} unit",
                      "amount": int(round(float(i.get("amount") or 0))) * n_units} for i in items]
    subtotal = _items_total(items)
    if subtotal <= 0:
        raise HTTPException(status_code=400, detail="Total penawaran harus lebih dari 0 (cek baris diskon)")

    doc = {
        "id": new_id("quo"), "number": await next_quotation_number(db),
        "lead_id": body.lead_id, "customer_id": body.customer_id,
        "customer_name": name, "phone": phone, "phone_normalized": normalize_phone(phone),
        "email": email, "origin": origin, "destination": destination, "trip_date": trip_date, "pax": pax,
        "units": int(body.units or 1),
        "items": items, "subtotal": subtotal, "total": subtotal,
        "status": "draft", "valid_until": valid_until_iso(body.valid_days),
        "notes": body.notes or "", "booking_id": None,
        "created_by": user.get("id"), "created_at": now_iso(), "updated_at": now_iso(),
    }
    await db.quotations.insert_one(doc)
    await record(db, actor=user, action="create", entity_type="quotation", entity_id=doc["id"],
                 after={"number": doc["number"], "total": doc["total"]},
                 summary=f"Buat penawaran {doc['number']} (Rp {doc['total']:,})".replace(",", "."))
    if body.lead_id:
        await log_activity(db, body.lead_id, user.get("id"), "note",
                           text=f"Penawaran {doc['number']} dibuat (Rp {doc['total']:,})".replace(",", "."))
        if (lead or {}).get("stage") in ("new", "contacted"):
            await db.leads.update_one({"id": body.lead_id}, {"$set": {"stage": "quoted", "last_activity_at": now_iso()}})
    return safe_doc(doc)


@router.get("/quotations/{quotation_id}/pdf")
async def quotation_pdf_export(quotation_id: str, user=Depends(QUOT)):
    quo = await get_db().quotations.find_one({"id": quotation_id}, {"_id": 0})
    if not quo:
        raise HTTPException(status_code=404, detail="Penawaran tidak ditemukan")
    from services.documents import org_name
    data = quotation_pdf(quo, org=await org_name(get_db()))
    fname = f"{quo.get('number', 'penawaran')}.pdf"
    return StreamingResponse(BytesIO(data), media_type="application/pdf",
                             headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@router.get("/quotations/{quotation_id}")
async def get_quotation(quotation_id: str, user=Depends(QUOT)):
    await expire_due(get_db())
    quo = await get_db().quotations.find_one({"id": quotation_id}, {"_id": 0})
    if not quo:
        raise HTTPException(status_code=404, detail="Penawaran tidak ditemukan")
    return safe_doc(quo)


@router.patch("/quotations/{quotation_id}")
async def update_quotation(quotation_id: str, body: QuotationDraftUpdate, user=Depends(QUOT)):
    db = get_db()
    quo = await db.quotations.find_one({"id": quotation_id}, {"_id": 0})
    if not quo:
        raise HTTPException(status_code=404, detail="Penawaran tidak ditemukan")
    if quo.get("status") not in ("draft", "sent", "expired"):
        raise HTTPException(status_code=400, detail="Hanya penawaran draft/terkirim/kedaluwarsa yang bisa diubah")
    biz_dates_or_400(trip_date=body.trip_date, valid_until=body.valid_until)  # L-49
    updates = {}
    for f in ("customer_name", "phone", "email", "origin", "destination", "trip_date", "pax", "units", "notes",
              "valid_until"):
        v = getattr(body, f)
        if v is not None:
            updates[f] = v
    if "origin" in updates and updates["origin"] != quo.get("origin"):
        updates["origin"] = await origin_or_400(db, updates["origin"], field_label="Titik jemput penawaran")
    if updates.get("valid_until"):
        updates["valid_until"] = normalize_valid_until(updates["valid_until"])
        # Masa berlaku diperpanjang → penawaran kedaluwarsa hidup lagi (Terkirim bila sudah pernah dikirim).
        if quo.get("status") == "expired" and not is_past_valid(updates):
            updates["status"] = "sent" if quo.get("sent_at") else "draft"
    elif quo.get("status") == "expired" and updates:
        raise HTTPException(status_code=400, detail="Penawaran kedaluwarsa — perpanjang masa berlaku dulu")
    # INV-REF-02: destinasi hanya divalidasi bila DIUBAH (penawaran lama tetap bisa diedit).
    if "destination" in updates and updates["destination"] != quo.get("destination"):
        updates["destination"] = await destination_or_400(db, updates["destination"],
                                                          field_label="Destinasi penawaran")
    if "phone" in updates:
        updates["phone_normalized"] = normalize_phone(updates["phone"])
    if "pax" in updates:
        updates["pax"] = int(updates["pax"] or 0)
    if body.items is not None:
        items = [{"label": i.label, "amount": int(round(float(i.amount or 0)))} for i in body.items]
        updates["items"] = items
        updates["subtotal"] = _items_total(items)
        if updates["subtotal"] <= 0:
            raise HTTPException(status_code=400, detail="Total penawaran harus lebih dari 0 (cek baris diskon)")
        updates["total"] = updates["subtotal"]
    if updates:
        updates["updated_at"] = now_iso()
        await db.quotations.update_one({"id": quotation_id}, {"$set": updates})
        await record(db, actor=user, action="update", entity_type="quotation", entity_id=quotation_id,
                     after={k: updates[k] for k in ("total", "customer_name", "trip_date") if k in updates},
                     summary=f"Ubah penawaran {quo.get('number')}")
    doc = await db.quotations.find_one({"id": quotation_id}, {"_id": 0})
    return safe_doc(doc)


@router.delete("/quotations/{quotation_id}")
async def delete_quotation(quotation_id: str, user=Depends(QUOT)):
    """Hapus penawaran yang belum jadi booking (draft/terkirim/ditolak/kedaluwarsa)."""
    db = get_db()
    quo = await db.quotations.find_one({"id": quotation_id}, {"_id": 0})
    if not quo:
        raise HTTPException(status_code=404, detail="Penawaran tidak ditemukan")
    if quo.get("booking_id") or quo.get("status") in ("converted", "accepted"):
        raise HTTPException(status_code=400,
                            detail="Penawaran yang sudah diterima/jadi booking tidak bisa dihapus — gunakan Tolak")
    await db.quotations.delete_one({"id": quotation_id})
    await record(db, actor=user, action="delete", entity_type="quotation", entity_id=quotation_id,
                 before={"number": quo.get("number"), "total": quo.get("total"), "status": quo.get("status")},
                 summary=f"Hapus penawaran {quo.get('number')}")
    if quo.get("lead_id"):
        await log_activity(db, quo["lead_id"], user.get("id"), "note",
                           text=f"Penawaran {quo.get('number')} dihapus")
    return {"ok": True, "id": quotation_id}


async def _set_status(db, quotation_id, new_status, allowed_from, user, label):
    quo = await db.quotations.find_one({"id": quotation_id}, {"_id": 0})
    if not quo:
        raise HTTPException(status_code=404, detail="Penawaran tidak ditemukan")
    if new_status in ("sent", "accepted") and (
            quo.get("status") == "expired" or (quo.get("status") in ("draft", "sent") and is_past_valid(quo))):
        # L-37/E-22: masa berlaku DITEGAKKAN — harga penawaran basi tak bisa dikirim/diterima lagi.
        await expire_due(db)
        raise HTTPException(status_code=400, detail=(
            "Penawaran sudah lewat masa berlaku — ubah 'Berlaku s/d' (Edit) dulu bila harga masih berlaku"))
    if quo.get("status") not in allowed_from:
        froms = ", ".join(QUO_STATUS_LABEL.get(s, s) for s in allowed_from)
        raise HTTPException(status_code=400, detail=f"Transisi tidak sah. Status harus salah satu: {froms}")
    ts_field = {"sent": "sent_at", "accepted": "accepted_at", "rejected": "rejected_at"}.get(new_status)
    upd = {"status": new_status, "updated_at": now_iso()}
    if ts_field:
        upd[ts_field] = now_iso()
    # CAS (R2-12): transisi paralel (mis. tolak ∥ konversi) tidak menimpa status yang baru berubah.
    res = await db.quotations.update_one({"id": quotation_id, "status": {"$in": list(allowed_from)}}, {"$set": upd})
    if not res.matched_count:
        raise HTTPException(status_code=409, detail="Status penawaran baru saja berubah — muat ulang")
    await record(db, actor=user, action="update", entity_type="quotation", entity_id=quotation_id,
                 after={"status": new_status}, summary=f"Penawaran {quo.get('number')} → {label}")
    if quo.get("lead_id"):
        await log_activity(db, quo["lead_id"], user.get("id"), "note",
                           text=f"Penawaran {quo.get('number')} → {label}")
    doc = await db.quotations.find_one({"id": quotation_id}, {"_id": 0})
    return safe_doc(doc)


@router.post("/quotations/{quotation_id}/send")
async def send_quotation(quotation_id: str, user=Depends(QUOT)):
    db = get_db()
    res = await _set_status(db, quotation_id, "sent", {"draft", "sent"}, user, "Terkirim")
    from services.documents import fdate
    # dedupe per ISI penawaran: klik ganda tak mengirim dua kali, tapi revisi (nominal/masa berlaku/
    # item berubah) terkirim lagi — dulu dedupe per id saja: revisi tak pernah sampai ke pelanggan.
    rev = hashlib.sha1(repr((res.get("total"), res.get("valid_until"), res.get("items"))).encode()).hexdigest()[:10]
    await emit(db, "quotation.sent", {
        "quotation_id": res.get("id"), "number": res.get("number"),
        "customer_name": res.get("customer_name"), "phone": res.get("phone"),
        "total": float(res.get("total", 0) or 0), "valid_until": fdate(res.get("valid_until")),
        "lead_id": res.get("lead_id"),
    }, source="quotations", ref_type="quotation", ref_id=res.get("id"),
        dedupe_key=f"quotation.sent:{quotation_id}:{rev}")
    return res


@router.post("/quotations/{quotation_id}/accept")
async def accept_quotation(quotation_id: str, user=Depends(QUOT)):
    return await _set_status(get_db(), quotation_id, "accepted", {"sent", "draft"}, user, "Diterima")


@router.post("/quotations/{quotation_id}/reject")
async def reject_quotation(quotation_id: str, user=Depends(QUOT)):
    return await _set_status(get_db(), quotation_id, "rejected", {"draft", "sent", "accepted"}, user, "Ditolak")


@router.post("/quotations/{quotation_id}/convert")
async def convert_quotation(quotation_id: str, body: QuotationConvert, user=Depends(QUOT)):
    db = get_db()
    # E-22 (audit 2026-12-16): cek-lalu-tulis tanpa kunci → dua konversi paralel (armada berbeda) = 2
    # booking untuk 1 penawaran. Kini serial per penawaran + klaim CAS `accepted → converting` (L-37) +
    # indeks unik parsial bookings.quotation_id.
    async with named_lock(db, f"quotation:{quotation_id}", "Penawaran ini sedang dikonversi, coba lagi sebentar"):
        return await _convert_quotation(db, quotation_id, body, user)


CONVERTING_STALE = timedelta(minutes=10)


async def _claim(db, quo: dict) -> bool:
    """CAS `accepted → converting` (klaim basi > 10 menit = proses mati → boleh diklaim ulang)."""
    stale = (datetime.now(timezone.utc) - CONVERTING_STALE).isoformat()
    won = await db.quotations.find_one_and_update(
        {"id": quo["id"], "booking_id": None,
         "$or": [{"status": "accepted"}, {"status": "converting", "converting_at": {"$lt": stale}}]},
        {"$set": {"status": "converting", "converting_at": now_iso()}})
    return bool(won)


async def _release_claim(db, quo: dict) -> None:
    await db.quotations.update_one({"id": quo["id"], "status": "converting", "booking_id": None},
                                   {"$set": {"status": "accepted"}, "$unset": {"converting_at": ""}})


async def _convert_quotation(db, quotation_id: str, body: QuotationConvert, user):
    quo = await db.quotations.find_one({"id": quotation_id}, {"_id": 0})
    if not quo:
        raise HTTPException(status_code=404, detail="Penawaran tidak ditemukan")
    if quo.get("booking_id"):  # INV-19: cegah double-convert
        raise HTTPException(status_code=400, detail="Penawaran sudah dikonversi menjadi booking")
    prior = await db.bookings.find_one({"quotation_id": quotation_id}, {"_id": 0, "id": 1, "code": 1})
    if prior:  # konversi sebelumnya terputus setelah booking dibuat → rapikan penawaran, jangan buat lagi
        await db.quotations.update_one({"id": quotation_id}, {"$set": {
            "status": "converted", "booking_id": prior["id"], "updated_at": now_iso()}, "$unset": {"converting_at": ""}})
        raise HTTPException(status_code=400, detail=f"Penawaran sudah dikonversi menjadi booking {prior.get('code')}")
    if quo.get("status") not in ("accepted", "converting"):
        raise HTTPException(status_code=400, detail="Hanya penawaran berstatus 'Diterima' yang bisa dikonversi")

    units = int(quo.get("units") or 1)
    vids = [v.strip() for v in (body.vehicle_ids or []) if v and v.strip()] or \
        ([body.vehicle_id.strip()] if (body.vehicle_id or "").strip() else [])
    if not vids:
        raise HTTPException(status_code=400, detail="Pilih armada")
    # L-66/E-53: penawaran rombongan dulu jadi SATU booking SATU armada bernilai seluruh penawaran
    # (ROI armada, piutang per unit, fee & jadwal salah). Kini N unit → N armada → booking multi-unit.
    if units > 1 and len(vids) != units:
        raise HTTPException(status_code=400, detail=(
            f"Penawaran ini untuk {units} unit — pilih {units} armada (dikonversi menjadi booking multi-unit/grup)"))
    if units == 1 and len(vids) > 1:
        raise HTTPException(status_code=400, detail=(
            "Penawaran ini untuk 1 unit — ubah jumlah unit di penawaran dulu bila rombongan"))
    if len(set(vids)) != len(vids):
        raise HTTPException(status_code=400, detail="Armada yang sama dipilih lebih dari sekali")
    # L-37: titik jemput WAJIB (dulu `quo.origin` tak pernah ditulis → booking origin kosong) & dari master.
    origin = await origin_or_400(db, body.origin if body.origin is not None else quo.get("origin"))
    if not origin:
        raise HTTPException(status_code=400, detail="Pilih titik jemput untuk booking ini")
    destination = await destination_or_400(
        db, body.destination if body.destination is not None else quo.get("destination"),
        field_label="Destinasi booking")
    start_dt = parse_input_dt(body.start_datetime)  # L-50: tanpa zona = WIB
    end_dt = parse_input_dt(body.end_datetime)
    if not start_dt or not end_dt:
        raise HTTPException(status_code=400, detail="Format tanggal tidak valid")
    if end_dt <= start_dt:
        raise HTTPException(status_code=400, detail="Tanggal selesai harus setelah tanggal mulai")
    start_iso, end_iso = start_dt.isoformat(), end_dt.isoformat()

    vehicle = await db.vehicles.find_one({"id": vids[0]}, {"_id": 0})
    if not vehicle:
        raise HTTPException(status_code=400, detail="Armada tidak ditemukan")
    assert_vehicle_bookable(vehicle)  # R2-06
    driver = None
    if len(vids) == 1 and body.driver_id:
        driver = await db.drivers.find_one({"id": body.driver_id}, {"_id": 0})
        if not driver:
            raise HTTPException(status_code=400, detail="Driver tidak ditemukan")

    # Identitas: pakai customer terkait; selain itu dedupe (nomor/email) atau buat baru (B4).
    cust = None
    if quo.get("customer_id"):
        cust = await db.customers.find_one({"id": quo["customer_id"]}, {"_id": 0})
    if not cust:
        cust, _created = await ensure_customer(
            db, name=quo.get("customer_name") or "Customer", phone=quo.get("phone") or "",
            email=quo.get("email") or "", notes=f"Dari penawaran {quo.get('number')}")

    if not await _claim(db, quo):
        raise HTTPException(status_code=409, detail="Penawaran sedang/sudah dikonversi — muat ulang")
    try:
        if len(vids) > 1:
            group = await _convert_to_group(db, quo, vids, body, cust, origin, destination, start_iso, end_iso, user)
            booking, bookings = group["bookings"][0], group["bookings"]
            link = {"booking_id": booking["id"], "booking_group_id": group["id"],
                    "booking_ids": [b["id"] for b in bookings]}
        else:
            booking = await _convert_single(db, quo, vehicle, driver, body, cust, origin, destination,
                                            start_iso, end_iso)
            group, bookings, link = None, [booking], {"booking_id": booking["id"]}
    except BaseException:
        await _release_claim(db, quo)
        raise
    await db.quotations.update_one({"id": quotation_id}, {"$set": {
        "status": "converted", **link, "customer_id": cust["id"], "updated_at": now_iso()},
        "$unset": {"converting_at": ""}})
    label = group["code"] if group else booking["code"]
    await record(db, actor=user, action="update", entity_type="quotation", entity_id=quotation_id,
                 after={"status": "converted", **link},
                 summary=f"Konversi penawaran {quo.get('number')} → booking {label}")
    if quo.get("lead_id"):
        await db.leads.update_one({"id": quo["lead_id"]}, {"$set": {
            "stage": "won", "won_at": now_iso(), "converted_customer_id": cust["id"],
            "last_activity_at": now_iso()}})
        await log_activity(db, quo["lead_id"], user.get("id"), "converted",
                           text=f"Penawaran {quo.get('number')} → booking {label} ({STAGE_LABEL.get('won')})")
    if not group:  # grup sudah mengirim SATU WA konfirmasi per grup (services.booking_groups)
        # SATU SUMBER event konfirmasi + DP (INV-PRICE-01) — dulu angka 30 ditulis mati di WA konversi.
        from services import booking_flow as bf
        await bf.emit_booking_confirmed(db, booking, source="quotations",
                                        overrides={"customer_name": cust.get("name"), "phone": cust.get("phone")})
    return {"quotation": safe_doc(await db.quotations.find_one({"id": quotation_id}, {"_id": 0})),
            "booking": safe_doc(booking), "bookings": safe_doc(bookings), "group": safe_doc(group),
            "customer": safe_doc(cust)}


async def _convert_single(db, quo, vehicle, driver, body, cust, origin, destination, start_iso, end_iso) -> dict:
    vehicle_id, driver_id = vehicle["id"], (driver or {}).get("id")
    base = money(quo.get("total", 0))
    booking = {
        "id": new_id("bk"), "code": await next_booking_code(db),
        "customer_id": cust["id"], "vehicle_id": vehicle_id, "driver_id": driver_id,
        "origin": origin, "destination": destination,
        "start_datetime": start_iso, "end_datetime": end_iso,
        "base_price": base, "add_ons": [], "total_amount": base, "paid_amount": 0,
        # Rincian item penawaran ikut ke booking → invoice tercetak per item (dulu satu baris "Sewa …").
        "price_breakdown": [{"label": i.get("label"), "amount": i.get("amount")} for i in (quo.get("items") or [])
                            if i.get("label")],
        "payment_status": "belum_bayar", "status": "confirmed",
        "customer_name": cust.get("name"), "vehicle_name": vehicle.get("name"),
        "driver_name": driver.get("name") if driver else None,
        "notes": f"Dari penawaran {quo.get('number')}", "quotation_id": quo["id"], "created_at": now_iso(),
    }
    # RC-16 (anti-TOCTOU): cek-final bentrok armada/perawatan/driver + insert booking HARUS serial
    # per armada; L-39: + per sopir (armada → sopir) bila sopir dipilih saat konversi.
    async with vehicle_lock(db, vehicle_id) as vlock, \
            (driver_lock(db, driver_id) if driver_id else nullcontext()):
        conflicts = await find_conflicts(db, vehicle_id, start_iso, end_iso)
        if conflicts:
            codes = ", ".join(c.get("code", c.get("id")) for c in conflicts)
            raise HTTPException(status_code=400, detail=f"Armada bentrok dengan booking aktif: {codes}")
        maint = await find_maintenance_conflicts(db, vehicle_id, start_iso, end_iso)
        if maint:
            raise HTTPException(status_code=400, detail="Armada dalam masa perawatan")
        # RC-07: bila driver di-assign saat konversi, tolak bila bentrok jadwal driver.
        if driver_id:
            dconf = await find_driver_conflicts(db, driver_id, start_iso, end_iso)
            if dconf:
                raise HTTPException(status_code=400,
                                    detail=f"Driver bentrok dengan booking aktif: {dconf[0].get('code')}")
        await vlock.verify()  # L-46
        await db.bookings.insert_one(booking)
    return booking


async def _convert_to_group(db, quo, vids, body, cust, origin, destination, start_iso, end_iso, user) -> dict:
    """L-66: penawaran rombongan → booking multi-unit (SSOT services.booking_groups.create_group): satu
    booking anak per armada, harga = total penawaran dibagi rata (sisa rupiah ke unit pertama — largest
    remainder), tanpa gerbang DP (penawaran sudah diterima), idempoten per penawaran."""
    from schemas import GroupBookingCreate, GroupUnit
    from services.booking_groups import create_group
    n = len(vids)
    share, rem = divmod(money(quo.get("total", 0)), n)
    drivers = list(body.driver_ids or [])
    units = [GroupUnit(vehicle_id=v, driver_id=(drivers[i] if i < len(drivers) else None) or None,
                       origin=origin, destination=destination, start_datetime=start_iso, end_datetime=end_iso,
                       base_price=share + (1 if i < rem else 0)) for i, v in enumerate(vids)]
    g = await create_group(db, GroupBookingCreate(
        customer_id=cust["id"], note=f"Dari penawaran {quo.get('number')}", require_dp=False, units=units,
        idempotency_key=f"quo:{quo['id']}"), user)
    from services.booking_groups import link_quotation
    await link_quotation(db, g["id"], quo["id"])  # INV-GROUP-01: penulis koleksi grup = modul grup
    return g
