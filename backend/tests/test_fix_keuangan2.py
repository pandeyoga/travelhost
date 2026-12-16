"""Regresi perbaikan audit domain KEUANGAN putaran 2 (2026-12-16): sisa L-72, L-18, L-27, L-32, L-70, L-12
(register L di docs/audit/2026-12-16-audit-data-lanjutan.md; catatan docs/audit/perbaikan/keuangan2.md).
Butuh backend hidup + seed demo. Data uji ber-id acak & dibersihkan di `finally`.

Ekspektasi terbalik: tiap tes gagal di kode sebelum perbaikan dan lulus sesudahnya."""
import random
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import requests

from test_audit_fixes_r6b import API, ENV, ROOT, _db, _login, _run
from test_fix_grup import _cleanup as _group_cleanup
from test_fix_grup import _create as _group_create
from test_fix_grup import _pay as _group_pay
from test_fix_grup import fleet, owner  # noqa: F401 — fixture modul (armada/sopir/pelanggan uji)


def _tag():
    return f"k2{random.randint(100000, 999999)}"


def _now(**delta):
    return (datetime.now(timezone.utc) + timedelta(**delta)).isoformat()


def _bk(tag, **extra):
    return {"id": f"bk_{tag}", "code": f"TK2-{tag}".upper(), "status": "confirmed", "customer_name": "Uji Keuangan 2",
            "start_datetime": "2020-07-01T01:00:00+00:00", "end_datetime": "2020-07-02T01:00:00+00:00",
            "total_amount": 1000000, "paid_amount": 0, "payment_status": "belum_bayar", **extra}


def _clean(db, *bids):
    for bid in bids:
        pays = [p["id"] for p in db.payments.find({"booking_id": bid}, {"id": 1})]
        db.bookings.delete_one({"id": bid})
        db.payments.delete_many({"booking_id": bid})
        invs = [i["id"] for i in db.invoices.find({"booking_id": bid}, {"id": 1})]
        db.invoices.delete_many({"booking_id": bid})
        db.invoice_allocations.delete_many({"invoice_id": {"$in": invs}})
        db.events.delete_many({"ref_id": bid})
        db.trips.delete_many({"booking_id": bid})
        db.notification_tasks.delete_many({"ref_id": bid})
        db.audit_logs.delete_many({"entity_id": {"$in": pays + [bid]}})


class _CrashColl:
    """Proksi koleksi Motor: metode `method` melempar SEKALI (simulasi proses mati di titik itu)."""

    def __init__(self, coll, method):
        self._c, self._m, self.fired = coll, method, False

    def __getattr__(self, name):
        if name == self._m and not self.fired:
            async def boom(*a, **k):
                self.fired = True
                raise RuntimeError("simulasi crash")
            return boom
        return getattr(self._c, name)


class _CrashDB:
    def __init__(self, db, coll, method):
        self._db, self._name, self._proxy = db, coll, _CrashColl(db[coll], method)

    def __getattr__(self, name):
        return self._proxy if name == self._name else getattr(self._db, name)

    def __getitem__(self, name):
        return self.__getattr__(name)


def _record_with_crash(booking_id, amount, key, coll, method, ptype="dp"):
    from services.payments_core import record_payment

    async def go(d):
        body = SimpleNamespace(booking_id=booking_id, amount=amount, type=ptype, method="transfer", note="",
                               idempotency_key=key, withholding_ref=None, accept_overpay=False)
        try:
            await record_payment(_CrashDB(d, coll, method), body, {"id": "usr_uji", "name": "Uji"})
        except RuntimeError:
            return "crash"
        return "ok"
    return _run(go)


# ------------------------------------------------------------------ L-72: record_payment crash-safe
def test_crash_at_payment_row_write_never_leaves_paid_without_record_and_replay_applies_once():
    """L-72: jalur lama `$inc` DULU lalu insert → crash di antaranya = terbayar naik tanpa catatan pembayaran
    (dan retry menaikkan lagi). Kini baris ditulis dulu: crash di titik itu tidak mengubah terbayar."""
    db, owner_h, tag = _db(), _login("owner@demo.local"), _tag()
    db.bookings.insert_one(_bk(tag, status="hold", dp_amount=300000))
    key = f"idem-{tag}"
    try:
        assert _record_with_crash(f"bk_{tag}", 300000, key, "payments", "insert_one") == "crash"
        b = db.bookings.find_one({"id": f"bk_{tag}"})
        assert b["paid_amount"] == 0 and db.payments.count_documents({"booking_id": f"bk_{tag}"}) == 0
        r = requests.post(f"{API}/payments", headers={**owner_h, "Idempotency-Key": key}, timeout=20,
                          json={"booking_id": f"bk_{tag}", "amount": 300000, "type": "dp"})
        assert r.status_code == 200, r.text
        b = db.bookings.find_one({"id": f"bk_{tag}"})
        rows = list(db.payments.find({"booking_id": f"bk_{tag}"}))
        assert b["paid_amount"] == 300000 and len(rows) == 1 and rows[0]["apply_state"] == "applied"
        assert b["status"] == "confirmed" and b["applied_payments"] == [rows[0]["id"]]
    finally:
        _clean(db, f"bk_{tag}")


