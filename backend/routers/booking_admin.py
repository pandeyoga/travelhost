"""routers/booking_admin.py — sisi ERP untuk pemesanan online (verifikasi DP + ACC).

Dipisah dari `bookings.py` (781 baris, batas guardrail 800) dan hanya memuat permukaan
baru milik alur web:

  GET  /api/bookings/payment-proofs                    — antrean bukti transfer masuk
  POST /api/bookings/{id}/proofs/{proof_id}/verify     — sahkan → catat pembayaran
  POST /api/bookings/{id}/proofs/{proof_id}/reject     — tolak + alasan (tamu bisa unggah ulang)
  POST /api/bookings/{id}/approve-hold                 — mode ops_approval: pending → hold + DP
  GET  /api/bookings/{id}/public-link · POST …/rotate  — tautan status pelanggan utk ops (S-12)

Keputusan penting: verifikasi bukti TIDAK menulis koleksi `payments` sendiri, melainkan
MEMANGGIL `routers.payments.create_payment` — satu-satunya jalur pembayaran yang sudah
dijaga invarian (INV-2 tak boleh overpay via `$expr` atomik, idempotency-key, derivasi
`payment_status`, audit, event `payment.recorded`, dan promosi otomatis `hold → confirmed`
pada DP-gate E18). Menyalin logikanya = mengundang drift dan kehilangan semua jaminan itu.
"""
from fastapi import APIRouter, Depends, HTTPException, Query

from core_utils import money, now_iso, safe_doc
from db import get_db
from dependencies import require_role, require_section
from schemas import PaymentCreate
from schemas_booking import ApproveHoldRequest, ProofRejectRequest, ProofVerifyRequest
from services import booking_flow as bf
from services import booking_public as bp
from services import booking_search as bs
from services.audit import record
from services.ops_integrity import actor_fields
from services.availability import (assert_vehicle_bookable, find_conflicts, find_maintenance_conflicts, vehicle_lock)
from services.events import emit
from services.pricing import get_dp_percent, get_pricing_rules
from services.revenue import with_finance_log

router = APIRouter(prefix="/api", tags=["booking-admin"])
FIN = require_section("finance")            # verifikasi uang = permukaan keuangan
MANAGER = require_role("owner", "ops_admin")  # persetujuan operasional


@router.get("/bookings/payment-proofs")
async def list_payment_proofs(status: str = Query(default="pending"),
                              limit: int = Query(default=100, le=300),
                              user=Depends(FIN)):
    """Antrean bukti transfer dari pelanggan web (default: yang belum diverifikasi)."""
    db = get_db()
    query = {}
    if status and status != "all":
        query["status"] = status
    rows = await db.payment_proofs.find(query, {"_id": 0}).sort("created_at", -1).to_list(limit)
    codes = {r.get("booking_id") for r in rows if r.get("booking_id")}
    bookings = await db.bookings.find(
        {"id": {"$in": list(codes)}},
        {"_id": 0, "id": 1, "code": 1, "status": 1, "total_amount": 1, "paid_amount": 1,
         "dp_amount": 1, "customer_name": 1, "vehicle_name": 1, "start_datetime": 1,
         "hold_expires_at": 1, "service_label": 1},
    ).to_list(300)
    by_id = {b["id"]: b for b in bookings}
    # H-11: bukti transfer GRUP (booking_id = group_id) → ringkasan grup sebagai "booking" baris antrean.
    gids = [r["group_id"] for r in rows if r.get("group_id")]
    if gids:
        from services.booking_groups import derive_group
        for g in await db.booking_groups.find({"id": {"$in": gids}}, {"_id": 0}).to_list(300):
            kids = await db.bookings.find({"group_id": g["id"]}, {"_id": 0}).to_list(40)
            s = derive_group(g, kids)
            by_id[g["id"]] = {"id": g["id"], "code": g.get("code"), "status": s["status"], "is_group": True,
                              "total_amount": s["total_amount"], "paid_amount": s["paid_amount"],
                              "dp_amount": s["dp_required"], "customer_name": g.get("customer_name"),
                              "vehicle_name": f"{s['active_units']} unit", "start_datetime": s["start_datetime"],
                              "hold_expires_at": g.get("hold_expires_at"), "service_label": "Multi-unit"}
    from services.media_lib import signed_url  # S-04: bukti transfer = URL bertanda tangan
    for r in rows:
        r["media_url"] = await signed_url(db, r.get("media_url") or "")
    return {"proofs": safe_doc([{**r, "booking": safe_doc(by_id.get(r.get("booking_id")) or {})}
                                for r in rows]),
            "total": await db.payment_proofs.count_documents(query),
            "pending": await db.payment_proofs.count_documents({"status": "pending"})}


