"""Regresi perbaikan audit data 2026-12-16 — domain OPERASIONAL (register L, docs/audit/perbaikan/operasional.md).

Ekspektasi terbalik: dulu rusak → kini benar. Butuh backend hidup + seed demo (konvensi sama dgn
test_audit_fixes_r6b.py). Semua data uji ber-id acak dan dibersihkan di `finally`.
"""
import asyncio
import os
import random
import sys
import threading
import time
from datetime import datetime, timezone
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
    return f"ops{random.randint(100000, 999999)}"


def _year():
    return random.randint(2070, 2098)


def _veh(db, tag, i=0, **kw):
    vid = f"veh_{tag}_{i}"
    # Kode/nama berawalan "zz" → urut PALING AKHIR di daftar API (tes lain yang memakai elemen pertama
    # daftar tidak mengambil data sementara modul ini).
    db.vehicles.insert_one({"id": vid, "code": f"zz-{tag}-{i}", "name": f"zz Uji Ops {tag}-{i}",
                            "plate_number": f"UJ {tag} {i}", "type": "hiace_premio", "status": "available",
                            "odometer": 1000.0, **kw})
    return vid


def _drv(db, tag, i=0):
    did = f"drv_{tag}_{i}"
    db.drivers.insert_one({"id": did, "name": f"zz Sopir Uji {tag}-{i}", "status": "offline"})
    return did


def _cust(db, tag):
    cid = f"cus_{tag}"
    db.customers.insert_one({"id": cid, "name": f"zz Pelanggan Uji {tag}", "phone": "", "email": ""})
    return cid


def _bk(tag, suffix="", **kw):
    return {"id": f"bk_{tag}{suffix}", "code": f"TST-{tag}{suffix}".upper(), "status": "confirmed",
            "customer_name": "Uji Ops", "start_datetime": "2080-06-01T01:00:00+00:00",
            "end_datetime": "2080-06-02T01:00:00+00:00", "total_amount": 1000000, "paid_amount": 0,
            "payment_status": "belum_bayar", **kw}


def _cleanup(db, tag):
    rx = {"$regex": tag}
    for coll in ("bookings", "trips", "vehicles", "drivers", "customers", "quotations", "leads",
                 "booking_groups", "maintenance_records", "transfer_routes"):
        db[coll].delete_many({"id": rx})
    db.bookings.delete_many({"vehicle_id": rx})
    db.bookings.delete_many({"customer_id": rx})
    db.trips.delete_many({"booking_id": rx})
    db.lead_activities.delete_many({"lead_id": rx})
    db.events.delete_many({"ref_id": rx})
    db.notification_tasks.delete_many({"booking_id": rx})
    db.booking_locks.delete_many({"_id": rx})


# --------------------------------------------------------------------------- L-46 mutex

def test_lock_lease_keeps_live_holder_and_verify_detects_loss(monkeypatch):
    """L-46/R1-16: kunci > masa basi dulu diambil alih walau pemegang masih bekerja → dua proses di bagian
    kritis. Kini sewa diperpanjang (detak) dan `verify()` menolak tulis bila kunci hilang."""
    from fastapi import HTTPException

    import services.availability as av
    monkeypatch.setattr(av, "_LOCK_STALE_SECONDS", 1)
    monkeypatch.setattr(av, "_LOCK_HEARTBEAT", 0.2, raising=False)
    monkeypatch.setattr(av, "_LOCK_ACQUIRE_TIMEOUT", 2.5)

    async def scenario(db):
        key = f"uji-lease:{_tag()}"
        out = {}
        async with av.named_lock(db, key) as handle:
            try:
                held = await av._acquire_lock(db, key, "sibuk")  # pemegang hidup > masa basi
                out["second"] = "acquired"
                await av._release_lock(db, held)
            except HTTPException as exc:
                out["second"] = exc.status_code
            await handle.verify()
            await db.booking_locks.update_one({"_id": key}, {"$set": {"owner": "proses-lain"}})
            try:
                await handle.verify()
                out["verify"] = "ok"
            except HTTPException as exc:
                out["verify"] = exc.status_code
            await db.booking_locks.delete_one({"_id": key})
        return out
    assert _run(scenario) == {"second": 409, "verify": 409}