def test_crash_after_row_before_inc_is_finished_by_replay_and_pending_row_is_not_money():
    """L-72: crash setelah baris tertulis tetapi sebelum `$inc` → baris `pending` (tidak dihitung Σ/kwitansi);
    replay kunci sama menyelesaikan `$inc` SEKALI + gerbang DP + audit."""
    db, owner_h, tag = _db(), _login("owner@demo.local"), _tag()
    db.bookings.insert_one(_bk(tag, status="hold", dp_amount=300000))
    key = f"idem-{tag}"
    try:
        assert _record_with_crash(f"bk_{tag}", 300000, key, "bookings", "find_one_and_update") == "crash"
        row = db.payments.find_one({"booking_id": f"bk_{tag}"})
        assert row["apply_state"] == "pending" and db.bookings.find_one({"id": f"bk_{tag}"})["paid_amount"] == 0
        from services.finance import sum_payments
        assert _run(lambda d: sum_payments(d, f"bk_{tag}")) == 0
        assert requests.post(f"{API}/payments/{row['id']}/receipt", headers=owner_h, timeout=20).status_code == 409
        again = requests.post(f"{API}/payments", headers={**owner_h, "Idempotency-Key": key}, timeout=20,
                              json={"booking_id": f"bk_{tag}", "amount": 300000, "type": "dp"})
        assert again.status_code == 200 and again.json()["id"] == row["id"], again.text
        twice = requests.post(f"{API}/payments", headers={**owner_h, "Idempotency-Key": key}, timeout=20,
                              json={"booking_id": f"bk_{tag}", "amount": 300000, "type": "dp"})
        assert twice.status_code == 200
        b = db.bookings.find_one({"id": f"bk_{tag}"})
        assert b["paid_amount"] == 300000 and b["status"] == "confirmed"
        assert db.payments.find_one({"id": row["id"]})["apply_state"] == "applied"
        assert db.audit_logs.find_one({"entity_type": "payment", "entity_id": row["id"]})
    finally:
        _clean(db, f"bk_{tag}")


def test_sweeper_finishes_or_compensates_stale_pending_rows():
    """L-72: baris `pending` tanpa kunci (tak ada replay) diselesaikan penyapu; yang tak lagi muat (booking
    keburu lunas) dihapus + notifikasi — tidak ada baris uang yatim."""
    db, tag = _db(), _tag()
    old = _now(minutes=-5)
    db.bookings.insert_many([_bk(f"{tag}a"), _bk(f"{tag}b", paid_amount=1000000, payment_status="lunas")])
    db.payments.insert_many([
        {"id": f"pay_{tag}a", "booking_id": f"bk_{tag}a", "amount": 400000, "type": "settlement", "method": "transfer",
         "cash_effect": "in", "apply_state": "pending", "paid_at": old, "created_at": old, "idempotency_key": None},
        {"id": f"pay_{tag}b", "booking_id": f"bk_{tag}b", "amount": 400000, "type": "settlement", "method": "transfer",
         "cash_effect": "in", "apply_state": "pending", "paid_at": old, "created_at": old, "idempotency_key": None}])
    try:
        from services.payments_core import sweep_pending
        _run(sweep_pending)
        a = db.bookings.find_one({"id": f"bk_{tag}a"})
        assert a["paid_amount"] == 400000 and db.payments.find_one({"id": f"pay_{tag}a"})["apply_state"] == "applied"
        assert db.bookings.find_one({"id": f"bk_{tag}b"})["paid_amount"] == 1000000
        assert not db.payments.find_one({"id": f"pay_{tag}b"})
        assert db.notification_tasks.find_one({"dedupe_key": f"payment-dropped:pay_{tag}b"})
        _run(sweep_pending)  # idempoten
        assert db.bookings.find_one({"id": f"bk_{tag}a"})["paid_amount"] == 400000
    finally:
        db.notification_tasks.delete_many({"dedupe_key": f"payment-dropped:pay_{tag}b"})
        _clean(db, f"bk_{tag}a", f"bk_{tag}b")


def test_parallel_payments_still_never_overpay_and_leave_no_pending_rows():
    """RC-01 tetap: 6 pembayaran paralel Rp400rb ke tagihan Rp1jt → tepat 2 lolos; Σ baris = terbayar."""
    db, owner_h, tag = _db(), _login("owner@demo.local"), _tag()
    db.bookings.insert_one(_bk(tag))
    try:
        with ThreadPoolExecutor(6) as ex:
            codes = [f.result().status_code for f in [ex.submit(
                requests.post, f"{API}/payments", headers=owner_h, timeout=30,
                json={"booking_id": f"bk_{tag}", "amount": 400000, "type": "settlement"}) for _ in range(6)]]
        assert sorted(codes) == [200, 200, 400, 400, 400, 400], codes
        b = db.bookings.find_one({"id": f"bk_{tag}"})
        rows = list(db.payments.find({"booking_id": f"bk_{tag}"}))
        assert b["paid_amount"] == 800000 == sum(r["amount"] for r in rows) and len(rows) == 2
        assert all(r["apply_state"] == "applied" for r in rows)
    finally:
        _clean(db, f"bk_{tag}")


