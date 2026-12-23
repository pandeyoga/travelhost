"""services/finance.py — logika pembayaran booking (INV-2 & INV-3).

INV-2: booking.paid_amount == Σ payments[booking].amount, dan paid <= total.
INV-3: derivasi payment_status = sinyal FINANSIAL murni (RC-02) — status operasional
  ('completed') TIDAK memaksa 'selesai'. Nilai:
  - 'belum_bayar'  bila paid <= 0
  - 'lunas'        bila paid >= total (total > 0)
  - 'dp'           bila 0 < paid < total
Dipusatkan di sini agar router tetap thin & tidak ada drift derivasi.
"""
from core_utils import money
from services.geo import business_month, month_range_wib


def derive_payment_status(paid: float, total: float, status: str = None) -> str:
    """Derivasi status FINANSIAL murni dari (paid, total).

    RC-02: status OPERASIONAL ('completed') TIDAK lagi memaksa payment_status='selesai'.
    Sinyal finansial harus jujur — booking selesai tapi belum lunas tetap 'dp'/'belum_bayar'
    sehingga tetap muncul di Piutang (AR) & konsisten dgn INV-3. Parameter `status`
    dipertahankan utk kompatibilitas pemanggil, namun tidak lagi mengubah derivasi.
    """
    if paid <= 0:
        return "belum_bayar"
    if total > 0 and paid >= total:
        return "lunas"
    return "dp"


async def _agg_sum(db, coll: str, match=None, field: str = "amount") -> float:
    """Σ `field` via aggregation server-side (hindari memuat semua dokumen ke memori)."""
    pipeline = [{"$match": match or {}},
                {"$group": {"_id": None, "t": {"$sum": {"$ifNull": [f"${field}", 0]}}}}]
    rows = await db[coll].aggregate(pipeline).to_list(1)
    return float(rows[0]["t"]) if rows else 0.0


async def sum_payments(db, booking_id: str) -> float:
    # L-72: baris `pending` (ditulis sebelum `$inc`, belum berlaku) tidak dihitung.
    return await _agg_sum(db, "payments", {"booking_id": booking_id, "apply_state": {"$ne": "pending"}})


async def recompute_booking_payment(db, booking_id: str):
    """Hitung ulang paid_amount + payment_status booking dari koleksi payments.
    Kembalikan (paid, payment_status) atau None bila booking tak ada."""
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        return None
    paid = await sum_payments(db, booking_id)
    total = float(booking.get("total_amount", 0) or 0)
    ps = derive_payment_status(paid, total, booking.get("status"))
    await db.bookings.update_one(
        {"id": booking_id}, {"$set": {"paid_amount": money(paid), "payment_status": ps}}
    )
    return paid, ps


async def refresh_payment_status(db, booking_id: str):
    """R4-03/R1-01: turunkan payment_status dari paid_amount SAAT INI tanpa menimpa paid_amount.

    paid_amount hanya digerakkan `$inc` atomik (pembayaran, refund). Dulu jalur selesai-trip memanggil
    recompute Σpayments di tengah pembayaran yang sudah me-reservasi `$inc` tetapi belum menyisipkan
    catatannya → paid_amount mundur → pembayaran berikutnya lolos guard → lebih bayar.
    `recompute_booking_payment` tetap ada utk alat rekonsiliasi manual."""
    b = await db.bookings.find_one({"id": booking_id}, {"_id": 0, "paid_amount": 1, "total_amount": 1})
    if not b:
        return None
    ps = derive_payment_status(money(b.get("paid_amount")), money(b.get("total_amount")))
    # CAS pada paid: bila pembayaran menyela, jalur pembayaran itu yang menurunkan status terbarunya.
    await db.bookings.update_one({"id": booking_id, "paid_amount": b.get("paid_amount")},
                                 {"$set": {"payment_status": ps}})
    return ps


# === Phase 5: agregasi keuangan (profit-loss, AR, invoice numbering) ===

