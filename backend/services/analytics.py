"""services/analytics.py — E4 BI & Management Cockpit (read-only aggregations).

Tidak menulis DB (kecuali set_marketing_spend ke `settings`). Semua berbasis rentang
tanggal (start/end ISO YYYY-MM-DD) + pembanding periode sebelumnya. Reuse helper finance.

Panel: exec KPI (+delta), sales funnel (cohort lead), channel mix + ROAS/CPL/CAC
(ad-spend manual dari settings.marketing_spend), fleet ROI/utilisasi, driver performance,
AR aging buckets, retention/cohort, forecast moving-average.
"""
from datetime import datetime, timedelta, timezone

from core_utils import money
from services.finance import CASH_DATE_EXPR, CASH_PAYMENTS_BASE, accounts_receivable
from services.attribution import channel_label as _channel_label
from services.geo import business_date, wib_month_expr
from services.statuses import BOOKING_REVENUE, TXN_KEY_EXPR, txn_key

# Progres tahap lead (untuk funnel cohort monotonic).
STAGE_RANK = {"new": 0, "contacted": 1, "quoted": 2, "negotiation": 3, "won": 4, "lost": 0}
DEFAULT_CHANNELS = ["website", "whatsapp", "manual", "meta_ads", "google_ads", "instagram", "tiktok"]


# ----------------------------------------------------------------------------- range
def _today():
    return business_date()  # hari WIB (E-45)


def parse_range(days=None, start=None, end=None):
    """Kembalikan dict rentang sekarang + sebelumnya (string YYYY-MM-DD, end eksklusif)."""
    today = _today()
    if start and end:
        try:
            s = datetime.fromisoformat(start).date()
            e = datetime.fromisoformat(end).date()
        except Exception:
            s, e = today - timedelta(days=29), today
        if e < s:
            s, e = e, s
        length = (e - s).days + 1
    else:
        length = int(days or 30)
        if length <= 0:
            length = 30
        e = today
        s = today - timedelta(days=length - 1)
    end_excl = e + timedelta(days=1)
    prev_start = s - timedelta(days=length)
    return {
        "start": s.isoformat(), "end": e.isoformat(), "end_excl": end_excl.isoformat(),
        "prev_start": prev_start.isoformat(), "prev_end_excl": s.isoformat(),
        "days": length,
        "label": f"{s.isoformat()} \u2192 {e.isoformat()}",
    }


def _rmatch(field, s, e_excl):
    return {field: {"$gte": s, "$lt": e_excl}}


async def _sum(db, coll, field, match):
    rows = await db[coll].aggregate([
        {"$match": match},
        {"$group": {"_id": None, "t": {"$sum": {"$ifNull": [f"${field}", 0]}}}},
    ]).to_list(1)
    return float(rows[0]["t"]) if rows else 0.0


async def _count(db, coll, match):
    return await db[coll].count_documents(match)


def _delta(cur, prev):
    cur = float(cur or 0)
    prev = float(prev or 0)
    if prev == 0:
        return 100.0 if cur > 0 else 0.0
    return round((cur - prev) / prev * 100, 1)


# ----------------------------------------------------------------------------- KPIs
async def _maint_cost(db, s, e_excl) -> float:
    """Biaya perawatan SELESAI pada rentang (SSOT finance_automation, sama dgn Laporan Keuangan).
    Dulu BI Cockpit mengabaikannya: laba BI Rp 1,23 jt vs Laporan Keuangan Rp -620 rb utk periode sama."""
    from services.finance_automation import _MAINT_REALIZED, _maint_date
    from services.geo import parse_iso
    lo, hi = parse_iso(s), parse_iso(e_excl)
    total = 0.0
    async for m in db.maintenance_records.find(_MAINT_REALIZED, {"_id": 0, "cost": 1, "completed_at": 1,
                                                                 "created_at": 1, "scheduled_date": 1}):
        d = parse_iso(_maint_date(m))
        if d and lo <= d < hi:
            total += float(m.get("cost", 0) or 0)
    return total