# ------------------------------------------------------------------ L-18: pembalik grup & kredit lebih bayar
def test_group_payment_reversal_mirrors_unit_lines_and_titipan_owner_only(owner, fleet):  # noqa: F811
    """L-18: pembalik pembayaran GRUP dulu ditolak 409 (salah catat tak bisa dikoreksi). Kini owner membalik
    penerimaan: baris negatif berpasangan per unit + titipan, kwitansi lama ditandai batal, kas grup seimbang."""
    db, ops = _db(), _login("ops@demo.local")
    g = _group_create(owner, fleet, n=2, price=1_000_000)
    try:
        total = g["summary"]["total_amount"]
        r = _group_pay(owner, g["id"], total + 250_000, accept_unapplied=True)
        assert r.status_code == 200, r.text
        gp = r.json()
        rc = requests.post(f"{API}/booking-groups/{g['id']}/payments/{gp['id']}/receipt", headers=owner, timeout=30)
        assert rc.status_code == 200, rc.text
        url = f"{API}/booking-groups/{g['id']}/payments/{gp['id']}/reverse"
        assert requests.post(url, headers=ops, json={"reason": "salah grup"}, timeout=30).status_code == 403
        assert requests.post(url, headers=owner, json={"reason": ""}, timeout=30).status_code == 422
        rv = requests.post(url, headers=owner, json={"reason": "transfer milik grup lain"}, timeout=60)
        assert rv.status_code == 200, rv.text
        d = rv.json()
        assert d["summary"]["paid_amount"] == 0 and d["summary"]["unapplied_amount"] == 0
        rev = db.group_payments.find_one({"kind": "reversal", "reverses_id": gp["id"]})
        assert rev["state"] == "applied" and rev["amount"] == -(total + 250_000) and rev["titipan_reversed"] == 250_000
        assert sorted(ln["amount"] for ln in rev["plan"]) == sorted(-ln["amount"] for ln in gp["plan"])
        src = db.group_payments.find_one({"id": gp["id"]})
        assert src["reversed_by_id"] == rev["id"] and src.get("receipt_voided_at") and src["receipt_no"]
        ids = [b["id"] for b in db.bookings.find({"group_id": g["id"]}, {"id": 1})]
        for b in db.bookings.find({"group_id": g["id"]}):  # INV-2 per unit
            assert b["paid_amount"] == sum(p["amount"] for p in db.payments.find({"booking_id": b["id"]})) == 0
        # Kas grup: Σ penerimaan + pembalik = Σ baris kas anak + Σ titipan (INV-G12 + pembalik)
        gps = list(db.group_payments.find({"group_id": g["id"]}))
        cash_gp = sum(p["amount"] for p in gps if p["kind"] in ("receipt", "refund", "reversal"))
        cash_rows = sum(p["amount"] for p in db.payments.find({"booking_id": {"$in": ids}, "cash_effect": {"$ne": "none"}}))
        assert cash_gp == cash_rows + sum(p.get("unapplied_amount") or 0 for p in gps if p["kind"] == "receipt") == 0
        assert requests.post(url, headers=owner, json={"reason": "ulang"}, timeout=30).status_code == 200  # idempoten
        assert db.group_payments.count_documents({"kind": "reversal", "reverses_id": gp["id"]}) == 1
        assert requests.post(f"{API}/booking-groups/{g['id']}/unapplied/refund", headers=owner, timeout=30,
                             json={"group_payment_id": gp["id"]}).status_code in (400, 409)
    finally:
        _group_cleanup(db, g["id"])


