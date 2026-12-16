"""services/payments_core.py — SATU jalur pencatatan pembayaran masuk (dipakai POST /payments,
verifikasi bukti transfer, dan pembayaran GRUP multi-unit).

Dipindah dari routers/payments.py agar pembayaran grup (services/booking_groups.py) memakai guard atomik
yang sama (RC-01 `$inc` ber-$expr, idempotensi, sinkron invoice) TANPA efek per unit yang harus terjadi
sekali per grup: WA `payment.recorded` (notify=False) & promosi DP per unit (promote=False → gerbang DP
grup). Perilaku POST /payments tidak berubah.
"""
from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from core_utils import money, new_id, now_iso, safe_doc
from services.audit import record
from services.events import emit
from services.finance import derive_payment_status, sum_payments
from services.refs import PAYMENT_METHODS, PAYMENT_TYPES, must_be_choice


async def record_payment(db, body, user, *, idempotency_key: str = None, notify: bool = True,
                         promote: bool = True, extra: dict = None):
    """Catat satu pembayaran booking. `body` = PaymentCreate-like (booking_id, amount, type, method,
    note, idempotency_key). `extra` = field tambahan di dokumen payment (group_id, group_payment_id,
    line_no). Mengembalikan dokumen payment (replay idempoten mengembalikan yang lama)."""
    booking = await db.bookings.find_one({"id": body.booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=400, detail="Booking tidak ditemukan")
    amount = money(body.amount)  # RC-11: rupiah integer (bebas drift float)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Nominal pembayaran harus lebih dari 0")
    # Validasi SEMUA input SEBELUM paid_amount dinaikkan (B-01: dulu jenis/metode tak sah ditolak 400
    # SETELAH $inc → booking tercatat terbayar tanpa catatan pembayaran, hilang dari piutang).
    # INV-REF-01: jenis & metode pembayaran menggerakkan DP-gate, laporan kas, dan rekonsiliasi.
    ptype = must_be_choice(body.type, PAYMENT_TYPES, field_label="Jenis pembayaran", default="settlement")
    pmethod = must_be_choice(body.method, PAYMENT_METHODS, field_label="Metode pembayaran", default="transfer")
    if ptype == "refund":
        # A2-03: "refund" lewat endpoint ini dulu MENAMBAH terbayar & pendapatan. Pengembalian dana
        # dicatat lewat pembatalan booking (payment negatif idempoten, services.booking_cancel).
        raise HTTPException(status_code=400, detail="Pengembalian dana dicatat lewat Batalkan booking, bukan sebagai pembayaran masuk")
    # RC-05: booking batal hanya menerima pelunasan SISA DENDA pembatalan (E-08/B-12: dulu denda yang
    # kurang ditagihkan ke pelanggan lewat invoice denda tetapi pembayarannya tak bisa dicatat).
    fee_remaining = None
    if booking.get("status") == "cancelled":
        from services.documents import OPEN_STATUS, invoice_paid_portion
        fee_inv = await db.invoices.find_one({"booking_id": body.booking_id, "type": "cancellation_fee",
                                              "status": {"$in": list(OPEN_STATUS)}}, {"_id": 0})
        if ptype != "penalty" or not fee_inv:
            raise HTTPException(status_code=400, detail="Booking dibatalkan — hanya sisa denda pembatalan yang bisa dibayar")
        fee_remaining = money(fee_inv.get("amount") or 0) - invoice_paid_portion(fee_inv, booking.get("paid_amount") or 0)
        if amount > fee_remaining:
            raise HTTPException(status_code=400, detail=f"Melebihi sisa denda (sisa Rp {max(fee_remaining, 0):,})".replace(",", "."))
    # IDEMPOTENCY (anti double-submit / retry jaringan / klik-ganda): bila client mengirim
    # idempotency_key & pembayaran dgn key itu SUDAH ada → replay (kembalikan yg lama, TANPA
    # menambah paid_amount / membuat catatan ganda). Tanpa ini, retry menggandakan pembayaran.
    # R4-05: header `Idempotency-Key` (draf IETF) diterima; kunci yang sama utk booking/nominal BERBEDA
    # = konflik (dulu dibalas 200 dgn pembayaran booking lain → pembayaran baru hilang diam-diam).
    idem = (getattr(body, "idempotency_key", None) or (idempotency_key if isinstance(idempotency_key, str) else "") or "").strip() or None
    if idem:
        prior = await db.payments.find_one({"idempotency_key": idem}, {"_id": 0})
        if prior:
            if prior.get("booking_id") != body.booking_id or money(prior.get("amount")) != amount:
                raise HTTPException(status_code=409, detail="Kunci idempoten sudah dipakai untuk pembayaran lain")
            return safe_doc(prior)
    # RC-01: cek-sisa + tambah paid_amount jadi SATU operasi ATOMIK (anti-TOCTOU/race).
    # find_one_and_update dgn guard $expr: paid_amount + amount <= total_amount (+toleransi).
    # MongoDB menjamin atomicity level-dokumen → request paralel di-serialize, tak bisa overpay.
    # AFTER: kembalikan dokumen SETELAH $inc agar paid_amount hasil reservasi terbaca.
    guard = {
        "id": body.booking_id,
        "status": {"$ne": "cancelled"},
        "$expr": {"$lte": [
            {"$add": [{"$ifNull": ["$paid_amount", 0]}, amount]},
            {"$add": [{"$ifNull": ["$total_amount", 0]}, 0.01]},
        ]},
    }
    if fee_remaining is not None:  # booking batal: CAS pada terbayar yang dibaca (sisa denda dihitung darinya)
        guard = {"id": body.booking_id, "status": "cancelled", "paid_amount": booking.get("paid_amount")}
    guarded = await db.bookings.find_one_and_update(
        guard, {"$inc": {"paid_amount": amount}}, return_document=ReturnDocument.AFTER)
    if not guarded:
        # Guard gagal → melebihi sisa (atau status berubah di tengah balapan).
        paid_now = await sum_payments(db, body.booking_id)
        remaining = max(money(booking.get("total_amount", 0)) - int(round(paid_now)), 0)
        raise HTTPException(
            status_code=400,
            detail=f"Pembayaran melebihi sisa tagihan (sisa Rp {remaining:,})".replace(",", "."),
        )
    doc = {
        "id": new_id("pay"), "booking_id": body.booking_id, "amount": amount,
        "type": ptype, "method": pmethod, "cash_effect": "in",  # H-04/R5 §3.3: laporan kas cukup baca satu field
        "note": body.note or "", "recorded_by": user.get("id"), "paid_at": now_iso(),
        "idempotency_key": idem, **(extra or {}),
    }
    try:
        await db.payments.insert_one(doc)
    except DuplicateKeyError:
        # Replay KONKUREN: dua retry identik lolos pre-check bersamaan; salah satu kalah di
        # unique-index. Batalkan $inc yang barusan kita lakukan agar paid_amount tidak dobel,
        # lalu kembalikan pembayaran pemenang (idempotent).
        await db.bookings.update_one({"id": body.booking_id}, {"$inc": {"paid_amount": -amount}})
        cur = await db.bookings.find_one({"id": body.booking_id}, {"_id": 0, "paid_amount": 1, "total_amount": 1}) or {}
        await db.bookings.update_one(
            {"id": body.booking_id},
            {"$set": {"payment_status": derive_payment_status(
                money(cur.get("paid_amount", 0)), money(cur.get("total_amount", 0)))}})
        winner = await db.payments.find_one({"idempotency_key": idem}, {"_id": 0})
        return safe_doc(winner or doc)
    # RC-01 (perbaikan race): paid_amount adalah SSOT ATOMIK hasil $inc. JANGAN di-overwrite
    # dgn recompute Σpayments di jalur ini — di tengah balapan Σpayments bisa lagging (insert
    # belum semua landing) sehingga mereset reservasi & membuka celah overpay. Cukup turunkan
    # payment_status dari nilai `after`. (Jalur lain spt trip-complete tetap boleh recompute.)
    new_paid = money(guarded.get("paid_amount", 0))
    total = money(guarded.get("total_amount", 0))
    ps = derive_payment_status(new_paid, total)
    await db.bookings.update_one({"id": body.booking_id}, {"$set": {"payment_status": ps}})
    # Invoice DP/pelunasan booking ini ikut berubah status (partial/paid) — satu sumber angka.
    from services.documents import sync_invoice_status
    await sync_invoice_status(db, body.booking_id)
    await record(db, actor=user, action="create", entity_type="payment", entity_id=doc["id"],
                 after=doc,
                 summary=f"Catat pembayaran Rp {int(doc['amount']):,} untuk booking {booking.get('code') or body.booking_id}".replace(",", "."))
    if notify:  # pembayaran grup → SATU WA per grup (services.booking_groups)
        cust = await db.customers.find_one({"id": booking.get("customer_id")}, {"_id": 0, "phone": 1}) or {}
        await emit(db, "payment.recorded", {
            "payment_id": doc["id"], "booking_id": body.booking_id, "code": booking.get("code"),
            "customer_name": booking.get("customer_name"), "phone": cust.get("phone"),
            "amount": float(doc["amount"]), "type": doc["type"],
            # label manusiawi utk WA (dulu "(settlement)"/"(dp)" mentah) + sisa tagihan
            "type_label": {"dp": "DP", "settlement": "pelunasan", "penalty": "denda",
                           "refund": "pengembalian"}.get(doc["type"], doc["type"]),
            "outstanding": float(max(total - new_paid, 0)) if fee_remaining is None else float(fee_remaining - amount),
            "outstanding_note": (("Denda pembatalan sudah lunas." if fee_remaining - amount <= 0 else
                                  f"Sisa denda Rp {fee_remaining - amount:,}.".replace(",", "."))
                                 if fee_remaining is not None else
                                 "Pembayaran Anda sudah lunas." if new_paid >= total > 0 else
                                 f"Sisa tagihan Rp {max(total - new_paid, 0):,}.".replace(",", ".")),
        }, source="payments", ref_type="booking", ref_id=body.booking_id,
            dedupe_key=f"payment.recorded:{doc['id']}")
    # E18: DP-gate — bila booking 'hold' & DP tercukupi → promote ke 'confirmed' (idempotent via
    # filter status:'hold') + emit booking.confirmed (WA konfirmasi + instruksi pelunasan).
    if promote and guarded.get("status") == "hold":
        dp_amount = money(guarded.get("dp_amount") or 0)
        if dp_amount <= 0:
            # E-35: DP 0% sah (pengaturan) — dulu `or 30` membaca 0% sebagai 30%.
            pct = guarded.get("dp_percent")
            dp_amount = money(total * float(30 if pct is None else pct) / 100.0)
        if new_paid >= dp_amount:
            promoted = await db.bookings.find_one_and_update(
                {"id": body.booking_id, "status": "hold"},
                {"$set": {"status": "confirmed", "dp_met_at": now_iso()}},
                return_document=ReturnDocument.AFTER,
            )
            if promoted:
                await record(db, actor=user, action="update", entity_type="booking",
                             entity_id=body.booking_id,
                             summary=f"DP tercukupi → booking {promoted.get('code')} dikonfirmasi (hold→confirmed)")
                from services import booking_flow as bf
                await bf.emit_booking_confirmed(db, promoted, source="payments")
    return safe_doc(doc)


GROUP_RECEIVING = ("hold", "confirmed", "ongoing", "completed")


async def post_group_line(db, *, booking_id: str, amount: int, ptype: str, method: str, cash_effect: str,
                          key: str, note: str, user, extra: dict = None) -> dict:
    """SATU baris alokasi pembayaran GRUP (penerimaan, realokasi ±, refund −) — dipanggil hanya oleh
    services.booking_groups / services.group_ops DI BAWAH `active_op` grup (anak grup tidak bisa dibayar,
    dibatalkan, atau dijadwal ulang lewat jalur per unit).

    Urutan crash-safe (R5-01/H-02): baris `payments` ber-kunci unik DITULIS DULU, lalu `paid_amount`
    digerakkan `$inc` SEKALI dengan penanda `group_lines` di booking. Diulang setelah crash di titik mana pun
    → tidak ada baris ganda dan tidak ada `$inc` ganda (jalur lama: `$inc` dulu lalu insert → crash di
    antaranya membuat terbayar naik tanpa catatan, dan ulang menaikkan lagi)."""
    amount = int(amount)
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=400, detail="Booking tidak ditemukan")
    prior = await db.payments.find_one({"idempotency_key": key}, {"_id": 0})
    if prior:
        if prior.get("booking_id") != booking_id or money(prior.get("amount")) != amount:
            raise HTTPException(status_code=409, detail="Kunci idempoten sudah dipakai untuk pembayaran lain")
        doc = prior
        if not prior.get("group_line"):  # baris lama (record_payment: $inc sudah terjadi) → jangan $inc lagi
            return safe_doc(prior)
    else:
        paid, total = money(booking.get("paid_amount")), money(booking.get("total_amount"))
        if amount > 0:
            if booking.get("status") not in GROUP_RECEIVING:
                raise HTTPException(status_code=400, detail=(
                    f"Unit {booking.get('code')} berstatus {booking.get('status')} — tidak bisa menerima alokasi"))
            if paid + amount > total:
                raise HTTPException(status_code=400, detail=(
                    f"Alokasi melebihi sisa tagihan unit {booking.get('code')} (sisa Rp {max(total - paid, 0):,})"
                ).replace(",", "."))
        elif paid + amount < 0:
            raise HTTPException(status_code=400, detail=f"Terbayar unit {booking.get('code')} tidak cukup untuk dipindah/dikembalikan")
        doc = {"id": new_id("pay"), "booking_id": booking_id, "amount": amount, "type": ptype, "method": method,
               "cash_effect": cash_effect, "note": (note or "")[:400], "recorded_by": (user or {}).get("id"),
               "paid_at": now_iso(), "idempotency_key": key, "group_line": True, **(extra or {})}
        try:
            await db.payments.insert_one(dict(doc))
        except DuplicateKeyError:
            doc = await db.payments.find_one({"idempotency_key": key}, {"_id": 0}) or doc
    moved = await db.bookings.find_one_and_update(
        {"id": booking_id, "group_lines": {"$ne": key}},
        {"$inc": {"paid_amount": amount}, "$push": {"group_lines": key}}, return_document=ReturnDocument.AFTER)
    if moved:
        await db.bookings.update_one({"id": booking_id, "paid_amount": moved.get("paid_amount")}, {"$set": {
            "payment_status": derive_payment_status(money(moved.get("paid_amount")), money(moved.get("total_amount")))}})
        from services.documents import sync_invoice_status
        await sync_invoice_status(db, booking_id)
        await record(db, actor=user or {}, action="create", entity_type="payment", entity_id=doc["id"], after=doc,
                     summary=(f"Baris grup {ptype} Rp {amount:,} booking {booking.get('code')}").replace(",", "."))
    return safe_doc(doc)
