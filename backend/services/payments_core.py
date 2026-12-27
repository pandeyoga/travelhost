"""services/payments_core.py — SATU jalur pencatatan pembayaran masuk (dipakai POST /payments,
verifikasi bukti transfer, dan pembayaran GRUP multi-unit).

Dipindah dari routers/payments.py agar pembayaran grup (services/booking_groups.py) memakai guard atomik
yang sama (RC-01 `$inc` ber-$expr, idempotensi, sinkron invoice) TANPA efek per unit yang harus terjadi
sekali per grup: WA `payment.recorded` (notify=False) & promosi DP per unit (promote=False → gerbang DP
grup). Perilaku POST /payments tidak berubah.

L-72 (crash-safe TANPA transaksi, pola `post_group_line`): baris `payments` ditulis DULU (`apply_state=pending`,
kunci idempoten unik), lalu `paid_amount` di-`$inc` SEKALI ber-guard dengan penanda `bookings.applied_payments`;
guard gagal → baris dikompensasi (dihapus — tak pernah berlaku). Replay (kunci sama) / penyapu `sweep_pending`
menyelesaikan langkah yang terputus. Baris lama tanpa `apply_state` = sudah berlaku.
"""
from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from core_utils import money, new_id, now_iso, safe_doc
from services.audit import record
from services.availability import named_lock
from services.events import emit
from services.finance import derive_payment_status, refresh_payment_status, sum_payments
from services.refs import PAYMENT_METHODS, PAYMENT_TYPES, must_be_choice

# Jenis pembayaran yang BUKAN kas masuk (L-23): potongan PPh 23 oleh pelanggan badan menutup piutang
# tetapi uangnya disetor pelanggan ke negara (bukti potong). Tidak dihitung kas masuk/kwitansi.
NON_CASH_TYPES = ("pph23",)


async def record_payment(db, body, user, *, idempotency_key: str = None, notify: bool = True,
                         promote: bool = True, extra: dict = None):
    """Catat satu pembayaran booking. `body` = PaymentCreate-like (booking_id, amount, type, method,
    note, idempotency_key[, withholding_ref]). `extra` = field tambahan di dokumen payment (group_id,
    group_payment_id, line_no). Mengembalikan dokumen payment (replay idempoten mengembalikan yang lama).

    L-11/R4-05: permintaan berkunci diserialkan per kunci (`named_lock`) — retry yang datang saat
    permintaan pertama masih diproses menunggu lalu menerima replay (dulu keduanya menaikkan terbayar
    lalu salah satunya dikompensasi)."""
    idem = (getattr(body, "idempotency_key", None) or (idempotency_key if isinstance(idempotency_key, str) else "") or "").strip() or None
    if not idem:
        from services.finance_controls import get_controls
        if (await get_controls(db))["require_idempotency_key"]:
            raise HTTPException(status_code=428, detail="Header Idempotency-Key wajib untuk mencatat pembayaran")
        return await _record(db, body, user, None, notify=notify, promote=promote, extra=extra)
    async with named_lock(db, f"payment-idem:{idem}", "Pembayaran dengan kunci ini sedang diproses — coba lagi sebentar"):
        return await _record(db, body, user, idem, notify=notify, promote=promote, extra=extra)


