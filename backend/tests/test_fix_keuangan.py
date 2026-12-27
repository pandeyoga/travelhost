"""Regresi perbaikan audit domain KEUANGAN (2026-12-16; register L & S-11 di
docs/audit/2026-12-16-audit-data-lanjutan.md). Butuh backend hidup + seed demo.

Ekspektasi terbalik: tiap tes gagal di kode sebelum perbaikan dan lulus sesudahnya."""
import io
import random
from datetime import datetime, timedelta, timezone

import pytest
import requests

from test_audit_fixes_r6b import API, _db, _login, _run

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def _tag():
    return f"fk{random.randint(100000, 999999)}"


def _now():
    return datetime.now(timezone.utc).isoformat()


def _month():
    from services.geo import business_month
    return business_month()


def _bk(tag, **extra):
    # Tanggal LAMPAU: daftar booking diurut start_datetime menurun → booking uji ini tidak "dipungut" tes lain
    # yang berjalan paralel (mereka memilih booking teratas yang masih bisa ditagih).
    return {"id": f"bk_{tag}", "code": f"TFK-{tag}".upper(), "status": "confirmed", "customer_name": "Uji Keuangan",
            "start_datetime": "2020-06-01T01:00:00+00:00", "end_datetime": "2020-06-02T01:00:00+00:00",
            "total_amount": 1000000, "paid_amount": 0, "payment_status": "belum_bayar", **extra}


def _clean(db, *bids):
    for bid in bids:
        db.bookings.delete_one({"id": bid})
        db.payments.delete_many({"booking_id": bid})
        db.invoices.delete_many({"booking_id": bid})
        db.events.delete_many({"ref_id": bid})
        db.trips.delete_many({"booking_id": bid})


def _uid(db, email):
    return (db.users.find_one({"email": email}, {"id": 1}) or {}).get("id")


# ------------------------------------------------------------------ L-05 / L-06 / L-11 / L-72 (pembayaran)
def test_penalty_rejected_on_active_booking():
    """L-05: `penalty` positif ke booking aktif dulu menaikkan terbayar & bisa mempromosikan hold."""
    db, owner, tag = _db(), _login("owner@demo.local"), _tag()
    db.bookings.insert_one(_bk(tag, status="hold", dp_amount=300000))
    try:
        r = requests.post(f"{API}/payments", headers=owner, timeout=20,
                          json={"booking_id": f"bk_{tag}", "amount": 300000, "type": "penalty"})
        assert r.status_code == 400, r.text
        b = db.bookings.find_one({"id": f"bk_{tag}"})
        assert b["paid_amount"] == 0 and b["status"] == "hold"
    finally:
        _clean(db, f"bk_{tag}")


def test_open_cancellation_fee_invoice_listed_in_receivables():
    """L-06: sisa denda pembatalan ditagih lewat invoice denda tetapi dulu tak pernah tampil di piutang."""
    db, owner, tag = _db(), _login("owner@demo.local"), _tag()
    db.bookings.insert_one(_bk(tag, status="cancelled", paid_amount=100000, cancellation_fee=300000))
    db.invoices.insert_one({"id": f"inv_{tag}", "number": f"INV-{tag}", "booking_id": f"bk_{tag}",
                            "type": "cancellation_fee", "status": "partial", "amount": 300000, "paid_before": 0,
                            "due_at": "2026-01-01T00:00:00+00:00"})
    try:
        ar = requests.get(f"{API}/finance/ar", headers=owner, timeout=20).json()
        rows = [i for i in ar["items"] if i["booking_id"] == f"bk_{tag}"]
        assert rows and rows[0]["kind"] == "cancellation_fee" and rows[0]["outstanding"] == 200000
    finally:
        _clean(db, f"bk_{tag}")


def test_idempotency_same_key_different_payload_is_422_and_replay_finishes_dp_gate():
    """L-11: kunci sama + isi beda dulu dijawab pembayaran lama tanpa peringatan. L-72/R4-14: crash setelah
    insert → retry hanya mengembalikan pembayaran lama, booking tetap 'hold' selamanya."""
    db, owner, tag = _db(), _login("owner@demo.local"), _tag()
    key = f"idem-{tag}"
    # Keadaan pasca-crash: pembayaran DP sudah tersimpan & terbayar naik, tetapi promosi hold belum jalan.
    db.bookings.insert_one(_bk(tag, status="hold", dp_amount=300000, paid_amount=300000))
    db.payments.insert_one({"id": f"pay_{tag}", "booking_id": f"bk_{tag}", "amount": 300000, "type": "dp",
                            "method": "transfer", "idempotency_key": key, "paid_at": _now()})
    try:
        bad = requests.post(f"{API}/payments", headers={**owner, "Idempotency-Key": key}, timeout=20,
                            json={"booking_id": f"bk_{tag}", "amount": 250000, "type": "dp"})
        assert bad.status_code == 422, bad.text
        again = requests.post(f"{API}/payments", headers={**owner, "Idempotency-Key": key}, timeout=20,
                              json={"booking_id": f"bk_{tag}", "amount": 300000, "type": "dp"})
        assert again.status_code == 200 and again.json()["id"] == f"pay_{tag}"
        b = db.bookings.find_one({"id": f"bk_{tag}"})
        assert b["status"] == "confirmed" and b["paid_amount"] == 300000
        assert db.audit_logs.find_one({"entity_type": "payment", "entity_id": f"pay_{tag}"})
    finally:
        _clean(db, f"bk_{tag}")
        db.audit_logs.delete_many({"entity_id": {"$in": [f"pay_{tag}", f"bk_{tag}"]}})


