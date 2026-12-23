"""Audit keuangan 2026-12-23 (docs/audit/2026-12-23-audit-keuangan.md): KU-01 s.d. KU-14 + aturan pendapatan
"saat lunas" (DP ditahan). Tiap tes menyebut perilaku lama yang rusak."""
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import requests

from test_audit_fixes_r6b import API, _db, _login, _run
from test_fix_grup import fleet as group_fleet  # noqa: F401 — fixture modul

WIB = timezone(timedelta(hours=7))


def _iso(y, m, d, h=10, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=WIB).astimezone(timezone.utc).isoformat()


@pytest.fixture(scope="module")
def owner():
    return _login("owner@demo.local")


@pytest.fixture(scope="module")
def ops():
    return _login("ops@demo.local")


@pytest.fixture()
def books():
    """Pembuat booking uji (langsung di DB) + pembersih semua jejaknya."""
    db, made = _db(), []

    def make(**x):
        tag = uuid.uuid4().hex[:10]
        bid = f"bk_k3_{tag}"
        db.bookings.insert_one({"id": bid, "code": f"K3-{tag}", "status": "confirmed", "customer_name": "Uji Keuangan 3",
                                "customer_id": f"cus_k3_{tag}", "start_datetime": _iso(2031, 3, 10, 7),
                                "end_datetime": _iso(2031, 3, 11, 20), "total_amount": 1_000_000, "paid_amount": 0,
                                "payment_status": "belum_bayar", "created_at": _iso(2031, 1, 5), **x})
        made.append(bid)
        return bid
    yield make
    for c in ("payments", "invoices", "expenses", "expense_archive", "trips", "subcharters", "customer_credits"):
        db[c].delete_many({"booking_id": {"$in": made}})
    db.customer_credits.delete_many({"customer_id": {"$regex": "^cus_k3_"}})
    db.notification_tasks.delete_many({"ref_id": {"$in": made}})
    db.bookings.delete_many({"id": {"$in": made}})


def _pay(h, bid, amount, **x):
    return requests.post(f"{API}/payments", headers=h, timeout=30, json={
        "booking_id": bid, "amount": amount, "type": "settlement", "method": "transfer",
        "idempotency_key": str(uuid.uuid4()), **x})


# ---------------------------------------------------------------- KU-01
def test_unpaid_cancellation_fee_survives_reconciliation_sync(owner, books):
    """KU-01 (regresi E4): bayar 1 jt, denda 700 rb, refund 600 rb → ditahan 400 rb, sisa denda 300 rb. Dulu Selaraskan
    menandai invoice denda LUNAS (refund ikut dihitung menutupnya) dan piutang 300 rb hilang; Rekonsiliasi 'lebih'."""
    db = _db()
    for fee, refund, status, owed in ((700_000, 600_000, "partial", 300_000), (400_000, 600_000, "paid", 0)):
        bid = books(total_amount=3_000_000)
        assert _pay(owner, bid, 1_000_000, type="dp").status_code == 200
        c = requests.post(f"{API}/bookings/{bid}/cancel", headers=owner, timeout=30,
                          json={"reason": "uji", "cancellation_fee": fee, "refund_amount": refund})
        assert c.status_code == 200, c.text
        assert requests.post(f"{API}/finance/reconciliation/sync", headers=owner, timeout=60).status_code == 200
        inv = db.invoices.find_one({"booking_id": bid, "type": "cancellation_fee"})
        assert inv["status"] == status, (fee, refund, inv["status"])
        ar = [i["outstanding"] for i in requests.get(f"{API}/finance/ar", headers=owner, timeout=60).json()["items"]
              if i["booking_id"] == bid]
        assert sum(ar) == owed, ar
        row = next(i for i in requests.get(f"{API}/finance/reconciliation", headers=owner, timeout=60).json()["items"]
                   if i["invoice_id"] == inv["id"])
        assert row["diff"] == -owed and row["recon_status"] == ("sebagian" if owed else "lunas"), row


# ================================================================ mesin "saat lunas" (tanpa DB)
def _bk(**x):
    return {"id": "b1", "code": "BK-1", "status": "confirmed", "total_amount": 5_000_000,
            "start_datetime": _iso(2026, 12, 12, 7), "end_datetime": _iso(2026, 12, 13, 20), **x}


def _p(amount, *ymdh, **x):
    return {"booking_id": "b1", "amount": amount, "type": "settlement", "cash_effect": "in", "paid_at": _iso(*ymdh), **x}


def _tl(b, pays, rule="departure"):
    from services.revenue import settled_timeline
    out = {}
    for r in settled_timeline(b, pays, rule):
        out[r["date"][:7]] = out.get(r["date"][:7], 0) + r["amount"]
    return {k: v for k, v in out.items() if v}


@pytest.mark.parametrize("rule", ["departure", "paid_off"])
def test_dp_is_held_and_whole_booking_becomes_revenue_in_the_paid_off_month(rule):
    """Permintaan klien: DP 1,5 jt November + pelunasan 3,5 jt Desember = 5 jt pendapatan Desember, 0 November."""
    pays = [_p(1_500_000, 2026, 11, 20, type="dp"), _p(3_500_000, 2026, 12, 10)]
    assert _tl(_bk(), pays[:1], rule) == {}
    assert _tl(_bk(), pays, rule) == {"2026-12": 5_000_000}


