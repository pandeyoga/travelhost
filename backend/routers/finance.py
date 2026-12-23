"""routers/finance.py — agregasi keuangan: laba-rugi, piutang (AR), ringkasan (Phase 5).

Read-only kecuali aksi E5 (sync status invoice, kirim reminder AR).
Logika di services/finance.py, services/finance_automation.py (E5) & services/reports.py.
Akses section 'finance' (owner/ops_admin).
"""
import re
from io import BytesIO

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from core_utils import money, new_id, now_iso, safe_doc
from db import get_db
from dependencies import require_role, require_section
from schemas import (ArWriteOff, BillAdjustmentCreate, CashOpeningUpdate, CustomerCreditApply, CustomerCreditRefund,
                     FinanceControlsUpdate, PaymentDateUpdate, PaymentReverse, PeriodLockUpdate)
from services.audit import record
from services.finance import accounts_receivable, profit_loss, refresh_payment_status
from services import finance_automation as fa
from services import finance_controls as fc
from services.finance_export import finance_report_pdf, finance_report_xlsx
from services.revenue import BASES

router = APIRouter(prefix="/api", tags=["finance"])
FIN = require_section("finance")
OWNER = require_role("owner")
_PERIOD = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _period(period):
    """A2-26: periode YYYY-MM sah (dulu nilai bebas → 500)."""
    if period and not _PERIOD.match(str(period)):
        raise HTTPException(status_code=400, detail="Periode tidak valid — format YYYY-MM")
    return period or None


def _basis(basis):
    if basis and basis not in BASES:
        raise HTTPException(status_code=400, detail="basis harus 'settled' (saat lunas), 'cash' (uang diterima), atau 'accrual' (perjalanan selesai)")
    return basis or None


@router.get("/finance/profit-loss")
async def get_profit_loss(period: str = Query(default=None), user=Depends(FIN)):
    return await profit_loss(get_db(), _period(period))


@router.get("/finance/ar")
async def get_ar(user=Depends(FIN)):
    return await accounts_receivable(get_db())


# ----------------------------------------------------------------- E5 Finance Automation
@router.get("/finance/pl-full")
async def get_pl_full(period: str = Query(default=None), basis: str = Query(default=None), user=Depends(FIN)):
    """Laba-rugi: total, kategori, per unit. `basis` kosong = aturan utama (pengaturan keuangan); `settled` saat
    lunas, `cash` saat uang diterima, `accrual` saat perjalanan selesai (L-22; konfirmasi konsultan)."""
    return await fa.pl_full(get_db(), _period(period), basis=_basis(basis))


@router.get("/finance/pl-detail")
async def get_pl_detail(period: str = Query(default=None), basis: str = Query(default=None), user=Depends(FIN)):
    """Rincian per booking di balik laba-rugi + daftar DP ditahan (KU-07)."""
    return safe_doc(await fa.pl_detail(get_db(), _period(period), _basis(basis)))


@router.get("/finance/yearly")
async def get_yearly(year: int = Query(ge=2000, le=2100), basis: str = Query(default=None), user=Depends(FIN)):
    """Rekap 12 bulan (KU-12)."""
    return await fa.yearly(get_db(), year, _basis(basis))


@router.get("/finance/reconciliation")
async def get_reconciliation(user=Depends(FIN)):
    """Rekonsiliasi invoice ↔ pembayaran + ringkasan selisih (G5)."""
    return await fa.reconciliation(get_db())


@router.post("/finance/reconciliation/sync")
async def post_reconciliation_sync(user=Depends(FIN)):
    """Selaraskan status invoice mengikuti pembayaran (paid/partial/sent)."""
    return await fa.sync_invoice_statuses(get_db())


@router.get("/finance/cashflow")
async def get_cashflow(months: int = Query(default=6, ge=1, le=24),
                       horizon: int = Query(default=3, ge=0, le=12), user=Depends(FIN)):
    return await fa.cashflow(get_db(), months_back=months, horizon=horizon)


@router.get("/finance/ar/overdue")
async def get_ar_overdue(user=Depends(FIN)):
    return await fa.ar_overdue(get_db())


@router.post("/finance/ar/{booking_id}/remind")
async def post_ar_remind(booking_id: str, user=Depends(FIN)):
    db = get_db()
    if not await db.bookings.find_one({"id": booking_id}, {"_id": 1}):
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    return await fa.send_ar_reminder(db, booking_id)