# ------------------------------------------------------------------ L-13 / L-21 / L-17 (laporan & piutang)
def test_fleet_roi_and_driver_performance_ignore_cancelled_trips():
    """L-13: Fleet ROI & kinerja sopir dulu menjumlah pendapatan trip BATAL."""
    db, tag = _db(), _tag()
    veh = db.vehicles.find_one({}, {"_id": 0, "id": 1})
    drv = db.drivers.find_one({}, {"_id": 0, "id": 1})
    if not veh or not drv:
        pytest.skip("seed tanpa armada/sopir")
    from services import analytics
    rng = analytics.parse_range(days=1)

    async def go(d):
        return await analytics.fleet_roi(d, rng), await analytics.driver_performance(d, rng)

    def rev(fleet, perf):  # pendapatan armada & sopir uji (0 bila belum ada baris)
        v = next((x for x in fleet["vehicles"] if x["vehicle_id"] == veh["id"]), {})
        p = next((x for x in perf["drivers"] if x["driver_id"] == drv["id"]), {})
        return round(v.get("revenue") or 0), round(p.get("revenue") or 0)
    before = rev(*_run(go))  # trip lain hari ini (data uji/E2E) ikut terhitung → bandingkan selisih, bukan angka mutlak
    now = _now()
    # KU-04: pendapatan armada berasal dari BOOKING unit itu (lunas hari ini), bukan dari kolom trip.
    db.bookings.insert_one(_bk(tag, status="completed", vehicle_id=veh["id"], total_amount=1000000, paid_amount=1000000,
                               start_datetime=now, end_datetime=now))
    db.payments.insert_one({"id": f"pay_{tag}", "booking_id": f"bk_{tag}", "amount": 1000000, "type": "settlement",
                            "cash_effect": "in", "paid_at": now})
    db.trips.insert_many([
        {"id": f"trp_{tag}a", "booking_id": f"bk_{tag}", "vehicle_id": veh["id"], "driver_id": drv["id"],
         "status": "completed", "revenue": 1000000, "created_at": now},
        {"id": f"trp_{tag}b", "booking_id": f"bk_{tag}", "vehicle_id": veh["id"], "driver_id": drv["id"],
         "status": "cancelled", "revenue": 7000000, "created_at": now}])
    try:
        after = rev(*_run(go))
        assert after[0] - before[0] == 1000000 and after[1] - before[1] == 1000000, (before, after)
    finally:
        _clean(db, f"bk_{tag}")


def test_receivables_exclude_pending_hold_and_totals_are_not_truncated():
    """L-17: piutang memuat permintaan `pending`/hold. L-21: total dihitung setelah `$limit` (terpotong)."""
    db, tag = _db(), _tag()
    big = 300_000_000_000  # sisa besar & unik → dua baris teratas, tahan derau tes paralel
    db.bookings.insert_many([_bk(f"{tag}p", status="pending"), _bk(f"{tag}h", status="hold"),
                             _bk(f"{tag}c", status="confirmed", total_amount=big),
                             _bk(f"{tag}d", status="completed", total_amount=big)])
    try:
        from services.finance import accounts_receivable

        async def go(d):
            return await accounts_receivable(d, limit=1), await accounts_receivable(d)
        small, full = _run(go)
        ids = {i["booking_id"] for i in full["items"]}
        assert f"bk_{tag}c" in ids and f"bk_{tag}d" in ids
        assert f"bk_{tag}p" not in ids and f"bk_{tag}h" not in ids
        assert full["awaiting_dp"]["count"] >= 1
        # limit=1: dulu total = jumlah baris yang LOLOS $limit (satu booking); kini total semua baris.
        assert small["truncated"] is True and len([i for i in small["items"] if i["kind"] == "booking"]) == 1
        assert small["total_outstanding"] >= 2 * big
    finally:
        _clean(db, *(f"bk_{tag}{s}" for s in "phcd"))


def test_write_off_is_owner_only_and_removes_from_receivables():
    """L-17: tanpa write-off, piutang booking selesai yang macet menumpuk selamanya."""
    db, owner, ops, tag = _db(), _login("owner@demo.local"), _login("ops@demo.local"), _tag()
    db.bookings.insert_one(_bk(tag, status="completed", paid_amount=400000))
    try:
        assert requests.post(f"{API}/finance/ar/bk_{tag}/write-off", headers=ops, timeout=20,
                             json={"reason": "macet"}).status_code == 403
        r = requests.post(f"{API}/finance/ar/bk_{tag}/write-off", headers=owner, timeout=20, json={"reason": "pelanggan hilang"})
        assert r.status_code == 200, r.text
        ar = requests.get(f"{API}/finance/ar", headers=owner, timeout=20).json()
        assert f"bk_{tag}" not in {i["booking_id"] for i in ar["items"]}
        assert db.bookings.find_one({"id": f"bk_{tag}"})["ar_written_off_amount"] == 600000
    finally:
        _clean(db, f"bk_{tag}")