def test_booking_fully_paid_before_its_departure_month_follows_the_chosen_rule():
    pays = [_p(5_000_000, 2026, 11, 25)]
    assert _tl(_bk(), pays, "departure") == {"2026-12": 5_000_000}
    assert _tl(_bk(), pays, "paid_off") == {"2026-11": 5_000_000}


def test_booking_paid_off_after_departure_counts_in_the_paid_off_month():
    b = _bk(start_datetime=_iso(2026, 11, 28, 7), status="completed")
    pays = [_p(2_000_000, 2026, 11, 20), _p(3_000_000, 2026, 12, 3)]
    for rule in ("departure", "paid_off"):
        assert _tl(b, pays, rule) == {"2026-12": 5_000_000}


def test_extra_charge_after_paid_off_never_erases_the_earlier_month():
    """KU: +300 rb sesudah lunas membuat status kembali 'dp'. Pendapatan lama tetap; tambahannya baru dihitung saat dibayar."""
    b = _bk(start_datetime=_iso(2026, 11, 28, 7), total_amount=5_300_000,
            adjustments=[{"amount": 300_000, "at": _iso(2026, 12, 2)}])
    pays = [_p(5_000_000, 2026, 11, 25)]
    assert _tl(b, pays) == {"2026-11": 5_000_000}
    assert _tl(b, [*pays, _p(300_000, 2027, 1, 4)]) == {"2026-11": 5_000_000, "2027-01": 300_000}


def test_discount_that_settles_the_booking_counts_on_the_discount_date():
    b = _bk(start_datetime=_iso(2026, 11, 28, 7), total_amount=4_800_000,
            adjustments=[{"amount": -200_000, "at": _iso(2026, 12, 9)}])
    assert _tl(b, [_p(4_800_000, 2026, 11, 25)]) == {"2026-12": 4_800_000}


def test_reschedule_reprice_after_paid_off_keeps_the_recorded_month():
    """Harga naik karena jadwal ulang (bukan `adjustments`) tercatat di `finance_log` → bulan lama tidak berubah."""
    b = _bk(start_datetime=_iso(2026, 11, 28, 7), total_amount=6_000_000,
            finance_log=[{"at": _iso(2026, 12, 1), "total_from": 5_000_000, "total_to": 6_000_000}])
    assert _tl(b, [_p(5_000_000, 2026, 11, 25)]) == {"2026-11": 5_000_000}


def test_departure_rule_follows_reschedule_only_before_departure():
    pays = [_p(5_000_000, 2026, 11, 25)]
    moved_early = _bk(start_datetime=_iso(2027, 1, 9), finance_log=[
        {"at": _iso(2026, 12, 1), "start_from": _iso(2026, 12, 12, 7), "start_to": _iso(2027, 1, 9)}])
    assert _tl(moved_early, pays) == {"2027-01": 5_000_000}
    moved_late = _bk(start_datetime=_iso(2027, 1, 9), finance_log=[
        {"at": _iso(2027, 1, 2), "start_from": _iso(2026, 12, 12, 7), "start_to": _iso(2027, 1, 9)}])
    assert _tl(moved_late, pays) == {"2026-12": 5_000_000}  # Desember sudah lewat → tidak berubah diam-diam


def test_cancelled_booking_recognises_only_the_retained_money_in_the_cancel_month():
    b = _bk(status="cancelled", cancelled_at=_iso(2026, 12, 5))
    dp = _p(1_000_000, 2026, 11, 20, type="dp")
    refund = _p(-600_000, 2026, 12, 5, type="refund", refund_status="pending")
    for rule in ("departure", "paid_off"):
        assert _tl(b, [dp, refund], rule) == {"2026-12": 400_000}
    late_fee = _p(300_000, 2027, 1, 8, type="penalty")
    assert _tl(b, [dp, refund, late_fee]) == {"2026-12": 400_000, "2027-01": 300_000}


def test_cancelling_a_fully_paid_booking_before_departure():
    b = _bk(status="cancelled", cancelled_at=_iso(2026, 12, 5), start_datetime=_iso(2027, 1, 20))
    pays = [_p(5_000_000, 2026, 11, 20), _p(-4_600_000, 2026, 12, 5, type="refund", refund_status="pending")]
    assert _tl(b, pays, "departure") == {"2026-12": 400_000}
    assert _tl(b, pays, "paid_off") == {"2026-11": 5_000_000, "2026-12": -4_600_000}


def test_reversed_payment_is_corrected_in_the_reversal_month_not_the_old_one():
    b = _bk(start_datetime=_iso(2026, 11, 28, 7))
    pays = [_p(1_000_000, 2026, 11, 20), _p(4_000_000, 2026, 11, 25), _p(-4_000_000, 2026, 12, 3, type="reversal")]
    assert _tl(b, pays) == {"2026-11": 5_000_000, "2026-12": -5_000_000}