def test_overpay_on_single_booking_becomes_customer_credit_usable_for_same_customer_only():
    """L-18/H-04 (booking tunggal): lebih bayar dulu selalu 400 — uang yang sudah diterima tak punya tempat.
    Kini (eksplisit) kelebihan = kredit pelanggan: dipakai booking lain pelanggan yang sama atau dikembalikan."""
    db, owner_h, ops, tag = _db(), _login("owner@demo.local"), _login("ops@demo.local"), _tag()
    cust, other = f"cus_{tag}", f"cus_{tag}x"
    db.bookings.insert_many([_bk(f"{tag}a", customer_id=cust),
                             _bk(f"{tag}b", customer_id=cust, status="hold", total_amount=500000, dp_amount=150000),
                             _bk(f"{tag}c", customer_id=other)])
    try:
        body = {"booking_id": f"bk_{tag}a", "amount": 1200000, "type": "settlement"}
        assert requests.post(f"{API}/payments", headers=owner_h, json=body, timeout=20).status_code == 400
        r = requests.post(f"{API}/payments", headers=owner_h, json={**body, "accept_overpay": True}, timeout=20)
        assert r.status_code == 200, r.text
        pay = r.json()
        assert pay["amount"] == 1000000 and pay["credit_amount"] == 200000 and pay["received_amount"] == 1200000
        assert db.bookings.find_one({"id": f"bk_{tag}a"})["paid_amount"] == 1000000
        cr = db.customer_credits.find_one({"source_payment_id": pay["id"]})
        assert cr["kind"] == "overpay" and cr["customer_id"] == cust and cr["remaining"] == 200000
        base = f"{API}/finance/customer-credits/{cr['id']}"
        assert requests.post(f"{base}/apply", headers=owner_h, timeout=20,
                             json={"booking_id": f"bk_{tag}c"}).status_code == 400  # pelanggan lain
        ap = requests.post(f"{base}/apply", headers=owner_h, timeout=30,
                           json={"booking_id": f"bk_{tag}b", "amount": 150000, "idempotency_key": f"ap-{tag}"})
        assert ap.status_code == 200, ap.text
        again = requests.post(f"{base}/apply", headers=owner_h, timeout=30,
                              json={"booking_id": f"bk_{tag}b", "amount": 150000, "idempotency_key": f"ap-{tag}"})
        assert again.status_code == 200 and again.json()["id"] == ap.json()["id"]
        b = db.bookings.find_one({"id": f"bk_{tag}b"})
        assert b["paid_amount"] == 150000 and b["status"] == "confirmed"  # gerbang DP lewat jalur yang sama
        used = db.payments.find_one({"booking_id": f"bk_{tag}b"})
        assert used["credit_id"] == cr["id"] and used["paid_at"] == pay["paid_at"]  # tanggal kas = uang diterima
        assert db.customer_credits.find_one({"id": cr["id"]})["remaining"] == 50000
        rf = requests.post(f"{base}/refund", headers=owner_h, timeout=20, json={"method": "transfer", "note": "kembali"})
        assert rf.status_code == 200, rf.text
        cur = db.customer_credits.find_one({"id": cr["id"]})
        assert cur["remaining"] == 0 and cur["refunded"] == 50000
        lst = requests.get(f"{API}/finance/customer-credits?customer_id={cust}", headers=ops, timeout=20).json()
        assert lst[0]["id"] == cr["id"] and {e["kind"] for e in lst[0]["entries"]} == {"apply", "refund"}
        # pembalik pembayaran yang membawa kredit ditolak (uangnya sudah bergerak sebagai kredit)
        assert requests.post(f"{API}/finance/payments/{pay['id']}/reverse", headers=owner_h, timeout=20,
                             json={"reason": "uji"}).status_code == 409
    finally:
        db.customer_credits.delete_many({"customer_id": {"$in": [cust, other]}})
        db.notification_tasks.delete_many({"ref_id": {"$in": [f"bk_{tag}a", f"bk_{tag}b"]}})
        _clean(db, f"bk_{tag}a", f"bk_{tag}b", f"bk_{tag}c")


# ------------------------------------------------------------------ L-27: pembalik/penyesuaian & pindah fee
def _fee_fixture(db, tag, did, amount=100000, trip=None):
    db.driver_fee_entries.insert_one({"id": f"dfe_{tag}", "driver_id": did, "driver_name": f"Sopir {did}",
                                      "trip_id": trip or f"trp_{tag}", "booking_id": f"bk_{tag}", "amount": amount,
                                      "status": "earned", "created_at": _now(minutes=-30)})
    from services.driver_fee_ledger import accrue_fee
    _run(lambda d: accrue_fee(d, db.driver_fee_entries.find_one({"id": f"dfe_{tag}"}, {"_id": 0})))


def _wipe_driver(db, *dids):
    db.driver_fee_entries.delete_many({"driver_id": {"$in": list(dids)}})
    db.expenses.delete_many({"driver_id": {"$in": list(dids)}})
    db.driver_withdrawals.delete_many({"driver_id": {"$in": list(dids)}})
    db.drivers.delete_many({"id": {"$in": list(dids)}})


def test_fee_reversal_and_adjustment_are_paired_entries_owner_only():
    """L-27: koreksi fee sopir dulu hanya lewat DB. Kini entri pembalik (unik) & penyesuaian ber-alasan (owner)."""
    db, owner_h, ops, tag = _db(), _login("owner@demo.local"), _login("ops@demo.local"), _tag()
    did = f"drv_{tag}"
    db.drivers.insert_one({"id": did, "name": f"Sopir {tag}", "status": "offline"})
    _fee_fixture(db, tag, did)
    try:
        url = f"{API}/driver/fees/entries/dfe_{tag}/reverse"
        assert requests.post(url, headers=ops, json={"reason": "salah trip"}, timeout=20).status_code == 403
        r = requests.post(url, headers=owner_h, json={"reason": "salah trip"}, timeout=20)
        assert r.status_code == 200, r.text
        assert r.json()["amount"] == -100000 and r.json()["reverses"] == f"dfe_{tag}"
        assert requests.post(url, headers=owner_h, json={"reason": "ulang"}, timeout=20).json()["id"] == r.json()["id"]
        bal = requests.get(f"{API}/driver/fees?driver_id={did}", headers=owner_h, timeout=20).json()
        assert bal["earned_total"] == 0 and bal["available"] == 0
        exps = list(db.expenses.find({"driver_id": did}))
        assert sum(e["amount"] for e in exps) == 0  # biaya akrual ikut dibalik (P&L)
        from services.driver_fee_ledger import unpaid_accrued
        assert _run(lambda d: unpaid_accrued(d, did)) == 0
        adj = requests.post(f"{API}/driver/fees/adjustments", headers=owner_h, timeout=20,
                            json={"driver_id": did, "amount": 50000, "reason": "bonus lembur"})
        assert adj.status_code == 200, adj.text
        cut = requests.post(f"{API}/driver/fees/adjustments", headers=owner_h, timeout=20,
                            json={"driver_id": did, "amount": -80000, "reason": "potongan"})
        assert cut.status_code == 409  # melebihi saldo tanpa penyesuaian eksplisit
        cut = requests.post(f"{API}/driver/fees/adjustments", headers=owner_h, timeout=20,
                            json={"driver_id": did, "amount": -20000, "reason": "potongan"})
        assert cut.status_code == 200, cut.text
        bal = requests.get(f"{API}/driver/fees?driver_id={did}", headers=owner_h, timeout=20).json()
        assert bal["available"] == 30000
        assert _run(lambda d: unpaid_accrued(d, did)) == 30000  # utang ke sopir = saldo tersedia
    finally:
        _wipe_driver(db, did)
        db.audit_logs.delete_many({"entity_id": f"dfe_{tag}"})