# ------------------------------------------------------------------ L-18 (koreksi & penyesuaian)
def test_payment_reversal_is_paired_negative_entry_owner_only():
    """L-18: dulu tak ada jalur koreksi pembayaran salah catat (hanya edit DB / batal+refund)."""
    db, owner, ops, tag = _db(), _login("owner@demo.local"), _login("ops@demo.local"), _tag()
    db.bookings.insert_one(_bk(tag))
    try:
        p = requests.post(f"{API}/payments", headers=owner, timeout=20,
                          json={"booking_id": f"bk_{tag}", "amount": 400000, "type": "dp"}).json()
        assert requests.post(f"{API}/finance/payments/{p['id']}/reverse", headers=ops, timeout=20,
                             json={"reason": "salah booking"}).status_code == 403
        r = requests.post(f"{API}/finance/payments/{p['id']}/reverse", headers=owner, timeout=20, json={"reason": "salah booking"})
        assert r.status_code == 200, r.text
        assert r.json()["amount"] == -400000 and r.json()["reverses"] == p["id"]
        assert requests.post(f"{API}/finance/payments/{p['id']}/reverse", headers=owner, timeout=20,
                             json={"reason": "ulang"}).status_code == 409
        b = db.bookings.find_one({"id": f"bk_{tag}"})
        assert b["paid_amount"] == 0 and b["payment_status"] == "belum_bayar"
        assert sum(x["amount"] for x in db.payments.find({"booking_id": f"bk_{tag}"})) == 0
        assert requests.post(f"{API}/payments/{p['id']}/receipt", headers=owner, timeout=20).status_code == 400
    finally:
        _clean(db, f"bk_{tag}")


def test_bill_adjustment_changes_total_atomically_and_discount_is_owner_only():
    """L-18: dulu tak ada cara menambah biaya (jam tambahan/BBM) selain jadwal ulang."""
    db, owner, ops, tag = _db(), _login("owner@demo.local"), _login("ops@demo.local"), _tag()
    db.bookings.insert_one(_bk(tag, paid_amount=600000, price_breakdown=[{"label": "Sewa", "amount": 1000000}]))
    try:
        r = requests.post(f"{API}/finance/bookings/bk_{tag}/adjustments", headers=ops, timeout=20,
                          json={"label": "Jam tambahan", "amount": 200000})
        assert r.status_code == 200, r.text
        b = db.bookings.find_one({"id": f"bk_{tag}"})
        assert b["total_amount"] == 1200000 and b["price_breakdown"][-1]["amount"] == 200000
        assert requests.post(f"{API}/finance/bookings/bk_{tag}/adjustments", headers=ops, timeout=20,
                             json={"label": "Diskon", "amount": -100000}).status_code == 403
        assert requests.post(f"{API}/finance/bookings/bk_{tag}/adjustments", headers=owner, timeout=20,
                             json={"label": "Diskon", "amount": -700000}).status_code == 400  # < terbayar
    finally:
        _clean(db, f"bk_{tag}")


# ------------------------------------------------------------------ L-19 / L-20 (refund & arus kas)
def _cf_month(owner):
    cf = requests.get(f"{API}/finance/cashflow?months=1&horizon=0", headers=owner, timeout=30).json()
    return cf, cf["months"][-1]


def test_refund_is_cash_out_only_when_transferred_with_segregation():
    """L-19: refund dulu dicatat kas keluar saat keputusan, tanpa status transfer/bukti."""
    db, owner, ops, tag = _db(), _login("owner@demo.local"), _login("ops@demo.local"), _tag()
    db.bookings.insert_one(_bk(tag, status="cancelled"))
    big = 7_777_777_000  # nominal besar & unik → tahan derau tes paralel di bulan berjalan
    db.payments.insert_one({"id": f"pay_{tag}", "booking_id": f"bk_{tag}", "amount": -big, "type": "refund",
                            "method": "refund", "paid_at": _now(), "refund_status": "pending",
                            "recorded_by": _uid(db, "ops@demo.local")})
    try:
        cf, m0 = _cf_month(owner)
        assert cf["pending_refunds"]["amount"] >= big and m0["cash_out"] < big  # belum ditransfer → bukan kas keluar
        r = requests.post(f"{API}/finance/refunds/pay_{tag}/pay", headers=ops, timeout=30,
                          files={"proof": ("b.png", io.BytesIO(PNG), "image/png")})
        assert r.status_code == 403, r.text  # pemutus refund ≠ pentransfer (S-11)
        r = requests.post(f"{API}/finance/refunds/pay_{tag}/pay", headers=owner, timeout=30,
                          files={"proof": ("b.png", io.BytesIO(PNG), "image/png")}, data={"bank_name": "BCA"})
        assert r.status_code == 200, r.text
        assert r.json()["refund_status"] == "paid" and "sig=" in r.json()["refund_proof_url"]
        _, m1 = _cf_month(owner)
        assert m1["cash_out"] - m0["cash_out"] >= big
    finally:
        _clean(db, f"bk_{tag}")


def test_cashflow_reads_partner_settlements_and_opening_balance():
    """L-20: pelunasan mitra tak dibaca arus kas (kas keluar mitra = COGS saat konfirmasi) & "saldo" mulai 0."""
    db, owner, tag = _db(), _login("owner@demo.local"), _tag()
    prev = db.settings.find_one({"key": "cash_opening_balance"}, {"_id": 0})
    try:
        _, m0 = _cf_month(owner)
        db.partner_settlements.insert_one({"id": f"pst_{tag}", "partner_id": f"prt_{tag}", "amount": 3_333_333_000,
                                           "paid_at": _now(), "created_at": _now()})
        db.expenses.insert_one({"id": f"exp_{tag}", "category": "sewa_mitra", "amount": 9_000_000_000_000,
                                "subcharter_id": f"sbc_{tag}", "created_at": _now()})
        _, m1 = _cf_month(owner)
        delta = m1["cash_out"] - m0["cash_out"]
        assert 3_333_333_000 <= delta < 9_000_000_000_000  # pelunasan dihitung, COGS saat konfirmasi tidak
        r = requests.put(f"{API}/finance/cash-opening", headers=owner, timeout=20, json={"amount": 5000000, "as_of": _month()})
        assert r.status_code == 200, r.text
        cf, m2 = _cf_month(owner)
        assert cf["balance_basis"] == "opening_balance" and round(m2["balance"]) == round(5000000 + m2["net"])
        assert requests.put(f"{API}/finance/cash-opening", headers=_login("ops@demo.local"), timeout=20,
                            json={"amount": 1, "as_of": _month()}).status_code == 403
    finally:
        db.partner_settlements.delete_one({"id": f"pst_{tag}"})
        db.expenses.delete_one({"id": f"exp_{tag}"})
        if prev:
            db.settings.replace_one({"key": "cash_opening_balance"}, prev)
        else:
            db.settings.delete_one({"key": "cash_opening_balance"})