async def _kpis_for(db, s, e_excl):
    revenue = await _sum(db, "payments", "amount", _rmatch("paid_at", s, e_excl))
    expenses = await _sum(db, "expenses", "amount", _rmatch("created_at", s, e_excl)) + await _maint_cost(db, s, e_excl)
    # L-65: "jumlah pesanan" = TRANSAKSI (rombongan N unit = 1); `units` tetap per dokumen unit.
    bk_rows = await db.bookings.aggregate([
        {"$match": {**_rmatch("created_at", s, e_excl), "status": {"$ne": "cancelled"}}},
        {"$group": {"_id": TXN_KEY_EXPR, "u": {"$sum": 1}}},
        {"$group": {"_id": None, "txn": {"$sum": 1}, "units": {"$sum": "$u"}}},
    ]).to_list(1)
    bookings = int(bk_rows[0]["txn"]) if bk_rows else 0
    units = int(bk_rows[0]["units"]) if bk_rows else 0
    leads = await _count(db, "leads", _rmatch("created_at", s, e_excl))
    won = await _count(db, "leads", {**_rmatch("created_at", s, e_excl), "stage": "won"})
    profit = money(revenue - expenses)
    return {
        "revenue": money(revenue),
        "expenses": money(expenses),
        "profit": profit,
        "margin": round((profit / revenue * 100), 1) if revenue > 0 else 0.0,
        "bookings": bookings,
        "booking_units": units,
        "leads": leads,
        "won": won,
        "conversion_rate": round((won / leads * 100), 1) if leads > 0 else 0.0,
        "avg_booking_value": money((revenue / bookings)) if bookings > 0 else 0.0,
    }


async def summary_kpis(db, rng):
    cur = await _kpis_for(db, rng["start"], rng["end_excl"])
    prev = await _kpis_for(db, rng["prev_start"], rng["prev_end_excl"])
    ar = await accounts_receivable(db)
    metrics = {}
    for k, v in cur.items():
        metrics[k] = {"value": v, "prev": prev.get(k, 0), "delta_pct": _delta(v, prev.get(k, 0))}
    metrics["outstanding_ar"] = {"value": ar["total_outstanding"], "prev": None, "delta_pct": None}
    metrics["ar_count"] = {"value": ar["count"], "prev": None, "delta_pct": None}
    return {"range": rng, "metrics": metrics}


# ----------------------------------------------------------------------------- funnel
async def funnel(db, rng):
    match = _rmatch("created_at", rng["start"], rng["end_excl"])
    docs = await db.leads.find(match, {"_id": 0, "stage": 1, "converted_customer_id": 1}).to_list(5000)
    total = len(docs)
    contacted = sum(1 for d in docs if STAGE_RANK.get(d.get("stage"), 0) >= 1)
    quoted = sum(1 for d in docs if STAGE_RANK.get(d.get("stage"), 0) >= 2)
    won = sum(1 for d in docs if d.get("stage") == "won")
    converted = sum(1 for d in docs if d.get("converted_customer_id"))

    def rate(a, b):
        return round((a / b * 100), 1) if b > 0 else 0.0

    stages = [
        {"key": "lead", "label": "Lead Masuk", "count": total, "rate": 100.0},
        {"key": "contacted", "label": "Dihubungi", "count": contacted, "rate": rate(contacted, total)},
        {"key": "quotation", "label": "Penawaran", "count": quoted, "rate": rate(quoted, total)},
        {"key": "won", "label": "Menang (Deal)", "count": won, "rate": rate(won, total)},
    ]
    return {"range": rng, "stages": stages, "bookings_from_leads": converted,
            "overall_conversion": rate(won, total)}


# ----------------------------------------------------------------------------- channels
def _lead_channel(ld):
    # E-ADS: kelompokkan per channel ber-atribusi; fallback ke source lalu 'lainnya'
    return ld.get("channel") or ld.get("source") or "lainnya"