def test_wrong_entry_fixed_on_the_same_day_leaves_no_trace():
    from services.revenue import settled_timeline
    pays = [_p(5_000_000, 2026, 12, 20, 9), _p(-5_000_000, 2026, 12, 20, 11, type="reversal")]
    assert settled_timeline(_bk(), pays, "departure") == []


def test_written_off_receivable_releases_the_held_dp():
    b = _bk(status="completed", start_datetime=_iso(2026, 11, 2), ar_written_off_at=_iso(2027, 1, 15))
    assert _tl(b, [_p(1_000_000, 2026, 10, 28)]) == {"2027-01": 1_000_000}


def test_wib_midnight_and_withholding_tax_and_applied_credit():
    b = _bk(total_amount=2_000_000, start_datetime=_iso(2026, 11, 2))
    assert _tl(b, [_p(2_000_000, 2026, 12, 1, 3)]) == {"2026-12": 2_000_000}  # 03.00 WIB 1 Des = 30 Nov UTC
    assert _tl(b, [_p(1_960_000, 2026, 12, 4), _p(40_000, 2026, 12, 4, type="pph23", cash_effect="none")]) == {"2026-12": 2_000_000}
    credit = _p(2_000_000, 2026, 11, 3, credit_id="crd", applied_on=_iso(2026, 12, 7))
    assert _tl(b, [credit]) == {"2026-12": 2_000_000}  # titipan menjadi pembayaran saat DIPAKAI


# ================================================================ angka yang sama di semua layar (November/Desember 2004)
Y = 2004


@pytest.fixture()
def nov_dec(books):
    """Sembilan kasus dengan hitungan tangan. Tahun 2004 supaya tidak bercampur data lain."""
    db = _db()
    veh = [v["id"] for v in db.vehicles.find({}, {"_id": 0, "id": 1}).limit(2)]
    ids, extra = {}, []

    def book(key, total, dep, pays, status="completed", unit=0, **x):
        bid = books(total_amount=total, status=status, vehicle_id=veh[unit], start_datetime=_iso(Y, *dep, 7),
                    end_datetime=_iso(Y, *dep, 20), paid_amount=sum(p[0] for p in pays), created_at=_iso(Y, 11, 1), **x)
        for n, (amount, m, d, h, more) in enumerate(pays):
            db.payments.insert_one({"id": f"pay_{bid}_{n}", "booking_id": bid, "amount": amount, "type": "settlement",
                                    "method": "transfer", "cash_effect": "in", "paid_at": _iso(Y, m, d, h), **more})
        ids[key] = bid
        return bid

    def cost(amount, cat, date, created=None, **x):
        eid = f"exp_k3_{uuid.uuid4().hex[:10]}"
        db.expenses.insert_one({"id": eid, "amount": amount, "category": cat, "booking_id": None, "expense_date": date,
                                "created_at": created or date, **x})
        extra.append(eid)
    a = book("A", 5_000_000, (12, 12), [(1_500_000, 11, 20, 10, {"type": "dp"}), (3_500_000, 12, 10, 10, {})])
    book("B", 4_000_000, (12, 15), [(4_000_000, 11, 25, 10, {})], unit=1)
    book("C", 3_000_000, (12, 28), [(1_000_000, 11, 21, 10, {"type": "dp"})], status="confirmed")
    e = book("E", 6_000_000, (11, 28), [(2_000_000, 11, 18, 10, {"type": "dp"}), (4_000_000, 12, 3, 10, {})], unit=1)
    book("F", 3_000_000, (12, 20), [(1_000_000, 11, 22, 10, {"type": "dp"}),
                                    (-600_000, 12, 5, 10, {"type": "refund", "cash_effect": "out", "refund_status": "pending"})],
         status="cancelled", cancelled_at=_iso(Y, 12, 5), cancellation_fee=400_000)
    book("G", 2_000_000, (12, 9), [(1_960_000, 12, 8, 10, {}), (40_000, 12, 8, 10, {"type": "pph23", "cash_effect": "none"})])
    book("H", 700_000, (12, 2), [(700_000, 12, 1, 3, {})])
    cost(1_200_000, "sewa_mitra", _iso(Y, 11, 26), booking_id=a)
    cost(500_000, "bbm", _iso(Y, 11, 28), booking_id=e)
    cost(300_000, "sewa_kantor", _iso(Y, 11, 10), created=_iso(Y, 12, 2))
    yield ids
    db.expenses.delete_many({"id": {"$in": extra}})


def _get(h, path, **params):
    r = requests.get(f"{API}{path}", headers=h, params=params, timeout=60)
    assert r.status_code == 200, r.text
    return r.json()


def test_monthly_profit_per_rule_matches_hand_calculation(owner, nov_dec):
    want = {("settled", 11): (0, 300_000), ("settled", 12): (18_100_000, 1_700_000),
            ("cash", 11): (9_500_000, 2_000_000), ("cash", 12): (10_160_000, 0),
            ("accrual", 11): (6_000_000, 2_000_000), ("accrual", 12): (12_100_000, 0)}
    for (basis, m), (rev, cost) in want.items():
        pl = _get(owner, "/finance/pl-full", period=f"{Y}-{m}", basis=basis)
        assert (pl["revenue"], pl["total_cost"], pl["profit"]) == (rev, cost, rev - cost), (basis, m, pl["revenue"], pl["total_cost"])
        assert pl["basis"] == basis


