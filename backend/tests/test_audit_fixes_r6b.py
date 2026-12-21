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
    return {"id": f"bk_{tag}", "code": f"TST-{tag}".upper(), "status": "hold", "customer_name": "Uji R6b",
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


# ======================= R4 — jalur tidak bahagia (uang & konkurensi) =======================

def test_completion_does_not_overwrite_paid_amount():
    """R4-03: selesai-trip memanggil recompute Σpayments → menimpa reservasi `$inc` pembayaran yang
    sedang berjalan (paid mundur → lebih bayar). Kini hanya payment_status yang diturunkan."""
    from services.finance import refresh_payment_status
    db = _db()
    tag = _tag()
    db.bookings.insert_one({"id": f"bk_{tag}", "code": f"TST-{tag}", "status": "confirmed",
                            "total_amount": 1000000, "paid_amount": 600000, "payment_status": "belum_bayar"})
    try:
        _run(lambda d: refresh_payment_status(d, f"bk_{tag}"))
        doc = db.bookings.find_one({"id": f"bk_{tag}"})
        assert doc["paid_amount"] == 600000 and doc["payment_status"] == "dp"
    finally:
        _cleanup(db, f"bk_{tag}")


def test_second_pending_proof_upload_rejected():
    """R4-04: unggah bukti 2× → 2 bukti pending → keduanya disahkan → satu transfer = DP ganda."""
    db = _db()
    tag = _tag()
    bk = _hold_booking(tag, hold_expires_at="2099-01-01T00:00:00+00:00")
    db.bookings.insert_one(dict(bk))
    png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
           b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7V\xbd\xfa\x00\x00\x00\x00IEND\xaeB`\x82")
    try:
        send = lambda: requests.post(f"{API}/public/booking/{bk['code']}/proof", timeout=20,  # noqa: E731
                                     data={"token": bk["public_token"], "amount": "300000"},
                                     files={"image": ("bukti.png", png, "image/png")})
        first = send()
        assert first.status_code == 200, first.text
        assert send().status_code == 400
        assert db.payment_proofs.count_documents({"booking_id": bk["id"], "status": "pending"}) == 1
    finally:
        mids = [p.get("media_id") for p in db.payment_proofs.find({"booking_id": bk["id"]})]
        db.media_assets.delete_many({"id": {"$in": mids}})
        _cleanup(db, bk["id"])


def test_idempotency_key_reused_for_other_booking_conflicts():
    """R4-05: kunci idempoten global — permintaan utk booking B dibalas 200 dgn pembayaran booking A."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    for i in (1, 2):
        db.bookings.insert_one({"id": f"bk_{tag}{i}", "code": f"TST-{tag}{i}", "status": "confirmed",
                                "total_amount": 1000000, "paid_amount": 0, "customer_name": "Uji R6b"})
    try:
        key = f"idem-{tag}"
        r1 = requests.post(f"{API}/payments", headers={**owner, "Idempotency-Key": key}, timeout=20,
                           json={"booking_id": f"bk_{tag}1", "amount": 100000, "type": "dp"})
        assert r1.status_code == 200, r1.text
        again = requests.post(f"{API}/payments", headers={**owner, "Idempotency-Key": key}, timeout=20,
                              json={"booking_id": f"bk_{tag}1", "amount": 100000, "type": "dp"})
        assert again.status_code == 200 and again.json()["id"] == r1.json()["id"]
        other = requests.post(f"{API}/payments", headers={**owner, "Idempotency-Key": key}, timeout=20,
                              json={"booking_id": f"bk_{tag}2", "amount": 100000, "type": "dp"})
        assert other.status_code == 409
        assert db.bookings.find_one({"id": f"bk_{tag}1"})["paid_amount"] == 100000
    finally:
        for i in (1, 2):
            db.payments.delete_many({"booking_id": f"bk_{tag}{i}"})
            _cleanup(db, f"bk_{tag}{i}")


def test_parallel_payroll_generate_creates_one_payout_and_rejects_bad_dates():
    """R4-07: generate payroll ×5 paralel → 5 payout periode sama. R4-22: '2027-02-30' diterima."""
    from concurrent.futures import ThreadPoolExecutor
    db = _db()
    owner = _login("owner@demo.local")
    drv = db.drivers.find_one({}, {"_id": 0, "id": 1})
    if not drv:
        pytest.skip("seed tanpa sopir")
    start, end = "2041-03-01", "2041-03-31"
    body = {"driver_id": drv["id"], "period_type": "monthly", "period_start": start, "period_end": end}
    try:
        bad = requests.post(f"{API}/payroll/payouts/generate", headers=owner, timeout=20,
                            json={**body, "period_start": "2041-02-30"})
        assert bad.status_code == 400
        with ThreadPoolExecutor(5) as ex:
            codes = list(ex.map(lambda _: requests.post(f"{API}/payroll/payouts/generate", headers=owner,
                                                        json=body, timeout=30).status_code, range(5)))
        assert codes.count(200) == 1, codes
        assert db.driver_payouts.count_documents({"driver_id": drv["id"], "period_start": start}) == 1
    finally:
        db.driver_payouts.delete_many({"driver_id": drv["id"], "period_start": start})


def test_campaign_send_claims_once():
    """R4-20/E-37: kirim kampanye paralel → blast WA ganda (22 kiriman utk 11 pelanggan)."""
    from services.campaigns import send_campaign
    db = _db()
    tag = _tag()
    camp = {"id": f"cmp_{tag}", "name": "Uji R6b", "status": "draft", "audience": "customer",
            "segment_snapshot": {"audience": "customer", "criteria": {"q": f"tidak-ada-{tag}"}}, "message": "x"}
    db.campaigns.insert_one(dict(camp))
    try:
        async def both(d):
            return await asyncio.gather(send_campaign(d, dict(camp)), send_campaign(d, dict(camp)))
        res = _run(both)
        assert sum(1 for r in res if r.get("error")) == 1
        assert db.campaigns.find_one({"id": camp["id"]})["status"] == "sent"
    finally:
        db.campaigns.delete_one({"id": camp["id"]})
        db.campaign_recipients.delete_many({"campaign_id": camp["id"]})


def test_excel_export_defuses_formulas():
    """R4-30: nama `=HYPERLINK(...)` dulu tersimpan sebagai rumus aktif di ekspor Excel."""
    from openpyxl import Workbook

    from services.xlsx_safe import defuse_formulas
    from services.hold_report import _csv_safe
    wb = Workbook()
    wb.active.append(["=HYPERLINK(\"http://x\",\"klik\")", "Budi"])
    assert wb.active["A1"].data_type == "f"
    assert defuse_formulas(wb) == 1 and wb.active["A1"].data_type == "s"
    assert _csv_safe("=1+1").startswith("'") and _csv_safe("Budi") == "Budi"


def test_reschedule_price_updates_trip_revenue():
    """R4-28: jadwal ulang berharga baru → trips.revenue tetap angka lama (laba trip & ROI salah)."""
    from services.trips import sync_trip_revenue
    db = _db()
    tag = _tag()
    db.bookings.insert_one({"id": f"bk_{tag}", "code": f"TST-{tag}", "status": "confirmed", "total_amount": 8400000})
    db.trips.insert_one({"id": f"trp_{tag}", "booking_id": f"bk_{tag}", "status": "standby", "revenue": 1950000})
    try:
        n = _run(lambda d: sync_trip_revenue(d, {"id": f"bk_{tag}", "total_amount": 8400000}))
        assert n == 1
        t = db.trips.find_one({"id": f"trp_{tag}"})
        assert t["revenue"] == 8400000 and t["profit"] == 8400000
    finally:
        db.trips.delete_one({"id": f"trp_{tag}"})
        _cleanup(db, f"bk_{tag}")


def test_driver_with_fee_balance_cannot_be_deleted():
    """R4-27: hapus sopir dgn saldo/pengajuan terbuka → utang ke sopir yatim."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    did = f"drv_{tag}"
    db.drivers.insert_one({"id": did, "name": "Uji R6b", "status": "offline"})
    db.driver_fee_entries.insert_one({"id": f"dfe_{tag}", "driver_id": did, "amount": 70000})
    try:
        assert requests.delete(f"{API}/drivers/{did}", headers=owner, timeout=20).status_code == 400
        assert db.drivers.find_one({"id": did})
    finally:
        db.driver_fee_entries.delete_many({"driver_id": did})
        db.drivers.delete_one({"id": did})


def test_parallel_bookings_same_driver_only_one_wins():
    """R4-09/E-24: cek sopir dulu di luar kunci armada → booking paralel (armada beda, sopir sama) semua lolos."""
    from concurrent.futures import ThreadPoolExecutor
    db = _db()
    owner = _login("owner@demo.local")
    y = random.randint(2060, 2095)
    s, e = f"{y}-04-01T01:00:00+00:00", f"{y}-04-02T01:00:00+00:00"
    av = requests.post(f"{API}/booking-groups/availability", headers=owner, timeout=30,
                       json={"start_datetime": s, "end_datetime": e}).json()["vehicles"]
    free = [v for v in av if v["available"]][:4]
    drv = db.drivers.find_one({}, {"_id": 0, "id": 1})
    cust = db.customers.find_one({}, {"_id": 0, "id": 1})
    if len(free) < 2 or not drv or not cust:
        pytest.skip("seed kurang")
    mk = lambda v: requests.post(f"{API}/bookings", headers=owner, timeout=30, json={  # noqa: E731
        "customer_id": cust["id"], "vehicle_id": v["vehicle_id"], "driver_id": drv["id"], "base_price": 1000000,
        "start_datetime": s, "end_datetime": e})
    with ThreadPoolExecutor(len(free)) as ex:
        res = list(ex.map(mk, free))
    try:
        assert [r.status_code for r in res].count(200) == 1, [r.status_code for r in res]
    finally:
        for r in res:
            if r.ok:
                db.bookings.delete_one({"id": r.json()["id"]})


def test_dp_zero_percent_is_not_read_as_thirty():
    """E-35: DP 0% (sah) dibaca 30% oleh gerbang DP pembayaran & penyapu hold → hold dibatalkan otomatis."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    a = _hold_booking(tag + "a", dp_percent=0, dp_amount=0)
    b = _hold_booking(tag + "b", dp_percent=0, dp_amount=0, hold_expires_at="2099-01-01T00:00:00+00:00")
    db.bookings.insert_many([dict(a), dict(b)])
    try:
        from services.notifications import scan
        _run(scan)
        assert db.bookings.find_one({"id": a["id"]})["status"] == "hold"  # tidak hangus otomatis
        assert db.notification_tasks.find_one({"dedupe_key": f"hold-no-dp:{a['id']}"})
        r = requests.post(f"{API}/payments", headers=owner, timeout=20,
                          json={"booking_id": b["id"], "amount": 1000, "type": "dp"})
        assert r.status_code == 200, r.text
        assert db.bookings.find_one({"id": b["id"]})["status"] == "confirmed"  # 0% → bayar apa pun cukup
    finally:
        _cleanup(db, a["id"])
        _cleanup(db, b["id"])
        db.payments.delete_many({"booking_id": b["id"]})


def test_counter_floor_and_new_scope_are_race_free():
    """R4-08/E-12: nomor awal khusus dipasang cek-lalu-set & upsert scope baru paralel → nomor kembar
    (kini juga 500 krn indeks unik). Kini `$max` atomik + ulang-coba upsert."""
    from services.counters import ensure_floor, next_seq
    scope = f"uji-r6b:{_tag()}"

    async def burst(db):
        async def one():
            await ensure_floor(db, scope, 99)
            return await next_seq(db, scope)
        try:
            return await asyncio.gather(*[one() for _ in range(8)])
        finally:
            await db.counters.delete_many({"id": scope})
    got = _run(burst)
    assert len(set(got)) == 8 and min(got) >= 100, got


def test_subcharter_settle_after_partial_payment_records_only_remaining():
    """Verifikasi adversarial (sampingan): Lunasi setelah pelunasan parsial → HTTP 500 (indeks unik terlalu
    ketat), dan dulu selalu mencatat biaya penuh (mitra dibayar lebih)."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    partner = db.partners.find_one({}, {"_id": 0, "id": 1})
    if not partner:
        pytest.skip("seed tanpa mitra")
    sid = f"sbc_{tag}"
    db.subcharters.insert_one({"id": sid, "code": f"SC-{tag}", "partner_id": partner["id"], "partner_name": "Uji",
                               "booking_id": f"bk_{tag}", "status": "confirmed", "cost": 1000000})
    try:
        r = requests.post(f"{API}/partners/{partner['id']}/settlements", headers=owner, timeout=20,
                          json={"amount": 400000, "subcharter_id": sid, "method": "transfer"})
        assert r.status_code == 200, r.text
        r = requests.post(f"{API}/subcharters/{sid}/settle", headers=owner, timeout=20)
        assert r.status_code == 200, r.text
        rows = list(db.partner_settlements.find({"subcharter_id": sid}))
        assert sum(x["amount"] for x in rows) == 1000000 and len(rows) == 2
    finally:
        db.partner_settlements.delete_many({"subcharter_id": sid})
        db.subcharters.delete_one({"id": sid})
        db.events.delete_many({"ref_id": sid})


def test_private_media_requires_signed_url():
    """S-04: bukti transfer dulu tersaji di /api/public/media/{id} tanpa login (cukup tahu id)."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    bk = _hold_booking(tag, hold_expires_at="2099-01-01T00:00:00+00:00")
    db.bookings.insert_one(dict(bk))
    png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
           b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7V\xbd\xfa\x00\x00\x00\x00IEND\xaeB`\x82")
    base = API.rsplit("/api", 1)[0]
    try:
        up = requests.post(f"{API}/public/booking/{bk['code']}/proof", timeout=20,
                           data={"token": bk["public_token"], "amount": "300000"},
                           files={"image": ("bukti.png", png, "image/png")})
        assert up.status_code == 200, up.text
        signed = up.json()["proof"]["media_url"]
        assert "sig=" in signed and "exp=" in signed
        raw = signed.split("?")[0]
        assert requests.get(base + raw, timeout=20).status_code == 404
        assert requests.get(base + signed, timeout=20).status_code == 200
        forged = signed[:-4] + ("0000" if not signed.endswith("0000") else "1111")
        assert requests.get(base + forged, timeout=20).status_code == 404
        listed = requests.get(f"{API}/bookings/payment-proofs", headers=owner, params={"status": "all"}, timeout=20).json()
        mine = [p for p in listed["proofs"] if p["booking_id"] == bk["id"]]
        assert mine and requests.get(base + mine[0]["media_url"], timeout=20).status_code == 200
    finally:
        mids = [p.get("media_id") for p in db.payment_proofs.find({"booking_id": bk["id"]})]
        db.media_assets.delete_many({"id": {"$in": mids}})
        _cleanup(db, bk["id"])


def test_interrupted_cancellation_and_checkout_resume_on_retry():
    """L-14/R4-11 & L-15/R4-12: crash setelah transisi status dulu meninggalkan pembukuan setengah jadi;
    klik ulang keluar awal ('sudah batal' / 'sudah selesai'). Kini langkah sesudahnya dilanjutkan."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    # (a) batal: status sudah cancelled + paid_at_cancel, tetapi refund/denda/void belum diposting
    bid = f"bk_{tag}c"
    db.bookings.insert_one({"id": bid, "code": f"TST-{tag}C".upper(), "status": "cancelled", "customer_name": "Uji",
                            "total_amount": 1000000, "paid_amount": 500000, "paid_at_cancel": 500000,
                            "cancellation_fee": 100000, "refund_amount": 400000, "cancellation_reason": "uji",
                            "cancelled_at": "2026-12-16T00:00:00+00:00", "cancelled_by": "x"})
    db.invoices.insert_one({"id": f"inv_{tag}", "number": f"INV-{tag}", "booking_id": bid, "type": "dp",
                            "status": "sent", "amount": 300000})
    # (b) checkout: trip completed, booking masih ongoing, fee belum terkredit
    bid2, tid = f"bk_{tag}t", f"trp_{tag}"
    drv = db.drivers.find_one({}, {"_id": 0, "id": 1})
    db.bookings.insert_one({"id": bid2, "code": f"TST-{tag}T".upper(), "status": "ongoing", "customer_name": "Uji",
                            "total_amount": 1000000, "paid_amount": 0})
    db.trips.insert_one({"id": tid, "booking_id": bid2, "status": "completed", "driver_id": (drv or {}).get("id"),
                         "driver_fee_rate": 150000, "driver_fee_days": 1, "end_at": "2026-12-16T00:00:00+00:00"})
    try:
        r = requests.post(f"{API}/bookings/{bid}/cancel", headers=owner, json={}, timeout=20)
        assert r.status_code == 200, r.text
        b = db.bookings.find_one({"id": bid})
        assert b["paid_amount"] == 100000 and b.get("cancel_posted_at") and b.get("refund_posted")
        assert db.invoices.find_one({"id": f"inv_{tag}"})["status"] == "void"
        assert db.invoices.find_one({"booking_id": bid, "type": "cancellation_fee"})
        again = requests.post(f"{API}/bookings/{bid}/cancel", headers=owner, json={}, timeout=20)
        assert again.status_code == 200 and db.bookings.find_one({"id": bid})["paid_amount"] == 100000
        assert db.payments.count_documents({"booking_id": bid, "type": "refund"}) == 1

        from services.trips import finalize_trip_completion
        trip = db.trips.find_one({"id": tid}, {"_id": 0})
        _run(lambda d: finalize_trip_completion(d, trip, {"id": "uji"}))
        assert db.bookings.find_one({"id": bid2})["status"] == "completed"
        if drv:
            assert db.driver_fee_entries.count_documents({"trip_id": tid}) == 1
    finally:
        for c in ("payments", "invoices", "notification_tasks"):
            db[c].delete_many({"booking_id": {"$in": [bid, bid2]}})
        db.events.delete_many({"ref_id": {"$in": [bid, bid2]}})
        db.driver_fee_entries.delete_many({"trip_id": tid})
        db.expenses.delete_many({"trip_id": tid})
        db.trips.delete_one({"id": tid})
        db.bookings.delete_many({"id": {"$in": [bid, bid2]}})