async def _record(db, body, user, idem, *, notify: bool, promote: bool, extra: dict):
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
    if ptype in NON_CASH_TYPES:
        pmethod = "other"  # potongan pajak: bukan transfer/tunai
    # IDEMPOTENCY (anti double-submit / retry jaringan / klik-ganda): pembayaran dgn kunci itu SUDAH ada →
    # replay (kembalikan yg lama, TANPA menambah paid_amount). Dicek SEBELUM validasi keadaan booking agar
    # retry pembayaran yang sudah melunasi tetap dibalas replay (bukan 400 "melebihi sisa").
    # R4-05: kunci yang sama utk booking BERBEDA = 409 (konflik sumber daya); utk booking sama dengan
    # isi berbeda (nominal/jenis/metode) = 422 (sidik permintaan beda — draf IETF Idempotency-Key).
    if idem:
        prior = await db.payments.find_one({"idempotency_key": idem}, {"_id": 0})
        if prior:
            return await _replay(db, prior, body.booking_id, amount, ptype, pmethod, user,
                                 notify=notify, promote=promote)
    # KU-03: tanggal transfer sebenarnya. Titipan/kredit & pembayaran grup membawa tanggal kasnya sendiri lewat `extra`.
    paid_at = (extra or {}).get("paid_at")
    if not paid_at:
        from services.finance_controls import transaction_date
        paid_at = await transaction_date(db, getattr(body, "paid_at", None), "Tanggal transfer")
    # L-05/E-07: `penalty` hanya utk SISA DENDA booking yang sudah dibatalkan. Dulu denda "positif" ke
    # booking aktif menaikkan terbayar & bisa mempromosikan hold → confirmed tanpa DP. Biaya tambahan
    # booking aktif dicatat lewat Penyesuaian tagihan (POST /finance/bookings/{id}/adjustments).
    if ptype == "penalty" and booking.get("status") != "cancelled":
        raise HTTPException(status_code=400, detail=(
            "Denda hanya untuk sisa denda pembatalan — biaya tambahan booking aktif dicatat lewat Penyesuaian tagihan"))
    withholding_ref = (getattr(body, "withholding_ref", None) or "").strip()
    if ptype == "pph23" and not withholding_ref:
        raise HTTPException(status_code=400, detail="Nomor bukti potong PPh 23 wajib diisi")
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
    # L-18 (sisa): LEBIH BAYAR booking tunggal → kelebihan menjadi KREDIT pelanggan (services.customer_credits)
    # bila dikonfirmasi eksplisit (`accept_overpay`); tanpa konfirmasi tetap 400 (cegah salah ketik nominal).
    received, credit = amount, 0
    if (getattr(body, "accept_overpay", False) and fee_remaining is None and ptype not in NON_CASH_TYPES):
        room = money(booking.get("total_amount")) - money(booking.get("paid_amount"))
        if amount > room:
            if room <= 0:
                raise HTTPException(status_code=400, detail="Booking sudah lunas — tidak ada tagihan yang bisa dibayar")
            if not booking.get("customer_id"):
                raise HTTPException(status_code=400, detail="Booking tanpa data pelanggan — kelebihan bayar tidak bisa dicatat sebagai kredit")
            amount, credit = room, amount - room
    doc = {
        "id": new_id("pay"), "booking_id": body.booking_id, "amount": amount,
        "type": ptype, "method": pmethod, "cash_effect": "in",  # H-04/R5 §3.3: laporan kas cukup baca satu field
        "note": body.note or "", "recorded_by": user.get("id"), "paid_at": paid_at, "created_at": now_iso(),
        "idempotency_key": idem, **(extra or {}),
        # L-72: baris DITULIS DULU sebagai `pending`, baru `paid_amount` digerakkan sekali (penanda
        # `bookings.applied_payments`). Crash di titik mana pun → replay/penyapu menyelesaikan atau
        # mengkompensasi (hapus baris yang tak pernah berlaku) — tidak ada terbayar tanpa catatan.
        "apply_state": "pending",
    }
    if credit:
        doc.update({"received_amount": received, "credit_amount": credit})
    if ptype in NON_CASH_TYPES:  # L-23: menutup piutang, BUKAN kas masuk (bukti potong = dokumennya)
        doc.update({"cash_effect": "none", "withholding_ref": withholding_ref[:80]})  # enum in|out|none (R5 §3.3)
    if fee_remaining is None and money(booking.get("paid_amount")) + amount > money(booking.get("total_amount")):
        raise _over_limit(booking, money(booking.get("paid_amount")))  # cek cepat tanpa menulis baris
    try:
        await db.payments.insert_one(dict(doc))
    except DuplicateKeyError:
        # Replay KONKUREN tanpa kunci bernama (mis. dua proses): pemenang yang menyelesaikan.
        winner = await db.payments.find_one({"idempotency_key": idem}, {"_id": 0})
        if not winner:
            raise
        return await _replay(db, winner, body.booking_id, received, ptype, pmethod, user, notify=notify, promote=promote)
    guarded = await _apply_inc(db, doc, cas_paid=booking.get("paid_amount") if fee_remaining is not None else None)
    if not guarded:
        await _compensate(db, doc)
        raise _over_limit(booking, money(await sum_payments(db, body.booking_id)))
    await _finish(db, doc, booking, guarded, user, notify=notify, promote=promote, fee_remaining=fee_remaining)
    return safe_doc({**doc, "apply_state": "applied"})