def test_held_dp_bridge_explains_the_gap_between_cash_and_revenue(owner, nov_dec):
    nov = _get(owner, "/finance/pl-full", period=f"{Y}-11", basis="settled")["bridge"]
    dec = _get(owner, "/finance/pl-full", period=f"{Y}-12", basis="settled")["bridge"]
    assert (nov["opening"], nov["received"], nov["recognized"], nov["closing"]) == (0, 9_500_000, 0, 9_500_000)
    assert dec == {"opening": 9_500_000, "received": 10_160_000, "from_credit": 0, "withheld_tax": 40_000,
                   "refunds": -600_000, "recognized": 18_100_000, "closing": 1_000_000}
    d = _get(owner, "/finance/pl-detail", period=f"{Y}-11", basis="settled")
    held = {r["booking_id"]: (r["held"], r["reason"]) for r in d["held"]}
    assert held == {nov_dec["A"]: (1_500_000, "belum_lunas"), nov_dec["B"]: (4_000_000, "menunggu_berangkat"),
                    nov_dec["C"]: (1_000_000, "belum_lunas"), nov_dec["E"]: (2_000_000, "lewat_belum_lunas"),
                    nov_dec["F"]: (1_000_000, "belum_lunas")}
    assert sum(r["amount"] for r in d["held_costs"]) == 1_700_000  # biaya booking ikut menunggu pendapatannya


def test_every_screen_shows_the_same_revenue(owner, nov_dec):
    """KU-02: BI Cockpit & Beranda dulu menghitung PPh 23, refund yang belum ditransfer, dan hari UTC."""
    p = f"{Y}-12"
    got = {
        "keuangan": _get(owner, "/finance/summary", period=p)["revenue"],
        "laba-rugi": _get(owner, "/finance/pl-full", period=p)["revenue"],
        "laporan": _get(owner, "/reports/summary", period=p)["revenue_total"],
        "tren": _get(owner, "/reports/summary", period=p)["revenue_by_month"][-1]["revenue"],
        "payroll": _get(owner, "/reports/payroll", period=p)["sdm_vs_revenue"]["revenue"],
        "bi": _get(owner, "/analytics/summary", start=f"{Y}-12-01", end=f"{Y}-12-31")["metrics"]["revenue"]["value"],
        "roi": sum(v["revenue"] for v in _get(owner, "/analytics/fleet", start=f"{Y}-12-01", end=f"{Y}-12-31")["vehicles"]),
        "per unit": sum(u["revenue"] for u in _get(owner, "/finance/pl-full", period=p)["per_unit"]),
        "rincian": sum(r["amount"] for r in _get(owner, "/finance/pl-detail", period=p)["revenue"]),
        "tahunan": next(m for m in _get(owner, "/finance/yearly", year=Y)["months"] if m["month"] == p)["revenue"]}
    assert set(got.values()) == {18_100_000}, got
    # Bulan berjalan: tes lain yang paralel bisa mencatat pembayaran di antara dua bacaan; selisih yang NYATA menetap.
    pairs = [(_get(owner, "/dashboard")["revenue_month"], _get(owner, "/finance/summary")["revenue"]) for _ in range(6)]
    assert any(d == f for d, f in pairs), pairs


def test_paid_off_month_rule_is_a_setting(nov_dec):
    async def go(db):
        from services import revenue
        bk = await revenue.load(db, rule="paid_off")
        return [sum(r["amount"] for r in revenue.revenue_rows(bk, "settled", f"{Y}-{m}-01", f"{Y}-{m}-31")) for m in (11, 12)]
    assert _run(go) == [4_000_000, 14_100_000]


def test_unit_profit_counts_bookings_completed_without_a_trip(owner, nov_dec):
    """KU-04: laba per unit dulu hanya membaca trip; booking selesai tanpa aplikasi sopir selalu Rp 0."""
    pl = _get(owner, "/finance/pl-full", period=f"{Y}-12", basis="settled")
    by = {u["vehicle_id"]: u for u in pl["per_unit"]}
    db = _db()
    va, vb = (db.bookings.find_one({"id": nov_dec[k]})["vehicle_id"] for k in ("A", "B"))
    assert (by[va]["revenue"], by[va]["operational_expenses"]) == (8_100_000, 1_200_000)   # A 5 + G 2 + H 0,7 + F 0,4
    assert (by[vb]["revenue"], by[vb]["operational_expenses"]) == (10_000_000, 500_000)    # B 4 + E 6


def test_unknown_basis_and_year_are_rejected(owner):
    for path, params in (("/finance/pl-full", {"basis": "xyz"}), ("/finance/pl-detail", {"basis": "xyz"}),
                         ("/finance/yearly", {"year": 99}), ("/finance/export", {"basis": "xyz"})):
        assert requests.get(f"{API}{path}", headers=owner, params=params, timeout=30).status_code in (400, 422), path