@router.post("/finance/ar/remind-all")
async def post_ar_remind_all(user=Depends(FIN)):
    return await fa.send_bulk_ar_reminders(get_db())


@router.post("/finance/ar/{booking_id}/write-off")
async def ar_write_off(booking_id: str, body: ArWriteOff, user=Depends(OWNER)):
    """L-17: hapus buku piutang macet booking selesai (owner). Tercatat & bisa dibatalkan; varian akrual
    membukukannya sebagai beban pada bulan penghapusan."""
    db = get_db()
    b = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not b:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    out = money(b.get("total_amount")) - money(b.get("paid_amount"))
    if b.get("status") != "completed" or out <= 0:
        raise HTTPException(status_code=400, detail="Hanya piutang booking selesai yang masih bersisa yang bisa dihapuskan")
    patch = {"ar_written_off_at": now_iso(), "ar_written_off_by": user.get("id"),
             "ar_written_off_amount": out, "ar_write_off_reason": body.reason.strip()}
    res = await db.bookings.update_one({"id": booking_id, "ar_written_off_at": None,
                                        "paid_amount": b.get("paid_amount")}, {"$set": patch})
    if not res.modified_count:
        raise HTTPException(status_code=409, detail="Piutang sudah dihapuskan atau baru saja dibayar — muat ulang")
    await record(db, actor=user, action="write_off", entity_type="booking", entity_id=booking_id, after=patch,
                 summary=f"Hapus buku piutang {b.get('code')} Rp {out:,}: {body.reason.strip()[:80]}".replace(",", "."))
    return {"ok": True, **patch}


@router.delete("/finance/ar/{booking_id}/write-off")
async def ar_write_off_undo(booking_id: str, user=Depends(OWNER)):
    db = get_db()
    b = await db.bookings.find_one({"id": booking_id, "ar_written_off_at": {"$ne": None}}, {"_id": 0})
    if not b:
        raise HTTPException(status_code=404, detail="Penghapusan piutang tidak ditemukan")
    await fc.assert_open(db, b.get("ar_written_off_at"), "Penghapusan piutang")
    await db.bookings.update_one({"id": booking_id}, {"$unset": {
        "ar_written_off_at": "", "ar_written_off_by": "", "ar_written_off_amount": "", "ar_write_off_reason": ""}})
    await record(db, actor=user, action="write_off_undo", entity_type="booking", entity_id=booking_id,
                 before={k: b.get(k) for k in ("ar_written_off_at", "ar_written_off_amount", "ar_write_off_reason")},
                 summary=f"Batalkan penghapusan piutang {b.get('code')}")
    return {"ok": True}


# ----------------------------------------------------------------- kontrol & saldo awal
@router.get("/finance/controls")
async def get_controls(user=Depends(FIN)):
    return await fc.get_controls(get_db())


@router.put("/finance/controls")
async def put_controls(body: FinanceControlsUpdate, user=Depends(OWNER)):
    """Owner: pemisahan tugas ketat, kunci idempoten wajib, ambang meterai (default sementara K-02/K-04)."""
    db = get_db()
    before = await fc.get_controls(db)
    after = await fc.set_controls(db, body.model_dump(exclude_unset=True), user)
    await record(db, actor=user, action="update", entity_type="finance_controls", entity_id=fc.CONTROLS_KEY,
                 before=before, after=after, summary="Ubah kontrol keuangan")
    return after


@router.put("/finance/period-lock")
async def put_period_lock(body: PeriodLockUpdate, user=Depends(OWNER)):
    """KU-08: owner mengunci bulan yang sudah dilaporkan (atau membukanya lagi). Tercatat di audit."""
    db = get_db()
    before = await fc.get_controls(db)
    after = await fc.set_closed_through(db, body.closed_through)
    await record(db, actor=user, action="update", entity_type="finance_controls", entity_id="period_lock",
                 before={"books_closed_through": before["books_closed_through"]}, after={"books_closed_through": after["books_closed_through"]},
                 summary=f"Kunci bulan s.d. {body.closed_through}" if body.closed_through else
                 f"Buka kunci bulan (sebelumnya s.d. {before['books_closed_through'] or '-'})")
    return after


@router.patch("/finance/payments/{payment_id}/date")
async def patch_payment_date(payment_id: str, body: PaymentDateUpdate, user=Depends(OWNER)):
    """KU-03: luruskan tanggal bayar (juga id penerimaan grup). Owner saja, beralasan, tercatat di audit."""
    from services.payments_core import change_payment_date
    return await change_payment_date(get_db(), payment_id, body.paid_at, body.reason, user)