async def _realized_by_lead(db, leads):
    """L-62: pendapatan NYATA per lead = nilai booking (status confirmed/ongoing/completed) milik
    pelanggan hasil lead itu, yang dibuat SETELAH lead masuk (atribusi lead terakhir sebelum
    booking). Pelanggan dikenali lewat `converted/linked_customer_id` atau telepon ter-normalisasi.
    Return {lead_id: {"revenue", "paid", "orders": set(kunci transaksi)}}."""
    by_cust, by_phone = {}, {}
    for ld in leads:
        cid = ld.get("converted_customer_id") or ld.get("linked_customer_id")
        if cid:
            by_cust.setdefault(cid, []).append(ld)
        elif ld.get("phone_normalized"):
            by_phone.setdefault(ld["phone_normalized"], []).append(ld)
    if by_phone:
        async for c in db.customers.find({"phone_normalized": {"$in": list(by_phone)}},
                                         {"_id": 0, "id": 1, "phone_normalized": 1}):
            by_cust.setdefault(c["id"], []).extend(by_phone.get(c["phone_normalized"], []))
    if not by_cust:
        return {}
    for lst in by_cust.values():
        lst.sort(key=lambda x: x.get("created_at") or "")
    out = {}
    async for b in db.bookings.find(
            {"customer_id": {"$in": list(by_cust)}, "status": {"$in": list(BOOKING_REVENUE)}},
            {"_id": 0, "id": 1, "group_id": 1, "customer_id": 1, "created_at": 1,
             "total_amount": 1, "paid_amount": 1}):
        cands = [ld for ld in by_cust.get(b.get("customer_id"), [])
                 if (ld.get("created_at") or "") <= (b.get("created_at") or "")]
        if not cands:
            continue
        agg = out.setdefault(cands[-1]["id"], {"revenue": 0, "paid": 0, "orders": set()})
        agg["revenue"] += money(b.get("total_amount"))
        agg["paid"] += money(b.get("paid_amount"))
        agg["orders"].add(txn_key(b))
    return out


async def channels_roi(db, rng, spend_map=None):
    """Kanal → lead, deal, pesanan & pendapatan NYATA + ROAS/CPL/CAC.

    L-62: dulu `revenue` (dan ROAS) = Σ `leads.value` lead `won` — angka ESTIMASI yang diketik
    sales. Kini `revenue` = nilai booking terkait (lihat `_realized_by_lead`); estimasi lama tetap
    tersedia sebagai `estimated_value` (berlabel) untuk perbandingan pipeline.
    """
    spend_map = spend_map or {}
    match = _rmatch("created_at", rng["start"], rng["end_excl"])
    leads = await db.leads.find(match, {"_id": 0, "id": 1, "channel": 1, "source": 1, "stage": 1,
                                        "value": 1, "created_at": 1, "phone_normalized": 1,
                                        "converted_customer_id": 1, "linked_customer_id": 1}
                                ).to_list(20000)
    realized = await _realized_by_lead(db, leads)
    by_src = {}
    for ld in leads:
        r = by_src.setdefault(_lead_channel(ld), {"leads": 0, "won": 0, "estimated": 0.0,
                                                  "revenue": 0, "paid": 0, "orders": set()})
        r["leads"] += 1
        if ld.get("stage") == "won":
            r["won"] += 1
            r["estimated"] += float(ld.get("value") or 0)
        got = realized.get(ld["id"])
        if got:
            r["revenue"] += got["revenue"]
            r["paid"] += got["paid"]
            r["orders"] |= got["orders"]
    channels = sorted(set(list(by_src.keys()) + list(spend_map.keys())))
    out = []
    tot = {"leads": 0, "won": 0, "orders": 0, "revenue": 0.0, "paid": 0.0, "estimated": 0.0, "spend": 0.0}
    for ch in channels:
        r = by_src.get(ch, {"leads": 0, "won": 0, "estimated": 0.0, "revenue": 0, "paid": 0, "orders": set()})
        leads_n, won, orders = int(r["leads"]), int(r["won"]), len(r["orders"])
        revenue = money(float(r["revenue"]))
        spend = money(float(spend_map.get(ch, 0) or 0))
        out.append({
            "channel": ch, "label": _channel_label(ch),
            "leads": leads_n, "won": won, "orders": orders,
            "revenue": revenue, "revenue_paid": money(float(r["paid"])),
            "estimated_value": money(float(r["estimated"])), "spend": spend,
            "cpl": money(spend / leads_n) if (spend > 0 and leads_n > 0) else None,
            "cac": money(spend / won) if (spend > 0 and won > 0) else None,
            "roas": round(revenue / spend, 2) if spend > 0 else None,
        })
        tot["leads"] += leads_n
        tot["won"] += won
        tot["orders"] += orders
        tot["revenue"] += revenue
        tot["paid"] += float(r["paid"])
        tot["estimated"] += float(r["estimated"])
        tot["spend"] += spend
    out.sort(key=lambda x: (-x["leads"], x["channel"]))
    totals = {
        "leads": tot["leads"], "won": tot["won"], "orders": tot["orders"],
        "revenue": money(tot["revenue"]), "revenue_paid": money(tot["paid"]),
        "estimated_value": money(tot["estimated"]), "spend": money(tot["spend"]),
        "cpl": money(tot["spend"] / tot["leads"]) if (tot["spend"] > 0 and tot["leads"] > 0) else None,
        "cac": money(tot["spend"] / tot["won"]) if (tot["spend"] > 0 and tot["won"] > 0) else None,
        "roas": round(tot["revenue"] / tot["spend"], 2) if tot["spend"] > 0 else None,
    }
    return {"range": rng, "channels": out, "totals": totals,
            "revenue_basis": "Nilai booking terkonfirmasi/berjalan/selesai dari pelanggan hasil lead "
                             "(bukan estimasi nilai lead)"}