# ================================================================ KU-03: tanggal transfer & tanggal biaya
def _ago(n):
    return (datetime.now(WIB) - timedelta(days=n)).date().isoformat()


def _wib(iso):
    from services.revenue import day
    return day(iso)


def test_payment_can_be_recorded_with_its_real_transfer_date(owner, books):
    """Dulu `paid_at` diabaikan diam-diam: transfer 30 Nov yang dicatat 2 Des masuk Desember."""
    bid = books()
    r = _pay(owner, bid, 400_000, paid_at=_ago(12))
    assert r.status_code == 200, r.text
    row = _db().payments.find_one({"id": r.json()["id"]})
    assert _wib(row["paid_at"]) == _ago(12) and _wib(row["created_at"]) == _ago(0)
    today = _pay(owner, bid, 100_000)
    assert _wib(today.json()["paid_at"]) == _ago(0)
    for bad in (_ago(-2), _ago(500), "31/11/2026", "kemarin"):
        assert _pay(owner, bid, 1_000, paid_at=bad).status_code in (400, 422), bad
    assert _db().bookings.find_one({"id": bid})["paid_amount"] == 500_000  # yang ditolak tidak menggerakkan terbayar


def test_owner_can_correct_a_payment_date_and_ops_cannot(owner, ops, books):
    """Booking yang dulu dicatat susulan punya tanggal bayar = tanggal input. Owner bisa meluruskannya, tercatat di audit."""
    db, bid = _db(), books(customer_id="cus_k3_dt")
    r = _pay(owner, bid, 1_250_000, accept_overpay=True)
    pid, url = r.json()["id"], f"{API}/finance/payments/{r.json()['id']}/date"
    body = {"paid_at": _ago(20), "reason": "Tanggal mutasi bank"}
    assert requests.patch(url, headers=ops, json=body, timeout=30).status_code == 403
    assert requests.patch(url, headers=owner, json={**body, "paid_at": _ago(-3)}, timeout=30).status_code == 400
    ok = requests.patch(url, headers=owner, json=body, timeout=30)
    assert ok.status_code == 200 and _wib(ok.json()["paid_at"]) == _ago(20), ok.text
    assert _wib(db.customer_credits.find_one({"source_payment_id": pid})["paid_at"]) == _ago(20)  # kelebihan bayarnya ikut
    log = db.audit_logs.find_one({"entity_type": "payment", "entity_id": pid, "action": "update"})
    assert log and "Tanggal mutasi bank" in log["summary"]
    cc = db.customer_credits.find_one({"source_payment_id": pid})
    requests.post(f"{API}/finance/customer-credits/{cc['id']}/refund", headers=owner, json={}, timeout=30)
    assert requests.post(f"{API}/finance/payments/{pid}/reverse", headers=owner, json={"reason": "uji"}, timeout=30).status_code == 200
    assert requests.patch(url, headers=owner, json=body, timeout=30).status_code == 409  # yang sudah dibalik tidak digeser


def test_group_receipt_date_correction_moves_every_unit_row(owner, group_fleet):  # noqa: F811
    from test_fix_grup import _cleanup, _create, _pay as gpay
    db, g = _db(), _create(owner, group_fleet, n=2, price=1_000_000)
    try:
        assert gpay(owner, g["id"], 2_000_000).status_code == 200
        gp = db.group_payments.find_one({"group_id": g["id"], "kind": "receipt"})
        row = db.payments.find_one({"group_payment_id": gp["id"]})
        r = requests.patch(f"{API}/finance/payments/{row['id']}/date", headers=owner, timeout=60,
                           json={"paid_at": _ago(9), "reason": "Tanggal mutasi bank"})
        assert r.status_code == 200, r.text
        assert db.group_payments.find_one({"id": gp["id"]})["business_date"] == _ago(9)
        assert {_wib(p["paid_at"]) for p in db.payments.find({"group_payment_id": gp["id"]})} == {_ago(9)}
    finally:
        _cleanup(db, g["id"])


def test_expense_date_can_be_set_changed_and_drives_the_month(owner, books):
    db = _db()
    r = requests.post(f"{API}/expenses", headers=owner, timeout=30, json={"category": "bbm", "amount": 1000, "expense_date": _ago(40)})
    assert r.status_code == 200, r.text
    eid = r.json()["id"]
    try:
        assert _wib(r.json()["expense_date"]) == _ago(40) and _wib(r.json()["created_at"]) == _ago(0)
        month = _ago(40)[:7]
        assert eid in [e["id"] for e in _get(owner, "/expenses", period=month)]
        assert eid in [c["id"] for c in _get(owner, "/finance/pl-detail", period=month, basis="cash")["costs"]]
        up = requests.patch(f"{API}/expenses/{eid}", headers=owner, json={"expense_date": _ago(3)}, timeout=30)
        assert _wib(up.json()["expense_date"]) == _ago(3)
        assert requests.patch(f"{API}/expenses/{eid}", headers=owner, json={"expense_date": _ago(-2)}, timeout=30).status_code == 400
    finally:
        db.expenses.delete_one({"id": eid})