@router.get("/finance/cash-opening")
async def get_cash_opening(user=Depends(FIN)):
    return {"opening_balance": await fa.get_opening_balance(get_db())}


@router.put("/finance/cash-opening")
async def put_cash_opening(body: CashOpeningUpdate, user=Depends(OWNER)):
    """L-20: saldo kas+bank awal → arus kas menampilkan saldo nyata (bukan net kumulatif)."""
    db = get_db()
    val = {"amount": money(body.amount), "as_of": body.as_of}
    await db.settings.update_one({"key": fa.OPENING_KEY}, {"$set": {
        "key": fa.OPENING_KEY, "value": val, "updated_at": now_iso(), "updated_by": user.get("id")}}, upsert=True)
    await record(db, actor=user, action="update", entity_type="settings", entity_id=fa.OPENING_KEY, after=val,
                 summary=f"Saldo kas awal {body.as_of}: Rp {val['amount']:,}".replace(",", "."))
    return {"opening_balance": val}


# ----------------------------------------------------------------- refund (L-19)
@router.get("/finance/refunds")
async def list_refunds(status: str = Query(default=None), limit: int = Query(default=300, le=1000), user=Depends(FIN)):
    """Refund pelanggan (payment negatif). `pending` = sudah diputuskan saat batal, belum ditransfer."""
    db = get_db()
    q = {"type": "refund"}
    if status == "pending":
        q["refund_status"] = "pending"
    elif status == "paid":
        q["$or"] = [{"refund_status": "paid"}, {"refund_status": None}]
    rows = await db.payments.find(q, {"_id": 0}).sort("paid_at", -1).to_list(limit)
    bks = {b["id"]: b for b in await db.bookings.find({"id": {"$in": list({r["booking_id"] for r in rows})}},
                                                       {"_id": 0, "id": 1, "code": 1, "customer_name": 1}).to_list(None)}
    from services.media_lib import signed_url
    for r in rows:
        b = bks.get(r.get("booking_id")) or {}
        r.update({"booking_code": b.get("code"), "customer_name": b.get("customer_name"),
                  "refund_status": r.get("refund_status") or "paid", "scope": "booking"})
    # Pengembalian TITIPAN grup (H-04) ikut antrean yang sama (L-19): keputusan di halaman grup, transfer + bukti di sini.
    gq = {"kind": "refund", "source": "titipan", "state": "applied"}
    if status == "pending":
        gq["refund_status"] = "pending"
    elif status == "paid":
        gq["refund_status"] = {"$ne": "pending"}
    gps = await db.group_payments.find(gq, {"_id": 0, "plan": 0}).sort("paid_at", -1).to_list(limit)
    gnames = {g["id"]: g for g in await db.booking_groups.find({"id": {"$in": list({p.get("group_id") for p in gps})}},
                                                               {"_id": 0, "id": 1, "code": 1, "customer_name": 1}).to_list(None)}
    for p in gps:
        g = gnames.get(p.get("group_id")) or {}
        rows.append({**p, "type": "refund", "scope": "group_titipan", "booking_id": None,
                     "booking_code": g.get("code") or p.get("group_code"), "customer_name": g.get("customer_name"),
                     "refund_status": p.get("refund_status") or "paid", "note": p.get("note") or "Pengembalian titipan grup"})
    rows.sort(key=lambda r: str(r.get("paid_at") or ""), reverse=True)
    rows = rows[:limit]
    for r in rows:
        if r.get("refund_proof_url"):
            r["refund_proof_url"] = await signed_url(db, r["refund_proof_url"])
    return safe_doc(rows)


