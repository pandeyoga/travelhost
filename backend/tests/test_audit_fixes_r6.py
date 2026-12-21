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
    # E-04: bukti pencairan fee sopir & gambar dokumen (TTD/stempel) juga tak boleh dikelola dari pustaka.
    ids = {"med_r6priv_pp": "payment_proof", "med_r6priv_wd": "withdrawal", "med_r6priv_doc": "documents"}
    db.media_assets.insert_many([{"id": mid, "source": src, "kind": "image", "deleted": False,
                                  "original_filename": "x.png", "created_at": "2026-12-16T00:00:00+00:00"}
                                 for mid, src in ids.items()])
    try:
        mkt = _login("marketing@demo.local")
        lst = requests.get(f"{API}/media", headers=mkt, params={"limit": 200}, timeout=20).json()
        assert not {a["id"] for a in lst["assets"]} & set(ids)
        for mid in ids:
            assert requests.get(f"{API}/media/{mid}", headers=mkt, timeout=20).status_code in (400, 404)
            assert requests.delete(f"{API}/media/{mid}", headers=mkt, timeout=20).status_code in (400, 404)
            assert db.media_assets.find_one({"id": mid})["deleted"] is False
    finally:
        db.media_assets.delete_many({"id": {"$in": list(ids)}})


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


def test_partially_paid_hold_is_not_auto_cancelled_or_self_cancelled():
    """E-05 (K-01): hold kedaluwarsa & batal-mandiri pelanggan dgn DP sebagian SUDAH masuk dulu
    dibatalkan tanpa refund/denda/void invoice. Kini hold dipertahankan + notifikasi ops."""
    import asyncio
    import random
    db = _db()
    tag = f"r6h{random.randint(10000, 99999)}"
    bk = {"id": f"bk_{tag}", "code": f"TST-{tag}", "status": "hold", "customer_name": "Uji R6",
          "start_datetime": "2032-05-01T01:00:00+00:00", "end_datetime": "2032-05-02T01:00:00+00:00",
          "total_amount": 1000000, "dp_amount": 300000, "paid_amount": 100000, "payment_status": "dp",
          "hold_expires_at": "2026-01-01T00:00:00+00:00", "public_token": f"tok{tag}", "source": "web_booking"}
    db.bookings.insert_one(dict(bk))
    try:
        from motor.motor_asyncio import AsyncIOMotorClient
        from services.notifications import scan

        async def run():
            client = AsyncIOMotorClient(ENV["MONGO_URL"])
            try:
                await scan(client[ENV.get("DB_NAME", "test_database")])
            finally:
                client.close()
        asyncio.run(run())
        assert db.bookings.find_one({"id": bk["id"]})["status"] == "hold"
        assert db.notification_tasks.find_one({"dedupe_key": f"hold-partial-dp:{bk['id']}"})
        from services.booking_public import BookingPublicError, cancel_public

        async def cancel():
            client = AsyncIOMotorClient(ENV["MONGO_URL"])
            try:
                await cancel_public(client[ENV.get("DB_NAME", "test_database")], dict(bk), "uji")
            finally:
                client.close()
        with pytest.raises(BookingPublicError):
            asyncio.run(cancel())
        assert db.bookings.find_one({"id": bk["id"]})["status"] == "hold"
    finally:
        db.bookings.delete_one({"id": bk["id"]})
        db.notification_tasks.delete_many({"booking_id": bk["id"]})
        db.events.delete_many({"ref_id": bk["id"]})


def test_invoice_sync_never_revives_cancelled_or_demotes_paid():
    """E-09: 'Selaraskan' dulu menurunkan invoice DP lunas (paid→sent) milik booking batal yang sudah
    direfund — invoice itu lalu bisa terkirim WA sebagai tagihan."""
    import random
    db = _db()
    tag = f"r6s{random.randint(10000, 99999)}"
    bid = f"bk_{tag}"
    db.bookings.insert_one({"id": bid, "code": f"TST-{tag}", "status": "cancelled", "total_amount": 1000000,
                            "paid_amount": 0, "start_datetime": "2032-06-01T01:00:00+00:00"})
    db.payments.insert_many([{"id": f"pay_{tag}a", "booking_id": bid, "amount": 300000, "type": "dp",
                              "paid_at": "2026-12-01T01:00:00+00:00"},
                             {"id": f"pay_{tag}b", "booking_id": bid, "amount": -300000, "type": "refund",
                              "paid_at": "2026-12-02T01:00:00+00:00"}])
    db.invoices.insert_one({"id": f"inv_{tag}", "booking_id": bid, "number": f"TST-{tag}", "kind": "dp",
                            "status": "paid", "amount": 300000, "paid_before": 0})
    try:
        r = requests.post(f"{API}/finance/reconciliation/sync", headers=_login("owner@demo.local"), timeout=30)
        assert r.status_code == 200, r.text
        assert db.invoices.find_one({"id": f"inv_{tag}"})["status"] == "paid"
    finally:
        db.bookings.delete_one({"id": bid})
        db.payments.delete_many({"booking_id": bid})
        db.invoices.delete_many({"booking_id": bid})