# ------------------------------------------------------------------ L-22 / L-23 (akrual, pajak & meterai)
def test_accrual_pl_recognizes_completed_bookings_and_defers_deposits():
    """L-22: laba-rugi hanya basis kas campuran (DP bulan depan = pendapatan bulan ini)."""
    db, owner, tag = _db(), _login("owner@demo.local"), _tag()
    now = datetime.now(timezone.utc)
    db.bookings.insert_many([
        _bk(f"{tag}a", status="completed", total_amount=2000000, paid_amount=2000000,
            end_datetime=now.isoformat()),
        _bk(f"{tag}b", status="confirmed", total_amount=3000000, paid_amount=900000,
            end_datetime=(now + timedelta(days=400)).isoformat())])
    db.payments.insert_one({"id": f"pay_{tag}", "booking_id": f"bk_{tag}b", "amount": 900000, "type": "dp",
                            "method": "transfer", "paid_at": now.isoformat()})
    try:
        acc = requests.get(f"{API}/finance/pl-full?basis=accrual", headers=owner, timeout=30).json()
        assert acc["basis"] == "accrual" and "konsultan" in acc["basis_note"]
        assert acc["revenue_breakdown"]["services"] >= 2000000
        assert acc["deferred_revenue"] >= 900000
        assert requests.get(f"{API}/finance/pl-full?basis=xyz", headers=owner, timeout=20).status_code == 400
        assert requests.get(f"{API}/finance/pl-full?period=2026-13", headers=owner, timeout=20).status_code == 400
        assert requests.get(f"{API}/finance/pl-full", headers=owner, timeout=30).json()["basis"] == "settled"  # bawaan
        assert requests.get(f"{API}/finance/pl-full?basis=cash", headers=owner, timeout=30).json()["basis"] == "cash"
    finally:
        _clean(db, f"bk_{tag}a", f"bk_{tag}b")


def test_pph23_withholding_is_non_cash_and_large_documents_flag_stamp_duty():
    """L-23: potongan PPh 23 tak bisa dicatat (pelanggan korporat tak pernah lunas); meterai tak terkait nominal."""
    db, owner, tag = _db(), _login("owner@demo.local"), _tag()
    db.bookings.insert_one(_bk(tag, total_amount=8000000, customer_id=None))
    try:
        assert requests.post(f"{API}/payments", headers=owner, timeout=20,
                             json={"booking_id": f"bk_{tag}", "amount": 160000, "type": "pph23"}).status_code == 400
        r = requests.post(f"{API}/payments", headers=owner, timeout=20,
                          json={"booking_id": f"bk_{tag}", "amount": 160000, "type": "pph23", "withholding_ref": "BP-001"})
        assert r.status_code == 200, r.text
        assert r.json()["cash_effect"] == "none" and r.json()["withholding_ref"] == "BP-001"
        assert requests.post(f"{API}/payments/{r.json()['id']}/receipt", headers=owner, timeout=20).status_code == 400
        inv = requests.post(f"{API}/invoices", headers=owner, timeout=30, json={"booking_id": f"bk_{tag}", "kind": "full"})
        assert inv.status_code == 200, inv.text
        assert inv.json()["stamp_duty_required"] is True
        pdf = requests.get(f"{API}/invoices/{inv.json()['id']}/pdf", headers=owner, timeout=30)
        assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
        big = requests.post(f"{API}/payments", headers=owner, timeout=20,
                            json={"booking_id": f"bk_{tag}", "amount": 6000000, "type": "settlement"}).json()
        rc = requests.post(f"{API}/payments/{big['id']}/receipt", headers=owner, timeout=30)
        assert rc.status_code == 200 and rc.json()["receipt_stamp_duty_required"] is True
    finally:
        _clean(db, f"bk_{tag}")


# ------------------------------------------------------------------ L-25 / L-27 / L-72 (fee sopir)
def test_partial_withdrawal_settles_fee_accrual_partially_with_explicit_links():
    """L-25: pencairan parsial dulu tak menandai apa pun (utang sopir terbaca penuh). L-27: tanpa tautan."""
    db, tag = _db(), _tag()
    did = f"drv_{tag}"
    db.driver_fee_entries.insert_one({"id": f"dfe_{tag}", "driver_id": did, "trip_id": f"trp_{tag}", "amount": 150000,
                                      "expense_id": f"exp_{tag}", "expensed_by": "accrual", "created_at": _now()})
    db.expenses.insert_one({"id": f"exp_{tag}", "category": "gaji_driver", "amount": 150000, "source": "driver_fee",
                            "driver_id": did, "driver_fee_entry_id": f"dfe_{tag}", "paid": False, "created_at": _now()})
    db.driver_withdrawals.insert_one({"id": f"wdr_{tag}", "driver_id": did, "amount": 100000, "status": "paid",
                                      "paid_at": _now(), "created_at": _now()})
    try:
        from services.driver_fee_ledger import settle, unpaid_accrued

        async def go(d):
            await settle(d, did)
            return await unpaid_accrued(d, did)
        assert _run(go) == 50000
        exp = db.expenses.find_one({"id": f"exp_{tag}"})
        assert exp["paid_amount"] == 100000 and exp["paid"] is False
        assert db.driver_withdrawals.find_one({"id": f"wdr_{tag}"})["settled_entries"] == [{"entry_id": f"dfe_{tag}", "amount": 100000}]
        assert db.driver_fee_entries.find_one({"id": f"dfe_{tag}"})["settled_amount"] == 100000
    finally:
        db.driver_fee_entries.delete_many({"driver_id": did})
        db.expenses.delete_many({"driver_id": did})
        db.driver_withdrawals.delete_many({"driver_id": did})