@router.post("/finance/refunds/{payment_id}/pay")
async def pay_refund(payment_id: str, proof: UploadFile = File(...), bank_name: str = Form(default=""),
                     account_number: str = Form(default=""), account_name: str = Form(default=""),
                     note: str = Form(default=""), user=Depends(FIN)):
    """L-19: tandai refund DITRANSFER (bukti wajib). Kas keluar refund dibaca pada tanggal ini.
    S-11: pentransfer ≠ yang memutuskan refund (kecuali owner; ketat lewat pengaturan)."""
    from services import media_lib as ml
    from services import media_store as ms
    db = get_db()
    is_group = False
    pay = await db.payments.find_one({"id": payment_id, "type": "refund"}, {"_id": 0})
    if not pay:  # pengembalian titipan grup (group_payments kind=refund source=titipan) — antrean yang sama
        pay = await db.group_payments.find_one({"id": payment_id, "kind": "refund", "source": "titipan",
                                                "state": "applied"}, {"_id": 0, "plan": 0})
        is_group = bool(pay)
    if not pay:
        raise HTTPException(status_code=404, detail="Refund tidak ditemukan")
    if pay.get("refund_status") != "pending":
        raise HTTPException(status_code=400, detail="Refund ini sudah ditandai ditransfer")
    await fc.assert_segregation(db, user, pay.get("recorded_by"), "transfer refund")
    blob = await proof.read()
    if not blob:
        raise HTTPException(status_code=400, detail="Bukti transfer wajib diunggah")
    try:
        meta = ms.upload_bytes(blob, (proof.content_type or "").lower(), filename=proof.filename or "bukti-refund",
                               folder="refunds")
    except ms.MediaError as exc:
        raise HTTPException(status_code=400, detail=f"Bukti transfer ditolak: {exc}") from None
    # Sumber 'withdrawal' = bukti transfer KELUAR (privat, hanya lewat URL bertanda tangan — S-04).
    asset = await ml.register_asset(db, meta, user, folder_id="", alt="Bukti transfer refund", source="withdrawal")
    ts = now_iso()
    patch = {"refund_status": "paid", "refund_paid_at": ts, "refund_paid_by": user.get("id"),
             "refund_paid_by_name": user.get("name"), "refund_proof_url": ml.public_doc(asset).get("url"),
             "refund_account": {"bank_name": bank_name.strip()[:60], "account_number": account_number.strip()[:40],
                                "account_name": account_name.strip()[:80]},
             "refund_note": (note or "").strip()[:300]}
    if is_group:  # INV-GROUP-01: koleksi grup hanya ditulis modul grup
        from services.booking_groups import mark_titipan_refund_paid
        res = await mark_titipan_refund_paid(db, payment_id, patch)
    else:
        res = await db.payments.update_one({"id": payment_id, "refund_status": "pending"}, {"$set": patch})
    if not res.modified_count:
        raise HTTPException(status_code=409, detail="Refund sudah diproses pengguna lain — muat ulang")
    await record(db, actor=user, action="pay", entity_type="refund", entity_id=payment_id, after=patch,
                 summary=f"Transfer refund Rp {abs(money(pay.get('amount'))):,}".replace(",", ".")
                 + (f" (titipan grup {pay.get('group_code')})" if is_group else ""))
    out = await (db.group_payments if is_group else db.payments).find_one({"id": payment_id}, {"_id": 0, "plan": 0})
    from services.media_lib import signed_url
    out["refund_proof_url"] = await signed_url(db, out["refund_proof_url"])
    return safe_doc(out)


