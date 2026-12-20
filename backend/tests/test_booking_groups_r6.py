"""Booking multi-unit satu transaksi (grup GRP-xxxx, services/booking_groups.py). Butuh backend hidup + seed demo.

Permintaan klien 16/12/2026: satu pelanggan memesan ≥5 unit sekaligus. Desain & invarian: audit R5
(INV-G1..G16), tahap MVP 1–3.
"""
import asyncio
import os
import random
import sys
import uuid
from pathlib import Path

import pytest
import requests
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

ENV = {**dotenv_values(ROOT / "backend" / ".env"), **os.environ}
API = (ENV.get("REACT_APP_BACKEND_URL") or "http://127.0.0.1:8001").rstrip("/") + "/api"


def _login(email):
    try:
        r = requests.post(f"{API}/auth/login", json={"email": email, "password": "demo12345"}, timeout=20)
    except requests.RequestException:
        pytest.skip("backend tidak hidup")
    if r.status_code != 200:
        pytest.skip(f"login {email} gagal ({r.status_code})")
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _db():
    if not ENV.get("MONGO_URL"):
        pytest.skip("MONGO_URL tidak tersedia")
    from pymongo import MongoClient
    return MongoClient(ENV["MONGO_URL"])[ENV.get("DB_NAME", "test_database")]


def _run(fn):
    from motor.motor_asyncio import AsyncIOMotorClient

    async def go():
        client = AsyncIOMotorClient(ENV["MONGO_URL"])
        try:
            return await fn(client[ENV.get("DB_NAME", "test_database")])
        finally:
            client.close()
    return asyncio.run(go())


@pytest.fixture(scope="module")
def owner():
    return _login("owner@demo.local")


def _period():
    """Periode acak jauh di depan agar tak bentrok dgn data/tes lain."""
    y = random.randint(2050, 2090)
    m = random.randint(1, 12)
    return f"{y}-{m:02d}-05T01:00:00+00:00", f"{y}-{m:02d}-08T11:00:00+00:00"


def _free(owner, start, end, n):
    r = requests.post(f"{API}/booking-groups/availability", headers=owner, timeout=30,
                      json={"start_datetime": start, "end_datetime": end})
    assert r.status_code == 200, r.text
    free = [v for v in r.json()["vehicles"] if v["available"] and v["est_price"] > 0]
    if len(free) < n:
        pytest.skip(f"armada kosong < {n}")
    return free[:n]


def _body(owner, n=5, require_dp=True, key=None, **unit_extra):
    start, end = _period()
    cust = requests.get(f"{API}/customers", headers=owner, timeout=20).json()[0]
    units = [{"vehicle_id": v["vehicle_id"], "start_datetime": start, "end_datetime": end, **unit_extra}
             for v in _free(owner, start, end, n)]
    return {"customer_id": cust["id"], "require_dp": require_dp, "note": "uji multi-unit",
            "idempotency_key": key or str(uuid.uuid4()), "units": units}


def _create(owner, body):
    """Buat grup; ulangi sekali bila kunci armada sedang dipegang tes paralel (409 sibuk)."""
    for _ in range(3):
        r = requests.post(f"{API}/booking-groups", headers=owner, json=body, timeout=60)
        if r.status_code != 409:
            break
    assert r.status_code == 200, r.text
    return r.json()


def _cleanup(db, gid):
    ids = [b["id"] for b in db.bookings.find({"group_id": gid}, {"id": 1})]
    for c in ("payments", "invoices", "trips", "notification_tasks"):
        db[c].delete_many({"booking_id": {"$in": ids}})
    db.events.delete_many({"$or": [{"ref_id": gid}, {"ref_id": {"$in": ids}}]})
    db.bookings.delete_many({"group_id": gid})
    db.group_payments.delete_many({"group_id": gid})
    db.booking_groups.delete_one({"id": gid})


def test_create_five_units_idempotent_with_shared_hold(owner):
    """Klien: ≥5 unit satu transaksi. Klik ganda / kunci sama = satu grup; isi beda = 409."""
    db = _db()
    body = _body(owner, 5)
    r = requests.post(f"{API}/booking-groups", headers=owner, json=body, timeout=60)
    assert r.status_code == 200, r.text
    g = r.json()
    try:
        assert g["code"].startswith("GRP-") and len(g["bookings"]) == 5
        assert g["summary"]["status"] == "hold" and g["summary"]["dp_required"] > 0
        assert len({b["hold_expires_at"] for b in g["bookings"]}) == 1  # INV-G6
        assert {b["group_code"] for b in g["bookings"]} == {g["code"]}
        assert sorted(b["group_index"] for b in g["bookings"]) == [1, 2, 3, 4, 5]
        again = requests.post(f"{API}/booking-groups", headers=owner, json=body, timeout=60)
        assert again.status_code == 200 and again.json()["id"] == g["id"]
        assert db.bookings.count_documents({"group_id": g["id"]}) == 5
        diff = requests.post(f"{API}/booking-groups", headers=owner, json={**body, "note": "lain"}, timeout=60)
        assert diff.status_code == 409
        events = [e["type"] for e in db.events.find({"ref_id": g["id"]})]
        assert events.count("booking.hold_created") == 1  # satu WA per grup (K-21)
    finally:
        _cleanup(db, g["id"])