def test_lists_follow_the_selected_month(owner, nov_dec):
    """KU-07: periode November dipilih, tetapi tab Pengeluaran & Kwitansi tetap menampilkan Desember."""
    rec = _get(owner, "/receipts", period=f"{Y}-11")
    assert {_wib(r["paid_at"])[:7] for r in rec} == {f"{Y}-11"} and len(rec) == 5
    assert {_wib(e.get("expense_date") or e["created_at"])[:7] for e in _get(owner, "/expenses", period=f"{Y}-11")} == {f"{Y}-11"}
    assert _get(owner, "/invoices", period=f"{Y}-11") == []


# ================================================================ KU-09: kategori biaya kantor
def test_office_cost_categories_are_accepted(owner):
    db, made = _db(), []
    for cat in ("sewa_kantor", "listrik_internet", "iklan", "pajak", "gaji_staf"):
        r = requests.post(f"{API}/expenses", headers=owner, json={"category": cat, "amount": 500}, timeout=30)
        assert r.status_code == 200, (cat, r.text)
        made.append(r.json()["id"])
    try:
        assert {"sewa_kantor", "iklan"} <= {c["category"] for c in _get(owner, "/finance/pl-full")["expense_by_category"]}
        assert requests.post(f"{API}/expenses", headers=owner, json={"category": "asal", "amount": 5}, timeout=30).status_code == 400
    finally:
        db.expenses.delete_many({"id": {"$in": made}})


# ================================================================ KU-08: kunci bulan
def test_locked_month_rejects_changes_until_owner_unlocks(owner, ops, books):
    """Dulu biaya November bisa diedit kapan pun dan laba November berubah tanpa pemberitahuan (K-05)."""
    db, url = _db(), f"{API}/finance/period-lock"
    now_month = _ago(0)[:7]
    assert requests.put(url, headers=ops, json={"closed_through": "2005-12"}, timeout=30).status_code == 403
    assert requests.put(url, headers=owner, json={"closed_through": now_month}, timeout=30).status_code == 400
    old, eid, bid = _iso(2005, 11, 20), f"exp_k3_{uuid.uuid4().hex[:8]}", books(ar_written_off_at=_iso(2005, 11, 3), status="completed")
    db.expenses.insert_one({"id": eid, "category": "bbm", "amount": 1000, "created_at": old, "expense_date": old})
    db.subcharters.insert_one({"id": f"sbc_{eid}", "code": f"SC-{eid}", "booking_id": bid, "status": "confirmed", "expense_id": eid})
    db.payments.insert_one({"id": f"pay_{eid}", "booking_id": bid, "amount": 1000, "type": "dp", "paid_at": old})
    try:
        assert requests.put(url, headers=owner, json={"closed_through": "2005-12"}, timeout=30).json()["books_closed_through"] == "2005-12"
        blocked = [
            requests.patch(f"{API}/expenses/{eid}", headers=owner, json={"amount": 5}, timeout=30),
            requests.delete(f"{API}/expenses/{eid}", headers=owner, timeout=30),
            requests.post(f"{API}/expenses", headers=owner, json={"category": "bbm", "amount": 5, "expense_date": "2005-11-03"}, timeout=30),
            _pay(owner, bid, 1000, paid_at="2005-11-03"),
            requests.patch(f"{API}/finance/payments/pay_{eid}/date", headers=owner, json={"paid_at": _ago(1), "reason": "uji"}, timeout=30),
            requests.post(f"{API}/subcharters/sbc_{eid}/cancel", headers=owner, timeout=30),
            requests.delete(f"{API}/finance/ar/{bid}/write-off", headers=owner, timeout=30)]
        assert [r.status_code for r in blocked] == [409] * 7, [r.text[:120] for r in blocked]
        assert "dikunci" in blocked[0].json()["detail"]
        assert db.expenses.find_one({"id": eid})["amount"] == 1000 and db.subcharters.find_one({"id": f"sbc_{eid}"})["status"] == "confirmed"
        assert requests.put(url, headers=owner, json={"closed_through": ""}, timeout=30).status_code == 200
        assert requests.patch(f"{API}/expenses/{eid}", headers=owner, json={"amount": 5}, timeout=30).status_code == 200
    finally:
        requests.put(url, headers=owner, json={"closed_through": ""}, timeout=30)
        db.expenses.delete_one({"id": eid})
        db.expense_archive.delete_one({"id": eid})