def _over_limit(booking: dict, paid_now: int) -> HTTPException:
    remaining = max(money(booking.get("total_amount", 0)) - paid_now, 0)
    return HTTPException(status_code=400, detail=f"Pembayaran melebihi sisa tagihan (sisa Rp {remaining:,})".replace(",", "."))


async def _apply_inc(db, doc: dict, *, cas_paid=None):
    """L-72: `$inc paid_amount` SEKALI per baris (penanda `applied_payments`). RC-01: cek-sisa + tambah
    jadi SATU operasi atomik ber-guard $expr (paralel di-serialize dokumen, tak bisa overpay).
    Booking batal (sisa denda): CAS pada terbayar yang dibaca. Return booking SESUDAH, atau None bila guard
    gagal. Penanda sudah ada (crash setelah `$inc`) → booking saat ini (tidak di-`$inc` lagi)."""
    bid, pid, amount = doc["booking_id"], doc["id"], money(doc.get("amount"))
    if cas_paid is not None:
        guard = {"id": bid, "status": "cancelled", "paid_amount": cas_paid, "applied_payments": {"$ne": pid}}
    else:
        guard = {"id": bid, "status": {"$ne": "cancelled"}, "applied_payments": {"$ne": pid}, "$expr": {"$lte": [
            {"$add": [{"$ifNull": ["$paid_amount", 0]}, amount]}, {"$add": [{"$ifNull": ["$total_amount", 0]}, 0.01]}]}}
    moved = await db.bookings.find_one_and_update(
        guard, {"$inc": {"paid_amount": amount}, "$push": {"applied_payments": pid}}, return_document=ReturnDocument.AFTER)
    if moved:
        return moved
    return await db.bookings.find_one({"id": bid, "applied_payments": pid}, {"_id": 0})


async def _compensate(db, doc: dict) -> None:
    """Guard gagal: baris `pending` yang tidak pernah menggerakkan terbayar dihapus (bukan dokumen sah —
    belum berkwitansi/berlaku). Hanya bila penanda TIDAK ada di booking."""
    if await db.bookings.find_one({"id": doc["booking_id"], "applied_payments": doc["id"]}, {"_id": 1}):
        return
    await db.payments.delete_one({"id": doc["id"], "apply_state": "pending"})