def test_group_unit_limits_and_intra_group_driver_clash(owner):
    db = _db()
    one = _body(owner, 2)
    one["units"] = one["units"][:1]
    assert requests.post(f"{API}/booking-groups", headers=owner, json=one, timeout=30).status_code == 400
    drv = db.drivers.find_one({}, {"_id": 0, "id": 1})
    if not drv:
        pytest.skip("seed tanpa sopir")
    body = _body(owner, 2, driver_id=drv["id"])
    r = requests.post(f"{API}/booking-groups", headers=owner, json=body, timeout=30)
    assert r.status_code == 400 and "sopir" in r.json()["detail"]
    assert not db.booking_groups.find_one({"idempotency_key": body["idempotency_key"]})


def test_partial_dp_keeps_group_together_then_confirms_all(owner):
    """R5-02: DP sebagian dulu memecah grup. Kini semua unit tetap hold sampai DP grup lunas, lalu serentak."""
    db = _db()
    g = _create(owner, _body(owner, 5))
    try:
        first = requests.get(f"{API}/bookings", headers=owner, timeout=30)  # daftar memuat group_code
        assert first.status_code == 200
        per_unit = requests.post(f"{API}/payments", headers=owner, timeout=20,
                                 json={"booking_id": g["bookings"][0]["id"], "amount": 1000, "type": "dp"})
        assert per_unit.status_code == 409
        half = g["summary"]["dp_required"] // 2
        pv = requests.post(f"{API}/booking-groups/{g['id']}/payments/preview", headers=owner,
                           json={"amount": half}, timeout=20).json()
        assert sum(ln["amount"] for ln in pv["lines"]) == half and pv["unplaced"] == 0
        key = str(uuid.uuid4())
        p1 = requests.post(f"{API}/booking-groups/{g['id']}/payments", headers=owner, timeout=30,
                           json={"amount": half, "method": "transfer", "idempotency_key": key})
        assert p1.status_code == 200 and p1.json()["confirmed_units"] == 0
        assert {b["status"] for b in db.bookings.find({"group_id": g["id"]})} == {"hold"}
        replay = requests.post(f"{API}/booking-groups/{g['id']}/payments", headers=owner, timeout=30,
                               json={"amount": half, "method": "transfer", "idempotency_key": key})
        assert replay.status_code == 200 and replay.json()["id"] == p1.json()["id"]
        rest = requests.get(f"{API}/booking-groups/{g['id']}", headers=owner, timeout=20).json()["summary"]["dp_outstanding"]
        p2 = requests.post(f"{API}/booking-groups/{g['id']}/payments", headers=owner, timeout=30,
                           json={"amount": rest, "method": "transfer", "idempotency_key": str(uuid.uuid4())})
        assert p2.status_code == 200 and p2.json()["confirmed_units"] >= 1
        d = requests.get(f"{API}/booking-groups/{g['id']}", headers=owner, timeout=20).json()
        # Tes lama lain bisa membatalkan unit terbaru dari daftar global → nilai berbasis unit yang aktif.
        assert {b["status"] for b in d["bookings"]} - {"cancelled"} == {"confirmed"}
        assert d["summary"]["dp_outstanding"] == 0
        for b in db.bookings.find({"group_id": g["id"]}):  # paid_amount == Σ payments per unit
            assert b["paid_amount"] == sum(p["amount"] for p in db.payments.find({"booking_id": b["id"]}))
        over = requests.post(f"{API}/booking-groups/{g['id']}/payments", headers=owner, timeout=20,
                             json={"amount": d["summary"]["outstanding"] + 1000})
        assert over.status_code == 400
        assert requests.post(f"{API}/booking-groups/{g['id']}/cancel", headers=owner, json={"reason": "x"},
                             timeout=20).status_code == 400  # sudah ada uang → batal per unit
        ids = [b["id"] for b in d["bookings"]]
        types = [e["type"] for e in db.events.find({"ref_id": {"$in": [g["id"], *ids]}})]
        assert types.count("payment.recorded") == 2 and types.count("booking.confirmed") == 1  # 1 WA/aksi/grup
    finally:
        _cleanup(db, g["id"])


