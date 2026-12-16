"""routers/booking_public.py — PEMESANAN ONLINE (publik, TANPA login).

Alur yang dilayani (analog Traveloka Rentcar / Antar-Jemput Bandara — bukan tiket per
kursi, karena yang dijual adalah SATU unit + driver):

  1. GET  /api/public/booking/config          — layanan aktif, tipe armada yang NYATA ada,
                                                rute bandara, DP%, batas waktu, kebijakan.
  2. POST /api/public/booking/search          — unit yang BENAR-BENAR bebas + harga masing2.
  3. POST /api/public/booking/quote           — rincian harga satu unit (langkah tinjau).
  4. POST /api/public/booking/submit          — buat pesanan (hold / menunggu ACC ops).
  5. POST /api/public/booking/lookup          — cek pesanan pakai kode + nomor WhatsApp.
  6. GET  /api/public/booking/{code}?token=   — halaman status (hitung mundur, instruksi DP).
  7. POST /api/public/booking/{code}/proof    — unggah bukti transfer (foto).
  8. POST /api/public/booking/{code}/cancel   — batalkan selama belum dikonfirmasi.
  9. POST /api/public/booking/group/lookup · GET /group/{code}?token= · POST /group/{code}/proof
                                              — status & bukti transfer GRUP multi-unit (H-11).

Seluruh logika ada di services/booking_public.py + services/booking_search.py (router thin).
Harga TIDAK PERNAH diterima dari klien — selalu dihitung ulang server (INV-BOOK-02).
Rute literal dideklarasikan SEBELUM `/{code}` agar tidak tertelan path-param.
"""
import hmac
from fastapi import APIRouter, File, Form, Header, HTTPException, Query, Request, UploadFile

from core_utils import money, safe_doc
from db import get_db
from schemas import GroupPublicLookup
from schemas_booking import (BookingCancelRequest, BookingLookupRequest, BookingPromoListRequest,
                            BookingQuoteRequest, BookingSearchRequest, PublicBookingSubmit)
from services import booking_flow as bf
from services import booking_public as bp
from services import booking_search as bs
from services import promos as promo_svc
from services.geo import parse_input_dt, parse_iso
from services.pricing import available_vehicle_types, get_dp_percent, get_pricing_rules
from services.ratelimit import allow_db, allow, client_ip

router = APIRouter(prefix="/api/public/booking", tags=["booking-public"])


def _guard(request: Request, bucket: str, limit: int, window: int = 60):
    if not allow(f"{bucket}:{client_ip(request)}", limit, window):
        raise HTTPException(status_code=429,
                            detail="Terlalu banyak permintaan. Mohon coba lagi sebentar lagi.")


async def _guard_db(request: Request, bucket: str, limit: int, window: int = 60):
    """S-18 ronde 2: batas laju PERSISTEN (Mongo `rate_limits`) — tahan restart & lintas worker. Dipakai
    endpoint sensitif (lookup, unggah bukti, batal, submit); pencarian/kutipan tetap in-memory (ringan)."""
    if not await allow_db(get_db(), f"{bucket}:{client_ip(request)}", limit, window):
        raise HTTPException(status_code=429,
                            detail="Terlalu banyak permintaan. Mohon coba lagi sebentar lagi.")


def _400(exc) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


async def _end_iso(db, body, flow):
    """Rentang waktu terpakai: sewa harian dari input tamu, bandara dari durasi rute."""
    start_dt = parse_input_dt(body.start_datetime)  # L-50: waktu tanpa zona = WIB
    if not start_dt:
        raise _400("Format tanggal mulai tidak valid")
    route = None
    if body.service == "airport_transfer":
        try:
            route = await bp.route_or_error(db, getattr(body, "route_id", ""))
        except bp.BookingPublicError as exc:
            raise _400(exc) from None
        end_dt = bp.transfer_window(route, flow, start_dt)
    else:
        end_dt = parse_input_dt(getattr(body, "end_datetime", "") or "")
        days = getattr(body, "days", None)
        if not end_dt and days:
            from datetime import timedelta
            end_dt = start_dt + timedelta(days=int(days))
        if not end_dt:
            raise _400("Tanggal selesai (atau jumlah hari) wajib diisi")
    if end_dt <= start_dt:
        raise _400("Tanggal selesai harus setelah tanggal mulai")
    return start_dt.isoformat(), end_dt.isoformat(), route