async def _finish(db, doc: dict, booking: dict, guarded: dict, user, *, notify: bool, promote: bool,
                  fee_remaining=None) -> None:
    """Langkah sesudah `$inc` (semuanya idempoten; dijalankan ulang oleh replay/penyapu)."""
    await db.payments.update_one({"id": doc["id"], "apply_state": "pending"}, {"$set": {"apply_state": "applied"}})
    # RC-01 (perbaikan race): paid_amount adalah SSOT ATOMIK hasil $inc. JANGAN di-overwrite
    # dgn recompute Σpayments di jalur ini. Cukup turunkan payment_status dari nilai `after` (CAS).
    new_paid = money(guarded.get("paid_amount", 0))
    total = money(guarded.get("total_amount", 0))
    await db.bookings.update_one({"id": doc["booking_id"], "paid_amount": guarded.get("paid_amount")},
                                 {"$set": {"payment_status": derive_payment_status(new_paid, total)}})
    # Invoice DP/pelunasan booking ini ikut berubah status (partial/paid) — satu sumber angka.
    from services.documents import sync_invoice_status
    await sync_invoice_status(db, doc["booking_id"], payment_id=doc["id"])
    if money(doc.get("credit_amount")) > 0:
        from services.customer_credits import post_overpay_credit
        await post_overpay_credit(db, doc, booking, user)
    if not await db.audit_logs.find_one({"entity_type": "payment", "entity_id": doc["id"]}, {"_id": 1}):
        await record(db, actor=user, action="create", entity_type="payment", entity_id=doc["id"],
                     after={**doc, "apply_state": "applied"},
                     summary=f"Catat pembayaran Rp {int(doc['amount']):,} untuk booking {booking.get('code') or doc['booking_id']}".replace(",", ".")
                     + (f" (+ kredit pelanggan Rp {money(doc['credit_amount']):,})".replace(",", ".") if doc.get("credit_amount") else ""))
    amount = money(doc.get("amount"))
    if notify:  # pembayaran grup → SATU WA per grup (services.booking_groups); dedupe per pembayaran
        cust = await db.customers.find_one({"id": booking.get("customer_id")}, {"_id": 0, "phone": 1}) or {}
        credit_note = (f" Kelebihan Rp {money(doc['credit_amount']):,} kami catat sebagai kredit/titipan Anda.".replace(",", ".")
                       if doc.get("credit_amount") else "")
        await emit(db, "payment.recorded", {
            "payment_id": doc["id"], "booking_id": doc["booking_id"], "code": booking.get("code"),
            "customer_name": booking.get("customer_name"), "phone": cust.get("phone"),
            "amount": float(doc.get("received_amount") or amount), "type": doc["type"],
            # label manusiawi utk WA (dulu "(settlement)"/"(dp)" mentah) + sisa tagihan
            "type_label": {"dp": "DP", "settlement": "pelunasan", "penalty": "denda",
                           "refund": "pengembalian", "pph23": "potongan PPh 23"}.get(doc["type"], doc["type"]),
            "outstanding": float(max(total - new_paid, 0)) if fee_remaining is None else float(fee_remaining - amount),
            "outstanding_note": (("Denda pembatalan sudah lunas." if fee_remaining - amount <= 0 else
                                  f"Sisa denda Rp {fee_remaining - amount:,}.".replace(",", "."))
                                 if fee_remaining is not None else
                                 "Pembayaran Anda sudah lunas." if new_paid >= total > 0 else
                                 f"Sisa tagihan Rp {max(total - new_paid, 0):,}.".replace(",", ".")) + credit_note,
        }, source="payments", ref_type="booking", ref_id=doc["booking_id"],
            dedupe_key=f"payment.recorded:{doc['id']}")
    if promote:
        await promote_if_dp_met(db, doc["booking_id"], user)


async def _replay(db, prior: dict, booking_id: str, amount: int, ptype: str, pmethod: str, user, *,
                  notify: bool, promote: bool) -> dict:
    """Replay idempoten. Baris `pending` (crash di antara insert dan `$inc`/penanda) DISELESAIKAN di sini —
    `$inc` ber-guard sekali; guard gagal → kompensasi + 400. Baris lama/`applied` → lengkapi langkah sesudah
    (L-72/R4-14) tanpa menggerakkan terbayar lagi."""
    if prior.get("booking_id") != booking_id:
        raise HTTPException(status_code=409, detail="Kunci idempoten sudah dipakai untuk pembayaran lain")
    if (money(prior.get("received_amount") or prior.get("amount")) != amount or prior.get("type") != ptype
            or (prior.get("method") or "transfer") != pmethod):
        raise HTTPException(status_code=422, detail="Kunci idempoten sama tetapi isi pembayaran berbeda")
    if prior.get("apply_state") == "pending":
        return await resume_pending(db, prior, user, notify=notify, promote=promote)
    await _repair_after_replay(db, prior, user, promote=promote)
    return safe_doc(prior)