# KU-09: biaya kantor punya kategori sendiri (dulu semuanya "Lainnya"). Kunci baru cukup ditambah di sini + label
# di finance_export.CAT_LABEL dan frontend/src/lib/financeLabels.js.
EXPENSE_CATEGORIES = ("bbm", "tol", "uang_jalan", "gaji_driver", "sewa_mitra", "gaji_staf", "sewa_kantor",
                      "listrik_internet", "iklan", "pajak", "other")

# KU-03: tanggal biaya terjadi (`expense_date`); baris lama tanpa field itu memakai tanggal input.
EXPENSE_DATE_EXPR = {"$ifNull": ["$expense_date", {"$ifNull": ["$created_at", ""]}]}


def expense_date_match(period: str) -> dict:
    rng = month_range_wib(period)
    return {"$expr": {"$and": [{"$gte": [EXPENSE_DATE_EXPR, rng["$gte"]]}, {"$lt": [EXPENSE_DATE_EXPR, rng["$lt"]]}]}}


async def sum_expenses(db, query=None) -> float:
    return await _agg_sum(db, "expenses", query or {})


async def recompute_trip_profit(db, trip_id: str):
    """Jaga INV-5: trip.profit == revenue - Σ expenses(trip)."""
    trip = await db.trips.find_one({"id": trip_id}, {"_id": 0})
    if not trip:
        return None
    rev = float(trip.get("revenue", 0) or 0)
    exp = await sum_expenses(db, {"trip_id": trip_id})
    profit = money(rev - exp)
    await db.trips.update_one({"id": trip_id}, {"$set": {"profit": profit}})
    return profit


async def profit_loss(db, period=None) -> dict:
    """Laba-rugi periodik. period = 'YYYY-MM' (default: bulan berjalan).
    revenue = Σ payments (cash-in) pada periode; expenses = Σ expenses pada periode.
    """
    if not period:
        period = business_month()

    revenue = await _agg_sum(db, "payments", cash_payments_match(month_range_wib(period)))

    # Pengeluaran periode + breakdown kategori — via aggregation ($group), bukan scan penuh.
    exp_rows = await db.expenses.aggregate([
        {"$match": expense_date_match(period)},
        {"$group": {"_id": "$category", "amount": {"$sum": {"$ifNull": ["$amount", 0]}}}},
    ]).to_list(100)
    expense_total = sum(float(r["amount"]) for r in exp_rows)
    by_cat = {c: 0.0 for c in EXPENSE_CATEGORIES}
    for r in exp_rows:
        cat = r["_id"] if r["_id"] in EXPENSE_CATEGORIES else "other"
        by_cat[cat] += float(r["amount"])
    expense_by_category = [{"category": c, "amount": money(v)} for c, v in by_cat.items()]

    profit = money(revenue - expense_total)
    margin = round((profit / revenue * 100), 1) if revenue > 0 else 0.0

    # Laba-rugi per trip — batch Σ expenses per trip_id (hindari N+1). L-13/L-21: hanya trip SELESAI pada
    # periode (dulu SEMUA trip sepanjang masa termasuk batal, dipotong diam-diam di 5000 baris).
    trips = await db.trips.find(
        {"status": "completed", "end_at": month_range_wib(period)},
        {"_id": 0, "id": 1, "booking_id": 1, "dest_name": 1, "revenue": 1}
    ).to_list(None)
    exp_trip_rows = await db.expenses.aggregate([
        {"$match": {"trip_id": {"$in": [t["id"] for t in trips]}}},
        {"$group": {"_id": "$trip_id", "amount": {"$sum": {"$ifNull": ["$amount", 0]}}}},
    ]).to_list(None)
    exp_by_trip = {r["_id"]: float(r["amount"]) for r in exp_trip_rows}
    by_trip = []
    for t in trips:
        rev = float(t.get("revenue", 0) or 0)
        ex = exp_by_trip.get(t.get("id"), 0.0)
        by_trip.append({
            "trip_id": t.get("id"), "booking_id": t.get("booking_id"),
            "dest_name": t.get("dest_name"), "revenue": money(rev),
            "expenses": money(ex), "profit": money(rev - ex),
        })

    return {
        "period": period,
        "revenue": money(revenue),
        "expenses": money(expense_total),
        "profit": profit,
        "margin": margin,
        "expense_by_category": expense_by_category,
        "by_trip": by_trip,
    }


