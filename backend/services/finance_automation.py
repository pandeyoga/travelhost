"""services/finance_automation.py — E5 Finance Automation.

Menutup gap finance:
  - G4: maintenance cost masuk P&L (total + alokasi per unit).
  - G5: rekonsiliasi invoice ↔ pembayaran + sinkronisasi status invoice.
  - AR collection otomatis: reminder WA (via event invoice.overdue → automation) + aging.
  - Cashflow bulanan (kas masuk vs keluar incl. maintenance) + proyeksi moving-average.

Read-only kecuali: sync_invoice_statuses (update invoices.status) & send reminder (emit event).
Reuse: services.finance (accounts_receivable, EXPENSE_CATEGORIES), services.analytics
(_month_keys/_next_months, ar_aging), services.events.emit.
"""
from datetime import datetime, timezone

from core_utils import money
from services.finance import CASH_DATE_EXPR, EXPENSE_CATEGORIES, accounts_receivable, cash_payments_match
from services.analytics import _month_keys, _next_months
from services.events import emit
from services.geo import business_month, month_range_wib, wib_month_expr


def _now():
    return datetime.now(timezone.utc)


def _month(dt_str):
    return business_month(dt_str) if dt_str else ""  # bulan WIB (E-27)


def _maint_date(m):
    """Tanggal realisasi biaya maintenance: completed_at bila ada, jika tidak created_at."""
    return m.get("completed_at") or m.get("created_at") or m.get("scheduled_date") or ""


# Biaya perawatan baru menjadi BIAYA (P&L/cashflow) saat pekerjaannya selesai. Dulu catatan
# 'scheduled'/'in_progress' (estimasi) ikut dijumlah → laba turun oleh biaya yang belum terjadi.
_MAINT_REALIZED = {"status": "done"}