# ----------------------------------------------------------------------------- fleet
async def fleet_roi(db, rng):
    # L-13/E-11: trip BATAL tidak dihitung (dulu ikut menggelembungkan pendapatan/utilisasi); pendapatan
    # hanya dari trip SELESAI (satu definisi "pendapatan trip diakui"). L-21: tanpa potong 5000 baris.
    match = {**_rmatch("created_at", rng["start"], rng["end_excl"]), "status": {"$ne": "cancelled"}}
    trips = await db.trips.find(match, {"_id": 0, "id": 1, "vehicle_id": 1, "revenue": 1,
                                        "distance_km": 1, "status": 1}).to_list(None)
    trip_ids_by_veh = {}
    rev_by_veh = {}
    cnt_by_veh = {}
    dist_by_veh = {}
    all_trip_ids = []
    for t in trips:
        v = t.get("vehicle_id")
        if not v:
            continue
        trip_ids_by_veh.setdefault(v, []).append(t["id"])
        all_trip_ids.append(t["id"])
        if t.get("status") == "completed":
            rev_by_veh[v] = rev_by_veh.get(v, 0.0) + float(t.get("revenue", 0) or 0)
        cnt_by_veh[v] = cnt_by_veh.get(v, 0) + 1
        dist_by_veh[v] = dist_by_veh.get(v, 0.0) + float(t.get("distance_km", 0) or 0)
    exp_by_veh = {}
    if all_trip_ids:
        exp_rows = await db.expenses.aggregate([
            {"$match": {"trip_id": {"$in": all_trip_ids}}},
            {"$group": {"_id": "$trip_id", "amount": {"$sum": {"$ifNull": ["$amount", 0]}}}},
        ]).to_list(None)
        exp_by_trip = {r["_id"]: float(r["amount"]) for r in exp_rows}
        for v, tids in trip_ids_by_veh.items():
            exp_by_veh[v] = sum(exp_by_trip.get(t, 0.0) for t in tids)
    vehicles = await db.vehicles.find({}, {"_id": 0, "id": 1, "name": 1, "code": 1}).to_list(1000)
    out = []
    for v in vehicles:
        vid = v["id"]
        revenue = money(rev_by_veh.get(vid, 0.0))
        expenses = money(exp_by_veh.get(vid, 0.0))
        profit = money(revenue - expenses)
        out.append({
            "vehicle_id": vid, "vehicle_name": v.get("name") or v.get("code"),
            "trips": cnt_by_veh.get(vid, 0), "distance_km": round(dist_by_veh.get(vid, 0.0), 1),
            "revenue": revenue, "expenses": expenses, "profit": profit,
            "roi_pct": round((profit / expenses * 100), 1) if expenses > 0 else None,
            "utilization": cnt_by_veh.get(vid, 0),
        })
    out.sort(key=lambda x: (-x["revenue"], x["vehicle_name"] or ""))
    return {"range": rng, "vehicles": out, "active_units": sum(1 for o in out if o["trips"] > 0),
            "idle_units": sum(1 for o in out if o["trips"] == 0)}


