"""services/reports.py — agregasi laporan (Phase 5).

Mengkombinasikan payments (revenue cash-in), expenses, bookings, customers, vehicles
menjadi ringkasan laporan: total, tren bulanan, breakdown status/kategori, top customer,
utilisasi armada. Read-only (tidak menulis DB).
"""
import re
from datetime import datetime, timezone

from core_utils import money
from services.finance import (CASH_DATE_EXPR, CASH_PAYMENTS_BASE, EXPENSE_CATEGORIES, _agg_sum,
                              accounts_receivable, cash_payments_match)
from services.geo import business_month, month_range_wib, wib_month_expr
from services.statuses import BOOKING_STATUSES, TXN_KEY_EXPR

_PERIOD_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
# L-62/L-64: himpunan status dari kamus SSOT (services.statuses) — dulu salinan lokal
# ("draft", "confirmed", …) tanpa `pending`/`hold` sehingga booking menunggu ACC/DP hilang dari
# laporan per status, sementara `draft` (tak pernah ditulis) tampil sebagai baris nol.


def _last_months(n: int, end: str = None):
    now = datetime.now(timezone.utc)
    y, m = (int(end[:4]), int(end[5:7])) if end else (now.year, now.month)
    keys = []
    for _ in range(n):
        keys.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    return list(reversed(keys))


async def _maintenance_by_month(db) -> dict:
    """Biaya perawatan SELESAI per bulan (tanggal selesai) — SSOT finance_automation."""
    from services.finance_automation import _MAINT_REALIZED, _maint_date, _month
    out = {}
    async for m in db.maintenance_records.find(_MAINT_REALIZED, {"_id": 0, "cost": 1, "completed_at": 1,
                                                                 "created_at": 1, "scheduled_date": 1}):
        k = _month(_maint_date(m))
        out[k] = out.get(k, 0.0) + float(m.get("cost", 0) or 0)
    return out


async def summary(db, period=None) -> dict:
    """Ringkasan laporan UNTUK PERIODE `YYYY-MM` (default bulan berjalan).

    Dulu `period` hanya dipakai sebagai label: KPI pemasukan/pengeluaran/laba, kategori biaya
    & status booking selalu total sepanjang masa, sehingga memilih "Oktober" tetap menampilkan
    angka semua bulan. Piutang, top customer & ringkasan invoice tetap posisi saat ini (snapshot).
    """
    period = period if period and _PERIOD_RE.match(str(period)) else business_month()
    in_period = month_range_wib(period)  # bulan WIB (E-27)
    # Totalan via aggregation server-side (tanpa memuat semua dokumen ke memori).
    # Pemasukan = definisi KAS yang sama dgn Keuangan → Laba-Rugi (tanpa non-kas PPh 23/realokasi,
    # refund saat ditransfer, tanpa baris `pending`) — dulu Σ semua baris payments sehingga angka beda.
    revenue_total = await _agg_sum(db, "payments", cash_payments_match(in_period))
    # Biaya = pengeluaran + perawatan SELESAI (definisi sama dgn Keuangan → Laba-Rugi/pl_full).
    maint_by_m = await _maintenance_by_month(db)
    expense_total = await _agg_sum(db, "expenses", {"created_at": in_period}) + maint_by_m.get(period, 0.0)
    profit_total = money(revenue_total - expense_total)

    ar = await accounts_receivable(db)

    # Tren 6 bulan yang BERAKHIR di periode terpilih — group by bulan (YYYY-MM) di DB.
    months = _last_months(6, period)
    rev_rows = await db.payments.aggregate([
        {"$match": CASH_PAYMENTS_BASE},
        {"$group": {"_id": wib_month_expr(CASH_DATE_EXPR),
                    "t": {"$sum": {"$ifNull": ["$amount", 0]}}}},
    ]).to_list(1000)
    exp_rows_m = await db.expenses.aggregate([
        {"$group": {"_id": wib_month_expr({"$ifNull": ["$created_at", ""]}),
                    "t": {"$sum": {"$ifNull": ["$amount", 0]}}}},
    ]).to_list(1000)
    rev_by_m = {r["_id"]: float(r["t"]) for r in rev_rows}
    exp_by_m = {r["_id"]: float(r["t"]) + maint_by_m.get(r["_id"], 0.0) for r in exp_rows_m}
    for k, v in maint_by_m.items():
        exp_by_m.setdefault(k, v)
    revenue_by_month = [
        {"month": k, "revenue": money(rev_by_m.get(k, 0.0)), "expenses": money(exp_by_m.get(k, 0.0)),
         "profit": money(rev_by_m.get(k, 0.0) - exp_by_m.get(k, 0.0))}
        for k in months
    ]

    # Breakdown status booking + utilisasi armada — via aggregation.
    # `count` = unit (dokumen booking, metrik operasional); `transactions` = transaksi
    # (rombongan N unit = 1, L-65). Status di luar kamus dilaporkan apa adanya (tidak hilang).
    status_rows = await db.bookings.aggregate([
        {"$match": {"start_datetime": in_period}},
        {"$group": {"_id": "$status", "c": {"$sum": 1}, "t": {"$addToSet": TXN_KEY_EXPR}}},
    ]).to_list(100)
    status_count = {s: [0, 0] for s in BOOKING_STATUSES}
    for r in status_rows:
        status_count[r["_id"] or "-"] = [r["c"], len(r.get("t") or [])]
    bookings_by_status = [{"status": s, "count": c[0], "transactions": c[1]}
                          for s, c in status_count.items()]

    transactions_vs_units = await txn_vs_units(db, in_period)

    util_rows = await db.bookings.aggregate([
        {"$match": {"status": {"$ne": "cancelled"}, "vehicle_id": {"$ne": None},
                    "start_datetime": in_period}},
        {"$group": {"_id": "$vehicle_id", "vehicle_name": {"$first": "$vehicle_name"}, "bookings": {"$sum": 1}}},
        {"$sort": {"bookings": -1}},
    ]).to_list(1000)
    fleet_utilization = [
        {"vehicle_name": r.get("vehicle_name") or r["_id"], "bookings": r["bookings"]} for r in util_rows
    ]

    # Breakdown kategori pengeluaran — group by category.
    cat_rows = await db.expenses.aggregate([
        {"$match": {"created_at": in_period}},
        {"$group": {"_id": "$category", "amount": {"$sum": {"$ifNull": ["$amount", 0]}}}},
    ]).to_list(100)
    cat = {c: 0.0 for c in EXPENSE_CATEGORIES}
    for r in cat_rows:
        c = r["_id"] if r["_id"] in cat else "other"
        cat[c] += float(r["amount"])
    expense_by_category = [{"category": c, "amount": money(v)} for c, v in cat.items()]

    # Top customer — sort + limit di DB (bukan muat 5000 lalu sort di Python).
    customers = await db.customers.find(
        {}, {"_id": 0, "id": 1, "name": 1, "lifetime_value": 1}
    ).sort("lifetime_value", -1).to_list(5)
    from services.growth import completed_txn_counts
    trips = await completed_txn_counts(db, [c.get("id") for c in customers])  # L-62: turunan
    top_customers = [
        {"name": c.get("name"), "lifetime_value": money(float(c.get("lifetime_value", 0) or 0)),
         "total_trips": trips.get(c.get("id"), 0)}
        for c in customers
    ]

    # Ringkasan invoice — group by status.
    inv_rows = await db.invoices.aggregate([
        {"$group": {"_id": "$status", "c": {"$sum": 1}}},
    ]).to_list(100)
    inv_by = {r["_id"]: r["c"] for r in inv_rows}
    invoice_summary = {
        "count": sum(inv_by.values()),
        "draft": inv_by.get("draft", 0),
        "sent": inv_by.get("sent", 0),
        "paid": inv_by.get("paid", 0),
    }

    return {
        "period": period,
        "revenue_total": money(revenue_total),
        "expense_total": money(expense_total),
        "profit_total": profit_total,
        "outstanding_ar": ar["total_outstanding"],
        "ar_count": ar["count"],
        "revenue_by_month": revenue_by_month,
        "bookings_by_status": bookings_by_status,
        "expense_by_category": expense_by_category,
        "top_customers": top_customers,
        "fleet_utilization": fleet_utilization,
        "invoices": invoice_summary,
        "transactions_vs_units": transactions_vs_units,
    }