# ----------------------------------------------------------------------------- P&L + maintenance
async def pl_full(db, period=None, basis: str = "cash"):
    """P&L komprehensif: revenue (cash-in) - opex - maintenance, total & per unit.
    `basis="accrual"` → varian akrual (L-22, lihat `pl_accrual`)."""
    if not period:
        period = business_month()
    if basis == "accrual":
        return await pl_accrual(db, period)

    rev_rows = await db.payments.aggregate([
        {"$match": cash_payments_match(month_range_wib(period))},
        {"$group": {"_id": None, "t": {"$sum": {"$ifNull": ["$amount", 0]}}}},
    ]).to_list(1)
    revenue = float(rev_rows[0]["t"]) if rev_rows else 0.0

    exp_rows = await db.expenses.aggregate([
        {"$match": {"created_at": month_range_wib(period)}},
        {"$group": {"_id": "$category", "amount": {"$sum": {"$ifNull": ["$amount", 0]}}}},
    ]).to_list(100)
    opex_total = sum(float(r["amount"]) for r in exp_rows)
    by_cat = {c: 0.0 for c in EXPENSE_CATEGORIES}
    for r in exp_rows:
        cat = r["_id"] if r["_id"] in EXPENSE_CATEGORIES else "other"
        by_cat[cat] += float(r["amount"])
    expense_by_category = [{"category": c, "amount": money(v)} for c, v in by_cat.items()]

    # Maintenance (fetch kecil → filter period di Python pakai tanggal efektif).
    maint = await db.maintenance_records.find(
        _MAINT_REALIZED, {"_id": 0, "vehicle_id": 1, "vehicle_name": 1, "cost": 1,
             "completed_at": 1, "created_at": 1, "scheduled_date": 1}).to_list(None)
    maint_total = 0.0
    maint_by_veh = {}
    for m in maint:
        if _month(_maint_date(m)) != period:
            continue
        c = float(m.get("cost", 0) or 0)
        maint_total += c
        maint_by_veh[m.get("vehicle_id")] = maint_by_veh.get(m.get("vehicle_id"), 0.0) + c

    total_cost = money(opex_total + maint_total)
    profit = money(revenue - total_cost)
    margin = round((profit / revenue * 100), 1) if revenue > 0 else 0.0

    # Per unit: revenue trip yang SELESAI pada periode (end_at) — dulu created_at & ikut trip
    # batal/masa depan; opex = expense yg terkait trip itu (incl. fee sopir akrual) + maintenance.
    trips = await db.trips.find(
        {"status": "completed", "end_at": month_range_wib(period)},
        {"_id": 0, "id": 1, "vehicle_id": 1, "revenue": 1}).to_list(None)
    rev_by_veh, trip_to_veh, trip_ids = {}, {}, []
    for t in trips:
        v = t.get("vehicle_id")
        rev_by_veh[v] = rev_by_veh.get(v, 0.0) + float(t.get("revenue", 0) or 0)
        trip_to_veh[t["id"]] = v
        trip_ids.append(t["id"])
    opex_by_veh = {}
    if trip_ids:
        ex_rows = await db.expenses.aggregate([
            {"$match": {"trip_id": {"$in": trip_ids}}},
            {"$group": {"_id": "$trip_id", "amount": {"$sum": {"$ifNull": ["$amount", 0]}}}},
        ]).to_list(None)
        for r in ex_rows:
            v = trip_to_veh.get(r["_id"])
            opex_by_veh[v] = opex_by_veh.get(v, 0.0) + float(r["amount"])

    vehicles = await db.vehicles.find({}, {"_id": 0, "id": 1, "name": 1, "code": 1}).to_list(1000)
    per_unit = []
    for v in vehicles:
        vid = v["id"]
        rev = money(rev_by_veh.get(vid, 0.0))
        ope = money(opex_by_veh.get(vid, 0.0))
        mnt = money(maint_by_veh.get(vid, 0.0))
        per_unit.append({
            "vehicle_id": vid, "vehicle_name": v.get("name") or v.get("code"),
            "revenue": rev, "operational_expenses": ope, "maintenance": mnt,
            "profit": money(rev - ope - mnt),
        })
    per_unit.sort(key=lambda x: -x["profit"])

    return {
        "period": period, "basis": "cash",
        "revenue": money(revenue),
        "operational_expenses": money(opex_total),
        "maintenance_cost": money(maint_total),
        "total_cost": total_cost,
        "profit": profit,
        "margin": margin,
        "expense_by_category": expense_by_category,
        "per_unit": per_unit,
    }


ACCRUAL_NOTE = ("Varian akrual (pendapatan diakui saat booking selesai; DP = uang muka/kewajiban) — "
                "perlu dikonfirmasi ke konsultan (PSAK 115/SAK EP).")


