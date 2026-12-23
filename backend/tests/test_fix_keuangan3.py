"""Audit keuangan 2026-12-23 (docs/audit/2026-12-23-audit-keuangan.md): KU-01 s.d. KU-14 + aturan pendapatan
"saat lunas" (DP ditahan). Tiap tes menyebut perilaku lama yang rusak."""
import io
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import requests

from test_audit_fixes_r6b import API, _db, _login, _run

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