# ----------------------------------------------------------------- koreksi (L-18)
@router.post("/finance/payments/{payment_id}/reverse")
async def reverse_payment(payment_id: str, body: PaymentReverse, user=Depends(OWNER)):
    """L-18/E-39: pembalik pembayaran salah catat (salah booking/nominal) — posting NEGATIF berpasangan
    (`type=reversal`, `reverses`), bukan hapus/ubah baris. Owner saja. Unik per pembayaran asal."""
    db = get_db()
    pay = await db.payments.find_one({"id": payment_id}, {"_id": 0})
    if not pay:
        raise HTTPException(status_code=404, detail="Pembayaran tidak ditemukan")
    amount = money(pay.get("amount"))
    if amount <= 0 or pay.get("type") in ("refund", "reversal"):
        raise HTTPException(status_code=400, detail="Hanya pembayaran masuk yang bisa dibalik")
    if pay.get("reversed_by"):
        raise HTTPException(status_code=409, detail="Pembayaran ini sudah dibalik")
    if pay.get("apply_state") == "pending":
        raise HTTPException(status_code=409, detail="Pembayaran ini belum selesai dicatat — muat ulang sebentar lagi")
    if pay.get("group_payment_id"):
        raise HTTPException(status_code=409, detail=(  # L-18: pembalik grup = per PENERIMAAN (semua baris unit + titipan)
            "Pembayaran grup tidak dibalik per unit — balik penerimaannya di halaman grup (Balik penerimaan)"))
    if money(pay.get("credit_amount")) > 0:
        # KU-15: kredit yang SUDAH dikembalikan penuh tidak lagi menghalangi (dulu tetap ditolak selamanya).
        cr = await db.customer_credits.find_one({"idempotency_key": f"overpay:{payment_id}"}, {"_id": 0, "refunded": 1})
        if money((cr or {}).get("refunded")) < money(pay["credit_amount"]):
            raise HTTPException(status_code=409, detail=(
                "Pembayaran ini membawa kredit pelanggan (lebih bayar) — kembalikan kreditnya dulu lewat Kredit pelanggan"))
    ts = now_iso()
    rev = {"id": new_id("pay"), "booking_id": pay["booking_id"], "amount": -amount, "type": "reversal",
           "method": pay.get("method"), "reverses": payment_id, "note": f"Pembalik: {body.reason.strip()}",
           "recorded_by": user.get("id"), "paid_at": ts, "created_at": ts}
    if pay.get("cash_effect") in (False, "none"):
        rev["cash_effect"] = "none"
    try:
        await db.payments.insert_one(dict(rev))
    except DuplicateKeyError:
        # L-72: pembalik yang terputus (baris ada, terbayar belum dikurangi) dilanjutkan; selain itu sudah dibalik.
        rev = await db.payments.find_one({"reverses": payment_id}, {"_id": 0}) or rev
        if (await db.payments.find_one({"id": payment_id}, {"_id": 0, "reversed_by": 1}) or {}).get("reversed_by"):
            raise HTTPException(status_code=409, detail="Pembayaran ini sudah dibalik") from None
        ts = rev.get("paid_at") or ts
    # L-72: terbayar dikurangi SEKALI (penanda `applied_payments`) — ulang setelah crash tidak mengurangi dua kali.
    g = await db.bookings.find_one_and_update(
        {"id": pay["booking_id"], "paid_amount": {"$gte": amount}, "applied_payments": {"$ne": rev["id"]}},
        {"$inc": {"paid_amount": -amount}, "$push": {"applied_payments": rev["id"]}}, return_document=ReturnDocument.AFTER)
    if not g:
        g = await db.bookings.find_one({"id": pay["booking_id"], "applied_payments": rev["id"]}, {"_id": 0})
    if not g:
        await db.payments.delete_one({"id": rev["id"]})
        raise HTTPException(status_code=409, detail="Terbayar booking lebih kecil dari nominal ini (sudah direfund?) — tidak bisa dibalik")
    await db.payments.update_one({"id": payment_id}, {"$set": {
        "reversed_by": rev["id"], "reversed_at": ts, "reversal_reason": body.reason.strip()}})
    await refresh_payment_status(db, pay["booking_id"])
    from services.documents import sync_invoice_status
    await sync_invoice_status(db, pay["booking_id"], keep_paid=False, payment_id=rev["id"])
    from services.payments_core import alert_dp_short_after_reversal
    await alert_dp_short_after_reversal(db, [await db.bookings.find_one({"id": pay["booking_id"]}, {"_id": 0})],
                                        ref_type="booking", ref_id=pay["booking_id"], label=f"booking {g.get('code')}")
    await record(db, actor=user, action="reverse", entity_type="payment", entity_id=payment_id, after=rev,
                 summary=f"Balik pembayaran Rp {amount:,} booking {g.get('code')}: {body.reason.strip()[:80]}".replace(",", "."))
    return safe_doc(rev)


@router.post("/finance/bookings/{booking_id}/adjustments")
async def add_bill_adjustment(booking_id: str, body: BillAdjustmentCreate, user=Depends(FIN)):
    """L-18/E-39: penyesuaian tagihan ber-audit (jam tambahan, BBM, kerusakan = positif; potongan =
    negatif, owner saja). Mengubah total booking secara atomik (total baru ≥ terbayar)."""
    db = get_db()
    amount = money(body.amount)
    if amount == 0:
        raise HTTPException(status_code=400, detail="Nominal penyesuaian tidak boleh 0")
    if amount < 0 and user.get("role") != "owner":
        raise HTTPException(status_code=403, detail="Potongan tagihan hanya bisa dicatat owner")
    b = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not b:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    if b.get("status") in ("cancelled", "pending"):
        raise HTTPException(status_code=400, detail="Booking batal/belum disetujui tidak bisa disesuaikan")
    from services import booking_groups as grp
    if grp.is_group_finance(b):  # anak grup GRP-xxxx: total grup = Σ anak → di bawah lease grup + invoice grup terbit ulang
        return await _adjust_group_child(db, b, amount, body, user)
    # Booking tunggal & rombongan lama (uang/invoice per unit) — jalur biasa.
    return safe_doc(await _apply_adjustment(db, booking_id, amount, body, user))