# ----------------------------------------------------------------------------- drivers
async def driver_performance(db, rng):
    # L-13: trip batal tidak dihitung; pendapatan hanya trip selesai.
    match = {**_rmatch("created_at", rng["start"], rng["end_excl"]), "status": {"$ne": "cancelled"}}
    rows = await db.trips.aggregate([
        {"$match": match},
        {"$group": {
            "_id": "$driver_id",
            "trips": {"$sum": 1},
            "revenue": {"$sum": {"$cond": [{"$eq": ["$status", "completed"]}, {"$ifNull": ["$revenue", 0]}, 0]}},
            "distance_km": {"$sum": {"$ifNull": ["$distance_km", 0]}},
            "completed": {"$sum": {"$cond": [{"$eq": ["$status", "completed"]}, 1, 0]}},
        }},
    ]).to_list(1000)
    by_drv = {r["_id"]: r for r in rows}
    drivers = await db.drivers.find({}, {"_id": 0, "id": 1, "name": 1, "phone": 1}).to_list(1000)
    out = []
    for d in drivers:
        r = by_drv.get(d["id"], {})
        trips = int(r.get("trips", 0))
        completed = int(r.get("completed", 0))
        out.append({
            "driver_id": d["id"], "driver_name": d.get("name"), "phone": d.get("phone"),
            "trips": trips, "completed": completed,
            "completion_rate": round((completed / trips * 100), 1) if trips > 0 else 0.0,
            "revenue": money(float(r.get("revenue", 0) or 0)),
            "distance_km": round(float(r.get("distance_km", 0) or 0), 1),
        })
    out.sort(key=lambda x: (-x["trips"], -x["revenue"]))
    return {"range": rng, "drivers": out}


# ----------------------------------------------------------------------------- AR aging
def _age_bucket(days):
    if days < 0:
        return "belum_jatuh_tempo"
    if days <= 30:
        return "0-30"
    if days <= 60:
        return "31-60"
    if days <= 90:
        return "61-90"
    return "90+"


BUCKET_ORDER = ["belum_jatuh_tempo", "0-30", "31-60", "61-90", "90+"]
BUCKET_LABEL = {"belum_jatuh_tempo": "Belum jatuh tempo", "0-30": "0-30 hari",
                "31-60": "31-60 hari", "61-90": "61-90 hari", "90+": ">90 hari"}


async def ar_aging(db):
    ar = await accounts_receivable(db)
    today = _today()
    buckets = {b: {"bucket": b, "label": BUCKET_LABEL[b], "amount": 0.0, "count": 0} for b in BUCKET_ORDER}
    for item in ar["items"]:
        sd = item.get("due_at") or item.get("start_datetime") or ""  # L-17: usia dari jatuh tempo
        try:
            d = datetime.fromisoformat(sd.replace("Z", "+00:00")).date()
            age = (today - d).days
        except Exception:
            age = 0
        b = _age_bucket(age)
        buckets[b]["amount"] = money(buckets[b]["amount"] + float(item.get("outstanding", 0) or 0))
        buckets[b]["count"] += 1
    rows = [buckets[b] for b in BUCKET_ORDER]
    return {"total_outstanding": ar["total_outstanding"], "count": ar["count"], "buckets": rows}


# ----------------------------------------------------------------------------- retention
async def retention(db, rng):
    from services.growth import completed_txn_counts
    total = await _count(db, "customers", {})
    # L-62: dulu `total_trips >= 2` — field yang tak pernah ditulis → "pelanggan kembali" selalu 0.
    # Kini ≥2 TRANSAKSI selesai (rombongan = 1 transaksi, L-65).
    returning = sum(1 for n in (await completed_txn_counts(db)).values() if n >= 2)
    new_in_range = await _count(db, "customers", _rmatch("created_at", rng["start"], rng["end_excl"]))
    seg_rows = await db.customers.aggregate([
        {"$group": {"_id": {"$ifNull": ["$rfm_segment", "lainnya"]}, "c": {"$sum": 1}}},
    ]).to_list(100)
    life_rows = await db.customers.aggregate([
        {"$group": {"_id": {"$ifNull": ["$lifecycle", "lainnya"]}, "c": {"$sum": 1}}},
    ]).to_list(100)
    return {
        "range": rng,
        "total_customers": total,
        "returning_customers": returning,
        "new_customers": new_in_range,
        "one_time_customers": max(total - returning, 0),
        "repeat_rate": round((returning / total), 3) if total > 0 else 0.0,
        "by_rfm": sorted([{"segment": r["_id"], "count": r["c"]} for r in seg_rows],
                         key=lambda x: -x["count"]),
        "by_lifecycle": sorted([{"lifecycle": r["_id"], "count": r["c"]} for r in life_rows],
                               key=lambda x: -x["count"]),
    }