async def _status_fields(db, booking, reupload=False) -> dict:
    """Tautan status utk WA (unggah bukti). Tanpa PUBLIC_SITE_URL → ajak balas WA saja."""
    url = await bp.status_link(db, booking)
    verb = "Silakan unggah ulang bukti transfer" if reupload else "Unggah bukti transfer"
    hint = f"{verb} di halaman status pesanan: {url}" if url else \
        f"{'Silakan kirim ulang' if reupload else 'Kirim'} bukti transfer dengan membalas pesan ini."
    return {"status_url": url, "status_hint": hint}


async def _sync_proof_mirror(db, booking_id: str, latest: str) -> None:
    """R2-04: `booking.proof_status` = cermin. Selama masih ada bukti lain yang menunggu, cermin
    tetap 'pending' (dulu bukti A yang diproses menimpa → penyapu hold membatalkan walau bukti B menunggu)."""
    waiting = await db.payment_proofs.find_one({"booking_id": booking_id, "status": "pending"}, {"_id": 1})
    await db.bookings.update_one({"id": booking_id}, {"$set": {"proof_status": "pending" if waiting else latest}})


async def _proof_or_404(db, booking_id: str, proof_id: str):
    proof = await db.payment_proofs.find_one({"id": proof_id, "booking_id": booking_id},
                                            {"_id": 0})
    if not proof:
        raise HTTPException(status_code=404, detail="Bukti pembayaran tidak ditemukan")
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    return proof, booking


# S-12 (ronde 2): `public_token` tidak lagi dikirim di daftar/detail booking ERP. Ops yang perlu mengirim ulang
# tautan status ke pelanggan memintanya di sini (beraudit, owner/ops saja — bukan sopir/marketing).
@router.get("/bookings/{booking_id}/public-link")
async def booking_public_link(booking_id: str, user=Depends(MANAGER)):
    db = get_db()
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    link = await bp.admin_link(db, booking)
    await record(db, actor=user, action="share_link", entity_type="booking", entity_id=booking_id,
                 summary=f"Ambil tautan status pelanggan {booking.get('code')}")
    return link


@router.post("/bookings/{booking_id}/public-link/rotate")
async def rotate_booking_public_link(booking_id: str, user=Depends(MANAGER)):
    """Cabut tautan status lama (mis. terkirim ke nomor yang salah) → tautan baru."""
    db = get_db()
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    booking["public_token"] = await bp.rotate_token(db, booking)
    await record(db, actor=user, action="update", entity_type="booking", entity_id=booking_id,
                 summary=f"Cabut & buat ulang tautan status pelanggan {booking.get('code')}")
    return await bp.admin_link(db, booking)