def test_locked_month_also_protects_finished_maintenance(owner):
    db, mid = _db(), f"mnt_k3_{uuid.uuid4().hex[:8]}"
    veh = db.vehicles.find_one({}, {"id": 1})["id"]
    db.maintenance_records.insert_one({"id": mid, "vehicle_id": veh, "status": "done", "cost": 1000, "type": "servis",
                                       "completed_at": _iso(2006, 5, 5), "created_at": _iso(2006, 5, 1)})

    async def guard(d):
        from fastapi import HTTPException
        from services import finance_controls as fc
        keep = await fc.get_controls(d)
        await d.settings.update_one({"key": fc.CONTROLS_KEY}, {"$set": {"value": {**keep, "books_closed_through": "2006-06"}}}, upsert=True)
        try:
            for when, ok in ((_iso(2006, 6, 30, 23), False), (_iso(2006, 7, 1, 1), True)):
                try:
                    await fc.assert_open(d, when, "uji")
                    assert ok, when
                except HTTPException as exc:
                    assert not ok and exc.status_code == 409
            loop = __import__("asyncio").get_running_loop()
            return await loop.run_in_executor(None, lambda: [
                requests.patch(f"{API}/maintenance/{mid}", headers=owner, json={"cost": 9}, timeout=30).status_code,
                requests.delete(f"{API}/maintenance/{mid}", headers=owner, timeout=30).status_code])
        finally:
            await d.settings.update_one({"key": fc.CONTROLS_KEY}, {"$set": {"value": keep}})
    try:
        assert _run(guard) == [409, 409]
    finally:
        db.maintenance_records.delete_one({"id": mid})
        db.maintenance_archive.delete_one({"id": mid})


# ================================================================ riwayat harga/jadwal, titipan, gaji
def test_reschedule_records_old_price_and_schedule(owner, books):
    db = _db()
    veh = db.vehicles.find_one({"status": {"$ne": "maintenance"}}, {"id": 1})["id"]
    bid = books(vehicle_id=veh)
    r = requests.post(f"{API}/bookings/{bid}/reschedule", headers=owner, timeout=30, json={
        "start_datetime": _iso(2031, 4, 2, 7), "end_datetime": _iso(2031, 4, 3, 20), "reprice": False})
    assert r.status_code == 200, r.text
    (log,) = db.bookings.find_one({"id": bid})["finance_log"]
    assert _wib(log["start_from"]) == "2031-03-10" and _wib(log["start_to"]) == "2031-04-02" and "total_to" not in log


def test_group_reschedule_records_old_schedule(owner, group_fleet):  # noqa: F811
    from test_fix_grup import _cleanup, _create
    db, g = _db(), _create(owner, group_fleet, n=2, price=1_000_000)
    try:
        kid = db.bookings.find_one({"group_id": g["id"], "group_index": 1})
        shift = [(datetime.fromisoformat(kid[k]) + timedelta(days=40)).isoformat() for k in ("start_datetime", "end_datetime")]
        r = requests.post(f"{API}/booking-groups/{g['id']}/reschedule", headers=owner, timeout=60, json={
            "units": [{"booking_id": kid["id"], "start_datetime": shift[0], "end_datetime": shift[1]}], "reprice": False, "reason": "uji"})
        assert r.status_code == 200, r.text
        log = db.bookings.find_one({"id": kid["id"]})["finance_log"]
        assert len(log) == 1 and log[0]["start_from"] == kid["start_datetime"]
    finally:
        _cleanup(db, g["id"])


def test_customer_credit_counts_for_the_new_booking_when_it_is_used(owner, books):
    db = _db()
    a, b = books(customer_id="cus_k3_cr"), books(customer_id="cus_k3_cr", total_amount=250_000)
    assert _pay(owner, a, 1_250_000, accept_overpay=True, paid_at=_ago(45)).status_code == 200
    cr = db.customer_credits.find_one({"source_booking_id": a})
    r = requests.post(f"{API}/finance/customer-credits/{cr['id']}/apply", headers=owner, json={"booking_id": b}, timeout=30)
    assert r.status_code == 200, r.text
    row = db.payments.find_one({"booking_id": b})
    assert _wib(row["paid_at"]) == _ago(45) and _wib(row["applied_on"]) == _ago(0)  # kas lama, pembayaran booking hari ini


def test_payroll_cost_belongs_to_the_month_worked(owner):
    """KU-05: gaji periode lalu yang disetujui bulan ini dulu menjadi biaya bulan ini."""
    from services.payroll import create_payout_expense
    pid = f"pay_k3_{uuid.uuid4().hex[:8]}"
    end = (datetime.now(WIB).replace(day=1) - timedelta(days=1)).date().isoformat()

    async def go(db):
        eid = await create_payout_expense(db, {"id": pid, "total": 100, "driver_name": "Uji", "period_start": end[:8] + "01", "period_end": end})
        return await db.expenses.find_one({"id": eid})
    try:
        assert _wib(_run(go)["expense_date"]) == end
    finally:
        _db().expenses.delete_one({"payout_id": pid})


def test_verifying_a_transfer_proof_can_use_the_transfer_date(owner, books):
    db, bid, prf = _db(), books(), f"prf_k3_{uuid.uuid4().hex[:8]}"
    db.payment_proofs.insert_one({"id": prf, "booking_id": bid, "status": "pending", "amount_claimed": 300_000, "created_at": _iso(2026, 1, 1)})
    try:
        r = requests.post(f"{API}/bookings/{bid}/proofs/{prf}/verify", headers=owner, json={"amount": 300_000, "paid_at": _ago(6)}, timeout=30)
        assert r.status_code == 200, r.text
        assert _wib(r.json()["payment"]["paid_at"]) == _ago(6)
    finally:
        db.payment_proofs.delete_one({"id": prf})