def test_reversing_withdrawn_fee_requires_explicit_adjustment():
    """L-27: fee yang sudah DICAIRKAN tak boleh dibalik diam-diam (saldo sopir jadi minus)."""
    db, owner_h, tag = _db(), _login("owner@demo.local"), _tag()
    did = f"drv_{tag}"
    db.drivers.insert_one({"id": did, "name": f"Sopir {tag}", "status": "offline"})
    _fee_fixture(db, tag, did)
    db.driver_withdrawals.insert_one({"id": f"wdr_{tag}", "driver_id": did, "amount": 100000, "status": "paid",
                                      "paid_at": _now(), "created_at": _now()})
    try:
        from services.driver_fee_ledger import settle
        _run(lambda d: settle(d, did))
        url = f"{API}/driver/fees/entries/dfe_{tag}/reverse"
        assert requests.post(url, headers=owner_h, json={"reason": "salah"}, timeout=20).status_code == 409
        r = requests.post(url, headers=owner_h, json={"reason": "salah", "allow_settled": True}, timeout=20)
        assert r.status_code == 200, r.text
        bal = requests.get(f"{API}/driver/fees?driver_id={did}", headers=owner_h, timeout=20).json()
        assert bal["available"] == -100000  # sopir berutang; dipotong dari fee berikutnya
    finally:
        _wipe_driver(db, did)


def test_correcting_driver_of_completed_booking_moves_fee_with_paired_entries():
    """L-27/R2-18: ganti sopir booking SELESAI dulu tidak memindahkan fee (kini PATCH 400; tak ada jalur koreksi).
    Kini owner: pembalik untuk sopir lama + entri baru sopir baru; trip & booking menunjuk sopir baru."""
    db, owner_h, tag = _db(), _login("owner@demo.local"), _tag()
    old, new = f"drv_{tag}o", f"drv_{tag}n"
    db.drivers.insert_many([{"id": old, "name": f"Lama {tag}", "status": "offline"},
                            {"id": new, "name": f"Baru {tag}", "status": "offline"}])
    db.bookings.insert_one(_bk(tag, status="completed", driver_id=old, driver_name=f"Lama {tag}"))
    db.trips.insert_one({"id": f"trp_{tag}", "booking_id": f"bk_{tag}", "driver_id": old, "status": "completed",
                         "revenue": 1000000, "created_at": _now(minutes=-40)})
    _fee_fixture(db, tag, old)
    try:
        assert requests.patch(f"{API}/bookings/bk_{tag}", headers=owner_h, timeout=20,
                              json={"driver_id": new}).status_code == 400
        url = f"{API}/bookings/bk_{tag}/driver-correction"
        assert requests.post(url, headers=_login("ops@demo.local"), json={"driver_id": new, "reason": "salah input"},
                             timeout=20).status_code == 403
        r = requests.post(url, headers=owner_h, json={"driver_id": new, "reason": "salah input sopir"}, timeout=30)
        assert r.status_code == 200, r.text
        assert r.json()["booking"]["driver_id"] == new and len(r.json()["moved"]) == 1
        assert db.trips.find_one({"id": f"trp_{tag}"})["driver_id"] == new
        f_old = requests.get(f"{API}/driver/fees?driver_id={old}", headers=owner_h, timeout=20).json()
        f_new = requests.get(f"{API}/driver/fees?driver_id={new}", headers=owner_h, timeout=20).json()
        assert f_old["earned_total"] == 0 and f_new["earned_total"] == 100000
        assert sum(e["amount"] for e in db.expenses.find({"trip_id": f"trp_{tag}"})) == 100000  # biaya trip tetap sekali
        assert db.trips.find_one({"id": f"trp_{tag}"})["profit"] == 900000
        again = requests.post(url, headers=owner_h, json={"driver_id": new, "reason": "ulang"}, timeout=30)
        assert again.status_code == 200 and again.json()["moved"] == []
        # Sopir baru sudah mencairkan fee-nya → kembali ke sopir lama ditolak tanpa penyesuaian eksplisit.
        db.driver_withdrawals.insert_one({"id": f"wdr_{tag}", "driver_id": new, "amount": 100000, "status": "paid",
                                          "paid_at": _now(), "created_at": _now()})
        from services.driver_fee_ledger import settle
        _run(lambda d: settle(d, new))
        back = requests.post(url, headers=owner_h, json={"driver_id": old, "reason": "balik"}, timeout=30)
        assert back.status_code == 409, back.text
        back = requests.post(url, headers=owner_h, json={"driver_id": old, "reason": "balik", "allow_settled": True}, timeout=30)
        assert back.status_code == 200, back.text
        assert requests.get(f"{API}/driver/fees?driver_id={old}", headers=owner_h, timeout=20).json()["earned_total"] == 100000
    finally:
        _wipe_driver(db, old, new)
        _clean(db, f"bk_{tag}")


