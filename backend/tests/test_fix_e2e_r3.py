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


# ------------------------------------------------------------ uji E2E UI (putaran 2): keuangan grup & tunggal
def _recon_row(owner, invoice_id):  # noqa: F811
    r = requests.get(f"{API}/finance/reconciliation", headers=owner, timeout=60)
    assert r.status_code == 200, r.text
    return next((i for i in r.json()["items"] if i["invoice_id"] == invoice_id), None)


def test_paid_invoice_stays_settled_in_reconciliation_after_cancellation_refund(owner, fleet):  # noqa: F811
    """Dulu: invoice LUNAS, lalu booking/unit dibatalkan + refund → Rekonsiliasi menampilkan invoice itu 'kurang bayar'
    sebesar refund (refund pembatalan dianggap membatalkan pembayaran)."""
    db, ops = _db(), _login("ops@demo.local")
    tag = uuid.uuid4().hex[:8]
    bid = f"bk_e3r_{tag}"
    db.bookings.insert_one({"id": bid, "code": f"E3R-{tag}", "status": "confirmed", "customer_name": "Uji E2E",
                            "start_datetime": "2031-07-01T01:00:00+00:00", "end_datetime": "2031-07-02T01:00:00+00:00",
                            "total_amount": 1_000_000, "paid_amount": 0, "payment_status": "belum_bayar"})
    try:
        inv = requests.post(f"{API}/invoices", headers=owner, json={"booking_id": bid, "kind": "full"}, timeout=30)
        assert inv.status_code == 200, inv.text
        assert requests.post(f"{API}/payments", headers=owner, timeout=30,
                             json={"booking_id": bid, "amount": 1_000_000, "type": "settlement"}).status_code == 200
        c = requests.post(f"{API}/bookings/{bid}/cancel", headers=owner, timeout=30,
                          json={"reason": "uji", "cancellation_fee": 200_000, "refund_amount": 800_000})
        assert c.status_code == 200, c.text
        row = _recon_row(owner, inv.json()["id"])
        assert row and row["recon_status"] == "lunas" and row["diff"] == 0, row
    finally:
        db.payments.delete_many({"booking_id": bid})
        db.invoices.delete_many({"booking_id": bid})
        db.bookings.delete_one({"id": bid})
    g = _group_create(owner, fleet, n=3, price=1_000_000)
    try:
        inv = requests.post(f"{API}/booking-groups/{g['id']}/invoices", headers=ops, json={"kind": "full"}, timeout=30)
        assert inv.status_code == 200, inv.text
        r1 = _group_pay(ops, g["id"], 1_000_000)
        assert r1.status_code == 200 and _group_pay(ops, g["id"], 2_000_000).status_code == 200
        assert db.invoices.find_one({"id": inv.json()["id"]})["status"] == "paid"
        kid = db.bookings.find_one({"group_id": g["id"], "group_index": 3})
        c = requests.post(f"{API}/booking-groups/{g['id']}/cancel-units", headers=ops, timeout=60, json={
            "booking_ids": [kid["id"]], "fees": [{"booking_id": kid["id"], "fee": 100_000}], "reallocate": False,
            "reason": "kurangi unit", "idempotency_key": str(uuid.uuid4())})
        assert c.status_code == 200, c.text
        row = _recon_row(owner, inv.json()["id"])
        assert row and row["recon_status"] == "lunas" and row["diff"] == 0, row
        # Pembalik penerimaan sesudah komposisi berubah: invoice lama yang BASI tidak hidup lagi — di-void & terbit
        # ulang untuk sisa tagihan unit AKTIF (dulu PDF lama dgn unit batal kembali 'Dibayar sebagian').
        rv = requests.post(f"{API}/booking-groups/{g['id']}/payments/{r1.json()['id']}/reverse", headers=owner,
                           json={"reason": "transfer salah grup"}, timeout=60)
        assert rv.status_code == 200, rv.text
        old = db.invoices.find_one({"id": inv.json()["id"]})
        new = db.invoices.find_one({"group_id": g["id"], "scope": "group", "status": {"$in": ["draft", "sent", "partial"]}})
        assert old["status"] == "void", old["status"]
        assert new and kid["id"] not in new["booking_ids"] and new["amount"] == rv.json()["summary"]["outstanding"] > 0, new
    finally:
        _group_cleanup(db, g["id"])


def test_receipts_register_lists_group_receipts_not_unit_lines(owner, fleet):  # noqa: F811
    db, ops = _db(), _login("ops@demo.local")
    g = _group_create(owner, fleet, n=2, price=1_000_000)
    try:
        gp = _group_pay(ops, g["id"], 2_000_000).json()
        rc = requests.post(f"{API}/booking-groups/{g['id']}/payments/{gp['id']}/receipt", headers=ops, timeout=30)
        assert rc.status_code == 200, rc.text
        rows = requests.get(f"{API}/receipts", headers=owner, timeout=30).json()
        unit_ids = {p["id"] for p in db.payments.find({"group_payment_id": gp["id"]}, {"id": 1})}
        assert not unit_ids & {r["id"] for r in rows}, "baris per unit grup tidak boleh tampil sebagai kwitansi sendiri"
        mine = [r for r in rows if r["id"] == gp["id"]]
        assert len(mine) == 1 and mine[0]["scope"] == "group" and mine[0]["receipt_no"] == rc.json()["receipt_no"] \
            and mine[0]["group_code"] == g["code"], mine
    finally:
        _group_cleanup(db, g["id"])