def test_paying_already_paid_withdrawal_repairs_interrupted_settlement():
    """L-72/R4-16: crash setelah CAS `paid` → akrual fee tetap belum lunas; retry dijawab 400 tanpa perbaikan."""
    db, owner, tag = _db(), _login("owner@demo.local"), _tag()
    did = f"drv_{tag}"
    db.driver_fee_entries.insert_one({"id": f"dfe_{tag}", "driver_id": did, "trip_id": f"trp_{tag}", "amount": 100000,
                                      "expense_id": f"exp_{tag}", "expensed_by": "accrual", "created_at": _now()})
    db.expenses.insert_one({"id": f"exp_{tag}", "category": "gaji_driver", "amount": 100000, "source": "driver_fee",
                            "driver_id": did, "driver_fee_entry_id": f"dfe_{tag}", "paid": False, "created_at": _now()})
    db.driver_withdrawals.insert_one({"id": f"wdr_{tag}", "driver_id": did, "amount": 100000, "status": "paid",
                                      "paid_at": _now(), "created_at": _now()})
    try:
        r = requests.post(f"{API}/payroll/withdrawals/wdr_{tag}/pay", headers=owner, timeout=30,
                          files={"proof": ("b.png", io.BytesIO(PNG), "image/png")})
        assert r.status_code == 400
        assert db.expenses.find_one({"id": f"exp_{tag}"})["paid"] is True
    finally:
        db.driver_fee_entries.delete_many({"driver_id": did})
        db.expenses.delete_many({"driver_id": did})
        db.driver_withdrawals.delete_many({"driver_id": did})


# ------------------------------------------------------------------ S-11 (pemisahan tugas)
def test_withdrawal_uses_master_account_and_payer_must_differ_from_requester():
    """S-11/K-02: ops dulu membuat pencairan atas nama sopir ke rekening diketik bebas lalu membayarnya sendiri."""
    db, owner, ops, tag = _db(), _login("owner@demo.local"), _login("ops@demo.local"), _tag()
    did = f"drv_{tag}"
    db.drivers.insert_one({"id": did, "name": f"Sopir {tag}", "status": "offline"})
    db.driver_fee_entries.insert_one({"id": f"dfe_{tag}", "driver_id": did, "trip_id": f"trp_{tag}", "amount": 500000,
                                      "expensed_by": "accrual", "created_at": _now()})
    try:
        acct = {"bank_name": "BCA", "account_number": "111222333", "account_name": "Sopir Asli"}
        assert requests.put(f"{API}/drivers/{did}/bank-account", headers=ops, timeout=20, json=acct).status_code == 403
        assert requests.put(f"{API}/drivers/{did}/bank-account", headers=owner, timeout=20, json=acct).status_code == 200
        bad = requests.post(f"{API}/driver/fees/withdraw", headers=ops, timeout=20, json={
            "driver_id": did, "amount": 100000, "bank_name": "BRI", "account_number": "999888777", "account_name": "Orang Lain"})
        assert bad.status_code == 400, bad.text
        ok = requests.post(f"{API}/driver/fees/withdraw", headers=ops, timeout=20, json={"driver_id": did, "amount": 100000})
        assert ok.status_code == 200, ok.text
        wd = ok.json()
        assert wd["account_number"] == "111222333" and wd["account_source"] == "master"
        r = requests.post(f"{API}/payroll/withdrawals/{wd['id']}/pay", headers=ops, timeout=30,
                          files={"proof": ("b.png", io.BytesIO(PNG), "image/png")})
        assert r.status_code == 403, r.text
        r = requests.post(f"{API}/payroll/withdrawals/{wd['id']}/pay", headers=owner, timeout=30,
                          files={"proof": ("b.png", io.BytesIO(PNG), "image/png")})
        assert r.status_code == 200, r.text
        over = requests.post(f"{API}/driver/fees/withdraw", headers=owner, timeout=20, json={
            "driver_id": did, "amount": 50000, "bank_name": "BRI", "account_number": "999888777", "account_name": "Lain"})
        assert over.status_code == 200 and over.json()["account_source"] == "override"
    finally:
        db.drivers.delete_one({"id": did})
        db.driver_fee_entries.delete_many({"driver_id": did})
        db.driver_withdrawals.delete_many({"driver_id": did})
        db.expenses.delete_many({"driver_id": did})