async def pl_accrual(db, period):
    """L-22/E-15: laba-rugi AKRUAL sebagai tampilan terpisah (laporan kas tetap default).

    - Pendapatan jasa = total booking `completed` yang berakhir (`end_datetime`, WIB) pada periode.
    - Pendapatan denda = denda pembatalan booking yang dibatalkan pada periode (bila tak tercatat:
      uang yang ditahan).
    - Uang muka diterima (kewajiban kontrak) per akhir periode = Σ pembayaran s.d. akhir periode milik
      booking yang belum selesai/batal pada akhir periode — BUKAN pendapatan.
    - Biaya = biaya yang sama dengan laporan kas (fee sopir akrual saat trip selesai, payroll saat
      disetujui, sewa mitra saat dikonfirmasi, perawatan saat selesai, biaya manual saat dicatat)
      + piutang yang dihapuskan pada periode.
    Perlu dikonfirmasi ke konsultan (PSAK 115/SAK EP)."""
    cash = await pl_full(db, period, basis="cash")
    rng = month_range_wib(period)
    done = await db.bookings.aggregate([
        {"$match": {"status": "completed", "end_datetime": rng}},
        {"$group": {"_id": None, "t": {"$sum": {"$ifNull": ["$total_amount", 0]}}, "n": {"$sum": 1}}},
    ]).to_list(1)
    services_rev = money(done[0]["t"]) if done else 0
    cancelled = await db.bookings.find(
        {"status": "cancelled", "cancelled_at": rng},
        {"_id": 0, "cancellation_fee": 1, "paid_amount": 1}).to_list(None)
    fee_rev = sum(money(b.get("cancellation_fee")) or max(money(b.get("paid_amount")), 0) for b in cancelled)
    wo = await db.bookings.aggregate([
        {"$match": {"ar_written_off_at": rng}},
        {"$group": {"_id": None, "t": {"$sum": {"$ifNull": ["$ar_written_off_amount", 0]}}}}]).to_list(1)
    written_off = money(wo[0]["t"]) if wo else 0
    # Uang muka diterima per akhir periode.
    end_excl = rng["$lt"]
    paid_rows = await db.payments.aggregate([
        {"$match": {"paid_at": {"$lt": end_excl}, "apply_state": {"$ne": "pending"}}},
        {"$group": {"_id": "$booking_id", "t": {"$sum": {"$ifNull": ["$amount", 0]}}}}]).to_list(None)
    paid_by = {r["_id"]: money(r["t"]) for r in paid_rows if money(r["t"]) > 0}
    deferred = 0
    if paid_by:
        async for b in db.bookings.find({"id": {"$in": list(paid_by)}},
                                        {"_id": 0, "id": 1, "status": 1, "end_datetime": 1, "cancelled_at": 1}):
            if b.get("status") == "completed" and str(b.get("end_datetime") or "") < end_excl:
                continue  # sudah diakui sebagai pendapatan
            if b.get("status") == "cancelled" and str(b.get("cancelled_at") or "") < end_excl:
                continue  # sudah menjadi denda / dikembalikan
            deferred += paid_by[b["id"]]
    revenue = services_rev + fee_rev
    total_cost = money(cash["total_cost"]) + written_off
    profit = revenue - total_cost
    return {
        **cash, "basis": "accrual", "basis_note": ACCRUAL_NOTE,
        "revenue": revenue,
        "revenue_breakdown": {"services": services_rev, "services_count": int(done[0]["n"]) if done else 0,
                              "cancellation_fees": fee_rev, "cancellation_count": len(cancelled)},
        "cash_received": cash["revenue"], "deferred_revenue": deferred, "written_off": written_off,
        "total_cost": total_cost, "profit": profit,
        "margin": round(profit / revenue * 100, 1) if revenue > 0 else 0.0,
    }


# ----------------------------------------------------------------------------- reconciliation (G5)
def _recon_status(invoice_amount, paid):
    if paid <= 0:
        return "belum"
    if paid + 0.01 < invoice_amount:
        return "sebagian"
    if paid > invoice_amount + 0.01:
        return "lebih"
    return "lunas"


def _status_from_paid(invoice_amount, paid, current):
    """Delegasi ke SSOT `documents.invoice_status_for` (L-32: dulu aturan sinkron massal ≠ per-bayar).
    E-09: invoice LUNAS tidak diturunkan otomatis; selisih tampil di rekonsiliasi untuk ditinjau."""
    from services.documents import invoice_status_for
    return invoice_status_for({"amount": invoice_amount, "status": current}, paid)


