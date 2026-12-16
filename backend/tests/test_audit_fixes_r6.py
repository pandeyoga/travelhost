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
