"""Regresi perbaikan audit data putaran 2 (2026-12-16, R2/R3/R5). Butuh backend hidup + seed demo."""
import asyncio
import os
import random
import sys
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


def _run(coro_fn):
    from motor.motor_asyncio import AsyncIOMotorClient

    async def go():
        client = AsyncIOMotorClient(ENV["MONGO_URL"])
        try:
            return await coro_fn(client[ENV.get("DB_NAME", "test_database")])
        finally:
            client.close()
    return asyncio.run(go())


def _tag():
    return f"r6b{random.randint(10000, 99999)}"


def _hold_booking(tag, **extra):
    return {"id": f"bk_{tag}", "code": f"TST-{tag}", "status": "hold", "customer_name": "Uji R6b",
            "start_datetime": "2032-06-01T01:00:00+00:00", "end_datetime": "2032-06-02T01:00:00+00:00",
            "total_amount": 1000000, "dp_amount": 300000, "paid_amount": 0, "payment_status": "belum_bayar",
            "hold_expires_at": "2026-01-01T00:00:00+00:00", "public_token": f"tok{tag}xxxxxxxxxx",
            "source": "web_booking", **extra}


def _cleanup(db, bid):
    db.bookings.delete_one({"id": bid})
    db.invoices.delete_many({"booking_id": bid})
    db.subcharters.delete_many({"booking_id": bid})
    db.payment_proofs.delete_many({"booking_id": bid})
    db.notification_tasks.delete_many({"booking_id": bid})
    db.events.delete_many({"ref_id": bid})


def test_expired_hold_voids_open_dp_invoice_and_requested_subcharter():
    """R2-01: penyapu hold (juga tolak & batal pelanggan) dulu tidak mem-void invoice DP `sent` →
    pemindai lewat tempo mengirim WA "mohon segera melunasi" untuk pesanan batal."""
    db = _db()
    tag = _tag()
    bk = _hold_booking(tag)
    db.bookings.insert_one(dict(bk))
    db.invoices.insert_one({"id": f"inv_{tag}", "number": f"INV-{tag}", "booking_id": bk["id"], "type": "dp",
                            "status": "sent", "amount": 300000, "due_at": "2026-01-02T00:00:00+00:00"})
    db.subcharters.insert_one({"id": f"sbc_{tag}", "booking_id": bk["id"], "status": "requested", "cost": 1})
    try:
        from services.notifications import scan
        _run(scan)
        assert db.bookings.find_one({"id": bk["id"]})["status"] == "cancelled"
        assert db.invoices.find_one({"id": f"inv_{tag}"})["status"] == "void"
        assert db.subcharters.find_one({"id": f"sbc_{tag}"})["status"] == "cancelled"
        _run(scan)  # pemindaian berikut: tidak ada pengingat tagihan utk pesanan batal
        assert not db.events.find_one({"type": "invoice.overdue", "payload.invoice_id": f"inv_{tag}"})
    finally:
        _cleanup(db, bk["id"])


def test_hold_with_second_pending_proof_is_not_expired():
    """R2-04: cermin `proof_status` hanya bukti terakhir — bukti lain yang menunggu tetap melindungi hold."""
    db = _db()
    tag = _tag()
    bk = _hold_booking(tag, proof_status="rejected")
    db.bookings.insert_one(dict(bk))
    db.payment_proofs.insert_one({"id": f"pp_{tag}", "booking_id": bk["id"], "status": "pending"})
    try:
        from services.notifications import scan
        _run(scan)
        assert db.bookings.find_one({"id": bk["id"]})["status"] == "hold"
    finally:
        _cleanup(db, bk["id"])


def test_public_booking_routes_reject_empty_token():
    """R3-01: token kosong dulu cocok dgn booking ERP tanpa `public_token` → bocor data & bukti palsu."""
    db = _db()
    tag = _tag()
    bk = _hold_booking(tag)
    bk.pop("public_token")
    db.bookings.insert_one(dict(bk))
    try:
        assert requests.get(f"{API}/public/booking/{bk['code']}", params={"token": ""}, timeout=20).status_code == 404
        r = requests.post(f"{API}/public/booking/{bk['code']}/proof", data={"token": "", "amount": "1000"},
                          files={"image": ("x.png", b"\x89PNG\r\n\x1a\n", "image/png")}, timeout=20)
        assert r.status_code == 404
        r = requests.post(f"{API}/public/booking/{bk['code']}/cancel", json={"token": "", "reason": "x"}, timeout=20)
        assert r.status_code in (404, 422)
        assert db.bookings.find_one({"id": bk["id"]})["status"] == "hold"
        assert not db.payment_proofs.find_one({"booking_id": bk["id"]})
    finally:
        _cleanup(db, bk["id"])


