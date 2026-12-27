"""services/customer_credits.py — KREDIT PELANGGAN dari LEBIH BAYAR booking tunggal (L-18 sisa; padanan
titipan grup H-04 untuk booking non-grup).

Dulu `POST /payments` menolak setiap kelebihan (400) — uang yang memang sudah diterima (transfer dobel,
salah nominal dari pelanggan) tidak punya tempat di buku. Kini, dengan konfirmasi eksplisit
(`accept_overpay=true`), pembayaran dipecah: bagian yang muat → baris `payments` biasa; kelebihannya →
satu entri `customer_credits{kind=overpay}` milik pelanggan booking itu. Kredit bisa:

- dipakai booking LAIN milik pelanggan yang SAMA (`apply`): baris `payments` di booking tujuan, bertanggal
  kas = tanggal uang diterima (kas bulan penerimaan tidak berubah — pola titipan grup), lewat
  services.payments_core (guard RC-01, gerbang DP, sinkron invoice);
- dikembalikan (`refund`): kas KELUAR pada tanggal pengembalian.

Buku besar append-only: entri `overpay` (+), `apply` (−), `refund` (−); sisa kredit = `remaining` di entri
`overpay` (cache, diubah hanya lewat CAS ber-penanda `applications`/`refunds`). Arus kas: entri `overpay`
menyumbang kas masuk `remaining + refunded` pada tanggal diterima (bagian yang sudah dipakai sudah terhitung
sebagai baris `payments`), entri `refund` = kas keluar. Semua langkah idempoten & bisa dilanjutkan
penyapu (`sweep`, dipanggil dari `payments_core.sweep_pending`).
"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from core_utils import money, new_id, now_iso, safe_doc
from services.audit import record
from services.availability import named_lock

RECEIVING = ("hold", "confirmed", "ongoing", "completed")
GRACE_SECONDS = 60


def _rp(v) -> str:
    return f"Rp {money(v):,}".replace(",", ".")


async def post_overpay_credit(db, pay: dict, booking: dict, user) -> dict:
    """Entri kredit untuk kelebihan bayar `pay.credit_amount` (idempoten per pembayaran)."""
    key = f"overpay:{pay['id']}"
    prior = await db.customer_credits.find_one({"idempotency_key": key}, {"_id": 0})
    if prior:
        return prior
    credit = money(pay.get("credit_amount"))
    doc = {"id": new_id("ccr"), "kind": "overpay", "state": "applied", "customer_id": booking.get("customer_id"),
           "customer_name": booking.get("customer_name"), "amount": credit, "remaining": credit, "refunded": 0,
           "applications": [], "refunds": [], "source_payment_id": pay["id"], "source_booking_id": booking.get("id"),
           "source_booking_code": booking.get("code"), "method": pay.get("method") or "transfer",
           "paid_at": pay.get("paid_at") or now_iso(), "idempotency_key": key,
           "recorded_by": (user or {}).get("id"), "created_at": now_iso(),
           "note": f"Lebih bayar booking {booking.get('code') or booking.get('id')}"}
    try:
        await db.customer_credits.insert_one(dict(doc))
    except DuplicateKeyError:
        return await db.customer_credits.find_one({"idempotency_key": key}, {"_id": 0}) or doc
    await record(db, actor=user or {}, action="create", entity_type="customer_credit", entity_id=doc["id"], after=doc,
                 summary=f"Kredit pelanggan {doc['customer_name'] or ''} {_rp(credit)} (lebih bayar {doc['source_booking_code']})")
    from services.notifications import create_task
    await create_task(db, f"customer-credit:{doc['id']}", {
        "type": "customer_credit", "title": f"Kredit pelanggan {doc['customer_name'] or ''}: {_rp(credit)}",
        "body": "Pelanggan membayar lebih dari tagihan. Pakai kredit untuk booking lain pelanggan ini atau kembalikan.",
        "ref_type": "booking", "ref_id": booking.get("id"), "scheduled_at": now_iso(), "target_role": "manager"})
    return doc


async def _credit_or_404(db, credit_id: str) -> dict:
    cr = await db.customer_credits.find_one({"id": credit_id, "kind": "overpay"}, {"_id": 0})
    if not cr:
        raise HTTPException(status_code=404, detail="Kredit pelanggan tidak ditemukan")
    return cr


async def apply_credit(db, credit_id: str, body, user) -> dict:
    """Pakai kredit untuk booking lain pelanggan yang sama. Entri `apply` (planned) ditulis dulu → `remaining`
    dikurangi CAS ber-penanda → pembayaran booking tujuan (kunci idempoten `credit:{entri}`) → applied."""
    key = (getattr(body, "idempotency_key", None) or "").strip() or new_id("cap")
    async with named_lock(db, f"customer-credit:{credit_id}", "Kredit pelanggan sedang diproses — coba lagi sebentar"):
        cr = await _credit_or_404(db, credit_id)
        prior = await db.customer_credits.find_one({"idempotency_key": f"apply:{key}"}, {"_id": 0})
        if prior:
            if prior.get("credit_id") != credit_id:
                raise HTTPException(status_code=409, detail="Kunci idempoten sudah dipakai untuk transaksi lain")
            return safe_doc(await _finish_apply(db, cr, prior, user))
        bk = await db.bookings.find_one({"id": body.booking_id}, {"_id": 0})
        if not bk:
            raise HTTPException(status_code=404, detail="Booking tujuan tidak ditemukan")
        if not cr.get("customer_id") or bk.get("customer_id") != cr.get("customer_id"):
            raise HTTPException(status_code=400, detail="Kredit hanya bisa dipakai booking milik pelanggan yang sama")
        from services.booking_groups import is_group_finance
        if is_group_finance(bk):
            raise HTTPException(status_code=409, detail=f"Booking bagian dari grup {bk.get('group_code')} — catat pembayaran di halaman grup")
        if bk.get("status") not in RECEIVING:
            raise HTTPException(status_code=400, detail=f"Booking berstatus {bk.get('status')} — tidak bisa menerima pembayaran")
        room = money(bk.get("total_amount")) - money(bk.get("paid_amount"))
        avail = money(cr.get("remaining"))
        want = money(body.amount) if getattr(body, "amount", None) else min(avail, room)
        if want <= 0 or want > avail:
            raise HTTPException(status_code=400, detail=f"Nominal harus 1–{_rp(avail)} (sisa kredit)")
        if want > room:
            raise HTTPException(status_code=400, detail=f"Melebihi sisa tagihan booking tujuan ({_rp(max(room, 0))})")
        entry = {"id": new_id("ccr"), "kind": "apply", "state": "planned", "credit_id": credit_id,
                 "customer_id": cr.get("customer_id"), "amount": -want, "booking_id": bk["id"],
                 "booking_code": bk.get("code"), "paid_at": cr.get("paid_at"), "idempotency_key": f"apply:{key}",
                 "recorded_by": (user or {}).get("id"), "created_at": now_iso()}
        try:
            await db.customer_credits.insert_one(dict(entry))
        except DuplicateKeyError:
            raise HTTPException(status_code=409, detail="Pemakaian kredit dengan kunci ini sedang diproses — muat ulang") from None
        out = await _finish_apply(db, cr, entry, user)
        await record(db, actor=user, action="apply", entity_type="customer_credit", entity_id=credit_id, after=out,
                     summary=f"Pakai kredit pelanggan {_rp(want)} untuk booking {bk.get('code')}")
        return safe_doc(out)


async def _finish_apply(db, cr: dict, entry: dict, user) -> dict:
    if entry.get("state") in ("applied", "failed"):
        return entry
    amt = -money(entry.get("amount"))
    if not await db.customer_credits.find_one({"id": cr["id"], "applications": entry["id"]}, {"_id": 1}):
        res = await db.customer_credits.update_one(
            {"id": cr["id"], "remaining": {"$gte": amt}, "applications": {"$ne": entry["id"]}},
            {"$inc": {"remaining": -amt}, "$push": {"applications": entry["id"]}})
        if not res.modified_count:
            await db.customer_credits.update_one({"id": entry["id"], "state": "planned"},
                                                 {"$set": {"state": "failed", "error": "Sisa kredit tidak cukup"}})
            raise HTTPException(status_code=409, detail="Sisa kredit sudah berubah — muat ulang")
    bk = await db.bookings.find_one({"id": entry["booking_id"]}, {"_id": 0, "status": 1}) or {}
    from services.payments_core import record_payment
    pbody = SimpleNamespace(booking_id=entry["booking_id"], amount=amt, type="dp" if bk.get("status") == "hold" else "settlement",
                            method=cr.get("method") or "transfer", note=f"Pakai kredit pelanggan (lebih bayar {cr.get('source_booking_code')})",
                            idempotency_key=None, withholding_ref=None, accept_overpay=False)
    try:
        pay = await record_payment(db, pbody, user, idempotency_key=f"credit:{entry['id']}",
                                   extra={"paid_at": cr.get("paid_at") or now_iso(), "applied_on": now_iso(),
                                          "credit_id": cr["id"],
                                          "credit_entry_id": entry["id"]})
    except HTTPException as exc:
        if exc.status_code == 409:  # sedang diproses (kunci) — biarkan planned, diulang nanti
            raise
        # Booking tujuan tak lagi muat (keburu lunas/batal) → kembalikan sisa kredit (penanda dilepas).
        await db.customer_credits.update_one({"id": cr["id"], "applications": entry["id"]},
                                             {"$inc": {"remaining": amt}, "$pull": {"applications": entry["id"]}})
        await db.customer_credits.update_one({"id": entry["id"], "state": "planned"},
                                             {"$set": {"state": "failed", "error": str(exc.detail)[:300]}})
        raise
    await db.customer_credits.update_one({"id": entry["id"], "state": "planned"},
                                         {"$set": {"state": "applied", "payment_id": pay.get("id"), "applied_at": now_iso()}})
    return await db.customer_credits.find_one({"id": entry["id"]}, {"_id": 0}) or entry


async def refund_credit(db, credit_id: str, body, user) -> dict:
    """Kembalikan kredit (kas keluar pada tanggal ini). Entri `refund` (planned) dulu → CAS `remaining`
    ber-penanda → applied. Diulang dengan kunci sama = idempoten."""
    from services.refs import PAYMENT_METHODS, must_be_choice
    method = must_be_choice(getattr(body, "method", None), PAYMENT_METHODS, field_label="Metode pengembalian",
                            default="transfer")
    key = (getattr(body, "idempotency_key", None) or "").strip() or new_id("crf")
    async with named_lock(db, f"customer-credit:{credit_id}", "Kredit pelanggan sedang diproses — coba lagi sebentar"):
        cr = await _credit_or_404(db, credit_id)
        prior = await db.customer_credits.find_one({"idempotency_key": f"refund:{key}"}, {"_id": 0})
        if prior:
            if prior.get("credit_id") != credit_id:
                raise HTTPException(status_code=409, detail="Kunci idempoten sudah dipakai untuk transaksi lain")
            return safe_doc(await _finish_refund(db, cr, prior))
        avail = money(cr.get("remaining"))
        amt = money(body.amount) if getattr(body, "amount", None) else avail
        if amt <= 0 or amt > avail:
            raise HTTPException(status_code=400, detail=f"Nominal pengembalian harus 1–{_rp(avail)} (sisa kredit)")
        ts = now_iso()
        entry = {"id": new_id("ccr"), "kind": "refund", "state": "planned", "credit_id": credit_id,
                 "customer_id": cr.get("customer_id"), "amount": -amt, "method": method,
                 "note": (getattr(body, "note", "") or "")[:300], "paid_at": ts, "idempotency_key": f"refund:{key}",
                 "recorded_by": (user or {}).get("id"), "created_at": ts}
        await db.customer_credits.insert_one(dict(entry))
        out = await _finish_refund(db, cr, entry)
        await record(db, actor=user, action="refund", entity_type="customer_credit", entity_id=credit_id, after=out,
                     summary=f"Kembalikan kredit pelanggan {cr.get('customer_name') or ''} {_rp(amt)} ({method})")
        return safe_doc(out)


async def _finish_refund(db, cr: dict, entry: dict) -> dict:
    if entry.get("state") in ("applied", "failed"):
        return entry
    amt = -money(entry.get("amount"))
    if not await db.customer_credits.find_one({"id": cr["id"], "refunds": entry["id"]}, {"_id": 1}):
        res = await db.customer_credits.update_one(
            {"id": cr["id"], "remaining": {"$gte": amt}, "refunds": {"$ne": entry["id"]}},
            {"$inc": {"remaining": -amt, "refunded": amt}, "$push": {"refunds": entry["id"]}})
        if not res.modified_count:
            await db.customer_credits.update_one({"id": entry["id"], "state": "planned"},
                                                 {"$set": {"state": "failed", "error": "Sisa kredit tidak cukup"}})
            raise HTTPException(status_code=409, detail="Sisa kredit sudah berubah — muat ulang")
    await db.customer_credits.update_one({"id": entry["id"], "state": "planned"},
                                         {"$set": {"state": "applied", "applied_at": now_iso()}})
    return await db.customer_credits.find_one({"id": entry["id"]}, {"_id": 0}) or entry


async def list_credits(db, *, customer_id: str = None, open_only: bool = False, limit: int = 300) -> list:
    q = {"kind": "overpay"}
    if customer_id:
        q["customer_id"] = customer_id
    if open_only:
        q["remaining"] = {"$gt": 0}
    rows = await db.customer_credits.find(q, {"_id": 0}).sort("created_at", -1).to_list(limit)
    if rows:
        children = await db.customer_credits.find({"credit_id": {"$in": [r["id"] for r in rows]}},
                                                  {"_id": 0}).sort("created_at", 1).to_list(None)
        by = {}
        for c in children:
            by.setdefault(c["credit_id"], []).append(c)
        for r in rows:
            r["entries"] = by.get(r["id"], [])
    return safe_doc(rows)


async def customer_balance(db, customer_id: str) -> int:
    rows = await db.customer_credits.aggregate([
        {"$match": {"kind": "overpay", "customer_id": customer_id}},
        {"$group": {"_id": None, "t": {"$sum": {"$ifNull": ["$remaining", 0]}}}}]).to_list(1)
    return money(rows[0]["t"]) if rows else 0


async def sweep(db) -> dict:
    """(1) pembayaran ber-`credit_amount` yang kreditnya belum tercatat (crash) → dicatat; (2) entri apply/refund
    `planned` macet → dilanjutkan."""
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=GRACE_SECONDS)).isoformat()
    posted = resumed = 0
    async for p in db.payments.find({"credit_amount": {"$gt": 0}, "apply_state": "applied"}, {"_id": 0}):
        if not await db.customer_credits.find_one({"idempotency_key": f"overpay:{p['id']}"}, {"_id": 1}):
            bk = await db.bookings.find_one({"id": p["booking_id"]}, {"_id": 0}) or {"id": p["booking_id"]}
            await post_overpay_credit(db, p, bk, {"id": p.get("recorded_by") or "system", "name": "Penyapu"})
            posted += 1
    async for e in db.customer_credits.find({"kind": {"$in": ["apply", "refund"]}, "state": "planned",
                                             "created_at": {"$lt": cutoff}}, {"_id": 0}):
        try:
            async with named_lock(db, f"customer-credit:{e['credit_id']}", "sibuk"):
                cr = await _credit_or_404(db, e["credit_id"])
                cur = await db.customer_credits.find_one({"id": e["id"]}, {"_id": 0})
                actor = {"id": e.get("recorded_by") or "system", "name": "Penyapu kredit"}
                if cur and cur.get("kind") == "apply":
                    await _finish_apply(db, cr, cur, actor)
                elif cur:
                    await _finish_refund(db, cr, cur)
            resumed += 1
        except HTTPException:
            continue
    return {"credits_posted": posted, "credit_entries_resumed": resumed}


async def ensure_indexes(db) -> None:
    """Indeks domain keuangan putaran 2 (dipanggil SEKALI dari blok indeks server.py). Tiap indeks berdiri
    sendiri: satu gagal (data lama ganda) tidak melewatkan sisanya — kegagalan dicatat ERROR."""
    import logging
    log = logging.getLogger("travel_fleet")
    specs = [
        # L-18: kredit pelanggan (lebih bayar booking tunggal)
        (db.customer_credits, "id", {"unique": True}),
        (db.customer_credits, "idempotency_key", {"unique": True,
                                                  "partialFilterExpression": {"idempotency_key": {"$type": "string"}}}),
        (db.customer_credits, [("customer_id", 1), ("kind", 1)], {}),
        (db.customer_credits, "credit_id", {"partialFilterExpression": {"credit_id": {"$type": "string"}}}),
        (db.customer_credits, [("kind", 1), ("state", 1), ("created_at", 1)], {}),
        # L-72: penyapu pembayaran `pending` & kredit lebih bayar yang belum tercatat
        (db.payments, [("apply_state", 1), ("created_at", 1)],
         {"name": "payments_pending_apply", "partialFilterExpression": {"apply_state": "pending"}}),
        (db.payments, "credit_amount", {"name": "payments_overpay_credit",
                                        "partialFilterExpression": {"credit_amount": {"$gt": 0}}}),
        # L-32: buku alokasi invoice append-only — (invoice, urutan) unik
        (db.invoice_allocations, [("invoice_id", 1), ("seq", 1)], {"unique": True, "name": "uniq_invoice_alloc_seq"}),
        (db.invoice_allocations, "payment_id", {"partialFilterExpression": {"payment_id": {"$type": "string"}}}),
        # L-27: satu pembalik per entri fee, satu entri pindah per entri asal
        (db.driver_fee_entries, "reverses", {"unique": True, "name": "uniq_fee_reversal",
                                             "partialFilterExpression": {"reverses": {"$type": "string"}}}),
        (db.driver_fee_entries, "transfer_of", {"unique": True, "name": "uniq_fee_transfer",
                                                "partialFilterExpression": {"transfer_of": {"$type": "string"}}}),
        (db.driver_fee_entries, "trip_ref", {"partialFilterExpression": {"trip_ref": {"$type": "string"}}}),
        # L-12: silang reservasi unit mitra (find_conflicts membaca sub-charter aktif per armada)
        (db.subcharters, [("vehicle_id", 1), ("status", 1)], {}),
    ]
    for coll, keys, opts in specs:
        try:
            await coll.create_index(keys, **opts)
        except Exception as exc:  # noqa: BLE001
            log.error("INDEKS GAGAL dibuat (%s %s): %s", coll.name, keys, exc)