async def reconciliation(db):
    """Bandingkan tiap invoice vs BAGIAN pembayaran yang dialokasikan kepadanya
    (documents.invoice_paid_portion). Invoice batal (void) tidak direkonsiliasi.
    'lebih' = booking terbayar melebihi rentang invoice terakhirnya (kelebihan bayar nyata)."""
    from services.documents import basis_from_map, basis_map, invoice_paid_portion
    pay = await basis_map(db)  # cakupan invoice: refund pembatalan tidak "membatalkan" invoice lunas
    invoices = await db.invoices.find({"status": {"$ne": "void"}}, {"_id": 0}).to_list(None)  # L-21: tanpa potong
    bookings = await db.bookings.find({"id": {"$in": list({i.get("booking_id") for i in invoices})}},
                                      {"_id": 0, "id": 1, "code": 1, "customer_name": 1}).to_list(None)
    bk = {b["id"]: b for b in bookings}
    tops = {}  # booking → (ujung rentang tagihan tertinggi, id invoice-nya)
    def _key(i):  # H-07: invoice grup (booking_id None) berbasis Σ unit grupnya — bukan booking mana pun
        return f"group:{i.get('group_id')}" if i.get("scope") == "group" else i.get("booking_id")
    for i in invoices:
        end = float(i.get("paid_before") or 0) + float(i.get("amount") or 0)
        if end >= tops.get(_key(i), (-1.0, None))[0]:
            tops[_key(i)] = (end, i.get("id"))
    items = []
    summary = {"lunas": 0, "sebagian": 0, "belum": 0, "lebih": 0,
               "total_invoiced": 0, "total_paid": 0}
    for inv in invoices:
        amount = money(float(inv.get("amount", 0) or 0))
        bk_paid = basis_from_map(inv, pay)
        paid = invoice_paid_portion(inv, bk_paid)
        top_end, top_id = tops[_key(inv)]
        if inv.get("id") == top_id and bk_paid > top_end + 0.01:
            paid = money(paid + bk_paid - top_end)  # kelebihan bayar → invoice teratas booking
        st = _recon_status(amount, paid)
        b = bk.get(inv.get("booking_id"), {})
        items.append({
            "invoice_id": inv.get("id"), "number": inv.get("number"),
            "booking_id": inv.get("booking_id"), "booking_code": b.get("code") or inv.get("booking_code"),
            "customer_name": b.get("customer_name") or inv.get("customer_name"), "group_id": inv.get("group_id"),
            "invoice_amount": amount, "paid": paid, "diff": money(paid - amount),
            "recon_status": st, "invoice_status": inv.get("status"), "due_at": inv.get("due_at"),
        })
        summary[st] += 1
        summary["total_invoiced"] = money(summary["total_invoiced"] + amount)
        summary["total_paid"] = money(summary["total_paid"] + paid)
    items.sort(key=lambda x: (x["recon_status"] == "lunas", x["number"] or ""))
    summary["mismatched"] = summary["sebagian"] + summary["belum"] + summary["lebih"]
    return {"items": items, "summary": summary}


async def sync_invoice_statuses(db):
    """Update invoices.status mengikuti pembayaran (paid/partial/sent|draft) + buku alokasi (L-32)."""
    from core_utils import now_iso
    from services.documents import basis_from_map, basis_map, invoice_paid_portion, invoice_status_for, record_allocation
    pay = await basis_map(db)
    # Invoice batal TIDAK disentuh (dulu sinkron menghidupkan 'void' jadi 'sent'/'paid').
    invoices = await db.invoices.find({"status": {"$ne": "void"}},
                                      {"_id": 0, "id": 1, "amount": 1, "booking_id": 1, "status": 1,
                                       "number": 1, "paid_before": 1, "type": 1, "allocated_amount": 1,
                                       "paid_at": 1, "scope": 1, "booking_ids": 1, "group_id": 1,
                                       "sent_at": 1, "issued_at": 1}).to_list(None)
    # E-09: invoice booking BATAL tidak disinkronkan ulang — statusnya ditetapkan saat pembatalan
    # (void tagihan terbuka, invoice denda berstatus jujur); invoice denda diselaraskan lewat pembayarannya.
    cancelled = set(await db.bookings.distinct("id", {"status": "cancelled",
                                                       "id": {"$in": [i.get("booking_id") for i in invoices]}}))
    invoices = [i for i in invoices if i.get("booking_id") not in cancelled or i.get("type") == "cancellation_fee"]
    updated = []
    for inv in invoices:
        paid = money(invoice_paid_portion(inv, basis_from_map(inv, pay)))  # H-07: grup = Σ unit
        new_status = invoice_status_for(inv, paid)
        if new_status != inv.get("status") or money(inv.get("allocated_amount")) != paid:
            alloc = await record_allocation(db, inv, paid, source="mass_sync")  # L-32: entri append-only
            # L-32: `paid_at` diisi juga oleh sinkron massal (dulu hanya sinkron per-bayar).
            patch = {"allocated_amount": alloc}
            if new_status != inv.get("status"):
                patch.update({"status": new_status, "reconciled_at": now_iso(),
                              "paid_at": (inv.get("paid_at") or now_iso()) if new_status == "paid" else None})
            await db.invoices.update_one({"id": inv["id"], "status": inv.get("status")}, {"$set": patch})
            if new_status != inv.get("status"):
                updated.append({"invoice_id": inv["id"], "number": inv.get("number"),
                                "from": inv.get("status"), "to": new_status})
    return {"updated_count": len(updated), "updated": updated}