def test_driver_cannot_read_other_vehicles_revenue_gps_or_costs():
    """R3-02: sopir dulu membaca trip/pendapatan semua armada, GPS seluruh armada & biaya bengkel."""
    db = _db()
    drv = _login("driver@demo.local")
    me = db.users.find_one({"email": "driver@demo.local"})
    veh = db.vehicles.find_one({}, {"_id": 0, "id": 1})
    if not veh:
        pytest.skip("seed tanpa armada")
    r = requests.get(f"{API}/vehicles/{veh['id']}/trips", headers=drv, timeout=20)
    assert r.status_code == 200
    body = r.json()
    assert "revenue" not in body["totals"]
    assert all("revenue" not in t for t in body["trips"])
    from_ids = {t.get("driver_id") for t in body["trips"]}
    assert len(from_ids) <= 1  # hanya trip miliknya
    mrec = requests.get(f"{API}/vehicles/{veh['id']}/maintenance", headers=drv, timeout=20).json()
    assert "total_cost" not in mrec["totals"] and all("cost" not in m for m in mrec["records"])
    assert all("cost" not in m for m in requests.get(f"{API}/maintenance", headers=drv, timeout=20).json())
    live = requests.get(f"{API}/gps/live", headers=drv, timeout=20).json()
    owner_live = requests.get(f"{API}/gps/live", headers=_login("owner@demo.local"), timeout=20).json()
    assert len(live) <= len(owner_live)
    assert requests.post(f"{API}/pickup-points", headers=drv, json={"name": "Uji R6b"}, timeout=20).status_code == 403
    assert me  # akun sopir demo ada


def test_user_targeted_notification_hidden_from_other_roles():
    """R3-03: notifikasi milik satu agen (target_role None) dulu terlihat & bisa ditutup semua peran."""
    db = _db()
    tag = _tag()
    owner_id = db.users.find_one({"email": "owner@demo.local"})["id"]
    db.notification_tasks.insert_one({"id": f"ntf_{tag}", "dedupe_key": tag, "status": "pending", "title": "Uji",
                                      "target_role": None, "target_user_id": owner_id, "booking_id": None,
                                      "created_at": "2026-12-16T00:00:00+00:00"})
    try:
        drv = _login("driver@demo.local")
        r = requests.get(f"{API}/notifications", headers=drv, params={"limit": 500}, timeout=20)
        rows = r.json() if isinstance(r.json(), list) else (r.json().get("items") or r.json().get("notifications") or [])
        assert f"ntf_{tag}" not in {n.get("id") for n in rows}
        assert requests.post(f"{API}/notifications/ntf_{tag}/dismiss", headers=drv, timeout=20).status_code in (403, 404)
    finally:
        db.notification_tasks.delete_one({"id": f"ntf_{tag}"})


def test_lead_ads_webhook_requires_secret():
    """R3-04: webhook lead-ads publik tanpa tanda tangan → lead 'setuju promosi' + WA teks penyerang."""
    r = requests.post(f"{API}/public/lead-ads/meta", timeout=20,
                      json={"full_name": "Uji R6b", "phone_number": "0812000000000"})
    assert r.status_code == 401
    r = requests.post(f"{API}/public/lead-ads/meta", timeout=20, headers={"X-Lead-Ads-Token": "salah"},
                      json={"full_name": "Uji R6b", "phone_number": "0812000000000"})
    assert r.status_code == 401


def test_password_reset_policy_and_session_revocation():
    """R3-05: sandi 1 huruf diterima saat reset; sesi lama tetap hidup 7 hari setelah reset."""
    db = _db()
    owner = _login("owner@demo.local")
    email = f"r6b.{_tag()}@demo.local"
    r = requests.post(f"{API}/users", headers=owner, timeout=20,
                      json={"name": "Uji R6b", "email": email, "password": "pendek", "role": "ops_admin"})
    assert r.status_code in (400, 422)
    r = requests.post(f"{API}/users", headers=owner, timeout=20,
                      json={"name": "Uji R6b", "email": email, "password": "demo12345", "role": "ops_admin"})
    assert r.status_code == 200, r.text
    uid = r.json()["id"]
    try:
        tok = requests.post(f"{API}/auth/login", json={"email": email, "password": "demo12345"}, timeout=20).json()["token"]
        h = {"Authorization": f"Bearer {tok}"}
        assert requests.get(f"{API}/auth/me", headers=h, timeout=20).status_code == 200
        assert requests.patch(f"{API}/users/{uid}", headers=owner, json={"password": "x"}, timeout=20).status_code == 400
        assert requests.patch(f"{API}/users/{uid}", headers=owner, json={"password": "sandiBaru123"},
                              timeout=20).status_code == 200
        assert requests.get(f"{API}/auth/me", headers=h, timeout=20).status_code == 401
    finally:
        db.users.delete_one({"id": uid})
        db.sessions.delete_many({"user_id": uid})


def test_regex_metacharacters_do_not_crash_search():
    """R3-07: q='(' dulu → HTTP 500 di leads/inbox/audit-log/quotations."""
    owner = _login("owner@demo.local")
    for path in ("/leads", "/conversations", "/audit-logs", "/quotations"):
        r = requests.get(f"{API}{path}", headers=owner, params={"q": "(["}, timeout=20)
        assert r.status_code == 200, path


