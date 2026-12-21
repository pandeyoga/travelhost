"""Regresi permintaan klien 16-12-2026: kalender menampilkan SELURUH tanggal periode booking.

Backend: kalender/ekspor/share-link memakai booking yang MEMAKAI unit di periode (beririsan),
bukan hanya yang berangkat di periode. Frontend (calendarCore.bucketByDay) menaruh booking di setiap
harinya; diverifikasi E2E terpisah.
"""
import os
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
import requests
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from services.schedule_share import build_query, overlap_filter, period_bounds  # noqa: E402

ENV = {**dotenv_values(ROOT / "backend" / ".env"), **os.environ}
API = (ENV.get("REACT_APP_BACKEND_URL") or "http://127.0.0.1:8001").rstrip("/") + "/api"


def test_overlap_filter_uses_start_before_end_and_end_after_start():
    lo, hi = period_bounds({"type": "month", "month": "2026-12"})
    q = overlap_filter(lo, hi)
    assert q["start_datetime"] == {"$lt": hi.isoformat()}
    assert {"end_datetime": {"$gt": lo.isoformat()}} in q["$or"]
    # tanpa jam selesai → dinilai dari jam mulai saja (data lama)
    assert any(c.get("end_datetime") == {"$in": [None, ""]} for c in q["$or"])


def test_share_link_month_scope_includes_running_bookings():
    q = build_query({"scope": {"type": "month", "month": "2026-12"}, "statuses": ["confirmed"]})
    assert "$or" in q and "start_datetime" in q and q["status"] == {"$in": ["confirmed"]}


# ------------------------------------------------------------------ API
def _login():
    try:
        r = requests.post(f"{API}/auth/login", json={"email": "owner@demo.local", "password": "demo12345"}, timeout=20)
    except requests.RequestException:
        pytest.skip("backend tidak hidup")
    if r.status_code != 200:
        pytest.skip(f"login gagal ({r.status_code})")
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture(scope="module")
def db():
    if not ENV.get("MONGO_URL"):
        pytest.skip("MONGO_URL tidak tersedia")
    from pymongo import MongoClient
    return MongoClient(ENV["MONGO_URL"])[ENV.get("DB_NAME", "test_database")]


def test_calendar_month_includes_booking_that_started_last_month(db):
    owner = _login()
    tag = f"cal{random.randint(10000, 99999)}"
    now = datetime.now(timezone.utc).isoformat()
    bk = {"id": f"bk_{tag}", "code": f"TST-{tag}", "vehicle_id": f"veh_{tag}", "customer_id": f"cus_{tag}",
          "status": "confirmed", "customer_name": "Uji", "vehicle_name": "Uji",
          # 28 Jan 2032 08.00 WIB – 3 Feb 2032 18.00 WIB
          "start_datetime": "2032-01-28T01:00:00+00:00", "end_datetime": "2032-02-03T11:00:00+00:00",
          "created_at": now}
    db.bookings.insert_one(dict(bk))
    try:
        ids = lambda m: {b["id"] for b in requests.get(f"{API}/bookings/calendar", headers=owner,  # noqa: E731
                                                     params={"month": m}, timeout=20).json()}
        assert bk["id"] in ids("2032-01") and bk["id"] in ids("2032-02")
        assert bk["id"] not in ids("2032-03")
        # selesai tepat 00.00 WIB 1 Mar tidak muncul di Maret
        db.bookings.update_one({"id": bk["id"]}, {"$set": {"end_datetime": "2032-02-29T17:00:00+00:00"}})
        assert bk["id"] not in ids("2032-03")
        r = requests.get(f"{API}/bookings/calendar/export", headers=owner, timeout=60,
                         params={"month": "2032-02", "format": "excel"})
        assert r.status_code == 200 and r.content[:2] == b"PK"
    finally:
        db.bookings.delete_one({"id": bk["id"]})