# ----------------------------------------------------------------------------- cashflow + proyeksi
OPENING_KEY = "cash_opening_balance"


async def get_opening_balance(db) -> dict:
    """L-20: saldo kas+bank awal (diisi owner) pada awal bulan `as_of` (YYYY-MM). None bila belum diisi."""
    doc = await db.settings.find_one({"key": OPENING_KEY}, {"_id": 0}) or {}
    val = doc.get("value") or {}
    if val.get("as_of") and val.get("amount") is not None:
        return {"amount": money(val["amount"]), "as_of": str(val["as_of"])[:7]}
    return None


async def cashflow(db, months_back=6, horizon=3):
    """Arus kas bulanan (basis kas).

    Kas MASUK = pembayaran pelanggan bernilai kas (bukan potongan PPh 23, L-23); pembalik salah catat
    (L-18) mengurangi kas masuk. Kas KELUAR = biaya dibayar + pencairan fee sopir + pelunasan ke mitra
    (`partner_settlements.paid_at`, L-20/L-12 — dulu dibaca dari expense sewa mitra saat DIKONFIRMASI)
    + perawatan selesai + refund pelanggan saat DITRANSFER (L-19).
    L-20: "saldo" hanya saldo kas bila saldo awal diisi owner (`opening_balance`); tanpa itu nilainya
    net kumulatif jendela (`balance_basis="cumulative_net"`)."""
    months = _month_keys(months_back)
    cash_date = {"$ifNull": [{"$cond": [{"$eq": ["$refund_status", "paid"]}, "$refund_paid_at", "$paid_at"]}, ""]}
    pay_rows = await db.payments.aggregate([
        # Non-kas: potongan PPh 23 (L-23, `cash_effect` False lama / "none") & realokasi antar-unit grup (H-10).
        {"$match": {"cash_effect": {"$nin": [False, "none"]}, "apply_state": {"$ne": "pending"},
                    "$or": [{"type": {"$ne": "refund"}}, {"refund_status": None}, {"refund_status": "paid"}]}},
        {"$group": {"_id": {"m": wib_month_expr(cash_date), "refund": {"$eq": ["$type", "refund"]}},
                    "t": {"$sum": {"$ifNull": ["$amount", 0]}}}},
    ]).to_list(None)
    cin, cout = {}, {}
    for r in pay_rows:
        k = r["_id"]["m"]
        if r["_id"]["refund"]:  # refund = payment negatif → kas KELUAR
            cout[k] = cout.get(k, 0.0) + abs(float(r["t"]))
        else:
            cin[k] = cin.get(k, 0.0) + float(r["t"])
    # H-04: TITIPAN grup (uang diterima, belum dialokasikan ke unit) = kas masuk pada bulan transfernya;
    # pengembalian titipan = kas KELUAR pada bulan refund. Σ kas grup = Σ group_payments.
    # L-18: pembalik penerimaan salah catat → titipan yang dibalik MENGURANGI kas masuk pada bulan pembalik
    # (penerimaan asal tetap menghitungnya di bulannya: `titipan_reversed`), sejajar baris unit pembaliknya.
    # Pengembalian titipan = kas keluar saat DITRANSFER (`refund_paid_at`, L-19); yang masih `pending` belum kas.
    tit_rows = await db.group_payments.aggregate([
        {"$match": {"$or": [{"kind": "receipt"},
                            {"kind": "refund", "source": "titipan", "state": "applied", "refund_status": {"$ne": "pending"}},
                            {"kind": "reversal", "state": "applied"}]}},
        {"$group": {"_id": {"m": wib_month_expr(CASH_DATE_EXPR), "kind": "$kind"},
                    "t": {"$sum": {"$switch": {"branches": [
                        {"case": {"$eq": ["$kind", "receipt"]},
                         "then": {"$add": [{"$ifNull": ["$unapplied_amount", 0]}, {"$ifNull": ["$titipan_refunded", 0]},
                                           {"$ifNull": ["$titipan_reversed", 0]}]}},
                        {"case": {"$eq": ["$kind", "reversal"]},
                         "then": {"$multiply": [-1, {"$ifNull": ["$titipan_reversed", 0]}]}}],
                        "default": {"$ifNull": ["$amount", 0]}}}}}},
    ]).to_list(None)
    for r in tit_rows:
        k = r["_id"]["m"]
        if r["_id"]["kind"] in ("receipt", "reversal"):
            cin[k] = cin.get(k, 0.0) + float(r["t"])
        else:
            cout[k] = cout.get(k, 0.0) + abs(float(r["t"]))
    # L-18: KREDIT PELANGGAN (lebih bayar booking tunggal) — pola sama dgn titipan grup: kas masuk pada tanggal
    # diterima = sisa + yang dikembalikan (bagian yang dipakai sudah menjadi baris `payments` bertanggal sama);
    # pengembalian kredit = kas keluar pada tanggal pengembalian.
    cc_rows = await db.customer_credits.aggregate([
        {"$match": {"$or": [{"kind": "overpay"}, {"kind": "refund", "state": "applied"}]}},
        {"$group": {"_id": {"m": wib_month_expr({"$ifNull": ["$paid_at", ""]}), "kind": "$kind"},
                    "t": {"$sum": {"$cond": [{"$eq": ["$kind", "overpay"]},
                                             {"$add": [{"$ifNull": ["$remaining", 0]}, {"$ifNull": ["$refunded", 0]}]},
                                             {"$ifNull": ["$amount", 0]}]}}}},
    ]).to_list(None)
    for r in cc_rows:
        k = r["_id"]["m"]
        if r["_id"]["kind"] == "overpay":
            cin[k] = cin.get(k, 0.0) + float(r["t"])
        else:
            cout[k] = cout.get(k, 0.0) + abs(float(r["t"]))
    # KAS keluar = uang yang benar-benar keluar (basis kas). Dulu semua expense dihitung pada
    # created_at → akrual payroll yang BELUM dibayar ikut jadi kas keluar.
    #  - expense biasa (tanpa flag `paid`)            → tanggal dibuat
    #  - akrual payroll (`paid` True/False)           → hanya bila lunas, pada paid_at
    #  - akrual fee sopir (source=driver_fee)         → DILEWATI; kasnya = pencairan di bawah
    #  - COGS sewa mitra (subcharter_id)              → DILEWATI; kasnya = pelunasan mitra di bawah
    exp_rows = await db.expenses.aggregate([
        {"$match": {"source": {"$ne": "driver_fee"}, "paid": {"$ne": False},
                    "subcharter_id": {"$in": [None, ""]}}},
        {"$group": {"_id": wib_month_expr({"$ifNull": ["$paid_at", {"$ifNull": ["$created_at", ""]}]}),
                    "t": {"$sum": {"$ifNull": ["$amount", 0]}}}},
    ]).to_list(None)
    for r in exp_rows:
        cout[r["_id"]] = cout.get(r["_id"], 0.0) + float(r["t"])
    # Pencairan fee sopir model baru (tanpa expense sendiri; model lama ber-expense_id sudah
    # terhitung di atas).
    wd_rows = await db.driver_withdrawals.aggregate([
        {"$match": {"status": "paid", "expense_id": {"$in": [None, ""]}}},
        {"$group": {"_id": wib_month_expr({"$ifNull": ["$paid_at", ""]}),
                    "t": {"$sum": {"$ifNull": ["$amount", 0]}}}},
    ]).to_list(None)
    for r in wd_rows:
        cout[r["_id"]] = cout.get(r["_id"], 0.0) + float(r["t"])
    st_rows = await db.partner_settlements.aggregate([
        {"$group": {"_id": wib_month_expr({"$ifNull": ["$paid_at", {"$ifNull": ["$created_at", ""]}]}),
                    "t": {"$sum": {"$ifNull": ["$amount", 0]}}}},
    ]).to_list(None)
    for r in st_rows:
        cout[r["_id"]] = cout.get(r["_id"], 0.0) + float(r["t"])
    # maintenance per bulan (tanggal efektif)
    maint = await db.maintenance_records.find(_MAINT_REALIZED, {"_id": 0, "cost": 1, "completed_at": 1, "created_at": 1, "scheduled_date": 1}).to_list(None)
    for m in maint:
        mk = _month(_maint_date(m))
        cout[mk] = cout.get(mk, 0.0) + float(m.get("cost", 0) or 0)

    def net_of(k):
        return money(cin.get(k, 0.0) - cout.get(k, 0.0))

    opening = await get_opening_balance(db)
    balance = 0.0
    if opening:
        all_keys = set(cin) | set(cout)
        if opening["as_of"] <= months[0]:
            balance = opening["amount"] + sum(net_of(k) for k in all_keys if opening["as_of"] <= k < months[0])
        else:
            balance = opening["amount"] - sum(net_of(k) for k in all_keys if months[0] <= k < opening["as_of"])
    balance = money(balance)
    rows = []
    nets = []
    for k in months:
        inflow = money(cin.get(k, 0.0))
        outflow = money(cout.get(k, 0.0))
        net = money(inflow - outflow)
        balance = money(balance + net)
        nets.append(net)
        rows.append({"month": k, "cash_in": inflow, "cash_out": outflow, "net": net, "balance": balance})

    window = min(3, len(nets) or 1)
    fc_keys = _next_months(months[-1], horizon)
    work = list(nets)
    projection = []
    bal = balance
    for k in fc_keys:
        tail = work[-window:] if window else work[-1:]
        pred = money(sum(tail) / len(tail)) if tail else 0.0
        bal = money(bal + pred)
        projection.append({"month": k, "net": pred, "balance": bal})
        work.append(pred)

    pending_refunds = await db.payments.aggregate([
        {"$match": {"type": "refund", "refund_status": "pending"}},
        {"$group": {"_id": None, "t": {"$sum": "$amount"}, "n": {"$sum": 1}}}]).to_list(1)
    tit_pending = await db.group_payments.aggregate([
        {"$match": {"kind": "refund", "source": "titipan", "state": "applied", "refund_status": "pending"}},
        {"$group": {"_id": None, "t": {"$sum": "$amount"}, "n": {"$sum": 1}}}]).to_list(1)
    if tit_pending:
        base = pending_refunds[0] if pending_refunds else {"t": 0, "n": 0}
        pending_refunds = [{"t": base["t"] + tit_pending[0]["t"], "n": base["n"] + tit_pending[0]["n"]}]
    return {"months": rows, "projection": projection, "window": window,
            "ending_balance": balance, "opening_balance": opening,
            "balance_basis": "opening_balance" if opening else "cumulative_net",
            "pending_refunds": {"count": int(pending_refunds[0]["n"]) if pending_refunds else 0,
                                "amount": abs(money(pending_refunds[0]["t"])) if pending_refunds else 0}}