def cash_payments_match(rng: dict) -> dict:
    """$match koleksi payments: baris yang menjadi KAS pada rentang `rng` (basis kas).

    - non-kas (`cash_effect` "none" — mis. potongan PPh 23 (L-23), realokasi grup (H-10); `False` = data lama)
      tidak dihitung;
    - refund (payment negatif) dihitung saat DITRANSFER (`refund_paid_at`, L-19); refund menunggu
      transfer belum mengurangi kas; refund lama tanpa `refund_status` tetap pada `paid_at`."""
    return {"cash_effect": {"$nin": [False, "none"]}, "apply_state": {"$ne": "pending"}, "$or": [
        {"type": {"$ne": "refund"}, "paid_at": rng},
        {"type": "refund", "refund_status": None, "paid_at": rng},
        {"type": "refund", "refund_status": "paid", "refund_paid_at": rng},
    ]}


# Varian TANPA rentang dari definisi kas di atas — untuk agregasi per bulan (tren/forecast). Dipakai
# bersama `CASH_DATE_EXPR` sebagai kunci tanggal kas; satu sumber agar Ringkasan, Analitik, Payroll,
# dan Keuangan → Laba-Rugi/Arus kas menyebut angka pemasukan yang SAMA untuk bulan yang sama.
CASH_PAYMENTS_BASE = {"cash_effect": {"$nin": [False, "none"]}, "apply_state": {"$ne": "pending"},
                      "$or": [{"type": {"$ne": "refund"}}, {"refund_status": None}, {"refund_status": "paid"}]}
CASH_DATE_EXPR = {"$ifNull": [{"$cond": [{"$eq": ["$refund_status", "paid"]}, "$refund_paid_at", "$paid_at"]}, ""]}


# L-17: piutang = booking yang SUDAH disepakati (bukan permintaan web `pending`/hold menunggu DP).
AR_STATUSES = ("confirmed", "ongoing", "completed")


def _ar_pipeline(match: dict) -> list:
    return [
        {"$match": match},
        {"$addFields": {"outstanding": {"$round": [{"$max": [
            {"$subtract": [{"$ifNull": ["$total_amount", 0]}, {"$ifNull": ["$paid_amount", 0]}]}, 0]}, 0]}}},
        {"$match": {"outstanding": {"$gt": 0}}},
    ]


async def _ar_totals(db, match: dict) -> tuple:
    rows = await db.bookings.aggregate(_ar_pipeline(match) + [
        {"$group": {"_id": None, "t": {"$sum": "$outstanding"}, "n": {"$sum": 1}}}]).to_list(1)
    return (money(rows[0]["t"]), int(rows[0]["n"])) if rows else (0, 0)