def test_one_day_maintenance_blocks_whole_wib_day():
    """E-18: tanggal-saja dulu dibaca 00.00 UTC (07.00 WIB) & setengah-terbuka → perawatan 1 hari,
    hari terakhir, dan subuh hari pertama tidak memblok booking."""
    import random
    db = _db()
    owner = _login("owner@demo.local")
    veh = requests.get(f"{API}/vehicles", headers=owner, timeout=20).json()[0]
    day = f"2033-0{random.randint(1, 9)}-1{random.randint(0, 8)}"
    r = requests.post(f"{API}/maintenance", headers=owner, timeout=20, json={
        "vehicle_id": veh["id"], "type": "service", "title": "Uji E-18", "status": "scheduled",
        "start_date": day, "end_date": day})
    assert r.status_code == 200, r.text
    mid = r.json()["id"]
    try:
        def avail(s_wib, e_wib):
            q = {"vehicle_id": veh["id"], "start": f"{day}T{s_wib}:00+07:00", "end": f"{day}T{e_wib}:00+07:00"}
            return requests.get(f"{API}/bookings/availability", headers=owner, params=q, timeout=20).json()["available"]
        assert avail("08:00", "17:00") is False      # siang hari perawatan
        assert avail("05:00", "06:30") is False      # subuh hari perawatan (dulu lolos)
        bad = requests.post(f"{API}/maintenance", headers=owner, timeout=20, json={
            "vehicle_id": veh["id"], "type": "service", "title": "Uji format", "status": "scheduled",
            "start_date": "20/12/2033", "end_date": "21/12/2033"})
        assert bad.status_code == 400
    finally:
        db.maintenance_records.delete_one({"id": mid})


def test_business_numbers_are_unique_in_database_and_skip_taken():
    """E-12/P1-1: nomor bisnis dulu hanya dijaga counter aplikasi; counter tertinggal → nomor kembar."""
    db = _db()
    for coll, key in (("counters", "id_1"), ("bookings", "code_1"), ("invoices", "number_1"),
                      ("payments", "receipt_no_1"), ("quotations", "number_1")):
        info = db[coll].index_information()
        assert key in info and info[key].get("unique"), (coll, key)
    import asyncio
    from motor.motor_asyncio import AsyncIOMotorClient
    from services.counters import next_booking_code

    seq = (db.counters.find_one({"id": "booking"}) or {}).get("seq", 0)
    taken = f"BK-{seq + 1:04d}"
    db.bookings.insert_one({"id": "bk_r6taken", "code": taken})
    try:
        async def gen():
            c = AsyncIOMotorClient(ENV["MONGO_URL"])
            try:
                return await next_booking_code(c[ENV.get("DB_NAME", "test_database")])
            finally:
                c.close()
        assert asyncio.run(gen()) != taken
    finally:
        db.bookings.delete_one({"id": "bk_r6taken"})


def test_remaining_cancellation_fee_can_be_paid():
    """E-08/B-12: denda yang kurang ditagihkan lewat invoice denda, tetapi pembayarannya dulu ditolak
    ('Booking dibatalkan — pembayaran ditolak')."""
    import random
    db = _db()
    owner = _login("owner@demo.local")
    vehs = requests.get(f"{API}/vehicles", headers=owner, timeout=20).json()
    cust = requests.get(f"{API}/customers", headers=owner, timeout=20).json()[0]
    day = random.randint(1, 27)
    bk = None
    for v in vehs:
        r = requests.post(f"{API}/bookings", headers=owner, timeout=20, json={
            "customer_id": cust["id"], "vehicle_id": v["id"], "base_price": 1000000,
            "start_datetime": f"2034-02-{day:02d}T01:00:00+00:00", "end_datetime": f"2034-02-{day:02d}T11:00:00+00:00"})
        if r.ok:
            bk = r.json()
            break
    assert bk, "tak ada armada kosong"
    try:
        assert requests.post(f"{API}/payments", headers=owner, timeout=20,
                             json={"booking_id": bk["id"], "amount": 100000, "type": "dp"}).status_code == 200
        r = requests.post(f"{API}/bookings/{bk['id']}/cancel", headers=owner, timeout=20,
                          json={"reason": "uji", "cancellation_fee": 300000, "refund_amount": 0})
        assert r.status_code == 200, r.text
        fee = db.invoices.find_one({"booking_id": bk["id"], "type": "cancellation_fee"})
        assert fee and fee["status"] == "partial"
        pay = lambda body: requests.post(f"{API}/payments", headers=owner, timeout=20,  # noqa: E731
                                         json={"booking_id": bk["id"], **body})
        assert pay({"amount": 50000, "type": "settlement"}).status_code == 400      # bukan denda
        assert pay({"amount": 250000, "type": "penalty"}).status_code == 400        # melebihi sisa
        assert pay({"amount": 200000, "type": "penalty"}).status_code == 200
        assert db.invoices.find_one({"id": fee["id"]})["status"] == "paid"
        assert pay({"amount": 1000, "type": "penalty"}).status_code == 400          # sudah lunas
    finally:
        db.bookings.delete_one({"id": bk["id"]})
        for c in ("payments", "invoices", "trips", "notification_tasks"):
            db[c].delete_many({"booking_id": bk["id"]})
        db.events.delete_many({"ref_id": bk["id"]})


def test_month_boundaries_follow_wib_calendar():
    """E-27/E-26: laporan & nomor dulu memotong string UTC — transaksi 1 Des 00.30 WIB (= 30 Nov 17.30
    UTC) masuk November."""
    from services.geo import business_month, month_range_wib, wib_month_expr
    assert business_month("2026-11-30T17:30:00+00:00") == "2026-12"
    assert business_month("2026-11-30T16:59:00+00:00") == "2026-11"
    assert business_month("2026-12-01") == "2026-12"
    r = month_range_wib("2026-12")
    assert r == {"$gte": "2026-11-30T17:00:00+00:00", "$lt": "2026-12-31T17:00:00+00:00"}
    db = _db()
    db.r6_month_probe.insert_many([{"v": "2026-11-30T17:30:00.123456+00:00"}, {"v": "2026-11-30T16:59:00+00:00"}])
    try:
        got = [x["m"] for x in db.r6_month_probe.aggregate([{"$project": {"_id": 0, "m": wib_month_expr("$v")}}])]
        assert got == ["2026-12", "2026-11"]
    finally:
        db.r6_month_probe.drop()
