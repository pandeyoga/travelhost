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