async def resume_pending(db, doc: dict, user, *, notify: bool = True, promote: bool = True) -> dict:
    """Selesaikan baris `pending` (replay atau penyapu): `$inc` ber-guard sekali → langkah sesudah; guard
    gagal (mis. booking keburu lunas/batal) → baris dihapus (tak pernah berlaku) + 400."""
    booking = await db.bookings.find_one({"id": doc["booking_id"]}, {"_id": 0})
    if not booking:
        await db.payments.delete_one({"id": doc["id"], "apply_state": "pending"})
        raise HTTPException(status_code=400, detail="Booking tidak ditemukan")
    fee_remaining = None
    if doc["id"] in (booking.get("applied_payments") or []):
        guarded = booking  # `$inc` sudah terjadi (crash sebelum baris ditandai applied)
    elif doc.get("type") == "penalty":  # sisa denda booking batal: CAS pada terbayar saat ini
        from services.documents import OPEN_STATUS, invoice_paid_portion
        fee_inv = await db.invoices.find_one({"booking_id": doc["booking_id"], "type": "cancellation_fee",
                                              "status": {"$in": list(OPEN_STATUS)}}, {"_id": 0})
        guarded = None
        if booking.get("status") == "cancelled" and fee_inv:
            fee_remaining = money(fee_inv.get("amount") or 0) - invoice_paid_portion(fee_inv, booking.get("paid_amount") or 0)
            if money(doc.get("amount")) <= fee_remaining:
                guarded = await _apply_inc(db, doc, cas_paid=booking.get("paid_amount"))
    else:
        guarded = await _apply_inc(db, doc)
    if not guarded:
        await _compensate(db, doc)
        raise _over_limit(booking, money(await sum_payments(db, doc["booking_id"])))
    await _finish(db, doc, booking, guarded, user, notify=notify, promote=promote, fee_remaining=fee_remaining)
    return safe_doc(await db.payments.find_one({"id": doc["id"]}, {"_id": 0}) or doc)


async def promote_if_dp_met(db, booking_id: str, user):
    """E18: DP-gate — booking 'hold' & DP tercukupi → 'confirmed' (idempoten via filter status:'hold')
    + emit booking.confirmed (WA konfirmasi + instruksi pelunasan). Dipanggil jalur catat bayar DAN replay
    idempoten (R4-14/L-72: dulu crash setelah insert → retry hanya mengembalikan pembayaran lama, booking
    tetap 'hold' selamanya)."""
    b = await db.bookings.find_one({"id": booking_id}, {"_id": 0, "status": 1, "paid_amount": 1,
                                                        "total_amount": 1, "dp_amount": 1, "dp_percent": 1})
    if not b or b.get("status") != "hold":
        return None
    total, paid = money(b.get("total_amount", 0)), money(b.get("paid_amount", 0))
    dp_amount = money(b.get("dp_amount") or 0)
    if dp_amount <= 0:
        # E-35: DP 0% sah (pengaturan) — dulu `or 30` membaca 0% sebagai 30%.
        pct = b.get("dp_percent")
        dp_amount = money(total * float(30 if pct is None else pct) / 100.0)
    if paid < dp_amount:
        return None
    promoted = await db.bookings.find_one_and_update(
        {"id": booking_id, "status": "hold"},
        {"$set": {"status": "confirmed", "dp_met_at": now_iso()}},
        return_document=ReturnDocument.AFTER,
    )
    if promoted:
        await record(db, actor=user, action="update", entity_type="booking", entity_id=booking_id,
                     summary=f"DP tercukupi → booking {promoted.get('code')} dikonfirmasi (hold→confirmed)")
        from services import booking_flow as bf
        await bf.emit_booking_confirmed(db, promoted, source="payments")
    return promoted