def test_payroll_approval_segregation_and_strict_setting():
    """S-11: generate→approve→pay payroll dulu bisa oleh satu akun. Default: owner dikecualikan; ketat = tidak."""
    db, owner, ops, tag = _db(), _login("owner@demo.local"), _login("ops@demo.local"), _tag()
    did = f"drv_{tag}"
    db.drivers.insert_one({"id": did, "name": f"Sopir {tag}", "status": "offline",
                           "comp": {"base_salary_monthly": 3000000, "enable_base": True}})
    body = {"driver_id": did, "period_type": "monthly", "period_start": "2031-01-01", "period_end": "2031-01-31"}
    try:
        p = requests.post(f"{API}/payroll/payouts/generate", headers=ops, timeout=20, json=body)
        assert p.status_code == 200, p.text
        pid = p.json()["id"]
        assert requests.post(f"{API}/payroll/payouts/{pid}/approve", headers=ops, timeout=20).status_code == 403
        assert requests.post(f"{API}/payroll/payouts/{pid}/approve", headers=owner, timeout=20).status_code == 200
        q = requests.post(f"{API}/payroll/payouts/generate", headers=owner, timeout=20,
                          json={**body, "period_start": "2031-02-01", "period_end": "2031-02-28"}).json()
        assert requests.post(f"{API}/payroll/payouts/{q['id']}/approve", headers=owner, timeout=20).status_code == 200
        assert requests.put(f"{API}/finance/controls", headers=ops, timeout=20, json={"sod_strict": True}).status_code == 403
    finally:
        db.drivers.delete_one({"id": did})
        db.driver_payouts.delete_many({"driver_id": did})
        db.expenses.delete_many({"driver_id": did})
    # Mode ketat (pengaturan owner) diuji di dalam proses — tanpa mengubah pengaturan global DB bersama.
    from types import SimpleNamespace
    from fastapi import HTTPException
    from services import finance_controls as fc

    class _Settings:
        async def find_one(self, *a, **k):
            return {"key": fc.CONTROLS_KEY, "value": {"sod_strict": True}}

    async def strict(_d):
        fake = SimpleNamespace(settings=_Settings())
        with pytest.raises(HTTPException) as ei:
            await fc.assert_segregation(fake, {"id": "own", "role": "owner"}, "own", "persetujuan payroll")
        await fc.assert_segregation(fake, {"id": "other", "role": "ops_admin"}, "own", "persetujuan payroll")
        return ei.value.status_code
    assert _run(strict) == 403


# ------------------------------------------------------------------ L-16 / L-72 (payroll)
def test_payout_patch_is_audited_pct_capped_and_unique_per_period():
    """L-16: PATCH payout tanpa audit; persen komisi tanpa batas; tanpa unik (sopir, periode)."""
    db, owner, tag = _db(), _login("owner@demo.local"), _tag()
    did = f"drv_{tag}"
    db.drivers.insert_one({"id": did, "name": f"Sopir {tag}", "status": "offline"})
    try:
        assert requests.patch(f"{API}/drivers/{did}/compensation", headers=owner, timeout=20,
                              json={"commission_pct_revenue": 150}).status_code == 422
        p = requests.post(f"{API}/payroll/payouts/generate", headers=owner, timeout=20, json={
            "driver_id": did, "period_type": "monthly", "period_start": "2031-03-01", "period_end": "2031-03-31"}).json()
        r = requests.patch(f"{API}/payroll/payouts/{p['id']}", headers=owner, timeout=20,
                           json={"bonuses": [{"label": "Lembur", "amount": 250000.6}]})
        assert r.status_code == 200 and r.json()["bonus_total"] == 250001
        assert db.audit_logs.find_one({"entity_type": "driver_payout", "entity_id": p["id"], "action": "update"})
        from pymongo.errors import DuplicateKeyError
        with pytest.raises(DuplicateKeyError):
            db.driver_payouts.insert_one({"id": f"dpo_{tag}", "driver_id": did, "period_start": "2031-03-01",
                                          "period_end": "2031-03-31"})
    finally:
        db.drivers.delete_one({"id": did})
        db.driver_payouts.delete_many({"driver_id": did})
        db.audit_logs.delete_many({"entity_id": {"$regex": f"^dpo_|{did}"}, "summary": {"$regex": tag}})


def test_payout_patch_racing_approval_is_rejected():
    """L-16/E-42: approve di sela baca & tulis PATCH → total payout ≠ expense gaji (dulu tanpa CAS)."""
    db, tag = _db(), _tag()
    import routers.payroll as rp
    from fastapi import HTTPException
    from schemas import PayoutUpdate
    db.driver_payouts.insert_one({"id": f"dpo_{tag}", "driver_id": f"drv_{tag}", "driver_name": "Uji", "status": "draft",
                                  "period_start": "2031-04-01", "period_end": "2031-04-30", "base_salary": 1000000,
                                  "bonuses": [], "deductions": [], "notes": "", "total": 1000000})
    orig_ct = rp.pr.compute_totals

    def racing(doc):  # approve masuk tepat di sela baca & tulis
        db.driver_payouts.update_one({"id": f"dpo_{tag}"}, {"$set": {"status": "approved"}})
        return orig_ct(doc)

    async def go(d):
        orig_get = rp.get_db
        rp.get_db, rp.pr.compute_totals = (lambda: d), racing
        try:
            with pytest.raises(HTTPException) as ei:
                await rp.update_payout(f"dpo_{tag}", PayoutUpdate(bonuses=[{"label": "x", "amount": 500000}]),
                                       {"id": "u", "name": "Uji"})
            return ei.value.status_code
        finally:
            rp.get_db, rp.pr.compute_totals = orig_get, orig_ct
    try:
        assert _run(go) == 409
        assert db.driver_payouts.find_one({"id": f"dpo_{tag}"})["total"] == 1000000
    finally:
        db.driver_payouts.delete_one({"id": f"dpo_{tag}"})