async def _apply_adjustment(db, booking_id: str, amount: int, body, user, *, blocked=("cancelled", "pending")) -> dict:
    """Satu jalur tulis penyesuaian: `$inc total_amount` atomik dgn syarat total baru ≥ terbayar + riwayat
    `adjustments[]` (+ `price_breakdown` agar rincian invoice = total booking), status bayar, laba trip, audit."""
    adj = {"id": new_id("adj"), "label": body.label.strip(), "amount": amount, "reason": (body.reason or "").strip(),
           "by": user.get("id"), "by_name": user.get("name"), "at": now_iso()}
    upd = {"$inc": {"total_amount": amount}, "$push": {"adjustments": adj}}
    cur = await db.bookings.find_one({"id": booking_id}, {"_id": 0, "price_breakdown": 1})
    if (cur or {}).get("price_breakdown"):  # rincian invoice tetap = total booking
        upd["$push"]["price_breakdown"] = {"label": adj["label"], "amount": amount, "adjustment_id": adj["id"]}
    g = await db.bookings.find_one_and_update(
        {"id": booking_id, "status": {"$nin": list(blocked)},
         "$expr": {"$gte": [{"$add": [{"$ifNull": ["$total_amount", 0]}, amount]}, {"$ifNull": ["$paid_amount", 0]}]}},
        upd, return_document=ReturnDocument.AFTER)
    if not g:
        raise HTTPException(status_code=400, detail="Total baru tidak boleh lebih kecil dari yang sudah dibayar "
                                                    "(atau status booking berubah — muat ulang)")
    await refresh_payment_status(db, booking_id)
    from services.trips import sync_trip_revenue
    await sync_trip_revenue(db, g)
    await record(db, actor=user, action="adjust", entity_type="booking", entity_id=booking_id, after=adj,
                 summary=(f"Penyesuaian tagihan {g.get('code')}: {adj['label']} Rp {amount:,} → total "
                          f"Rp {money(g.get('total_amount')):,}").replace(",", "."))
    return await db.bookings.find_one({"id": booking_id}, {"_id": 0})


async def _adjust_group_child(db, b: dict, amount: int, body, user) -> dict:
    """L-18 (sisa): penyesuaian tagihan unit anak grup. Total/terbayar grup TURUNAN dari anak (INV-G5), jadi
    cukup menyesuaikan anak — tetapi di bawah lease `active_op` grup (berurutan dgn penerimaan/alokasi/batal
    unit yang menghitung sisa per unit), lalu invoice grup TERBUKA di-void & diterbitkan ulang dgn total baru
    (nomor lama tersimpan; invoice lunas tak disentuh). Unit `hold` ditolak: DP grup dihitung dari total unit
    dan gerbang DP serentak (INV-G7) tidak boleh berubah diam-diam — sesuaikan setelah DP grup terkonfirmasi."""
    from services import booking_groups as grp
    from services.group_docs import void_group_invoices
    gid = b.get("group_id")
    async with grp.group_op(db, gid, "adjust"):
        g = await grp.group_or_404(db, gid)
        grp.require_finance_group(g)
        cur = await db.bookings.find_one({"id": b["id"]}, {"_id": 0, "status": 1, "code": 1})
        if (cur or {}).get("status") == "hold":
            raise HTTPException(status_code=409, detail=(
                f"Unit {cur.get('code')} grup {g.get('code')} masih menunggu DP grup — DP dihitung dari total unit; "
                "sesuaikan tagihan setelah DP grup terkonfirmasi"))
        out = await _apply_adjustment(db, b["id"], amount, body, user, blocked=("cancelled", "pending", "hold"))
        reason = f"Penyesuaian tagihan unit {out.get('code')}: {body.label.strip()}"[:200]
        reissued = await void_group_invoices(db, g, reason, user=user)
        issued = None
        if amount > 0:
            # Biaya tambahan sesudah invoice grup LUNAS: tak ada invoice terbuka yang terbit ulang → terbitkan invoice
            # grup (draft) utk sisa tagihan, agar setiap rupiah yang ditagih punya dokumen tagihan (dulu: dibayar tanpa
            # invoice → Rekonsiliasi menampilkan invoice lama "lebih bayar"). Uji E2E 2026-12-20.
            from services.documents import OPEN_STATUS
            if not await db.invoices.find_one({"group_id": gid, "scope": "group", "status": {"$in": list(OPEN_STATUS)}}, {"_id": 1}):
                from types import SimpleNamespace
                from services.booking_groups import GroupError
                from services.group_docs import issue_group_invoice
                try:
                    issued = (await issue_group_invoice(db, gid, SimpleNamespace(kind="full", due_at=None, notes=reason),
                                                        user)).get("number")
                except GroupError:
                    issued = None  # mis. invoice per unit masih terbuka (INV-G8) — tagih dari sana
    res = safe_doc(out)
    res["group_invoices_voided"] = reissued
    res["group_invoice_issued"] = issued
    return res


