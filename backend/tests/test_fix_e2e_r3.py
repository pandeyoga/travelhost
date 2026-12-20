"""Regresi temuan uji END-TO-END alur multi-unit → keuangan (2026-12-20).

Uji E2E (grup 5 unit → DP → konfirmasi → kwitansi/invoice → titipan → penyesuaian → trip selesai → fee sopir →
batal sebagian → refund → jadwal ulang → pembalik; angka direkonsiliasi di Laba-Rugi, Ringkasan, Laporan, Arus kas,
Piutang & buku kas DB) menemukan tiga celah di jalur grup yang tidak ada di jalur booking tunggal:
  1. Refund titipan grup tanpa pemisahan tugas (S-11): pencatat lebih bayar bisa mengembalikannya sendiri.
  2. Refund batal unit grup langsung dianggap TERKIRIM: tak masuk antrean Refund, tanpa bukti transfer, tanpa
     pemisahan tugas, dan kas keluar tercatat sebelum uang benar-benar ditransfer (L-19).
  3. Pembalik DP salah catat meninggalkan booking terkonfirmasi tanpa DP — tanpa peringatan ke ops.
"""
import uuid

import requests

from test_audit_fixes_r6b import API, _db, _login
from test_fix_grup import _cleanup as _group_cleanup
from test_fix_grup import _create as _group_create
from test_fix_grup import _pay as _group_pay
from test_fix_grup import fleet, owner  # noqa: F401 — fixture modul

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def test_group_titipan_refund_requires_separation_of_duties(owner, fleet):  # noqa: F811
    db, ops = _db(), _login("ops@demo.local")
    g = _group_create(owner, fleet, n=2, price=1_000_000)
    try:
        r = _group_pay(ops, g["id"], g["summary"]["total_amount"] + 200_000, accept_unapplied=True)
        assert r.status_code == 200, r.text
        body = {"group_payment_id": r.json()["id"], "method": "transfer", "idempotency_key": str(uuid.uuid4())}
        same = requests.post(f"{API}/booking-groups/{g['id']}/unapplied/refund", headers=ops, json=body, timeout=30)
        assert same.status_code == 403 and "Pemisahan tugas" in same.text, same.text
        assert db.group_payments.count_documents({"group_id": g["id"], "kind": "refund"}) == 0
        ok = requests.post(f"{API}/booking-groups/{g['id']}/unapplied/refund", headers=owner, json=body, timeout=30)
        assert ok.status_code == 200, ok.text
        assert ok.json()["summary"]["unapplied_amount"] == 0
    finally:
        _group_cleanup(db, g["id"])


def test_group_cancel_refund_goes_through_refund_queue(owner, fleet):  # noqa: F811
    db, ops = _db(), _login("ops@demo.local")
    g = _group_create(owner, fleet, n=2, price=1_000_000, require_dp=True)
    try:
        assert _group_pay(ops, g["id"], g["summary"]["dp_required"]).status_code == 200
        kid = db.bookings.find_one({"group_id": g["id"], "group_index": 1})
        paid = round(kid["paid_amount"])
        r = requests.post(f"{API}/booking-groups/{g['id']}/cancel-units", headers=ops, timeout=60, json={
            "booking_ids": [kid["id"]], "fees": [{"booking_id": kid["id"], "fee": 0}], "reallocate": False,
            "reason": "uji refund", "idempotency_key": str(uuid.uuid4())})
        assert r.status_code == 200, r.text
        ref = db.payments.find_one({"booking_id": kid["id"], "type": "refund"}, {"_id": 0})
        assert ref and round(ref["amount"]) == -paid and ref.get("refund_status") == "pending", ref
        queue = requests.get(f"{API}/finance/refunds?status=pending", headers=owner, timeout=30).json()
        assert any(x["id"] == ref["id"] for x in queue), "refund batal unit grup wajib tampil di menu Refund"
        url = f"{API}/finance/refunds/{ref['id']}/pay"
        same = requests.post(url, headers=ops, files={"proof": ("b.png", PNG, "image/png")}, timeout=30)
        assert same.status_code == 403, same.text  # yang memutuskan refund ≠ yang mentransfer
        done = requests.post(url, headers=owner, files={"proof": ("b.png", PNG, "image/png")}, timeout=30,
                             data={"bank_name": "BCA"})
        assert done.status_code == 200 and done.json()["refund_status"] == "paid", done.text
        assert db.bookings.find_one({"id": kid["id"]})["paid_amount"] == 0
    finally:
        _group_cleanup(db, g["id"])


def test_reversing_dp_alerts_ops_when_confirmed_booking_is_left_without_dp(owner, fleet):  # noqa: F811
    db, ops = _db(), _login("ops@demo.local")
    g = _group_create(owner, fleet, n=2, price=1_000_000, require_dp=True)
    try:
        gp = _group_pay(ops, g["id"], g["summary"]["dp_required"])
        assert gp.status_code == 200
        assert {b["status"] for b in db.bookings.find({"group_id": g["id"]})} == {"confirmed"}
        rv = requests.post(f"{API}/booking-groups/{g['id']}/payments/{gp.json()['id']}/reverse", headers=owner,
                           json={"reason": "salah grup"}, timeout=60)
        assert rv.status_code == 200, rv.text
        n = db.notification_tasks.find_one({"type": "dp_short_after_reversal", "ref_id": g["id"]}, {"_id": 0})
        assert n and n.get("target_role") == "manager", "pembalik DP grup wajib memberi peringatan ke ops"
    finally:
        db.notification_tasks.delete_many({"ref_id": g["id"]})
        _group_cleanup(db, g["id"])
    tag = uuid.uuid4().hex[:8]
    bid = f"bk_e3_{tag}"
    db.bookings.insert_one({"id": bid, "code": f"E3-{tag}", "status": "confirmed", "customer_name": "Uji E2E",
                            "start_datetime": "2020-07-01T01:00:00+00:00", "end_datetime": "2020-07-02T01:00:00+00:00",
                            "total_amount": 1_000_000, "dp_amount": 300_000, "paid_amount": 0, "payment_status": "belum_bayar"})
    try:
        p = requests.post(f"{API}/payments", headers=owner, json={"booking_id": bid, "amount": 300_000, "type": "dp"}, timeout=30)
        assert p.status_code == 200, p.text
        rv = requests.post(f"{API}/finance/payments/{p.json()['id']}/reverse", headers=owner, json={"reason": "salah booking"},
                           timeout=30)
        assert rv.status_code == 200, rv.text
        assert db.notification_tasks.find_one({"type": "dp_short_after_reversal", "ref_id": bid}), \
            "pembalik DP booking tunggal wajib memberi peringatan ke ops"
    finally:
        db.notification_tasks.delete_many({"ref_id": bid})
        db.payments.delete_many({"booking_id": bid})
        db.invoices.delete_many({"booking_id": bid})
        db.bookings.delete_one({"id": bid})