# ------------------------------------------------------------------ L-32: alokasi append-only, terbit ≠ terkirim
def test_invoice_allocations_are_append_only_ledger_and_source_of_allocated_amount():
    """L-32: alokasi invoice dulu hanya angka yang ditimpa (`allocated_amount`). Kini buku `invoice_allocations`:
    tiap perubahan = entri baru (pembalik = entri negatif), `allocated_amount` = Σ entri."""
    db, owner_h, tag = _db(), _login("owner@demo.local"), _tag()
    db.bookings.insert_one(_bk(tag))
    db.invoices.insert_one({"id": f"inv_{tag}", "number": f"INV-{tag}", "booking_id": f"bk_{tag}", "kind": "dp",
                            "status": "sent", "sent_at": _now(minutes=-5), "issued_at": _now(minutes=-10),
                            "amount": 300000, "paid_before": 0, "subtotal": 1000000})
    try:
        p1 = requests.post(f"{API}/payments", headers=owner_h, timeout=20,
                           json={"booking_id": f"bk_{tag}", "amount": 100000, "type": "dp"}).json()
        requests.post(f"{API}/payments", headers=owner_h, timeout=20,
                      json={"booking_id": f"bk_{tag}", "amount": 250000, "type": "dp"})
        assert requests.post(f"{API}/finance/payments/{p1['id']}/reverse", headers=owner_h, timeout=20,
                             json={"reason": "salah catat"}).status_code == 200
        rows = list(db.invoice_allocations.find({"invoice_id": f"inv_{tag}"}).sort("seq", 1))
        assert [r["amount"] for r in rows] == [100000, 200000, -50000]
        assert [r["kind"] for r in rows] == ["allocation", "allocation", "reversal"]
        assert rows[0]["payment_id"] == p1["id"] and rows[2]["payment_id"] != p1["id"]
        inv = db.invoices.find_one({"id": f"inv_{tag}"})
        assert inv["allocated_amount"] == sum(r["amount"] for r in rows) == 250000 and inv["status"] == "partial"
        # sinkron massal tidak menulis entri baru bila tidak ada perubahan
        requests.post(f"{API}/finance/reconciliation/sync", headers=owner_h, timeout=60)
        assert db.invoice_allocations.count_documents({"invoice_id": f"inv_{tag}"}) == 3
    finally:
        _clean(db, f"bk_{tag}")


def test_issued_is_not_sent_until_actually_sent():
    """L-32: `sent` dulu berarti "terbit" sekaligus "terkirim" (invoice denda lahir `sent`). Kini terbit = draft +
    issued_at; `sent`/`sent_at` hanya setelah benar-benar dikirim; invoice turun dari partial kembali ke keadaan
    kirimnya (draft bila belum pernah terkirim)."""
    from services.documents import invoice_status_for
    assert invoice_status_for({"amount": 300, "status": "partial", "issued_at": "x"}, 0) == "draft"
    assert invoice_status_for({"amount": 300, "status": "partial", "issued_at": "x", "sent_at": "y"}, 0) == "sent"
    db, owner_h, tag = _db(), _login("owner@demo.local"), _tag()
    db.bookings.insert_one(_bk(tag, status="confirmed"))
    try:
        inv = requests.post(f"{API}/invoices", headers=owner_h, timeout=20, json={"booking_id": f"bk_{tag}", "kind": "dp"})
        assert inv.status_code == 200, inv.text
        assert inv.json()["status"] == "draft" and inv.json()["issued_at"] and not inv.json().get("sent_at")
        sent = requests.patch(f"{API}/invoices/{inv.json()['id']}", headers=owner_h, timeout=20, json={"status": "sent"})
        assert sent.status_code == 200 and sent.json()["sent_at"] and sent.json()["sent_via"] == "manual"
        back = requests.patch(f"{API}/invoices/{inv.json()['id']}", headers=owner_h, timeout=20, json={"status": "draft"})
        assert back.status_code == 200 and not back.json().get("sent_at")
        c = requests.post(f"{API}/bookings/bk_{tag}/cancel", headers=owner_h, timeout=30,
                          json={"reason": "uji", "cancellation_fee": 50000})
        assert c.status_code == 200, c.text
        fee = db.invoices.find_one({"booking_id": f"bk_{tag}", "type": "cancellation_fee"})
        assert fee["status"] == "draft" and fee["issued_at"] and not fee.get("sent_at")
        ar = requests.get(f"{API}/finance/ar", headers=owner_h, timeout=20).json()
        assert any(i.get("invoice_id") == fee["id"] for i in ar["items"])  # tetap ditagih (L-06)
    finally:
        _clean(db, f"bk_{tag}")


