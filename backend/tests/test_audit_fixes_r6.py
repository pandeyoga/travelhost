"""Regresi perbaikan audit data 2026-12-16 (docs/audit/). Butuh backend hidup + seed demo."""
import os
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


def test_dashboard_recent_bookings_scoped_by_role():
    """A2-01: dulu 6 booking terbaru (nama pelanggan, total, status bayar) terkirim ke SEMUA peran."""
    owner = requests.get(f"{API}/dashboard", headers=_login("owner@demo.local"), timeout=20).json()
    assert any("total_amount" in b for b in owner["recent_bookings"])
    mkt = requests.get(f"{API}/dashboard", headers=_login("marketing@demo.local"), timeout=20).json()
    assert mkt["recent_bookings"] == []
    drv_h = _login("driver@demo.local")
    drv = requests.get(f"{API}/dashboard", headers=drv_h, timeout=20).json()
    assert all("total_amount" not in b and "payment_status" not in b for b in drv["recent_bookings"])
    mine = {b["id"] for b in requests.get(f"{API}/bookings", headers=drv_h, timeout=20).json()}
    assert {b["id"] for b in drv["recent_bookings"]} <= mine


def test_trips_and_gps_require_gps_section():
    """A1-01: dulu /api/trips* & /api/locations* hanya cek login — marketing bisa membaca semua trip +
    GPS dan MENGUBAH status trip (memicu fee sopir & WA)."""
    mkt = _login("marketing@demo.local")
    for path in ("/trips", "/locations/live", "/locations/history?vehicle_id=x"):
        assert requests.get(f"{API}{path}", headers=mkt, timeout=20).status_code == 403, path
    owner = _login("owner@demo.local")
    trips = requests.get(f"{API}/trips", headers=owner, timeout=20).json()
    if trips:
        r = requests.post(f"{API}/trips/{trips[0]['id']}/status", headers=mkt, json={"status": "completed"}, timeout=20)
        assert r.status_code == 403
    drv = _login("driver@demo.local")
    mine = requests.get(f"{API}/trips", headers=drv, timeout=20).json()
    assert len(mine) <= len(trips)


def test_payment_proofs_hidden_from_media_library():
    """A1-02: bukti transfer DP (source=payment_proof) dulu tampil & bisa dihapus di Media Library."""
    if not ENV.get("MONGO_URL"):
        pytest.skip("MONGO_URL tidak tersedia")
    from pymongo import MongoClient
    db = MongoClient(ENV["MONGO_URL"])[ENV.get("DB_NAME", "test_database")]
    mid = "med_r6privtest"
    db.media_assets.insert_one({"id": mid, "source": "payment_proof", "kind": "image", "deleted": False,
                                "original_filename": "bukti.png", "created_at": "2026-12-16T00:00:00+00:00"})
    try:
        mkt = _login("marketing@demo.local")
        lst = requests.get(f"{API}/media", headers=mkt, params={"limit": 200}, timeout=20).json()
        assert all(a["id"] != mid for a in lst["assets"])
        assert requests.get(f"{API}/media/{mid}", headers=mkt, timeout=20).status_code in (400, 404)
        assert requests.delete(f"{API}/media/{mid}", headers=mkt, timeout=20).status_code in (400, 404)
        assert db.media_assets.find_one({"id": mid})["deleted"] is False
    finally:
        db.media_assets.delete_one({"id": mid})


def _db():
    if not ENV.get("MONGO_URL"):
        pytest.skip("MONGO_URL tidak tersedia")
    from pymongo import MongoClient
    return MongoClient(ENV["MONGO_URL"])[ENV.get("DB_NAME", "test_database")]


def test_rejected_payment_does_not_change_paid_amount():
    """B-01: jenis/metode tak sah ditolak 400 SETELAH paid_amount dinaikkan → booking 'terbayar' tanpa
    catatan pembayaran. A2-03: 'refund' lewat /payments menambah terbayar & pendapatan."""
    db = _db()
    owner = _login("owner@demo.local")
    bk = db.bookings.find_one({"status": {"$in": ["confirmed", "hold"]},
                               "$expr": {"$lt": ["$paid_amount", "$total_amount"]}}, {"_id": 0, "id": 1, "paid_amount": 1})
    if not bk:
        pytest.skip("seed tanpa booking yang belum lunas")
    for body in ({"type": "ngawur"}, {"method": "bitcoin"}, {"type": "refund"}):
        r = requests.post(f"{API}/payments", headers=owner, timeout=20,
                          json={"booking_id": bk["id"], "amount": 1000, **body})
        assert r.status_code == 400, body
    assert db.bookings.find_one({"id": bk["id"]})["paid_amount"] == bk["paid_amount"]


def test_events_without_dedupe_key_are_all_recorded():
    """B-02: dedupe_key null + indeks unik sparse → event tanpa kunci ke-2 dst. gagal E11000."""
    db = _db()
    owner = _login("owner@demo.local")
    before = db.events.count_documents({"type": "wa.inbound"})
    phones = ["081299900r61", "081299900r62"]
    try:
        for p in phones:
            r = requests.post(f"{API}/wa/simulate-inbound", headers=owner, timeout=20,
                              json={"from_phone": p.replace("r", "7"), "text": "uji r6", "name": "Uji R6"})
            assert r.status_code == 200
        assert db.events.count_documents({"type": "wa.inbound"}) - before == 2
        assert db.events.count_documents({"dedupe_key": {"$exists": True, "$eq": None}}) == 0
    finally:
        nums = [p.replace("r", "7") for p in phones]
        cids = [c["id"] for c in db.conversations.find({"contact_phone": {"$in": nums}}, {"id": 1})]
        db.messages.delete_many({"conversation_id": {"$in": cids}})
        db.conversations.delete_many({"id": {"$in": cids}})
        lids = [x["id"] for x in db.leads.find({"phone": {"$in": nums}}, {"id": 1})]
        db.lead_activities.delete_many({"lead_id": {"$in": lids}})
        db.leads.delete_many({"id": {"$in": lids}})
        db.events.delete_many({"type": "wa.inbound", "payload.phone": {"$in": nums}})