async def _repair_after_replay(db, prior: dict, user, *, promote: bool) -> None:
    """L-72/R4-14: replay idempoten melengkapi langkah sesudah insert yang mungkin terputus (crash):
    status bayar booking, status invoice, jejak audit, dan gerbang DP. Semua langkah idempoten."""
    bid = prior.get("booking_id")
    await refresh_payment_status(db, bid)
    from services.documents import sync_invoice_status
    await sync_invoice_status(db, bid, payment_id=prior.get("id"))
    if money(prior.get("credit_amount")) > 0:  # L-18: kredit lebih bayar yang belum tercatat (crash)
        from services.customer_credits import post_overpay_credit
        booking = await db.bookings.find_one({"id": bid}, {"_id": 0}) or {}
        await post_overpay_credit(db, prior, booking, user)
    if not await db.audit_logs.find_one({"entity_type": "payment", "entity_id": prior.get("id")}, {"_id": 1}):
        await record(db, actor=user, action="create", entity_type="payment", entity_id=prior.get("id"), after=prior,
                     summary=f"Catat pembayaran Rp {money(prior.get('amount')):,} (dilengkapi saat replay)".replace(",", "."))
    if promote:
        await promote_if_dp_met(db, bid, user)


PENDING_GRACE_SECONDS = 60


async def sweep_pending(db) -> dict:
    """Penyapu L-72 (scheduler): baris pembayaran `pending` lebih tua dari 60 dtk (proses mati di antara
    insert & `$inc`) diselesaikan atau dikompensasi; kredit lebih bayar yang belum tercatat dilengkapi."""
    from datetime import datetime, timedelta, timezone
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=PENDING_GRACE_SECONDS)).isoformat()
    done = dropped = 0
    # `created_at` (bukan `paid_at` yang bisa bertanggal mundur, mis. pemakaian kredit) = umur proses.
    async for p in db.payments.find({"apply_state": "pending", "created_at": {"$lt": cutoff}}, {"_id": 0}):
        actor = {"id": p.get("recorded_by") or "system", "name": "Penyapu pembayaran"}
        try:
            if p.get("idempotency_key"):
                async with named_lock(db, f"payment-idem:{p['idempotency_key']}", "sibuk"):
                    cur = await db.payments.find_one({"id": p["id"], "apply_state": "pending"}, {"_id": 0})
                    if cur:
                        await resume_pending(db, cur, actor)
            else:
                await resume_pending(db, p, actor)
            done += 1
        except HTTPException as exc:
            if exc.status_code == 409:  # masih dipegang proses lain (kunci) — putaran berikutnya
                continue
            dropped += 1
            from services.notifications import create_task
            await create_task(db, f"payment-dropped:{p['id']}", {
                "type": "payment_dropped", "title": f"Pembayaran Rp {money(p.get('amount')):,} tidak jadi dicatat".replace(",", "."),
                "body": "Proses pencatatan terputus dan pembayaran ini sudah tidak muat (booking lunas/batal). "
                        "Periksa mutasi bank; bila uang memang diterima, catat ulang (kredit/refund).",
                "ref_type": "booking", "ref_id": p.get("booking_id"), "scheduled_at": now_iso(), "target_role": "manager"})
        except Exception:  # noqa: BLE001 — satu baris rusak tak menghentikan penyapu
            continue
    from services.customer_credits import sweep as credit_sweep
    credits = await credit_sweep(db)
    return {"resumed": done, "dropped": dropped, **credits}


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


