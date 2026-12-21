"""services/booking_cancel.py — pembukuan pembatalan booking (E21/E26).

Dipanggil routers/bookings.cancel_booking SETELAH transisi ke 'cancelled' dimenangkan lewat CAS,
jadi tiap langkah di sini berjalan sekali per booking (dulu cancel paralel me-refund ganda):
  1) tagihan terbuka booking → void (tidak lagi ditagih / ikut piutang);
  2) refund → payment negatif (method="refund") + recompute paid_amount (INV-2/INV-3);
  3) denda → invoice `cancellation_fee` dgn status JUJUR ('paid' hanya bila uang yang
     ditahan = terbayar − refund menutup denda);
  4) kuota promo dikembalikan (dulu hanya pembatalan pelanggan & hold hangus yang melepasnya).
"""
from core_utils import money, new_id, now_iso
from services import documents as docs
from services import numbering as nb
from services.finance import refresh_payment_status


async def apply_cancel_effects(db, booking: dict, *, ts: str = None,
                               reason: str = "Booking dibatalkan") -> dict:
    """SSOT efek ke dokumen anak saat booking menjadi `cancelled` — dipanggil SEMUA jalur batal
    (admin, tolak, batal pelanggan, hold hangus) SETELAH transisi CAS dimenangkan.

    R2-01: dulu hanya batal admin yang mem-void invoice; tolak/pelanggan/penyapu meninggalkan invoice
    DP `sent` → pemindai lewat tempo mengirim WA "mohon segera melunasi" utk pesanan batal.
      1) invoice terbuka non-denda → void;
      2) sub-charter `requested` → cancelled (yang sudah `confirmed`/`settled` punya COGS → ops
         diberi tugas tinjau, tidak dibatalkan diam-diam);
      3) tautan pelacakan trip booking ini dicabut (R2-15).
    Idempotent."""
    ts = ts or now_iso()
    bid = booking["id"]
    inv = await db.invoices.update_many(
        {"booking_id": bid, "status": {"$in": list(docs.OPEN_STATUS)},
         "type": {"$ne": "cancellation_fee"}},
        {"$set": {"status": "void", "voided_at": ts, "void_reason": reason}})
    sc = await db.subcharters.update_many(
        {"booking_id": bid, "status": "requested"},
        {"$set": {"status": "cancelled", "cancelled_at": ts, "cancel_reason": reason}})
    live = await db.subcharters.count_documents({"booking_id": bid, "status": {"$in": ["confirmed", "settled"]}})
    if live:
        from services.notifications import create_task
        await create_task(db, f"subcharter-on-cancelled:{bid}", {
            "type": "subcharter_on_cancelled_booking",
            "title": f"Sub-charter aktif pada booking batal {booking.get('code')}",
            "body": f"{live} order sewa mitra sudah dikonfirmasi/dilunasi — tinjau biaya mitra "
                    "(negosiasi batal/refund) di Armada → Sub-charter.",
            "ref_type": "booking", "ref_id": bid, "booking_id": bid,
            "scheduled_at": ts, "target_role": "manager",
        })
    trip_ids = await db.trips.distinct("id", {"booking_id": bid})
    if trip_ids:
        await db.trip_shares.update_many({"trip_id": {"$in": trip_ids}, "revoked": {"$ne": True}},
                                         {"$set": {"revoked": True, "revoked_at": ts}})
    from services.quotations import sync_on_booking_cancel  # L-67: penawaran & lead ikut nasib booking
    await sync_on_booking_cancel(db, booking, ts=ts)
    return {"invoices_voided": inv.modified_count, "subcharters_cancelled": sc.modified_count,
            "subcharters_live": live}