def test_titipan_refund_goes_through_refund_queue_and_counts_as_cash_only_when_transferred(owner, fleet):  # noqa: F811
    db, ops = _db(), _login("ops@demo.local")
    g = _group_create(owner, fleet, n=2, price=1_000_000)
    try:
        gp = _group_pay(ops, g["id"], 2_250_000, accept_unapplied=True).json()

        def cash_out():
            cf = requests.get(f"{API}/finance/cashflow", headers=owner, timeout=60).json()
            return sum(m["cash_out"] for m in cf["months"]), cf["pending_refunds"]
        out0, pend0 = cash_out()
        r = requests.post(f"{API}/booking-groups/{g['id']}/unapplied/refund", headers=owner, timeout=30, json={
            "group_payment_id": gp["id"], "method": "transfer", "note": "kembalikan", "idempotency_key": str(uuid.uuid4())})
        assert r.status_code == 200 and r.json()["summary"]["unapplied_amount"] == 0, r.text
        ref = db.group_payments.find_one({"group_id": g["id"], "kind": "refund"}, {"_id": 0})
        assert ref["refund_status"] == "pending"
        out1, pend1 = cash_out()
        assert out1 == out0 and pend1["amount"] - pend0["amount"] == 250_000, (out0, out1, pend0, pend1)
        queue = requests.get(f"{API}/finance/refunds?status=pending", headers=owner, timeout=30).json()
        row = next((x for x in queue if x["id"] == ref["id"]), None)
        assert row and row["scope"] == "group_titipan" and row["booking_code"] == g["code"], queue[:3]
        done = requests.post(f"{API}/finance/refunds/{ref['id']}/pay", headers=ops, timeout=30,
                             files={"proof": ("b.png", PNG, "image/png")}, data={"bank_name": "BCA"})
        assert done.status_code == 200 and done.json()["refund_status"] == "paid", done.text  # pemutus = owner
        out2, _ = cash_out()
        assert out2 - out1 == 250_000, (out1, out2)
    finally:
        _group_cleanup(db, g["id"])


def test_receivables_rows_of_group_units_carry_group_and_group_invoice_due(owner, fleet):  # noqa: F811
    db, ops = _db(), _login("ops@demo.local")
    g = _group_create(owner, fleet, n=2, price=1_000_000)
    try:
        inv = requests.post(f"{API}/booking-groups/{g['id']}/invoices", headers=ops, timeout=30,
                            json={"kind": "full", "due_at": "2031-02-01T10:00:00+07:00"})
        assert inv.status_code == 200, inv.text
        ar = requests.get(f"{API}/finance/ar", headers=owner, timeout=60).json()
        mine = [i for i in ar["items"] if i["booking_id"] in {b["id"] for b in db.bookings.find({"group_id": g["id"]})}]
        assert len(mine) == 2 and all(i["group_code"] == g["code"] and i["group_id"] == g["id"] for i in mine), mine
        assert all(i["due_at"] == inv.json()["due_at"] for i in mine), [i["due_at"] for i in mine]
    finally:
        _group_cleanup(db, g["id"])


def test_extra_charge_after_paid_group_invoice_gets_its_own_invoice_and_validator_knows_reversal(owner, fleet):  # noqa: F811
    """Uji E2E: biaya tambahan sesudah invoice grup LUNAS dibayar tanpa invoice → Rekonsiliasi menandai invoice lama
    'lebih bayar'. Kini penyesuaian menerbitkan invoice grup untuk sisa tagihan. Juga: validator $jsonSchema
    group_payments (grup2) belum mengenal kind 'reversal' (keuangan2) — bila dinaikkan ke `error`, pembalik ditolak DB."""
    db, ops = _db(), _login("ops@demo.local")
    g = _group_create(owner, fleet, n=2, price=1_000_000)
    try:
        inv = requests.post(f"{API}/booking-groups/{g['id']}/invoices", headers=ops, json={"kind": "full"}, timeout=30)
        gp = _group_pay(ops, g["id"], 2_000_000)
        assert inv.status_code == 200 and gp.status_code == 200
        kid = db.bookings.find_one({"group_id": g["id"], "group_index": 1})
        r = requests.post(f"{API}/finance/bookings/{kid['id']}/adjustments", headers=ops, timeout=30,
                          json={"label": "Jam tambahan", "amount": 150_000})
        assert r.status_code == 200 and r.json()["group_invoice_issued"], r.text
        new = db.invoices.find_one({"number": r.json()["group_invoice_issued"]})
        assert new["amount"] == 150_000 and new["status"] == "draft"
        assert _group_pay(ops, g["id"], 150_000).status_code == 200
        rows = {i["invoice_id"]: i for i in requests.get(f"{API}/finance/reconciliation", headers=owner, timeout=60).json()["items"]}
        assert rows[inv.json()["id"]]["recon_status"] == "lunas" and rows[new["id"]]["recon_status"] == "lunas", \
            (rows[inv.json()["id"]], rows[new["id"]])
        rv = requests.post(f"{API}/booking-groups/{g['id']}/payments/{gp.json()['id']}/reverse", headers=owner,
                           json={"reason": "uji validator"}, timeout=60)
        assert rv.status_code == 200, rv.text
        from services.group_integrity import SCHEMAS
        rev = db.group_payments.find_one({"group_id": g["id"], "kind": "reversal"})
        assert db.group_payments.count_documents({"_id": rev["_id"], "$jsonSchema": SCHEMAS["group_payments"]}) == 1, \
            "dokumen pembalik wajib lolos validator group_payments"
    finally:
        _group_cleanup(db, g["id"])