async def alert_dp_short_after_reversal(db, bookings: list, *, ref_type: str, ref_id: str, label: str) -> int:
    """Pembalik pembayaran salah catat (L-18) TIDAK menurunkan status booking yang sudah dikonfirmasi (WA konfirmasi
    sudah terkirim; armada tetap dipesan). Agar tidak terlewat, booking confirmed/ongoing yang terbayarnya kini
    di bawah DP memunculkan SATU notifikasi ops/owner: tagih ulang DP atau batalkan. Return jumlah booking."""
    short = []
    for b in bookings or []:
        dp = money(b.get("dp_amount"))
        if b.get("status") in ("confirmed", "ongoing") and dp > 0 and money(b.get("paid_amount")) < dp:
            short.append(b)
    if not short:
        return 0
    from services.notifications import create_task
    codes = ", ".join(b.get("code") or b.get("id") for b in short[:10])
    await create_task(db, f"dp-short-after-reversal:{ref_id}:{len(short)}", {
        "type": "dp_short_after_reversal",
        "title": f"DP dibalik — {label}: {len(short)} booking terkonfirmasi tanpa DP cukup",
        "body": (f"{codes}. Pembayaran yang mengonfirmasi booking ini dibalik (salah catat). Status tetap "
                 "terkonfirmasi & armada tetap dipesan — tagih ulang DP ke pelanggan atau batalkan booking."),
        "ref_type": ref_type, "ref_id": ref_id, "scheduled_at": now_iso(), "target_role": "manager"})
    return len(short)


# ---------------------------------------------------------------- koreksi tanggal bayar (KU-03)
async def change_payment_date(db, payment_id: str, value, reason: str, user) -> dict:
    """Owner meluruskan tanggal kas satu penerimaan (dulu selalu = tanggal input). Nominal/terbayar tidak berubah;
    bulan asal DAN bulan tujuan harus terbuka. Penerimaan grup → satu penerimaan beserta semua baris unitnya."""
    from services.finance_controls import assert_open, transaction_date
    pay = await db.payments.find_one({"id": payment_id}, {"_id": 0})
    gp_id = (pay or {}).get("group_payment_id") or (None if pay else payment_id)
    if gp_id:
        from services.booking_groups import change_receipt_date
        return await change_receipt_date(db, gp_id, value, reason, user)
    if pay.get("reversed_by"):
        raise HTTPException(status_code=409, detail="Pembayaran ini sudah dibalik — tanggalnya tidak bisa diubah")
    if pay.get("apply_state") == "pending":
        raise HTTPException(status_code=409, detail="Pembayaran ini belum selesai dicatat — muat ulang sebentar lagi")
    if money(pay.get("amount")) <= 0 or pay.get("type") in ("refund", "reversal"):
        raise HTTPException(status_code=400, detail="Hanya tanggal pembayaran masuk yang bisa diubah")
    if pay.get("credit_id"):
        raise HTTPException(status_code=400, detail="Pembayaran ini memakai kredit pelanggan — ubah tanggal pembayaran asalnya")
    await assert_open(db, pay.get("paid_at"), "Tanggal transfer lama")
    new = await transaction_date(db, value, "Tanggal transfer")
    res = await db.payments.update_one({"id": payment_id, "paid_at": pay.get("paid_at"), "reversed_by": None},
                                       {"$set": {"paid_at": new}})
    if not res.matched_count:
        raise HTTPException(status_code=409, detail="Pembayaran baru saja berubah — muat ulang")
    # Kelebihan bayarnya adalah uang yang sama: kas kredit & pemakaiannya ikut tanggal baru.
    for cr in await db.customer_credits.find({"source_payment_id": payment_id, "kind": "overpay"}, {"_id": 0, "id": 1}).to_list(None):
        await db.customer_credits.update_one({"id": cr["id"]}, {"$set": {"paid_at": new}})
        await db.customer_credits.update_many({"credit_id": cr["id"], "kind": "apply"}, {"$set": {"paid_at": new}})
        await db.payments.update_many({"credit_id": cr["id"]}, {"$set": {"paid_at": new}})
    out = {**pay, "paid_at": new}
    await record(db, actor=user, action="update", entity_type="payment", entity_id=payment_id, before=pay, after=out,
                 summary=f"Ubah tanggal bayar {str(pay.get('paid_at'))[:10]} → {str(new)[:10]}: {reason.strip()[:160]}")
    return safe_doc(out)