def test_cancel_group_without_money_and_role_access(owner):
    db = _db()
    g = _create(owner, _body(owner, 3, require_dp=False))
    try:
        mkt = _login("marketing@demo.local")
        drv = _login("driver@demo.local")
        for h in (mkt, drv):
            assert requests.get(f"{API}/booking-groups/{g['id']}", headers=h, timeout=20).status_code == 403
        r = requests.post(f"{API}/booking-groups/{g['id']}/cancel", headers=owner, json={"reason": "uji"}, timeout=30)
        assert r.status_code == 200 and r.json()["summary"]["status"] == "cancelled"
        assert {b["status"] for b in db.bookings.find({"group_id": g["id"]})} == {"cancelled"}
    finally:
        _cleanup(db, g["id"])


def test_hold_sweeper_treats_group_as_one(owner):
    """Grup dgn DP sebagian & hold lewat → SEMUA unit dipertahankan; grup tanpa uang → semua batal, satu WA."""
    db = _db()
    paid_g = _create(owner, _body(owner, 3))
    free_g = _create(owner, _body(owner, 3))
    try:
        requests.post(f"{API}/booking-groups/{paid_g['id']}/payments", headers=owner, timeout=30,
                      json={"amount": 100000, "idempotency_key": str(uuid.uuid4())})
        past = "2020-01-01T00:00:00+00:00"
        db.bookings.update_many({"group_id": {"$in": [paid_g["id"], free_g["id"]]}}, {"$set": {"hold_expires_at": past}})
        from services.notifications import scan
        _run(scan)
        assert {b["status"] for b in db.bookings.find({"group_id": paid_g["id"]})} == {"hold"}
        assert {b["status"] for b in db.bookings.find({"group_id": free_g["id"]})} == {"cancelled"}
        ids = [b["id"] for b in db.bookings.find({"group_id": free_g["id"]}, {"id": 1})]
        assert db.events.count_documents({"type": "booking.hold_expired", "ref_id": {"$in": ids}}) == 1
    finally:
        _cleanup(db, paid_g["id"])
        _cleanup(db, free_g["id"])
        db.notification_tasks.delete_many({"ref_id": {"$in": [paid_g["id"], free_g["id"]]}})


def test_legacy_group_endpoint_wraps_new_service(owner):
    db = _db()
    body = _body(owner, 2, require_dp=False)
    r = requests.post(f"{API}/bookings/group", headers=owner, json=body, timeout=60)
    assert r.status_code == 200, r.text
    out = r.json()
    try:
        assert out["count"] == 2 and out["group_code"].startswith("GRP-") and out["grand_total"] > 0
        assert db.booking_groups.find_one({"id": out["group_id"], "state": "active"})
    finally:
        _cleanup(db, out["group_id"])


def test_allocation_dp_first_then_earliest_departure():
    """R5 §7.4: DP unit hold dulu, sisa ke unit yang berangkat paling awal; Σ baris + sisa == nominal."""
    from services.booking_groups import plan_allocation
    kids = [
        {"id": "a", "status": "hold", "total_amount": 1000, "paid_amount": 0, "dp_amount": 300,
         "start_datetime": "2030-01-03T00:00:00+00:00", "group_index": 1},
        {"id": "b", "status": "hold", "total_amount": 1000, "paid_amount": 0, "dp_amount": 300,
         "start_datetime": "2030-01-02T00:00:00+00:00", "group_index": 2},
        {"id": "c", "status": "cancelled", "total_amount": 1000, "paid_amount": 0, "dp_amount": 300,
         "start_datetime": "2030-01-01T00:00:00+00:00", "group_index": 3},
    ]
    lines, left = plan_allocation(1000, kids)
    got = {}
    for ln in lines:
        got[ln["booking_id"]] = got.get(ln["booking_id"], 0) + ln["amount"]
    assert got == {"b": 700, "a": 300} and left == 0
    # Kwitansi jujur: hanya nominal DP yang berlabel "dp"; sisanya pada unit yang sama = pelunasan.
    assert [(ln["booking_id"], ln["amount"], ln["type"]) for ln in lines] == [
        ("b", 300, "dp"), ("b", 400, "settlement"), ("a", 300, "dp")]
    lines, left = plan_allocation(2500, kids)
    assert sum(ln["amount"] for ln in lines) + left == 2500 and left == 500


def test_parallel_create_same_key_makes_one_group(owner):
    """Klik ganda serentak (kunci sama) → tepat satu grup & satu set unit; sisanya replay/409."""
    from concurrent.futures import ThreadPoolExecutor
    db = _db()
    body = _body(owner, 3, require_dp=False)
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(lambda _: requests.post(f"{API}/booking-groups", headers=owner, json=body, timeout=60), range(4)))
    groups = list(db.booking_groups.find({"idempotency_key": body["idempotency_key"]}))
    try:
        assert len(groups) == 1
        assert all(r.status_code in (200, 409) for r in res) and any(r.status_code == 200 for r in res)
        assert db.bookings.count_documents({"group_id": groups[0]["id"]}) == 3
    finally:
        for g in groups:
            _cleanup(db, g["id"])
