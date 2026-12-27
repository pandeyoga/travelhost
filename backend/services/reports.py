"""services/reports.py — agregasi laporan (Phase 5).

Mengkombinasikan payments (revenue cash-in), expenses, bookings, customers, vehicles
menjadi ringkasan laporan: total, tren bulanan, breakdown status/kategori, top customer,
utilisasi armada. Read-only (tidak menulis DB).
"""
import re
from datetime import datetime, timezone

from core_utils import money
from services.finance import EXPENSE_CATEGORIES, accounts_receivable
from services.geo import business_month, month_range_wib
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


async def summary(db, period=None) -> dict:
    """Ringkasan laporan UNTUK PERIODE `YYYY-MM` (default bulan berjalan).

    Dulu `period` hanya dipakai sebagai label: KPI pemasukan/pengeluaran/laba, kategori biaya
    & status booking selalu total sepanjang masa, sehingga memilih "Oktober" tetap menampilkan
    angka semua bulan. Piutang, top customer & ringkasan invoice tetap posisi saat ini (snapshot).
    """
    period = period if period and _PERIOD_RE.match(str(period)) else business_month()
    in_period = month_range_wib(period)  # bulan WIB (E-27)
    # Pemasukan & biaya = SATU sumber dgn Keuangan → Laba-Rugi (services.revenue, aturan utama).
    from services import revenue as rev
    bk = await rev.load(db)
    income, costs = rev.revenue_rows(bk, bk.basis), rev.cost_rows(bk, bk.basis)
    rev_by_m, exp_by_m = rev.by_month(income), rev.by_month(costs)
    revenue_total, expense_total = rev_by_m.get(period, 0), exp_by_m.get(period, 0)
    profit_total = revenue_total - expense_total

    ar = await accounts_receivable(db)

    # Tren 6 bulan yang BERAKHIR di periode terpilih.
    months = _last_months(6, period)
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
    cat = {c: 0.0 for c in EXPENSE_CATEGORIES}
    for r in costs:
        if r["date"][:7] == period and r["category"] != "perawatan":
            cat[r["category"] if r["category"] in cat else "other"] += r["amount"]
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

    from services.finance_automation import basis_note
    return {
        "period": period,
        "basis": bk.basis, "basis_note": basis_note(bk, bk.basis),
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