# ------------------------------------------------------------------ L-70: uang bilangan bulat
def test_finance_report_money_fields_are_integers_and_trip_revenue_int():
    """L-70: respons laporan keuangan dulu `round(x, 2)` float; trips.revenue float dari check-in sopir."""
    db, owner_h, tag = _db(), _login("owner@demo.local"), _tag()
    db.bookings.insert_one(_bk(tag, total_amount=1500000.0, start_datetime=_now(hours=-1), end_datetime=_now(hours=20)))
    db.expenses.insert_one({"id": f"exp_{tag}", "category": "other", "amount": 1000.5, "created_at": _now(),
                            "note": "uji pecahan"})
    try:
        pl = requests.get(f"{API}/finance/pl-full", headers=owner_h, timeout=30).json()
        for k in ("revenue", "total_cost", "profit", "operational_expenses", "maintenance_cost"):
            assert type(pl[k]) is int, (k, pl[k])
        assert all(type(c["amount"]) is int for c in pl["expense_by_category"])
        old = requests.get(f"{API}/finance/profit-loss", headers=owner_h, timeout=30).json()
        assert type(old["revenue"]) is int and type(old["expenses"]) is int and type(old["profit"]) is int
        cf = requests.get(f"{API}/finance/cashflow", headers=owner_h, timeout=30).json()
        assert all(type(m[k]) is int for m in cf["months"] for k in ("cash_in", "cash_out", "net", "balance"))
        rec = requests.get(f"{API}/finance/reconciliation", headers=owner_h, timeout=60).json()
        assert type(rec["summary"]["total_invoiced"]) is int and type(rec["summary"]["total_paid"]) is int
        ck = requests.post(f"{API}/driver/checkin", headers=owner_h, timeout=30, json={"booking_id": f"bk_{tag}"})
        assert ck.status_code == 200, ck.text
        assert type(db.trips.find_one({"booking_id": f"bk_{tag}"})["revenue"]) is int
    finally:
        db.expenses.delete_one({"id": f"exp_{tag}"})
        _clean(db, f"bk_{tag}")


def test_money_migration_script_is_dry_run_unless_apply():
    """L-70: skrip normalisasi float → rupiah bulat: DRY-RUN menampilkan dampak tanpa menulis; --apply eksplisit
    membulatkan setengah-ke-atas (2,5 → 3)."""
    from pymongo import MongoClient
    name = f"migr_{uuid.uuid4().hex[:8]}"
    cli = MongoClient(ENV["MONGO_URL"])
    mdb = cli[name]
    mdb.payments.insert_many([{"id": "p1", "amount": 1500.5}, {"id": "p2", "amount": 2000.0}, {"id": "p3", "amount": 7}])
    mdb.bookings.insert_one({"id": "b1", "total_amount": 10.5, "add_ons": [{"name": "x", "amount": 2.5}]})
    script = str(ROOT / "scripts" / "migrate_money_ints.py")
    try:
        out = subprocess.run([sys.executable, script, "--mongo-url", ENV["MONGO_URL"], "--db", name],
                             capture_output=True, text=True, timeout=60)
        assert out.returncode == 0, out.stderr
        assert "DRY-RUN" in out.stdout and "payments.amount: 2 float, 1 berubah nilai" in out.stdout
        assert mdb.payments.find_one({"id": "p1"})["amount"] == 1500.5  # tidak ditulis
        out = subprocess.run([sys.executable, script, "--mongo-url", ENV["MONGO_URL"], "--db", name, "--apply"],
                             capture_output=True, text=True, timeout=60)
        assert out.returncode == 0, out.stdout + out.stderr
        assert mdb.payments.find_one({"id": "p1"})["amount"] == 1501
        assert type(mdb.payments.find_one({"id": "p2"})["amount"]) is int
        b = mdb.bookings.find_one({"id": "b1"})
        assert b["total_amount"] == 11 and b["add_ons"][0]["amount"] == 3
    finally:
        cli.drop_database(name)


# ------------------------------------------------------------------ L-12: silang reservasi unit mitra & kunci AP
def _partner_unit(db, tag):
    db.partners.insert_one({"id": f"ptn_{tag}", "name": f"Mitra {tag}", "phone": "0811000000"})
    db.vehicles.insert_one({"id": f"veh_{tag}", "name": f"Unit Mitra {tag}", "ownership": "partner",
                            "partner_id": f"ptn_{tag}", "status": "available", "type": "hiace_premio", "capacity": 14})


def _wipe_partner(db, tag):
    db.partners.delete_many({"id": f"ptn_{tag}"})
    db.vehicles.delete_many({"id": f"veh_{tag}"})
    db.subcharters.delete_many({"partner_id": f"ptn_{tag}"})
    db.partner_settlements.delete_many({"partner_id": f"ptn_{tag}"})
    db.expenses.delete_many({"subcharter_id": {"$regex": f"^sbc_{tag}"}})