# ----------------------------------------------------------------------------- AR collection
def _age_days(start_dt):
    try:
        d = datetime.fromisoformat(str(start_dt).replace("Z", "+00:00"))
        return (_now() - d).days
    except Exception:
        return 0


async def ar_overdue(db):
    """Item AR yang sudah lewat JATUH TEMPO (invoice terbuka; fallback tanggal berangkat) — kandidat
    reminder. L-17: dulu usia dihitung dari keberangkatan & memuat permintaan `pending`."""
    ar = await accounts_receivable(db)
    items = [dict(i, age_days=_age_days(i.get("due_at") or i.get("start_datetime"))) for i in ar["items"]]
    overdue = [i for i in items if i["age_days"] >= 0]
    overdue.sort(key=lambda x: -x["age_days"])
    return {"total_outstanding": ar["total_outstanding"], "count": len(overdue),
            "all_count": ar["count"], "items": overdue}


async def _reminder_payload(db, booking_id):
    b = await db.bookings.find_one({"id": booking_id}, {"_id": 0}) or {}
    phone = b.get("customer_phone") or ""
    if not phone and b.get("customer_id"):
        cust = await db.customers.find_one({"id": b["customer_id"]}, {"_id": 0, "phone": 1}) or {}
        phone = cust.get("phone", "")
    from services.documents import OPEN_STATUS, invoice_paid_portion
    if b.get("status") == "cancelled":
        # L-06: booking batal → yang ditagih hanya sisa denda pembatalan (invoice denda terbuka).
        inv = await db.invoices.find_one({"booking_id": booking_id, "type": "cancellation_fee",
                                          "status": {"$in": list(OPEN_STATUS)}}, {"_id": 0}) or {}
        outstanding = money(inv.get("amount")) - invoice_paid_portion(inv, b.get("paid_amount") or 0) if inv else 0
    else:
        # A2-24: nomor invoice TERBUKA (dulu invoice apa pun, termasuk void).
        inv = await db.invoices.find_one({"booking_id": booking_id, "status": {"$in": list(OPEN_STATUS)}},
                                         {"_id": 0, "number": 1}, sort=[("created_at", -1)]) or {}
        outstanding = money(float(b.get("total_amount", 0) or 0) - float(b.get("paid_amount", 0) or 0))
    return {
        "booking_id": booking_id, "code": b.get("code"),
        "customer_id": b.get("customer_id"), "customer_name": b.get("customer_name"),
        "phone": phone, "number": inv.get("number") or b.get("code"),
        "amount": outstanding,
    }