@router.get("/config")
async def booking_config():
    """Semua yang dibutuhkan formulir publik — SELALU dari data, bukan daftar hardcode."""
    db = get_db()
    flow = await bf.get_flow(db)
    routes = await db.transfer_routes.find(
        {"active": {"$ne": False}}, {"_id": 0}).sort([("position", 1), ("name", 1)]).to_list(60)
    types = await available_vehicle_types(db)
    rules = await get_pricing_rules(db)
    payment = dict(flow.get("payment") or {})
    return {
        "services": [bf.SERVICES[s] for s in flow["enabled_services"] if s in bf.SERVICES],
        "mode": flow["mode"],
        "dp_percent": await get_dp_percent(db),
        "hold_hours": flow["hold_hours"],
        "approval_hold_hours": flow["approval_hold_hours"],
        "approval_sla_hours": flow["approval_sla_hours"],
        "min_lead_hours": flow["min_lead_hours"],
        "max_advance_days": flow["max_advance_days"],
        "min_days": flow["min_days"], "max_days": flow["max_days"],
        "vehicle_types": types,
        "routes": [{"id": r.get("id"), "code": r.get("code"), "name": r.get("name"),
                    "from_label": r.get("from_label"), "to_label": r.get("to_label"),
                    "airport_code": r.get("airport_code"),
                    "duration_minutes": r.get("duration_minutes"),
                    "from_price": min([money(v) for v in (r.get("rates") or {}).values()
                                       if money(v) > 0] or [0]),
                    "vehicle_types": [k for k, v in (r.get("rates") or {}).items()
                                      if money(v) > 0]} for r in routes],
        "payment": payment,
        "cancellation_policy": flow.get("cancellation_policy") or "",
        "terms": flow.get("terms") or "",
        "driver_fee_per_day": money(rules.get("driver_fee_per_day")),
        "toll_parking_per_day": money(rules.get("toll_parking_per_day")),
    }


@router.post("/search")
async def booking_search(body: BookingSearchRequest, request: Request):
    """Ketersediaan NYATA + harga per unit. Tidak menulis apa pun ke database."""
    _guard(request, "booking-search", 60)
    db = get_db()
    flow = await bf.get_flow(db)
    if body.service not in flow["enabled_services"]:
        raise _400("Layanan ini sedang tidak dibuka untuk pemesanan online")
    start_iso, end_iso, route = await _end_iso(db, body, flow)
    try:
        bf.validate_window(flow, start_dt=parse_iso(start_iso), end_dt=parse_iso(end_iso),
                          service=body.service)
    except bf.FlowError as exc:
        raise _400(exc) from None
    code = (body.promo_code or "").strip()
    result = await bs.search(db, service=body.service, start_iso=start_iso, end_iso=end_iso,
                            pax=body.pax or 0, vehicle_type=(body.vehicle_type or "").strip() or None,
                            route=route, promo_code=code)
    # Ringkasan promo: potongan terbesar di antara unit yang memenuhi syarat (per unit, SSOT
    # booking_search.quote_with_promo); error hanya bila TIDAK ADA unit yang memenuhi syarat.
    eligible = [o for o in result["options"] if code and not o.get("promo_error")]
    best = max(eligible, key=lambda o: o["quote"].get("discount", 0), default=None)
    discount = (best or {}).get("quote", {}).get("discount", 0) if best else 0
    label = (best or {}).get("quote", {}).get("promo_label", "") if best else ""
    promo_error = "" if (best or not code or not result["options"]) else result["options"][0].get("promo_error", "")
    return {
        **result,
        "search": {"service": body.service, "start_datetime": start_iso,
                   "end_datetime": end_iso, "pax": body.pax or 1,
                   "route": {"id": (route or {}).get("id"), "name": (route or {}).get("name")}
                   if route else None},
        "promo": {"code": (body.promo_code or "").strip().upper(), "discount": discount,
                  "label": label, "error": promo_error},
    }