async def post_cancellation(db, booking: dict, *, reason: str, cfee: float, refund: float,
                            paid: float, ts: str, user=None) -> None:
    booking_id = booking["id"]
    if booking.get("promo_id"):
        from services import promos as promo_svc
        await promo_svc.release(db, booking["promo_id"])
    # Tagihan terbuka, sub-charter `requested`, tautan lacak → SSOT efek batal (semua jalur).
    await apply_cancel_effects(db, booking, ts=ts)
    # E21-Ledger: post REFUND sbg payment negatif (idempotent per booking).
    # Rekomendasi HANDOFF: refund = payments negatif method="refund"; paid_amount otomatis
    # berkurang via recompute (Σ payments incl. negatif). Denda diposting sbg invoice terpisah
    # utk paper trail (revenue sudah terekam via net payments — TIDAK double-count).
    if refund > 0:
        # Idempotent: cek apakah refund payment utk booking ini sudah ada (mis. retry cancel).
        existing = await db.payments.find_one(
            {"booking_id": booking_id, "type": "refund"}, {"_id": 0}
        )
        if not existing:
            pay_doc = {
                "id": new_id("pay"),
                "booking_id": booking_id,
                "amount": -money(refund),  # negatif → mengurangi paid_amount
                "type": "refund",
                "method": "refund", "cash_effect": "out",  # H-04/R5 §3.3: kas keluar (satu field utk laporan)
                "note": f"Refund pembatalan: {reason}" if reason else "Refund pembatalan",
                "recorded_by": (user or {}).get("id"),
                "paid_at": ts,
                # L-19: keputusan refund ≠ transfer. Kas keluar dibaca saat ditandai ditransfer (bukti
                # wajib) lewat POST /finance/refunds/{id}/pay.
                "refund_status": "pending",
            }
            await db.payments.insert_one(pay_doc)
        # R4-03/R1-01: paid_amount digerakkan `$inc` (satu semantik dgn pembayaran), bukan recompute Σ.
        # L-14: penanda `refund_posted` membuat langkah ini aman diulang setelah crash (insert sudah
        # terjadi tetapi $inc belum) — dulu ulang-batal keluar awal dan terbayar tak pernah dikoreksi.
        res = await db.bookings.update_one({"id": booking_id, "refund_posted": {"$ne": True}},
                                           {"$inc": {"paid_amount": -money(refund)}, "$set": {"refund_posted": True}})
        if res.modified_count:
            await refresh_payment_status(db, booking_id)
    # E26: auto-invoice DENDA sbg paper trail revenue (idempotent per booking).
    # Revenue sudah terekam via Σ payments (denda = paid_amount - refund_amount setelah cancel);
    # TIDAK double-count di P&L. Status JUJUR: 'paid' hanya bila uang yang ditahan (terbayar −
    # refund) menutup denda; kurang → 'partial'/'sent' (sisa ditagih). Dulu selalu 'paid'.
    if cfee > 0:
        existing_inv = await db.invoices.find_one(
            {"booking_id": booking_id, "type": "cancellation_fee"}, {"_id": 0}
        )
        if not existing_inv:
            retained = money(paid) - money(refund)  # uang yang tetap di perusahaan
            # L-32: terbit ≠ terkirim — invoice denda yang belum dibayar lahir `draft` (+`issued_at`); `sent`
            # hanya setelah benar-benar dikirim (WA/tandai terkirim). Dulu lahir `sent`.
            fee_status = "paid" if retained >= money(cfee) else ("partial" if retained > 0 else "draft")
            inv_doc = {
                "id": new_id("inv"),
                # Ikuti aturan penomoran "invoice" (dulu pola lama tetap INV-YYYY-NNNN).
                "number": await nb.generate(db, "invoice", {"booking_code": booking.get("code"),
                                                            "customer_name": booking.get("customer_name")}),
                "kind_label": docs.CANCEL_FEE_LABEL,
                "booking_id": booking_id,
                "customer_id": booking.get("customer_id"),
                "customer_name": booking.get("customer_name"),
                "booking_code": booking.get("code"),
                "amount": money(cfee), "subtotal": money(cfee), "paid_before": 0,
                "type": "cancellation_fee",  # E26: bedakan dari invoice booking normal
                "status": fee_status,
                "issued_at": ts,
                "due_at": ts,
                "paid_at": ts if fee_status == "paid" else None,
                "notes": f"Denda pembatalan: {reason}" if reason else "Denda pembatalan",
                "created_by": (user or {}).get("id"),
                "created_at": ts,
                "reconciled_at": ts,
            }
            await db.invoices.insert_one(inv_doc)