def test_partner_unit_booking_and_subcharter_check_each_other():
    """L-12/R2-05: unit mitra punya dua buku reservasi tanpa silang (booking vs sub-charter)."""
    db, owner_h, tag = _db(), _login("owner@demo.local"), _tag()
    _partner_unit(db, tag)
    s, e = "2091-03-01T01:00:00+00:00", "2091-03-03T01:00:00+00:00"
    db.bookings.insert_one(_bk(f"{tag}x", start_datetime=s, end_datetime=e))  # induk sub-charter (unit lain)
    db.subcharters.insert_one({"id": f"sbc_{tag}", "code": f"SC-{tag}", "booking_id": f"bk_{tag}x",
                               "partner_id": f"ptn_{tag}", "vehicle_id": f"veh_{tag}", "status": "requested",
                               "start_datetime": s, "end_datetime": e, "cost": 500000})
    try:
        from services.availability import find_conflicts
        conf = _run(lambda d: find_conflicts(d, f"veh_{tag}", "2091-03-02T01:00:00+00:00", "2091-03-04T01:00:00+00:00"))
        assert [c.get("code") for c in conf] == [f"SC-{tag}"] and conf[0]["conflict_kind"] == "subcharter"
        # booking induk sub-charter itu sendiri (unit mitra yang melayaninya) bukan bentrok
        assert _run(lambda d: find_conflicts(d, f"veh_{tag}", s, e, exclude_id=f"bk_{tag}x")) == []
        # sebaliknya: unit mitra dipakai booking aktif lain → sub-charter baru di rentang itu ditolak
        db.bookings.insert_one(_bk(f"{tag}y", vehicle_id=f"veh_{tag}", start_datetime="2091-05-01T01:00:00+00:00",
                                   end_datetime="2091-05-02T01:00:00+00:00"))
        db.bookings.insert_one(_bk(f"{tag}z", start_datetime="2091-05-01T01:00:00+00:00",
                                   end_datetime="2091-05-02T01:00:00+00:00"))
        r = requests.post(f"{API}/subcharters", headers=owner_h, timeout=20, json={
            "booking_id": f"bk_{tag}z", "partner_id": f"ptn_{tag}", "vehicle_id": f"veh_{tag}", "cost": 400000})
        assert r.status_code == 400 and f"TK2-{tag}Y".upper() in r.text.upper(), r.text
        ok = requests.post(f"{API}/subcharters", headers=owner_h, timeout=20, json={
            "booking_id": f"bk_{tag}y", "partner_id": f"ptn_{tag}", "vehicle_id": f"veh_{tag}", "cost": 400000})
        assert ok.status_code == 200, ok.text  # sub-charter untuk booking yang memang memakai unit ini
        db.events.delete_many({"ref_id": ok.json()["id"]})
    finally:
        _wipe_partner(db, tag)
        _clean(db, f"bk_{tag}x", f"bk_{tag}y", f"bk_{tag}z")


def test_subcharter_settle_waits_for_shared_partner_ap_lock():
    """L-12: tombol Lunasi & pelunasan manual mitra dulu memakai kunci berbeda (Lunasi tanpa kunci) → pelunasan
    parsial yang masuk di sela "baca sisa" & "insert sisa" membuat mitra dibayar lebih."""
    db, owner_h, tag = _db(), _login("owner@demo.local"), _tag()
    _partner_unit(db, tag)
    db.bookings.insert_one(_bk(tag))
    db.subcharters.insert_one({"id": f"sbc_{tag}", "code": f"SC-{tag}", "booking_id": f"bk_{tag}",
                               "partner_id": f"ptn_{tag}", "status": "confirmed", "cost": 1000000,
                               "start_datetime": "2020-07-01T01:00:00+00:00", "end_datetime": "2020-07-02T01:00:00+00:00"})
    from services.availability import named_lock
    held, release = threading.Event(), threading.Event()

    def hold():
        async def go(d):
            async with named_lock(d, f"partner-ap:ptn_{tag}"):
                held.set()
                while not release.is_set():
                    import asyncio
                    await asyncio.sleep(0.05)
        _run(go)
    th = threading.Thread(target=hold)
    th.start()
    try:
        assert held.wait(10)
        t0 = time.monotonic()
        threading.Timer(1.5, release.set).start()
        r = requests.post(f"{API}/subcharters/sbc_{tag}/settle", headers=owner_h, timeout=30)
        assert r.status_code == 200, r.text
        assert time.monotonic() - t0 >= 1.2  # menunggu kunci utang mitra yang sama
        with ThreadPoolExecutor(4) as ex:
            list(ex.map(lambda _: requests.post(f"{API}/partners/ptn_{tag}/settlements", headers=owner_h, timeout=30,
                                                json={"amount": 300000, "subcharter_id": f"sbc_{tag}"}), range(3)))
        assert sum(x["amount"] for x in db.partner_settlements.find({"subcharter_id": f"sbc_{tag}"})) == 1000000
    finally:
        release.set()
        th.join(15)
        _wipe_partner(db, tag)
        _clean(db, f"bk_{tag}")