@router.post("/quote")
async def booking_quote(body: BookingQuoteRequest, request: Request):
    """Rincian harga final satu unit (dipakai langkah tinjau sebelum memesan)."""
    _guard(request, "booking-quote", 60)
    db = get_db()
    flow = await bf.get_flow(db)
    start_iso, end_iso, route = await _end_iso(db, body, flow)
    rows = await bs.publishable_vehicles(db, vehicle_id=body.vehicle_id)
    if not rows:
        raise HTTPException(status_code=404, detail="Unit tidak tersedia untuk pemesanan online")
    vehicle = rows[0]
    busy = await bs.busy_map(db, start_iso, end_iso)
    try:
        quote, promo = await bp.build_quote(
            db, service=body.service, vehicle=vehicle, route=route, start_iso=start_iso,
            end_iso=end_iso, add_ons=[a.model_dump() for a in (body.add_ons or [])],
            promo_code=body.promo_code, flow=flow)
    except (bp.BookingPublicError, promo_svc.PromoError) as exc:
        raise _400(exc) from None
    return {
        "vehicle": bs.public_vehicle(vehicle, rate=quote.get("day_rate"),
                                    basis=quote.get("rate_basis", "")),
        "quote": quote, "available": vehicle["id"] not in busy,
        "unavailable_reason": busy.get(vehicle["id"], ""),
        "promo": {"code": (promo or {}).get("code", ""), "discount": quote.get("discount", 0)},
        "start_datetime": start_iso, "end_datetime": end_iso,
        "mode": flow["mode"], "hold_hours": flow["hold_hours"],
    }


@router.post("/promos")
async def booking_promos(body: BookingPromoListRequest, request: Request):
    """Daftar promo aktif + kelayakannya untuk pesanan yang sedang disusun.

    Subtotal dihitung ULANG di sini (mesin harga yang sama dengan `/quote`), lalu setiap promo
    dinilai `services/promos.evaluate`. Jadi angka "Hemat Rp X" yang tampil di wizard adalah
    angka yang benar-benar akan dipakai saat memesan — bukan taksiran frontend.
    """
    _guard(request, "booking-promos", 60)
    db = get_db()
    flow = await bf.get_flow(db)
    start_iso, end_iso, route = await _end_iso(db, body, flow)
    rows = await bs.publishable_vehicles(db, vehicle_id=body.vehicle_id)
    if not rows:
        raise HTTPException(status_code=404, detail="Unit tidak tersedia untuk pemesanan online")
    vehicle = rows[0]
    base = await bs.quote_for_vehicle(db, vehicle, start_iso=start_iso, end_iso=end_iso,
                                      service=body.service, route=route, add_ons=[])
    if not base:
        raise _400("Unit ini tidak melayani rute yang dipilih")
    days = base["days"] if body.service != "airport_transfer" else bp.span_days(start_iso, end_iso)
    promos = await promo_svc.list_for_context(
        db, subtotal=base["subtotal"], days=days, vehicle_type=vehicle.get("type"),
        service=body.service, start_dt=parse_iso(start_iso))
    return {"promos": promos, "total": len(promos),
            "eligible_count": sum(1 for p in promos if p.get("eligible"))}


@router.post("/submit")
async def booking_submit(body: PublicBookingSubmit, request: Request):
    """Buat pesanan sungguhan: unit nyata + harga server + reservasi/persetujuan.

    Batas laju 60/menit per IP DENGAN SENGAJA longgar: pengunjung seluler Indonesia berbagi
    satu IP publik lewat CGNAT operator, jadi ambang ketat akan menolak pemesan SAH yang
    berbeda orang — kehilangan penjualan nyata (pelajaran sama seperti form lead halaman
    iklan). Pengaman utama di sini bukan IP, melainkan honeypot + idempotency-key + mutex
    armada (satu unit tidak mungkin ganda) + verifikasi DP sebelum pesanan berlaku.
    """
    await _guard_db(request, "booking-submit", 60)
    if (body.hp or "").strip():  # bot → balas sukses palsu tanpa menulis DB
        return {"status": "received", "code": "", "token": "", "duplicate": False,
                "message": "Permintaan diterima."}
    db = get_db()
    payload = body.model_dump()
    payload["add_ons"] = [a.model_dump() if hasattr(a, "model_dump") else a
                          for a in (body.add_ons or [])]
    try:
        result = await bp.create_booking(db, payload, ip=client_ip(request))
    except (bp.BookingPublicError, promo_svc.PromoError, bf.FlowError) as exc:
        raise _400(exc) from None
    return {"status": "received", **result}