def test_approved_payout_without_expense_is_repaired_on_retry_and_pay():
    """L-72/R4-13: crash setelah CAS approve → payout approved tanpa expense; retry 400, bayar jalan tanpa biaya."""
    db, owner, tag = _db(), _login("owner@demo.local"), _tag()
    did = f"drv_{tag}"
    db.driver_payouts.insert_one({"id": f"dpo_{tag}", "driver_id": did, "driver_name": "Uji", "status": "approved",
                                  "period_start": "2031-05-01", "period_end": "2031-05-31", "total": 2000000,
                                  "expense_id": None})
    try:
        assert requests.post(f"{API}/payroll/payouts/dpo_{tag}/approve", headers=owner, timeout=20).status_code == 400
        assert db.expenses.count_documents({"payout_id": f"dpo_{tag}"}) == 1
        r = requests.post(f"{API}/payroll/payouts/dpo_{tag}/pay", headers=owner, timeout=20)
        assert r.status_code == 200, r.text
        assert db.expenses.count_documents({"payout_id": f"dpo_{tag}"}) == 1
        assert db.expenses.find_one({"payout_id": f"dpo_{tag}"})["paid"] is True
    finally:
        db.driver_payouts.delete_one({"id": f"dpo_{tag}"})
        db.expenses.delete_many({"payout_id": f"dpo_{tag}"})


# ------------------------------------------------------------------ L-28 (jadwal ulang)
def test_reschedule_reprice_rejects_payment_that_landed_mid_validation():
    """L-28: jadwal ulang membaca `paid` di luar CAS — pembayaran di sela membuat harga baru < terbayar."""
    tag = _tag()
    import routers.bookings as rb
    from fastapi import HTTPException
    from schemas import BookingReschedule

    async def go(d):
        veh = await d.vehicles.find_one({}, {"_id": 0})
        if not veh:
            return None
        await d.bookings.insert_one(_bk(tag, vehicle_id=veh["id"], vehicle_name=veh.get("name"), paid_amount=500000))
        orig_get, orig_rp = rb.get_db, rb.bs.repriced_fields

        async def racing(db_, booking, vehicle, **kw):
            await d.bookings.update_one({"id": f"bk_{tag}"}, {"$inc": {"paid_amount": 400000}})  # pembayaran di sela
            return {"total_amount": 800000}, ""
        rb.get_db, rb.bs.repriced_fields = (lambda: d), racing
        try:
            with pytest.raises(HTTPException) as ei:
                await rb.reschedule_booking(f"bk_{tag}", BookingReschedule(
                    start_datetime="2033-03-05T01:00:00+00:00", end_datetime="2033-03-06T01:00:00+00:00"),
                    {"id": "u", "name": "Uji", "role": "owner"})
            return ei.value.status_code, await d.bookings.find_one({"id": f"bk_{tag}"})
        finally:
            rb.get_db, rb.bs.repriced_fields = orig_get, orig_rp
            await d.bookings.delete_one({"id": f"bk_{tag}"})
    out = _run(go)
    if out is None:
        pytest.skip("seed tanpa armada")
    code, doc = out
    assert code == 409 and doc["total_amount"] == 1000000 and doc["paid_amount"] == 900000


# ------------------------------------------------------------------ L-30 / L-31 / L-32 (dokumen)
def test_deleted_expense_and_maintenance_are_archived_not_destroyed():
    """L-30: biaya manual & perawatan dulu dihapus permanen (laporan bulan lalu berubah tanpa jejak)."""
    db, owner, tag = _db(), _login("owner@demo.local"), _tag()
    veh = db.vehicles.find_one({}, {"_id": 0, "id": 1, "name": 1})
    try:
        e = requests.post(f"{API}/expenses", headers=owner, timeout=20, json={"category": "bbm", "amount": 75000, "note": tag}).json()
        r = requests.delete(f"{API}/expenses/{e['id']}?reason=salah%20input", headers=owner, timeout=20)
        assert r.status_code == 200 and r.json()["archived"] is True
        assert not db.expenses.find_one({"id": e["id"]})
        arc = db.expense_archive.find_one({"id": e["id"]})
        assert arc and arc["delete_reason"] == "salah input" and arc["amount"] == 75000
        listed = requests.get(f"{API}/expenses?archived=true", headers=owner, timeout=20).json()
        assert any(x["id"] == e["id"] for x in listed)
        if veh:
            db.maintenance_records.insert_one({"id": f"mnt_{tag}", "vehicle_id": veh["id"], "vehicle_name": veh.get("name"),
                                               "title": "Uji", "status": "done", "cost": 500000, "created_at": _now()})
            assert requests.delete(f"{API}/maintenance/mnt_{tag}", headers=owner, timeout=20).status_code == 200
            assert db.maintenance_archive.find_one({"id": f"mnt_{tag}"})["cost"] == 500000
    finally:
        db.expense_archive.delete_many({"note": tag})
        db.maintenance_archive.delete_one({"id": f"mnt_{tag}"})
        db.maintenance_records.delete_one({"id": f"mnt_{tag}"})


def test_reopening_void_invoice_overlapping_live_invoice_is_rejected():
    """L-31: void→draft tanpa cek tumpang-tindih → dua invoice lunas atas uang yang sama."""
    db, owner, tag = _db(), _login("owner@demo.local"), _tag()
    db.bookings.insert_one(_bk(tag, paid_amount=100000))
    db.invoices.insert_many([
        {"id": f"inv_{tag}a", "number": f"INV-{tag}A", "booking_id": f"bk_{tag}", "kind": "dp", "status": "void",
         "amount": 300000, "paid_before": 0, "subtotal": 1000000, "created_at": _now()},
        {"id": f"inv_{tag}b", "number": f"INV-{tag}B", "booking_id": f"bk_{tag}", "kind": "dp", "status": "partial",
         "amount": 300000, "paid_before": 0, "subtotal": 1000000, "created_at": _now()}])
    try:
        r = requests.patch(f"{API}/invoices/inv_{tag}a", headers=owner, timeout=20, json={"status": "draft"})
        assert r.status_code == 409, r.text
        assert db.invoices.find_one({"id": f"inv_{tag}a"})["status"] == "void"
        db.invoices.update_one({"id": f"inv_{tag}b"}, {"$set": {"status": "void"}})
        assert requests.patch(f"{API}/invoices/inv_{tag}a", headers=owner, timeout=20,
                              json={"status": "draft"}).status_code == 200  # tak ada lagi yang tumpang-tindih
    finally:
        _clean(db, f"bk_{tag}")