# --------------------------------------------------------------------------- L-37 penawaran

def _quotation(db, tag, owner, **extra):
    r = requests.post(f"{API}/quotations", headers=owner, timeout=20, json={
        "customer_id": extra.pop("customer_id", None), "customer_name": f"Uji Ops {tag}",
        "items": [{"label": "Sewa", "amount": 3000001}], "valid_days": 7, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def test_quotation_valid_until_enforced_and_revivable():
    """L-37/E-22: `expired` dulu tak pernah ditulis — penawaran basi tetap bisa diterima & dikonversi."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    quo = _quotation(db, tag, owner)
    try:
        db.quotations.update_one({"id": quo["id"]}, {"$set": {"valid_until": "2020-01-01T00:00:00+00:00"}})
        r = requests.get(f"{API}/quotations/{quo['id']}", headers=owner, timeout=20)
        assert r.json()["status"] == "expired"
        r = requests.post(f"{API}/quotations/{quo['id']}/accept", headers=owner, timeout=20)
        assert r.status_code == 400 and "masa berlaku" in r.json()["detail"]
        # Perpanjang (tanggal saja = akhir hari WIB) → hidup lagi lalu bisa diterima.
        r = requests.patch(f"{API}/quotations/{quo['id']}", headers=owner, timeout=20,
                           json={"valid_until": f"{_year()}-01-31"})
        assert r.status_code == 200 and r.json()["status"] == "draft"
        assert r.json()["valid_until"].endswith("16:59:59+00:00")  # 23.59.59 WIB
        assert requests.post(f"{API}/quotations/{quo['id']}/accept", headers=owner, timeout=20).status_code == 200
        bad = requests.patch(f"{API}/quotations/{quo['id']}", headers=owner, timeout=20, json={"trip_date": "31/12/2026"})
        assert bad.status_code == 400  # status accepted → tak bisa diubah, dan format salah tetap ditolak
    finally:
        db.quotations.delete_one({"id": quo["id"]})


def test_quotation_convert_requires_pickup_and_claims_with_cas():
    """L-37: booking hasil konversi dulu ber-`origin` kosong (quo.origin tak pernah ditulis); konversi kedua
    yang lolos di sela cek-lalu-tulis kini ditolak klaim CAS `accepted → converting`."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    vid = _veh(db, tag)
    cid = _cust(db, tag)
    pickup = db.pickup_points.find_one({"deleted": {"$ne": True}, "active": {"$ne": False}}, {"_id": 0, "name": 1})
    if not pickup:
        _cleanup(db, tag)
        pytest.skip("seed tanpa titik jemput")
    quo = _quotation(db, tag, owner, customer_id=cid)
    y = _year()
    body = {"vehicle_id": vid, "start_datetime": f"{y}-03-10T08:00:00+07:00", "end_datetime": f"{y}-03-11T08:00:00+07:00"}
    try:
        assert requests.post(f"{API}/quotations/{quo['id']}/accept", headers=owner, timeout=20).status_code == 200
        r = requests.post(f"{API}/quotations/{quo['id']}/convert", headers=owner, timeout=20, json=body)
        assert r.status_code == 400 and "titik jemput" in r.json()["detail"].lower()
        # Klaim konversi lain masih berjalan (segar) → ditolak, tidak membuat booking kedua.
        db.quotations.update_one({"id": quo["id"]}, {"$set": {"status": "converting",
                                                              "converting_at": datetime.now(timezone.utc).isoformat()}})
        r = requests.post(f"{API}/quotations/{quo['id']}/convert", headers=owner, timeout=20,
                          json={**body, "origin": pickup["name"]})
        assert r.status_code == 409, r.text
        db.quotations.update_one({"id": quo["id"]}, {"$set": {"status": "accepted"}})
        r = requests.post(f"{API}/quotations/{quo['id']}/convert", headers=owner, timeout=20,
                          json={**body, "origin": pickup["name"]})
        assert r.status_code == 200, r.text
        bk = r.json()["booking"]
        assert bk["origin"] == pickup["name"]
        assert bk["start_datetime"] == f"{y}-03-10T01:00:00+00:00"
        assert isinstance(bk["total_amount"], int) and bk["total_amount"] == 3000001
        q = db.quotations.find_one({"id": quo["id"]})
        assert q["status"] == "converted" and q["booking_id"] == bk["id"] and "converting_at" not in q
    finally:
        db.quotations.delete_one({"id": quo["id"]})
        _cleanup(db, tag)


# --------------------------------------------------------------------------- L-66 + L-67

def test_group_quotation_converts_to_multi_unit_and_follows_cancellation():
    """L-66/E-53: penawaran rombongan dulu jadi SATU booking SATU armada bernilai seluruh penawaran.
    L-67/R2-12: lead `won` & penawaran `converted` dulu tetap walau booking hasil konversi dibatalkan."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    v1, v2 = _veh(db, tag, 1), _veh(db, tag, 2)
    cid = _cust(db, tag)
    pickup = db.pickup_points.find_one({"deleted": {"$ne": True}, "active": {"$ne": False}}, {"_id": 0, "name": 1})
    lead_id = f"led_{tag}"
    db.leads.insert_one({"id": lead_id, "customer_name": f"Uji {tag}", "stage": "quoted", "phone": ""})
    quo = _quotation(db, tag, owner, customer_id=cid, lead_id=lead_id, units=2,
                     origin=(pickup or {}).get("name", ""))
    y = _year()
    body = {"start_datetime": f"{y}-05-01T07:00:00+07:00", "end_datetime": f"{y}-05-03T07:00:00+07:00"}
    try:
        assert requests.post(f"{API}/quotations/{quo['id']}/accept", headers=owner, timeout=20).status_code == 200
        r = requests.post(f"{API}/quotations/{quo['id']}/convert", headers=owner, timeout=20,
                          json={**body, "vehicle_id": v1})
        assert r.status_code == 400 and "2 unit" in r.json()["detail"]
        r = requests.post(f"{API}/quotations/{quo['id']}/convert", headers=owner, timeout=30,
                          json={**body, "vehicle_ids": [v1, v2]})
        assert r.status_code == 200, r.text
        out = r.json()
        kids = out["bookings"]
        assert out["group"] and len(kids) == 2
        assert sorted(k["vehicle_id"] for k in kids) == sorted([v1, v2])
        assert sum(k["total_amount"] for k in kids) == 3000001  # dibagi rata, sisa rupiah tak hilang
        q = db.quotations.find_one({"id": quo["id"]})
        assert q["status"] == "converted" and q["booking_group_id"] == out["group"]["id"]
        assert db.leads.find_one({"id": lead_id})["stage"] == "won"
        r = requests.post(f"{API}/booking-groups/{out['group']['id']}/cancel", headers=owner, timeout=30,
                          json={"reason": "uji batal"})
        assert r.status_code == 200, r.text
        assert db.quotations.find_one({"id": quo["id"]})["status"] == "booking_cancelled"
        lead = db.leads.find_one({"id": lead_id})
        assert lead["stage"] == "lost" and "dibatalkan" in lead["lost_reason"]
        kid = db.bookings.find_one({"id": kids[0]["id"]})
        assert kid["cancel_kind"] == "group" and kid["cancelled_by_name"]  # L-68
    finally:
        for g in db.booking_groups.find({"quotation_id": quo["id"]}, {"_id": 0, "id": 1}):
            db.bookings.delete_many({"group_id": g["id"]})
            db.booking_groups.delete_one({"id": g["id"]})
        db.quotations.delete_one({"id": quo["id"]})
        _cleanup(db, tag)


# --------------------------------------------------------------------------- L-41 lifecycle armada

def test_vehicle_not_stuck_on_trip_and_master_status_does_not_override_operations():
    """L-41/E-31: trip standby minggu depan dulu menahan unit 'on_trip' setelah trip lain selesai;
    form master 'available' menimpa 'on_trip'; unit dijual walau masih punya pesanan aktif."""
    from services.trips import release_vehicle
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    vid = _veh(db, tag, status="on_trip")
    db.trips.insert_one({"id": f"trp_{tag}a", "booking_id": f"bk_{tag}a", "vehicle_id": vid, "status": "completed"})
    db.trips.insert_one({"id": f"trp_{tag}b", "booking_id": f"bk_{tag}b", "vehicle_id": vid, "status": "standby"})
    try:
        _run(lambda d: release_vehicle(d, vid, exclude_trip_id=f"trp_{tag}a"))
        assert db.vehicles.find_one({"id": vid})["status"] == "available"
        db.vehicles.update_one({"id": vid}, {"$set": {"status": "on_trip"}})
        r = requests.patch(f"{API}/vehicles/{vid}", headers=owner, timeout=20,
                           json={"name": f"Uji Ops {tag} baru", "status": "available"})
        assert r.status_code == 200 and r.json()["status"] == "on_trip"
        db.bookings.insert_one(_bk(tag, "c", vehicle_id=vid, vehicle_name="lama"))
        r = requests.patch(f"{API}/vehicles/{vid}", headers=owner, timeout=20, json={"status": "sold"})
        assert r.status_code == 400 and "pesanan aktif" in r.json()["detail"]
        # L-63: nama baru ikut ke pesanan AKTIF
        assert db.bookings.find_one({"id": f"bk_{tag}c"})["vehicle_name"] == "lama"
        requests.patch(f"{API}/vehicles/{vid}", headers=owner, timeout=20, json={"name": f"Uji Ops {tag} v3"})
        assert db.bookings.find_one({"id": f"bk_{tag}c"})["vehicle_name"] == f"Uji Ops {tag} v3"
    finally:
        _cleanup(db, tag)


def test_maintenance_finish_restores_on_trip_and_records_service_odometer():
    """L-41: selesai perawatan dulu selalu 'available' walau trip unit sedang berjalan.
    L-44/B-21: `last_service_odometer` tak diperbarui → preventif langsung 'overdue' setelah servis."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    vid = _veh(db, tag, status="maintenance", odometer=50000.0, service_interval_km=10000.0,
               last_service_odometer=33000.0)
    db.trips.insert_one({"id": f"trp_{tag}", "booking_id": f"bk_{tag}", "vehicle_id": vid, "status": "on_trip"})
    mid = f"mnt_{tag}"
    db.maintenance_records.insert_one({"id": mid, "vehicle_id": vid, "type": "servis", "title": "Servis",
                                       "status": "in_progress", "odometer": 0})
    try:
        r = requests.post(f"{API}/maintenance/{mid}/complete", headers=owner, timeout=20,
                          json={"odometer": 50200, "completed_at": "2026-12-16"})
        assert r.status_code == 200, r.text
        v = db.vehicles.find_one({"id": vid})
        assert v["status"] == "on_trip"
        assert v["last_service_odometer"] == 50200.0
        from services.preventive import vehicle_preventive
        assert vehicle_preventive(v)["km"]["remaining_km"] == 10000
    finally:
        _cleanup(db, tag)


# --------------------------------------------------------------------------- L-42 booking ≠ trip

def test_driver_assignment_on_booking_and_trip_stays_single():
    """L-42/E-32: ganti sopir di booking selesai & 'kosongkan sopir' dulu tak menyentuh trip; jadwal ulang
    booking berjalan menggeser jam mulai/armada sementara trip tetap lama."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    vid = _veh(db, tag)
    d1, d2 = _drv(db, tag, 1), _drv(db, tag, 2)
    y = _year()
    s, e = f"{y}-07-01T01:00:00+00:00", f"{y}-07-02T01:00:00+00:00"
    db.bookings.insert_one(_bk(tag, "done", status="completed", vehicle_id=vid, driver_id=d1, start_datetime=s, end_datetime=e))
    db.bookings.insert_one(_bk(tag, "act", vehicle_id=vid, driver_id=d1, start_datetime=s, end_datetime=e))
    db.trips.insert_one({"id": f"trp_{tag}", "booking_id": f"bk_{tag}act", "vehicle_id": vid, "driver_id": d1,
                         "status": "standby"})
    try:
        r = requests.patch(f"{API}/bookings/bk_{tag}done", headers=owner, timeout=20, json={"driver_id": d2})
        assert r.status_code == 400
        r = requests.patch(f"{API}/bookings/bk_{tag}done", headers=owner, timeout=20, json={"notes": "catatan"})
        assert r.status_code == 200  # field lain tetap bisa diedit
        r = requests.patch(f"{API}/bookings/bk_{tag}act", headers=owner, timeout=20, json={"driver_id": ""})
        assert r.status_code == 200 and r.json()["driver_id"] is None
        assert db.trips.find_one({"id": f"trp_{tag}"})["driver_id"] is None
        db.trips.update_one({"id": f"trp_{tag}"}, {"$set": {"status": "to_pickup", "driver_id": d1}})
        db.bookings.update_one({"id": f"bk_{tag}act"}, {"$set": {"driver_id": d1, "status": "ongoing"}})
        r = requests.patch(f"{API}/bookings/bk_{tag}act", headers=owner, timeout=20, json={"driver_id": ""})
        assert r.status_code == 400
        r = requests.post(f"{API}/bookings/bk_{tag}act/reschedule", headers=owner, timeout=20, json={
            "start_datetime": f"{y}-07-01T03:00:00+00:00", "end_datetime": e, "reprice": False})
        assert r.status_code == 400 and "berlangsung" in r.json()["detail"]
        r = requests.post(f"{API}/bookings/bk_{tag}act/reschedule", headers=owner, timeout=20, json={
            "start_datetime": s, "end_datetime": f"{y}-07-03T01:00:00+00:00", "reprice": False})
        assert r.status_code == 200, r.text
    finally:
        _cleanup(db, tag)


# --------------------------------------------------------------------------- L-43 trip ganda

def test_only_one_active_trip_per_booking():
    """L-43/E-55: dua trip aktif untuk satu booking dulu mungkin (assign paralel beda armada / check-in)."""
    from pymongo.errors import DuplicateKeyError
    db = _db()
    if "booking_id_active_trip_unique" not in db.trips.index_information():
        pytest.skip("indeks belum dibuat (backend belum restart)")
    tag = _tag()
    db.trips.insert_one({"id": f"trp_{tag}1", "booking_id": f"bk_{tag}", "status": "standby"})
    try:
        with pytest.raises(DuplicateKeyError):
            db.trips.insert_one({"id": f"trp_{tag}2", "booking_id": f"bk_{tag}", "status": "to_pickup"})
        db.trips.insert_one({"id": f"trp_{tag}3", "booking_id": f"bk_{tag}", "status": "cancelled"})
    finally:
        _cleanup(db, tag)


# --------------------------------------------------------------------------- L-45 balapan lintas agregat

def _hold_booking_lock(db, booking_id, then, delay=1.0):
    """Pegang kunci `booking:<id>` (seolah proses lain di bagian kritis), jalankan `then`, lalu lepas."""
    db.booking_locks.insert_one({"_id": f"booking:{booking_id}", "acquired_at": datetime.now(timezone.utc),
                                 "owner": "proses-lain"})

    def release():
        time.sleep(delay)
        then()
        db.booking_locks.delete_one({"_id": f"booking:{booking_id}", "owner": "proses-lain"})
    t = threading.Thread(target=release)
    t.start()
    return t


def test_cancel_waits_for_trip_start_and_rereads_booking():
    """L-45/R2-14: batal membaca status SEBELUM tulis tanpa penjaga → trip yang mulai bersamaan berakhir dgn
    booking batal (armada 'on_trip' tanpa trip). Kini batal diserialkan per booking & membaca ulang."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    vid = _veh(db, tag)
    db.bookings.insert_one(_bk(tag, vehicle_id=vid))
    try:
        t = _hold_booking_lock(db, f"bk_{tag}", lambda: db.bookings.update_one(
            {"id": f"bk_{tag}"}, {"$set": {"status": "ongoing"}}))
        r = requests.post(f"{API}/bookings/bk_{tag}/cancel", headers=owner, timeout=30, json={"reason": "uji"})
        t.join()
        assert r.status_code == 400, r.text
        assert db.bookings.find_one({"id": f"bk_{tag}"})["status"] == "ongoing"
    finally:
        _cleanup(db, tag)


def test_dispatch_assign_rechecks_booking_status_inside_lock():
    """L-45/R2-14(b): assign mengecek status booking sebelum kunci → batal bersamaan meninggalkan trip standby
    untuk booking batal."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    vid, did = _veh(db, tag), _drv(db, tag)
    db.bookings.insert_one(_bk(tag, vehicle_id=vid))
    try:
        t = _hold_booking_lock(db, f"bk_{tag}", lambda: db.bookings.update_one(
            {"id": f"bk_{tag}"}, {"$set": {"status": "cancelled"}}))
        r = requests.post(f"{API}/dispatch/bk_{tag}/assign", headers=owner, timeout=30,
                          json={"driver_id": did, "vehicle_id": vid})
        t.join()
        assert r.status_code == 400, r.text
        assert not db.trips.find_one({"booking_id": f"bk_{tag}"})
    finally:
        _cleanup(db, tag)


# --------------------------------------------------------------------------- L-39 sopir dobel

def test_parallel_approvals_same_driver_only_one_wins():
    """L-39/E-24: approve memegang kunci armada saja → dua permintaan (armada beda, sopir sama) lolos."""
    from concurrent.futures import ThreadPoolExecutor
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    did = _drv(db, tag)
    vids = [_veh(db, tag, i) for i in range(3)]
    y = _year()
    for i in range(3):
        db.bookings.insert_one(_bk(tag, f"p{i}", status="pending", vehicle_id=None, total_amount=0,
                                   start_datetime=f"{y}-08-01T01:00:00+00:00", end_datetime=f"{y}-08-02T01:00:00+00:00"))
    try:
        mk = lambda i: requests.post(f"{API}/bookings/bk_{tag}p{i}/approve", headers=owner, timeout=30,  # noqa: E731
                                     json={"vehicle_id": vids[i], "driver_id": did, "base_price": 1000000})
        with ThreadPoolExecutor(3) as ex:
            res = list(ex.map(mk, range(3)))
        assert [r.status_code for r in res].count(200) == 1, [(r.status_code, r.text[:80]) for r in res]
        ok = next(r for r in res if r.status_code == 200).json()
        assert ok["approved_by"] and ok["approved_by"].startswith("usr") and ok["approved_by_name"]  # L-68
    finally:
        _cleanup(db, tag)


def test_reservation_guardrail_requires_driver_lock():
    """L-39: guardrail INV-RACE-01 dulu hijau palsu (kunci armada dianggap cukup untuk cek sopir)."""
    sys.path.insert(0, str(ROOT / "scripts" / "guardrails"))
    import verify_reservation_locks as g
    assert g.main() == 0


# --------------------------------------------------------------------------- L-48 hari WIB

def test_attention_panel_uses_wib_day():
    """L-48/E-27: berangkat 1 Des 05.00 WIB (= 30 Nov UTC) dulu hilang dari panel Perlu Perhatian Desember."""
    from services.attention import departure_attention
    db = _db()
    tag = _tag()
    y = _year()
    db.bookings.insert_one(_bk(tag, vehicle_id=f"veh_{tag}", start_datetime=f"{y}-11-30T22:00:00+00:00",
                               end_datetime=f"{y}-12-01T10:00:00+00:00"))
    try:
        dec = _run(lambda d: departure_attention(d, month=f"{y}-12"))
        nov = _run(lambda d: departure_attention(d, month=f"{y}-11"))
        assert f"bk_{tag}" in [i["booking_id"] for i in dec["items"]]
        assert f"bk_{tag}" not in [i["booking_id"] for i in nov["items"]]
    finally:
        _cleanup(db, tag)


# --------------------------------------------------------------------------- L-49 / L-50 waktu

def test_business_dates_must_be_iso():
    """L-49/E-45: tanggal bisnis dulu diterima teks bebas ('31/12/2026') → biaya/jadwal hilang dari laporan."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    vid = _veh(db, tag)
    try:
        r = requests.post(f"{API}/maintenance", headers=owner, timeout=20, json={
            "vehicle_id": vid, "type": "servis", "title": "Uji", "scheduled_date": "31/12/2026"})
        assert r.status_code == 400
        r = requests.patch(f"{API}/vehicles/{vid}", headers=owner, timeout=20, json={"next_service_date": "besok"})
        assert r.status_code == 400
        r = requests.post(f"{API}/leads", headers=owner, timeout=20, json={
            "customer_name": f"Uji {tag}", "trip_date": "12/31/2026"})
        assert r.status_code == 400
        r = requests.patch(f"{API}/vehicles/{vid}", headers=owner, timeout=20, json={"next_service_date": "2027-01-15"})
        assert r.status_code == 200
    finally:
        _cleanup(db, tag)


def test_naive_input_time_is_wib():
    """L-50/E-66: '08:00' tanpa zona dulu = 08.00 UTC (15.00 WIB)."""
    from services.geo import is_business_date, parse_input_dt
    assert parse_input_dt("2027-01-10T08:00").isoformat() == "2027-01-10T01:00:00+00:00"
    assert parse_input_dt("2027-01-10").isoformat() == "2027-01-09T17:00:00+00:00"
    assert parse_input_dt("2027-01-10T08:00:00+00:00").isoformat() == "2027-01-10T08:00:00+00:00"
    assert parse_input_dt("31/12/2026") is None
    assert not is_business_date("31/12/2026") and is_business_date("2026-12-31")
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    vid, cid = _veh(db, tag), _cust(db, tag)
    y = _year()
    try:
        r = requests.post(f"{API}/bookings", headers=owner, timeout=20, json={
            "customer_id": cid, "vehicle_id": vid, "base_price": 1000000,
            "start_datetime": f"{y}-03-10T08:00", "end_datetime": f"{y}-03-10T18:00"})
        assert r.status_code == 200, r.text
        assert r.json()["start_datetime"] == f"{y}-03-10T01:00:00+00:00"
    finally:
        _cleanup(db, tag)


# --------------------------------------------------------------------------- L-63 denormalisasi

def test_destination_change_refreshes_active_trip_coordinates():
    """L-63/R2-11: ganti tujuan booking dulu tak menyentuh trip → geofence 'tiba' memakai koordinat lama."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    dests = [d["name"] for d in db.destinations.find({"deleted": {"$ne": True}, "ops_active": {"$ne": False}},
                                                    {"_id": 0, "name": 1}).limit(2)]
    if len(dests) < 2:
        pytest.skip("seed destinasi kurang")
    db.bookings.insert_one(_bk(tag, vehicle_id=f"veh_{tag}", destination=dests[0]))
    db.trips.insert_one({"id": f"trp_{tag}", "booking_id": f"bk_{tag}", "status": "standby",
                         "dest_name": dests[0], "dest_lat": -1.0, "dest_lng": 100.0})
    q = " ".join(dests[1].strip().lower().split())
    had_cache = db.geocode_cache.find_one({"q": q})
    if not had_cache:
        db.geocode_cache.insert_one({"q": q, "result": {"lat": -7.5, "lng": 110.5, "display_name": dests[1]}})
    expect = (had_cache or {}).get("result") or {"lat": -7.5}
    try:
        r = requests.patch(f"{API}/bookings/bk_{tag}", headers=owner, timeout=30, json={"destination": dests[1]})
        assert r.status_code == 200, r.text
        t = db.trips.find_one({"id": f"trp_{tag}"})
        assert t["dest_name"] == dests[1] and t["dest_lat"] == expect.get("lat")
    finally:
        if not had_cache:
            db.geocode_cache.delete_one({"q": q})
        _cleanup(db, tag)


# --------------------------------------------------------------------------- L-68 pembatalan seragam

def test_cancellation_fields_are_uniform_across_paths():
    """L-68/E-54: tolak `cancellation_reason`+id, pelanggan `cancel_reason`+'pelanggan', penyapu tanpa
    `cancelled_at`/alasan. Kini semua jalur: cancelled_at, cancelled_by(+nama), cancellation_reason, cancel_kind."""
    from services.booking_public import cancel_public
    from services.notifications import scan
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    keys = ("cancelled_at", "cancelled_by", "cancelled_by_name", "cancellation_reason", "cancel_kind")
    db.bookings.insert_one(_bk(tag, "rej", status="pending", vehicle_id=None))
    db.bookings.insert_one(_bk(tag, "cus", status="hold", vehicle_id=None))
    db.bookings.insert_one(_bk(tag, "exp", status="hold", vehicle_id=None, hold_expires_at="2026-01-01T00:00:00+00:00"))
    try:
        assert requests.post(f"{API}/bookings/bk_{tag}rej/reject", headers=owner, timeout=20,
                             json={"reason": "penuh"}).status_code == 200
        _run(lambda d: cancel_public(d, db.bookings.find_one({"id": f"bk_{tag}cus"}, {"_id": 0}), "ganti rencana"))
        _run(scan)
        kinds = {}
        for s in ("rej", "cus", "exp"):
            b = db.bookings.find_one({"id": f"bk_{tag}{s}"})
            assert b["status"] == "cancelled" and all(b.get(k) for k in keys), (s, {k: b.get(k) for k in keys})
            kinds[s] = (b["cancel_kind"], b["cancelled_by"])
        assert kinds["cus"] == ("customer", "pelanggan") and kinds["exp"] == ("hold_expired", "system")
        assert kinds["rej"][0] == "rejected" and kinds["rej"][1].startswith("usr")
        assert "cancel_reason" not in db.bookings.find_one({"id": f"bk_{tag}cus"})
    finally:
        _cleanup(db, tag)


# --------------------------------------------------------------------------- L-69 validasi

def test_lead_validation_lengths_agent_role_and_phone_key():
    """L-69/E-58: nama lead tanpa batas panjang; `assigned_to` boleh akun sopir; ubah telepon tanpa
    `phone_normalized`; PATCH perawatan menerima bengkel hantu."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    driver_user = db.users.find_one({"role": "driver"}, {"_id": 0, "id": 1})
    r = requests.post(f"{API}/leads", headers=owner, timeout=20, json={"customer_name": "x" * 500})
    assert r.status_code == 422
    r = requests.post(f"{API}/leads", headers=owner, timeout=20, json={"customer_name": f"Uji {tag}"})
    assert r.status_code == 200, r.text
    lid = r.json()["id"]
    vid = _veh(db, tag)
    mid = f"mnt_{tag}"
    db.maintenance_records.insert_one({"id": mid, "vehicle_id": vid, "type": "servis", "status": "scheduled"})
    try:
        if driver_user:
            r = requests.post(f"{API}/leads/{lid}/assign", headers=owner, timeout=20,
                              json={"assigned_to": driver_user["id"]})
            assert r.status_code == 400
        r = requests.patch(f"{API}/leads/{lid}", headers=owner, timeout=20, json={"phone": "0812-3456-7890"})
        assert r.status_code == 200 and r.json()["phone_normalized"].endswith("81234567890")
        r = requests.patch(f"{API}/maintenance/{mid}", headers=owner, timeout=20, json={"workshop_id": "wsh_hantu"})
        assert r.status_code == 400
    finally:
        db.leads.delete_one({"id": lid})
        db.lead_activities.delete_many({"lead_id": lid})
        _cleanup(db, tag)


# --------------------------------------------------------------------------- L-71 rute tanpa kode

def test_second_transfer_route_without_code_is_not_500():
    """L-71/B-20: kode kosong disimpan "" + indeks unik-sparse → rute kedua tanpa kode HTTP 500."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    made = []
    try:
        for i in range(2):
            r = requests.post(f"{API}/transfer-routes", headers=owner, timeout=20, json={
                "name": f"Uji {tag} {i}", "from_label": "Asal", "to_label": "Tujuan", "code": "",
                "rates": {"hiace_premio": 1000000}})
            assert r.status_code == 200, r.text
            made.append(r.json()["id"])
            assert r.json()["code"] == ""
        assert not db.transfer_routes.find_one({"id": made[0], "code": ""})
    finally:
        db.transfer_routes.delete_many({"id": {"$in": made}})