async def txn_vs_units(db, in_period: dict) -> dict:
    """Laporan "transaksi vs unit" (L-65/C-11, KP-34 "keduanya"): booking non-batal yang BERANGKAT pada
    periode, dihitung per TRANSAKSI (rombongan GRP N unit = 1, kunci `TXN_KEY_EXPR`) dan per UNIT (dokumen
    booking — basis utilisasi armada), dipecah tunggal vs grup, dengan nilai Σ total_amount. Baca-saja."""
    is_group = {"$cond": [{"$gt": ["$group_id", ""]}, 1, 0]}
    rows = await db.bookings.aggregate([
        {"$match": {"start_datetime": in_period, "status": {"$ne": "cancelled"}}},
        {"$group": {"_id": TXN_KEY_EXPR, "u": {"$sum": 1}, "g": {"$max": is_group},
                    "v": {"$sum": {"$ifNull": ["$total_amount", 0]}}}},
        {"$group": {"_id": "$g", "txn": {"$sum": 1}, "units": {"$sum": "$u"}, "value": {"$sum": "$v"}}},
    ]).to_list(5)
    by = {int(r["_id"] or 0): r for r in rows}
    single, group = by.get(0, {}), by.get(1, {})

    def part(r):
        return {"transactions": int(r.get("txn", 0)), "units": int(r.get("units", 0)),
                "value": round(float(r.get("value", 0) or 0), 2)}
    s_part, g_part = part(single), part(group)
    txn = s_part["transactions"] + g_part["transactions"]
    units = s_part["units"] + g_part["units"]
    value = s_part["value"] + g_part["value"]
    return {"transactions": txn, "units": units, "value": round(value, 2),
            "single": s_part, "group": g_part,
            "avg_units_per_group": round(g_part["units"] / g_part["transactions"], 2) if g_part["transactions"] else 0,
            "avg_value_per_transaction": round(value / txn, 2) if txn else 0,
            "group_unit_share_pct": round(g_part["units"] / units * 100, 1) if units else 0}