@router.post("/bookings/{booking_id}/proofs/{proof_id}/verify")
async def verify_proof(booking_id: str, proof_id: str, body: ProofVerifyRequest,
                       user=Depends(FIN)):
    """Sahkan bukti → catat pembayaran lewat jalur resmi (DP cukup → otomatis confirmed)."""
    db = get_db()
    if await db.payment_proofs.find_one({"id": proof_id, "group_id": booking_id}, {"_id": 1}):
        from services.group_public import verify_group_proof  # H-11: bukti GRUP → pembayaran grup `proof:{id}`
        return await verify_group_proof(db, booking_id, proof_id, amount=body.amount, method=body.method,
                                        note=body.note, paid_at=body.paid_at, user=user)
    proof, booking = await _proof_or_404(db, booking_id, proof_id)
    if proof.get("status") == "verified":
        return {"verified": True, "already": True, "proof": safe_doc(proof)}
    if proof.get("status") != "pending":  # R2-04: bukti yang sudah ditolak tidak bisa disahkan diam-diam
        raise HTTPException(status_code=400, detail="Bukti ini sudah ditolak — minta pelanggan mengunggah ulang")
    amount = money(body.amount if body.amount is not None else proof.get("amount_claimed"))
    if amount <= 0:
        raise HTTPException(status_code=400,
                            detail="Nominal pembayaran harus lebih dari 0 — isi nominal sesuai bukti")
    outstanding = max(money(booking.get("total_amount")) - money(booking.get("paid_amount")), 0)
    if amount > outstanding:
        raise HTTPException(
            status_code=400,
            detail=f"Nominal melebihi sisa tagihan (sisa Rp {outstanding:,})".replace(",", "."))
    from routers.payments import create_payment  # satu-satunya jalur pembayaran (lihat docstring)
    payment = await create_payment(
        PaymentCreate(booking_id=booking_id, amount=float(amount),
                      type="dp" if money(booking.get("paid_amount")) <= 0 else "settlement",
                      method=body.method or "transfer",
                      note=(body.note or f"Verifikasi bukti transfer {proof_id}")[:400], paid_at=body.paid_at,
                      idempotency_key=f"proof:{proof_id}"),
        user=user)
    await db.payment_proofs.update_one(
        {"id": proof_id},
        {"$set": {"status": "verified", "verified_by": user.get("email") or user.get("id"),
                  "verified_at": now_iso(), "amount_verified": amount,
                  "payment_id": (payment or {}).get("id") or "", "reject_reason": ""}})
    await _sync_proof_mirror(db, booking_id, "verified")
    await record(db, actor=user, action="update", entity_type="booking", entity_id=booking_id,
                 summary=f"Verifikasi bukti transfer {booking.get('code')} — "
                         f"Rp {int(amount):,}".replace(",", "."))
    fresh = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    return {"verified": True, "payment": safe_doc(payment),
            "booking": safe_doc(fresh), "already": False}


@router.post("/bookings/{booking_id}/proofs/{proof_id}/reject")
async def reject_proof(booking_id: str, proof_id: str, body: ProofRejectRequest,
                       user=Depends(FIN)):
    """Tolak bukti (mis. nominal tak cocok) — alasan tampil di halaman status pelanggan."""
    db = get_db()
    if await db.payment_proofs.find_one({"id": proof_id, "group_id": booking_id}, {"_id": 1}):
        from services.group_public import reject_group_proof  # H-11: bukti GRUP
        return await reject_group_proof(db, booking_id, proof_id, body.reason, user)
    proof, booking = await _proof_or_404(db, booking_id, proof_id)
    if proof.get("status") == "verified":
        raise HTTPException(status_code=400,
                            detail="Bukti ini sudah diverifikasi — tidak bisa ditolak. "
                                   "Gunakan pembatalan/refund bila perlu koreksi.")
    if proof.get("status") == "rejected":  # idempotent — tanpa WA tolak ganda
        return {"rejected": True, "proof_id": proof_id, "already": True}
    won = await db.payment_proofs.update_one(
        {"id": proof_id, "status": "pending"},  # CAS: verifikasi paralel menang → jangan timpa
        {"$set": {"status": "rejected", "reject_reason": body.reason[:240],
                  "verified_by": user.get("email") or user.get("id"), "verified_at": now_iso()}})
    if not won.matched_count:
        raise HTTPException(status_code=409, detail="Bukti baru saja diproses — muat ulang")
    await _sync_proof_mirror(db, booking_id, "rejected")
    await record(db, actor=user, action="update", entity_type="booking", entity_id=booking_id,
                 summary=f"Tolak bukti transfer {booking.get('code')}: {body.reason[:80]}")
    await emit(db, "booking.payment_proof_rejected", {
        "booking_id": booking_id, "code": booking.get("code"),
        "customer_name": booking.get("customer_name"),
        "phone": booking.get("contact_phone"), "reason": body.reason[:240],
        **(await _status_fields(db, booking, reupload=True)),
    }, source="bookings", ref_type="booking", ref_id=booking_id,
        dedupe_key=f"booking.proof_rejected:{proof_id}")
    return {"rejected": True, "proof_id": proof_id}