# ----------------------------------------------------------------------------- forecast
def _month_keys(n):
    now = datetime.now(timezone.utc)
    y, m = now.year, now.month
    keys = []
    for _ in range(n):
        keys.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            m, y = 12, y - 1
    return list(reversed(keys))


def _next_months(last_key, horizon):
    y, m = int(last_key[:4]), int(last_key[5:7])
    out = []
    for _ in range(horizon):
        m += 1
        if m == 13:
            m, y = 1, y + 1
        out.append(f"{y:04d}-{m:02d}")
    return out


async def forecast(db, months_back=6, horizon=3, metric="revenue"):
    coll, field, datefield = ("payments", "amount", "paid_at") if metric == "revenue" else \
        ("bookings", None, "created_at")
    months = _month_keys(months_back)
    if metric == "revenue":
        rows = await db.payments.aggregate([  # definisi kas yang sama dgn Laba-Rugi/Arus kas
            {"$match": CASH_PAYMENTS_BASE},
            {"$group": {"_id": wib_month_expr(CASH_DATE_EXPR),
                        "t": {"$sum": {"$ifNull": ["$amount", 0]}}}},
        ]).to_list(1000)
        by_m = {r["_id"]: float(r["t"]) for r in rows}
    else:
        rows = await db.bookings.aggregate([  # L-65: jumlah TRANSAKSI per bulan
            {"$match": {"status": {"$ne": "cancelled"}}},
            {"$group": {"_id": {"m": wib_month_expr({"$ifNull": ["$created_at", ""]}), "t": TXN_KEY_EXPR}}},
            {"$group": {"_id": "$_id.m", "t": {"$sum": 1}}},
        ]).to_list(1000)
        by_m = {r["_id"]: float(r["t"]) for r in rows}
    rnd = money if metric == "revenue" else (lambda v: round(v, 2))  # L-70: uang = rupiah bulat
    history = [{"month": k, "value": rnd(by_m.get(k, 0.0))} for k in months]
    series = [h["value"] for h in history]
    window = min(3, len([v for v in series if v > 0]) or 1)
    fc_keys = _next_months(months[-1], horizon)
    fc = []
    work = list(series)
    for k in fc_keys:
        tail = [v for v in work[-window:]] if window > 0 else work[-1:]
        pred = rnd(sum(tail) / len(tail)) if tail else 0
        fc.append({"month": k, "value": pred})
        work.append(pred)
    return {"metric": metric, "method": "moving_average", "window": window,
            "history": history, "forecast": fc}


# ----------------------------------------------------------------------------- ad-spend (settings)
SPEND_KEY = "marketing_spend"


async def assemble_cockpit(db, rng):
    """Kumpulkan SELURUH panel cockpit (untuk export PDF/Excel)."""
    spend = await get_marketing_spend(db)
    return {
        "range": rng,
        "summary": await summary_kpis(db, rng),
        "funnel": await funnel(db, rng),
        "channels": await channels_roi(db, rng, spend_map=spend["spend_map"]),
        "fleet": await fleet_roi(db, rng),
        "drivers": await driver_performance(db, rng),
        "ar_aging": await ar_aging(db),
        "retention": await retention(db, rng),
        "forecast": await forecast(db, months_back=6, horizon=3, metric="revenue"),
    }


async def get_marketing_spend(db):
    doc = await db.settings.find_one({"key": SPEND_KEY}, {"_id": 0, "value": 1}) or {}
    val = doc.get("value") or {}
    items = val.get("items") or []
    return {"items": items, "note": val.get("note", ""), "updated_at": val.get("updated_at"),
            "spend_map": {i.get("channel"): float(i.get("amount", 0) or 0) for i in items if i.get("channel")}}


async def set_marketing_spend(db, items, note=""):
    from core_utils import now_iso
    clean = []
    for i in items or []:
        ch = (i.get("channel") or "").strip()
        if not ch:
            continue
        clean.append({"channel": ch, "amount": money(float(i.get("amount", 0) or 0))})
    value = {"items": clean, "note": note or "", "updated_at": now_iso()}
    await db.settings.update_one({"key": SPEND_KEY}, {"$set": {"key": SPEND_KEY, "value": value}}, upsert=True)
    return await get_marketing_spend(db)