async def send_ar_reminder(db, booking_id):
    """Kirim reminder tagih (emit invoice.overdue → automation → WA mock).

    dedupe_key unik+non-null (hindari tabrakan index unik `dedupe_key`; null hanya
    boleh 1 baris) — reminder boleh dikirim berulang (timestamp + uuid).
    """
    import uuid
    from core_utils import now_iso
    payload = await _reminder_payload(db, booking_id)
    dkey = f"ar_reminder:{booking_id}:{now_iso()}:{uuid.uuid4().hex[:8]}"
    ev = await emit(db, "invoice.overdue", payload, source="finance:ar_collection",
                    ref_type="booking", ref_id=booking_id, dedupe_key=dkey)
    return {"sent": bool(ev), "runs": (ev or {}).get("runs_created", 0),
            "customer_name": payload["customer_name"], "phone": payload["phone"],
            "amount": payload["amount"]}


async def send_bulk_ar_reminders(db):
    overdue = await ar_overdue(db)
    results = []
    for item in overdue["items"]:
        r = await send_ar_reminder(db, item["booking_id"])
        results.append({"booking_id": item["booking_id"], **r})
    sent = sum(1 for r in results if r["sent"])
    return {"attempted": len(results), "sent": sent, "results": results}


# ----------------------------------------------------------------------------- assemble report
async def assemble_finance_report(db, period=None):
    from services.analytics import ar_aging
    pl = await pl_full(db, period)
    return {
        "period": pl["period"],
        "pl": pl,
        "ar_aging": await ar_aging(db),
        "cashflow": await cashflow(db, months_back=6, horizon=3),
        "reconciliation": (await reconciliation(db))["summary"],
    }