@router.post("/bookings/{booking_id}/approve-hold")
async def approve_hold(booking_id: str, body: ApproveHoldRequest, user=Depends(MANAGER)):
    """Mode `ops_approval`: setujui permintaan web → TAHAN unit + minta DP (pending → hold).

    Berbeda dari `/bookings/{id}/approve` (yang langsung `confirmed` tanpa syarat bayar),
    endpoint ini dipakai ketika pemilik memilih "ACC dulu, baru tamu bayar": unit baru
    dikunci setelah ops setuju, dan tamu punya batas waktu DP yang jelas.
    """
    db = get_db()
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    if booking.get("status") != "pending":
        raise HTTPException(status_code=400,
                            detail="Hanya permintaan berstatus 'pending' yang bisa disetujui")
    flow = await bf.get_flow(db)
    vehicle_id = (body.vehicle_id or booking.get("vehicle_id") or "").strip()
    if not vehicle_id:
        raise HTTPException(status_code=400, detail="Tentukan armada untuk permintaan ini")
    vehicle = await db.vehicles.find_one({"id": vehicle_id}, {"_id": 0})
    if not vehicle:
        raise HTTPException(status_code=400, detail="Armada tidak ditemukan")
    assert_vehicle_bookable(vehicle)  # R2-06
    start_iso, end_iso = booking.get("start_datetime"), booking.get("end_datetime")
    total = money(booking.get("total_amount"))
    price_set, drop_promo = {}, ""
    if body.recompute_price is not False or total <= 0:
        price_set, drop_promo = await bs.repriced_fields(db, booking, vehicle)
        total = price_set.get("total_amount", total)
    paid = money(booking.get("paid_amount"))
    if total <= 0 or total < paid:  # R2-03: hold butuh harga > 0 & tak boleh di bawah terbayar
        raise HTTPException(status_code=400, detail=(
            "Harga otomatis tidak tersedia untuk unit/rute ini" if total <= 0 else
            f"Total baru Rp {total:,} di bawah yang sudah dibayar Rp {paid:,}".replace(",", ".")))
    if not price_set:  # harga dipertahankan — tetap jaga INV-1 (base = total − Σ add-on)
        price_set = {"total_amount": total, "base_price": total - sum(
            money(a.get("amount")) for a in booking.get("add_ons") or [])}
    dp_percent = booking.get("dp_percent")
    dp_percent = await get_dp_percent(db) if dp_percent is None else dp_percent
    hold = bf.hold_fields(total=total, dp_percent=dp_percent,
                         hold_hours=body.hold_hours or flow["approval_hold_hours"],
                         rounding=(await get_pricing_rules(db)).get("rounding"))
    async with vehicle_lock(db, vehicle_id):
        conflicts = await find_conflicts(db, vehicle_id, start_iso, end_iso, exclude_id=booking_id)
        if conflicts:
            codes = ", ".join(c.get("code", c.get("id")) for c in conflicts)
            raise HTTPException(status_code=400,
                                detail=f"Armada bentrok dengan booking aktif: {codes}")
        maint = await find_maintenance_conflicts(db, vehicle_id, start_iso, end_iso)
        if maint:
            titles = ", ".join((m.get("title") or m.get("type") or "perawatan") for m in maint)
            raise HTTPException(status_code=400, detail=f"Armada dalam masa perawatan: {titles}")
        updated = await db.bookings.find_one_and_update(
            {"id": booking_id, "status": "pending", "paid_amount": booking.get("paid_amount")},  # R2-03
            with_finance_log(booking, {"status": "hold", "vehicle_id": vehicle_id,
                                       "vehicle_name": vehicle.get("name"),
                                       "requested_vehicle_type": vehicle.get("type"),
                                       "approved_at": now_iso(), **actor_fields(user, "approved"),  # L-68: user id + nama
                                       **price_set, **hold}))
    if not updated:
        raise HTTPException(status_code=400, detail="Status permintaan sudah berubah — muat ulang")
    if drop_promo:  # promo tak berlaku utk unit pengganti → kuotanya dikembalikan
        from services import promos as promo_svc
        await promo_svc.release(db, drop_promo)
    fresh = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    await record(db, actor=user, action="approve", entity_type="booking", entity_id=booking_id,
                 summary=f"Setujui permintaan web {booking.get('code')} → hold DP "
                         f"Rp {int(money(hold['dp_amount'])):,}".replace(",", "."))
    await emit(db, "booking.hold_created", {
        "booking_id": booking_id, "code": fresh.get("code"),
        "customer_name": fresh.get("customer_name"), "phone": fresh.get("contact_phone"),
        "vehicle_name": fresh.get("vehicle_name"), "total_amount": float(total),
        "dp_amount": float(money(hold["dp_amount"])), "hold_expires_at": hold["hold_expires_at"],
        "start_datetime": start_iso or "", **(await _status_fields(db, fresh)),
    }, source="bookings", ref_type="booking", ref_id=booking_id,
        dedupe_key=f"booking.hold_created:{booking_id}")
    return safe_doc(fresh)