def test_segment_criteria_operator_values_are_ignored():
    """R3-07: kriteria segmen tersimpan dulu meneruskan objek ({"$ne": null}) sebagai operator Mongo."""
    from services.segments import build_query
    q = build_query({"source": {"$ne": None}, "q": ".*", "stage": ["new", {"$gt": ""}]}, "lead")
    assert "source" not in q
    assert q["stage"] == {"$in": ["new"]}
    assert q["$or"][0]["customer_name"]["$regex"] == r"\.\*"


def test_named_lock_release_only_by_owner():
    """R5-06: holder lambat yang lock-nya sudah diambil alih dulu menghapus lock pemegang baru."""
    from services.availability import _acquire_lock, _release_lock

    async def scenario(db):
        key = f"uji-lock:{_tag()}"
        first = await _acquire_lock(db, key, "sibuk")
        await db.booking_locks.update_one({"_id": key}, {"$set": {"acquired_at": first and
                                                                  __import__("datetime").datetime(2000, 1, 1)}})
        second = await _acquire_lock(db, key, "sibuk")  # ambil alih lock basi
        await _release_lock(db, first)  # holder lama selesai belakangan
        still = await db.booking_locks.find_one({"_id": key})
        await _release_lock(db, second)
        return still, await db.booking_locks.find_one({"_id": key})
    still, gone = _run(scenario)
    assert still is not None
    assert gone is None


def test_approve_cannot_lower_total_below_paid_and_confirm_needs_vehicle():
    """R2-03: approve dgn harga di bawah terbayar → lunas palsu tanpa kewajiban refund.
    R2-02: /confirm meloloskan permintaan web tanpa armada & Rp0."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    bk = _hold_booking(tag, status="pending", vehicle_id=None, total_amount=0, paid_amount=500000,
                       start_datetime="2033-03-01T01:00:00+00:00", end_datetime="2033-03-02T01:00:00+00:00")
    db.bookings.insert_one(dict(bk))
    veh = db.vehicles.find_one({"status": {"$nin": ["sold", "inactive"]}}, {"_id": 0, "id": 1})
    try:
        assert requests.post(f"{API}/bookings/{bk['id']}/confirm", headers=owner, timeout=20).status_code == 400
        if veh:
            r = requests.post(f"{API}/bookings/{bk['id']}/approve", headers=owner, timeout=20,
                              json={"vehicle_id": veh["id"], "base_price": 100000})
            assert r.status_code == 400, r.text
        assert db.bookings.find_one({"id": bk["id"]})["status"] == "pending"
    finally:
        _cleanup(db, bk["id"])


def test_sold_vehicle_cannot_be_booked():
    """R2-06: unit terjual/nonaktif dulu bisa dipakai booking/approve (gagal baru saat dispatch)."""
    from fastapi import HTTPException

    from services.availability import assert_vehicle_bookable
    with pytest.raises(HTTPException):
        assert_vehicle_bookable({"name": "Unit A", "status": "sold"})
    assert_vehicle_bookable({"name": "Unit B", "status": "available"})


def test_subcharter_rejected_for_cancelled_booking():
    """R2-05: sub-charter (COGS mitra) dulu bisa dibuat & dikonfirmasi untuk booking batal."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    bk = _hold_booking(tag, status="cancelled")
    db.bookings.insert_one(dict(bk))
    partner = db.partners.find_one({}, {"_id": 0, "id": 1})
    if not partner:
        _cleanup(db, bk["id"])
        pytest.skip("seed tanpa mitra")
    try:
        r = requests.post(f"{API}/subcharters", headers=owner, timeout=20,
                          json={"booking_id": bk["id"], "partner_id": partner["id"], "cost": 100000})
        assert r.status_code == 400
    finally:
        _cleanup(db, bk["id"])


def test_done_maintenance_status_is_terminal():
    """R2-13: PATCH dulu mengizinkan done → scheduled (biaya pindah periode/ganda)."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    veh = db.vehicles.find_one({}, {"_id": 0, "id": 1, "name": 1})
    if not veh:
        pytest.skip("seed tanpa armada")
    db.maintenance_records.insert_one({"id": f"mnt_{tag}", "vehicle_id": veh["id"], "vehicle_name": veh.get("name"),
                                       "status": "done", "title": "Uji R6b", "cost": 1000,
                                       "start_date": "2020-01-01", "end_date": "2020-01-01"})
    try:
        r = requests.patch(f"{API}/maintenance/mnt_{tag}", headers=owner, json={"status": "scheduled"}, timeout=20)
        assert r.status_code == 400
        assert db.maintenance_records.find_one({"id": f"mnt_{tag}"})["status"] == "done"
    finally:
        db.maintenance_records.delete_one({"id": f"mnt_{tag}"})