async def accounts_receivable(db, limit: int = 1000) -> dict:
    """Piutang (AR).

    L-17/E-38: hanya booking confirmed/ongoing/completed yang belum dihapuskan (write-off); hold
    (menunggu DP) diringkas terpisah di `awaiting_dp`; permintaan `pending` tidak termasuk.
    L-21/E-44: total & jumlah dihitung di pipeline TANPA batas (dulu `$limit 1000` lalu dijumlah →
    total terpotong diam-diam); daftar baris dibatasi `limit` dengan penanda `truncated`.
    L-06/E-08: invoice denda pembatalan yang masih terbuka ikut piutang (baris `kind=cancellation_fee`).
    Aging memakai jatuh tempo invoice terbuka (`due_at`), bukan tanggal berangkat (fallback)."""
    from services.documents import OPEN_STATUS, invoice_paid_portion
    match = {"status": {"$in": list(AR_STATUSES)}, "ar_written_off_at": None}
    total_out, count = await _ar_totals(db, match)
    booking_count = count
    raw = await db.bookings.aggregate(_ar_pipeline(match) + [
        {"$sort": {"outstanding": -1}}, {"$limit": int(limit)}]).to_list(None)
    ids = [b.get("id") for b in raw]
    due = {}
    async for inv in db.invoices.find({"booking_id": {"$in": ids}, "status": {"$in": list(OPEN_STATUS)},
                                       "type": {"$ne": "cancellation_fee"}},
                                      {"_id": 0, "booking_id": 1, "due_at": 1}):
        d = inv.get("due_at")
        if d and (inv["booking_id"] not in due or str(d) < str(due[inv["booking_id"]])):
            due[inv["booking_id"]] = d
    # Anak grup multi-unit ditagih lewat invoice GRUP (booking_ids) — jatuh temponya ikut invoice itu (dulu tanggal
    # berangkat) dan barisnya membawa kode grup agar layar Piutang mengarah ke halaman grup (bukan bayar per unit).
    async for inv in db.invoices.find({"scope": "group", "booking_ids": {"$in": ids}, "status": {"$in": list(OPEN_STATUS)}},
                                      {"_id": 0, "booking_ids": 1, "due_at": 1}):
        d = inv.get("due_at")
        for bid in inv.get("booking_ids") or []:
            if d and bid in ids and (bid not in due or str(d) < str(due[bid])):
                due[bid] = d
    rows = []
    for b in raw:
        grp_fin = bool(b.get("group_code")) and (b.get("group_finance_mode") or "group") == "group"
        rows.append({
            "kind": "booking", "booking_id": b.get("id"), "code": b.get("code"),
            "customer_name": b.get("customer_name"), "status": b.get("status"),
            "total_amount": money(b.get("total_amount")), "paid_amount": money(b.get("paid_amount")),
            "outstanding": money(b.get("outstanding")), "payment_status": b.get("payment_status"),
            "start_datetime": b.get("start_datetime"),
            "due_at": due.get(b.get("id")) or b.get("start_datetime"),
            "group_id": b.get("group_id") if grp_fin else None, "group_code": b.get("group_code") if grp_fin else None,
        })
    # Sisa denda pembatalan (booking batal): ditagih lewat invoice denda — dulu tak pernah tampil di piutang.
    fee_invs = await db.invoices.find({"type": "cancellation_fee", "status": {"$in": list(OPEN_STATUS)},
                                       "archived": {"$ne": True}}, {"_id": 0}).to_list(None)
    if fee_invs:
        bks = {b["id"]: b for b in await db.bookings.find(
            {"id": {"$in": [i.get("booking_id") for i in fee_invs]}},
            {"_id": 0, "id": 1, "code": 1, "customer_name": 1, "paid_amount": 1, "start_datetime": 1}).to_list(None)}
        for inv in fee_invs:
            b = bks.get(inv.get("booking_id")) or {}
            covered = invoice_paid_portion(inv, b.get("paid_amount") or 0)
            out = money(inv.get("amount")) - covered
            if out <= 0:
                continue
            total_out += out
            count += 1
            rows.append({
                "kind": "cancellation_fee", "booking_id": inv.get("booking_id"), "invoice_id": inv.get("id"),
                "invoice_number": inv.get("number"), "code": b.get("code") or inv.get("booking_code"),
                "customer_name": b.get("customer_name") or inv.get("customer_name"), "status": "cancelled",
                "total_amount": money(inv.get("amount")), "paid_amount": covered, "outstanding": out,
                "payment_status": "denda", "start_datetime": b.get("start_datetime"),
                "due_at": inv.get("due_at") or inv.get("issued_at"),
            })
    hold_out, hold_n = await _ar_totals(db, {"status": "hold"})
    return {"total_outstanding": total_out, "count": count, "items": rows,
            "truncated": len(raw) < booking_count,
            "awaiting_dp": {"count": hold_n, "total_outstanding": hold_out}}