# ----------------------------------------------------------------- kredit pelanggan (L-18 sisa)
@router.get("/finance/customer-credits")
async def list_customer_credits(customer_id: str = Query(default=None, max_length=40), open: bool = Query(default=False),
                                user=Depends(FIN)):
    """Kredit pelanggan dari lebih bayar booking tunggal (+ riwayat pakai/kembali)."""
    from services import customer_credits as cc
    return await cc.list_credits(get_db(), customer_id=customer_id, open_only=open)


@router.post("/finance/customer-credits/{credit_id}/apply")
async def apply_customer_credit(credit_id: str, body: CustomerCreditApply, user=Depends(FIN)):
    from services import customer_credits as cc
    return await cc.apply_credit(get_db(), credit_id, body, user)


@router.post("/finance/customer-credits/{credit_id}/refund")
async def refund_customer_credit(credit_id: str, body: CustomerCreditRefund, user=Depends(FIN)):
    """Kembalikan kredit (kas keluar). S-11: yang mengembalikan ≠ pencatat lebih bayar (kecuali owner)."""
    from services import customer_credits as cc
    db = get_db()
    cr = await db.customer_credits.find_one({"id": credit_id, "kind": "overpay"}, {"_id": 0, "recorded_by": 1})
    if not cr:
        raise HTTPException(status_code=404, detail="Kredit pelanggan tidak ditemukan")
    await fc.assert_segregation(db, user, cr.get("recorded_by"), "pengembalian kredit pelanggan")
    return await cc.refund_credit(db, credit_id, body, user)


@router.get("/finance/export")
async def export_finance(format: str = Query(default="excel"), period: str = Query(default=None),
                         basis: str = Query(default=None), user=Depends(FIN)):
    data = await fa.assemble_finance_report(get_db(), _period(period), _basis(basis))
    label = data.get("period", "")
    if format == "pdf":
        blob = finance_report_pdf(data)
        return StreamingResponse(
            BytesIO(blob), media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="laporan-keuangan-{label}.pdf"'})
    blob = finance_report_xlsx(data)
    return StreamingResponse(
        BytesIO(blob),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="laporan-keuangan-{label}.xlsx"'})


@router.get("/finance/summary")
async def get_summary(period: str = Query(default=None), basis: str = Query(default=None), user=Depends(FIN)):
    db = get_db()
    # KPI header = angka Laba-Rugi yang SAMA (pl_full: opex + perawatan selesai). Dulu header
    # memakai profit_loss tanpa perawatan → dua "Laba Bersih" berbeda di satu halaman.
    pl = await fa.pl_full(db, _period(period), _basis(basis))
    ar = await accounts_receivable(db)
    invoices_total = await db.invoices.count_documents({"status": {"$ne": "void"}})
    invoices_unpaid = await db.invoices.count_documents({"status": {"$nin": ["paid", "void"]}})
    return {
        "period": pl["period"],
        "basis": pl["basis"], "main_basis": pl["main_basis"], "basis_note": pl["basis_note"],
        "held": (pl.get("bridge") or {}).get("closing"), "cash_received": pl["cash_received"],
        "revenue": pl["revenue"],
        "expenses": pl["total_cost"],
        "profit": pl["profit"],
        "margin": pl["margin"],
        "outstanding_ar": ar["total_outstanding"],
        "ar_count": ar["count"],
        "invoices_total": invoices_total,
        "invoices_unpaid": invoices_unpaid,
    }