def test_invoice_status_single_rule_and_explicit_allocation():
    """L-32: sinkron per-bayar & sinkron massal dulu punya aturan status berbeda; alokasi implisit."""
    from services.documents import invoice_status_for
    from services.finance_automation import _status_from_paid
    for amount, covered, cur in [(300, 300, "sent"), (300, 100, "sent"), (300, 0, "paid"), (300, 0, "partial"), (300, 0, "draft")]:
        assert _status_from_paid(amount, covered, cur) == invoice_status_for({"amount": amount, "status": cur}, covered)
    assert invoice_status_for({"amount": 300, "status": "paid"}, 0, keep_paid=False) == "sent"
    db, owner, tag = _db(), _login("owner@demo.local"), _tag()
    db.bookings.insert_one(_bk(tag))
    db.invoices.insert_one({"id": f"inv_{tag}", "number": f"INV-{tag}", "booking_id": f"bk_{tag}", "kind": "dp",
                            "status": "sent", "amount": 300000, "paid_before": 0, "subtotal": 1000000})
    try:
        requests.post(f"{API}/payments", headers=owner, timeout=20, json={"booking_id": f"bk_{tag}", "amount": 100000, "type": "dp"})
        inv = db.invoices.find_one({"id": f"inv_{tag}"})
        assert inv["status"] == "partial" and inv["allocated_amount"] == 100000
    finally:
        _clean(db, f"bk_{tag}")


# ------------------------------------------------------------------ L-70 / L-12 / L-72 (lain-lain)
def test_money_rounds_half_up_like_frontend_and_addons_are_integers():
    """L-70: half-to-even (money(2.5)=2; 1.502.500→1.502.000) ≠ Math.round FE; add-on pecahan tersimpan."""
    from core_utils import money
    from schemas import AddOn
    from services.pricing import _round
    assert money(2.5) == 3 and money(1502500.5) == 1502501
    assert _round(1502500, 1000) == 1503000 and _round(1503500, 1000) == 1504000
    assert AddOn(label="x", amount=250000.75).amount == 250001


def test_manual_partner_settlement_capped_at_remaining_payable():
    """L-12 (sisa): pelunasan mitra manual dulu tanpa batas sisa utang (AP negatif)."""
    db, owner, tag = _db(), _login("owner@demo.local"), _tag()
    db.partners.insert_one({"id": f"prt_{tag}", "name": f"Mitra {tag}"})
    db.subcharters.insert_one({"id": f"sbc_{tag}", "code": f"SC-{tag}", "partner_id": f"prt_{tag}", "status": "confirmed",
                               "cost": 1000000, "booking_id": f"bk_{tag}"})
    try:
        over = requests.post(f"{API}/partners/prt_{tag}/settlements", headers=owner, timeout=20,
                             json={"amount": 1200000, "subcharter_id": f"sbc_{tag}"})
        assert over.status_code == 400, over.text
        ok = requests.post(f"{API}/partners/prt_{tag}/settlements", headers=owner, timeout=20,
                           json={"amount": 1000000, "subcharter_id": f"sbc_{tag}"})
        assert ok.status_code == 200, ok.text
        assert requests.post(f"{API}/partners/prt_{tag}/settlements", headers=owner, timeout=20,
                             json={"amount": 1}).status_code == 400  # AP mitra sudah 0
    finally:
        db.partners.delete_one({"id": f"prt_{tag}"})
        db.subcharters.delete_one({"id": f"sbc_{tag}"})
        db.partner_settlements.delete_many({"partner_id": f"prt_{tag}"})


def test_lead_ads_interrupted_ingest_is_resumed_on_redelivery():
    """L-72/R4-17: crash setelah `platform_leads` tersimpan → redelivery dianggap duplikat → lead CRM hilang."""
    db, tag = _db(), _tag()
    old = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    db.platform_leads.insert_one({"id": f"plead_{tag}", "provider": "meta", "leadgen_id": f"lg{tag}", "form_id": "",
                                  "page_id": "", "ad_id": "", "adset_id": "", "campaign_id": "",
                                  "fields": {"name": "Calon", "phone": f"0812{random.randint(10000000, 99999999)}"},
                                  "fetch_status": "ok", "lead_id": None, "status": "received", "claimed_at": old,
                                  "created_at": old})
    try:
        from services.lead_ads import ingest
        res = _run(lambda d: ingest(d, {"leadgen_id": f"lg{tag}"}))
        assert res["status"] == "received" and res["lead_id"]
        assert db.platform_leads.find_one({"leadgen_id": f"lg{tag}"})["status"] == "processed"
        assert db.leads.count_documents({"platform_lead_id": f"plead_{tag}"}) == 1
        again = _run(lambda d: ingest(d, {"leadgen_id": f"lg{tag}"}))
        assert again["status"] == "duplicate" and db.leads.count_documents({"platform_lead_id": f"plead_{tag}"}) == 1
    finally:
        db.leads.delete_many({"platform_lead_id": f"plead_{tag}"})
        db.platform_leads.delete_one({"leadgen_id": f"lg{tag}"})