# S-12: batas percobaan GAGAL per kode booking (lintas IP, persisten) — dulu hanya 12/menit per IP,
# sehingga nomor WA pemilik satu kode bisa ditebak dari banyak IP.
LOOKUP_CODE_FAIL_LIMIT = 10
LOOKUP_CODE_FAIL_WINDOW = 3600.0


@router.post("/lookup")
async def booking_lookup(body: BookingLookupRequest, request: Request):
    """Tanpa akun: kode booking + nomor WhatsApp → tautan status ber-token."""
    from services import ratelimit
    await _guard_db(request, "booking-lookup", 12)
    db = get_db()
    code_key = f"lookup-code:{str(body.code or '').strip().upper()[:20]}"
    if await ratelimit.failure_count_db(db, code_key, LOOKUP_CODE_FAIL_WINDOW) >= LOOKUP_CODE_FAIL_LIMIT:
        raise HTTPException(status_code=429, detail="Terlalu banyak percobaan untuk kode booking ini. "
                                                    "Coba lagi nanti atau hubungi admin kami.")
    booking = await bp.find_by_code_phone(db, body.code, body.phone)
    if not booking:
        await ratelimit.note_failure_db(db, code_key, LOOKUP_CODE_FAIL_WINDOW)
        raise HTTPException(status_code=404,
                            detail="Pesanan tidak ditemukan. Periksa kode booking & nomor WhatsApp.")
    if bp.token_expired(booking):
        raise HTTPException(status_code=404, detail="Masa akses online pesanan ini sudah berakhir — "
                                                    "hubungi admin kami untuk salinan dokumen.")
    token = await bp.ensure_token(db, booking)
    return {"code": booking.get("code"), "token": token,
            "status": await bp.status_payload(db, booking)}


async def _booking_by_token(db, code: str, token: str) -> dict:
    """R3-01: token WAJIB tidak kosong & cocok (constant-time). Dulu token kosong cocok dgn booking
    ERP yang belum punya `public_token` → siapa pun bisa mengunggah bukti palsu / membatalkan
    pesanan hanya dgn menebak kode berurutan (BK-0001…)."""
    tok = str(token or "").strip()
    booking = await db.bookings.find_one({"code": str(code or "").strip().upper()}, {"_id": 0}) if tok else None
    expected = str((booking or {}).get("public_token") or "")
    if not booking or not expected or not hmac.compare_digest(tok.encode(), expected.encode()):
        raise HTTPException(status_code=404, detail="Tautan status pesanan tidak valid")
    if bp.token_expired(booking):  # S-12: tautan status kedaluwarsa 30 hari setelah perjalanan
        raise HTTPException(status_code=404, detail="Tautan status pesanan sudah kedaluwarsa")
    return booking


def _status_token(header_token, query_token) -> str:
    """S-17 ronde 2: token boleh dikirim lewat header `X-Status-Token` (tidak tercatat di log akses &
    tidak ikut Referer). `?token=` tetap diterima agar tautan/klien lama tidak putus."""
    return str(header_token or "").strip() or str(query_token or "").strip()


@router.get("/{code}")
async def booking_status(code: str, token: str = Query(default=""),
                         x_status_token: str = Header(default=None, max_length=120)):
    """Halaman status pesanan (tautan ber-token — tanpa login)."""
    db = get_db()
    booking = await _booking_by_token(db, code, _status_token(x_status_token, token))
    payload = await bp.status_payload(db, booking)
    payload["countdown_seconds"] = await bp.hold_countdown_seconds(booking)
    return payload