def test_month_list_uses_wib_calendar():
    """KU-11: pukul 03.00 WIB tanggal 1, daftar bulan Arus Kas & proyeksi dulu masih berhenti di bulan lalu."""
    from services import analytics, geo
    real = geo.datetime

    class Dawn(real):
        @classmethod
        def now(cls, tz=None):
            return real(2026, 12, 31, 20, 0, tzinfo=timezone.utc).astimezone(tz)
    geo.datetime = Dawn
    try:
        assert analytics._month_keys(2) == ["2026-12", "2027-01"]
    finally:
        geo.datetime = real


# ================================================================ KU-06: ekspor mengikuti aturan yang dipilih
def _xlsx(tok, **params):
    from io import BytesIO
    from openpyxl import load_workbook
    r = requests.get(f"{API}/finance/export", headers=tok, params={"format": "excel", **params}, timeout=60)
    assert r.status_code == 200, r.text
    return load_workbook(BytesIO(r.content))


def test_export_uses_the_chosen_rule_and_lists_the_bookings(owner, nov_dec):
    """Dulu file ekspor selalu basis kas tanpa menyebutkannya, dan tidak ada rincian booking."""
    period = f"{Y}-12"
    for basis in ("settled", "cash", "accrual"):
        wb = _xlsx(owner, period=period, basis=basis)
        top = {r[0]: r[1] for r in wb["Laba-Rugi"].iter_rows(values_only=True) if r[0]}
        api = _get(owner, "/finance/pl-full", period=period, basis=basis)
        assert top["Pendapatan"] == api["revenue"] and top["Laba Bersih"] == api["profit"], basis
        assert top["Aturan pendapatan"] == {"settled": "Saat lunas (DP ditahan)", "cash": "Saat uang diterima",
                                            "accrual": "Saat perjalanan selesai"}[basis]
        rows = list(wb["Rincian Pendapatan"].iter_rows(min_row=2, values_only=True))
        assert sum(r[4] for r in rows) == api["revenue"], basis
        assert sum(r[4] for r in wb["Rincian Biaya"].iter_rows(min_row=2, values_only=True)) == api["total_cost"], basis
        assert ("DP Ditahan" in wb.sheetnames) == (basis == "settled")
    held = list(_xlsx(owner, period=period)["DP Ditahan"].iter_rows(values_only=True))
    assert [r[1] for r in held if r[0] == "DP ditahan akhir bulan"] == [1_000_000]
    assert requests.get(f"{API}/finance/export", headers=owner, params={"format": "pdf", "period": period}, timeout=60).content[:4] == b"%PDF"


def test_every_expense_category_has_a_label():
    from services.finance import EXPENSE_CATEGORIES
    from services.finance_export import CAT_LABEL
    assert set(EXPENSE_CATEGORIES) <= set(CAT_LABEL)
    js = open(os.path.join(os.path.dirname(__file__), "../../frontend/src/lib/financeLabels.js"), encoding="utf-8").read()
    assert [c for c in EXPENSE_CATEGORIES if f"{c}:" not in js] == []


def test_group_proof_uses_the_transfer_date_from_both_screens(owner, group_fleet):  # noqa: F811
    from test_fix_grup import _cleanup, _create
    db, g = _db(), _create(owner, group_fleet, n=2, price=1_000_000)
    try:
        for url, days in ((f"{API}/booking-groups/{g['id']}/proofs", 5), (f"{API}/bookings/{g['id']}/proofs", 4)):
            prf = f"prf_k3_{uuid.uuid4().hex[:8]}"
            db.payment_proofs.insert_one({"id": prf, "group_id": g["id"], "status": "pending", "amount_claimed": 500_000})
            r = requests.post(f"{url}/{prf}/verify", headers=owner, json={"amount": 500_000, "paid_at": _ago(days)}, timeout=60)
            assert r.status_code == 200, r.text
            assert db.group_payments.find_one({"proof_id": prf})["business_date"] == _ago(days)
    finally:
        _cleanup(db, g["id"])


def test_cash_received_matches_cash_flow_while_an_overpayment_is_still_unused(owner, books):
    """"Uang diterima" di Keuangan/Beranda/Rekap Tahun harus sama dengan kas masuk Arus Kas. Titipan yang belum dipakai
    dulu hanya terlihat di Arus Kas. Memakai bulan lama yang tidak disentuh tes lain (suite berjalan paralel)."""
    on = _ago(330)
    month = on[:7]

    def seen():
        get = lambda p, **q: requests.get(f"{API}{p}", headers=owner, params=q, timeout=60).json()  # noqa: E731
        flow = {m["month"]: m["cash_in"] for m in get("/finance/cashflow", months=14)["months"]}
        year = {m["month"]: m["cash_received"] for m in get("/finance/yearly", year=int(month[:4]))["months"]}
        return [flow[month], year[month]] + [
            get("/finance/summary", period=month, basis=b)["cash_received"] for b in ("settled", "cash", "accrual")]
    before = seen()
    assert _pay(owner, books(total_amount=1_000_000), 1_300_000, accept_overpay=True, paid_at=on).status_code == 200
    assert [b - a for a, b in zip(before, seen())] == [1_300_000] * 5