@router.post("/{code}/proof")
async def booking_proof(code: str, request: Request, token: str = Form(default=""),
                        amount: float = Form(default=0), sender_name: str = Form(default=""),
                        bank: str = Form(default=""), note: str = Form(default=""),
                        image: UploadFile = File(...)):
    """Unggah bukti transfer DP (foto). Masuk Media Library + antrean verifikasi ops."""
    await _guard_db(request, "booking-proof", 10)
    db = get_db()
    booking = await _booking_by_token(db, code, token)
    if booking.get("status") == "cancelled":
        raise _400("Pesanan sudah dibatalkan — bukti pembayaran tidak bisa diunggah")
    if booking.get("status") == "pending":  # unit belum dikunci → belum ada yang perlu dibayar
        raise _400("Pesanan masih menunggu persetujuan tim kami — transfer DP setelah pesanan disetujui")
    from services.http_guards import read_limited  # S-18: unggah publik dibaca terbatas
    from services.media_store import MAX_IMAGE_BYTES
    data = await read_limited(image, MAX_IMAGE_BYTES)
    try:
        proof = await bp.attach_proof(
            db, booking, data=data, content_type=image.content_type or "",
            filename=image.filename or "bukti-bayar", amount_claimed=amount,
            sender_name=sender_name, bank=bank, note=note)
    except bp.BookingPublicError as exc:
        raise _400(exc) from None
    fresh = await db.bookings.find_one({"id": booking["id"]}, {"_id": 0})
    from services.media_lib import signed_url  # S-04
    proof = {**proof, "media_url": await signed_url(db, proof.get("media_url") or "")}
    return {"uploaded": True, "proof": proof, "status": await bp.status_payload(db, fresh)}


@router.post("/{code}/cancel")
async def booking_cancel(code: str, body: BookingCancelRequest, request: Request):
    await _guard_db(request, "booking-cancel", 10)
    db = get_db()
    booking = await _booking_by_token(db, code, body.token)
    try:
        res = await bp.cancel_public(db, booking, body.reason)
    except bp.BookingPublicError as exc:
        raise _400(exc) from None
    fresh = await db.bookings.find_one({"id": booking["id"]}, {"_id": 0})
    return {**res, "status": await bp.status_payload(db, safe_doc(fresh))}


# ------------------------------------------------------------------ status GRUP multi-unit (H-11)
# Tautan ber-token HMAC berversi + kedaluwarsa (services/group_public). Payload allowlist. Rute dua/tiga
# segmen `/group/...` tidak bertabrakan dengan `/{code}` (satu segmen).

@router.post("/group/lookup")
async def group_lookup(body: GroupPublicLookup, request: Request):
    """Kode GRP + nomor WhatsApp → tautan status grup. Batas 12/menit/IP DAN 5/jam per kode (K-08)."""
    from services import group_public as gpub
    await _guard_db(request, "group-lookup", 12)
    code = str(body.code or "").strip().upper()[:20]
    if not await allow_db(get_db(), f"group-lookup-code:{code}", 5, 3600):  # per KODE, persisten (S-18)
        raise HTTPException(status_code=429, detail="Terlalu banyak percobaan untuk kode ini. Coba lagi nanti.")
    db = get_db()
    g = await gpub.lookup(db, code, body.phone)
    if not g:
        raise HTTPException(status_code=404, detail="Pesanan grup tidak ditemukan. Periksa kode GRP & nomor WhatsApp.")
    return {"code": g.get("code"), "token": await gpub.public_token(db, g), "status": await gpub.public_payload(db, g)}


@router.get("/group/{code}")
async def group_status(code: str, request: Request, token: str = Query(default="", max_length=80),
                       x_status_token: str = Header(default=None, max_length=120)):
    from services import group_public as gpub
    _guard(request, "group-status", 60)
    db = get_db()
    return await gpub.public_payload(db, await gpub.group_by_token(db, code, _status_token(x_status_token, token)))


@router.post("/group/{code}/proof")
async def group_proof(code: str, request: Request, token: str = Form(default=""),
                      amount: float = Form(default=0), sender_name: str = Form(default=""),
                      bank: str = Form(default=""), note: str = Form(default=""),
                      image: UploadFile = File(...)):
    """Unggah bukti transfer GRUP (satu menunggu per grup) → antrean verifikasi ops."""
    from services import group_public as gpub
    await _guard_db(request, "group-proof", 10)
    db = get_db()
    g = await gpub.group_by_token(db, code, token)
    from services.http_guards import read_limited  # S-18: unggah publik dibaca terbatas (dulu read() penuh)
    from services.media_store import MAX_IMAGE_BYTES
    proof = await gpub.attach_group_proof(db, g, data=await read_limited(image, MAX_IMAGE_BYTES),
                                          content_type=image.content_type or "",
                                          filename=image.filename or "bukti-bayar", amount_claimed=amount,
                                          sender_name=sender_name, bank=bank, note=note)
    return {"uploaded": True, "proof": proof, "status": await gpub.public_payload(db, g)}
