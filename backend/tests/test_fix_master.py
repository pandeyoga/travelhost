"""Regresi perbaikan audit 2026-12-16 — domain PESAN & DATA MASTER.

L-54 L-55 L-56 L-57 L-58 L-59 L-60 L-61 L-62 L-64 L-65 S-10. Butuh backend hidup + seed demo.
Ekspektasi terbalik: tiap tes gagal pada kode lama dan lulus setelah perbaikan.
"""
import asyncio
import os
import random
import re
import sys
from datetime import datetime, timedelta, timezone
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
    return f"fm{random.randint(100000, 999999)}"


def _phone(tag):
    return "0857" + tag[-6:] + str(random.randint(10, 99))


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def _purge_refs(db, ref_ids):
    evs = [e["id"] for e in db.events.find({"ref_id": {"$in": ref_ids}}, {"id": 1})]
    db.automation_runs.delete_many({"event_id": {"$in": evs}})
    db.notification_tasks.delete_many({"$or": [{"ref_id": {"$in": ref_ids}}, {"booking_id": {"$in": ref_ids}},
                                               {"lead_id": {"$in": ref_ids}}]})
    db.events.delete_many({"id": {"$in": evs}})


def _purge_phone(db, norm):
    convs = [c["id"] for c in db.conversations.find({"contact_phone_normalized": norm}, {"id": 1})]
    leads = [ld["id"] for ld in db.leads.find({"phone_normalized": norm}, {"id": 1})]
    _purge_refs(db, convs + leads)
    db.messages.delete_many({"conversation_id": {"$in": convs}})
    db.conversations.delete_many({"id": {"$in": convs}})
    db.lead_activities.delete_many({"lead_id": {"$in": leads}})
    db.leads.delete_many({"id": {"$in": leads}})
    db.customers.delete_many({"phone_normalized": norm})


# ------------------------------------------------------------------------------------- L-59
def test_normalize_phone_handles_0062_plus620_and_fullwidth():
    """R4-23/B06: `0062…`, `+62 0…`, digit lebar-penuh dulu menghasilkan kunci beda/kosong."""
    from services.identity import normalize_email, normalize_phone
    want = "+6281234567890"
    for raw in ["0812 3456 7890", "+62 812-3456-7890", "0062 812 3456 7890", "+62 0812 3456 7890",
                "０８１２３４５６７８９０", "＋６２ ８１２ ３４５６ ７８９０", "+62 (0) 812 3456 7890"]:
        assert normalize_phone(raw) == want, raw
    assert normalize_phone("abc") == ""
    assert normalize_email("  Budi@Contoh.ID ") == "budi@contoh.id"


def test_customer_dedupe_recognises_phone_variants_and_email_case():
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    local = "8" + str(random.randint(1000000000, 1999999999))
    email = f"Uji.{tag}@Contoh.ID"
    r = requests.post(f"{API}/customers", headers=owner, timeout=20,
                      json={"name": f"Uji {tag}", "phone": "0" + local, "email": email})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    try:
        assert r.json()["email"] == email.lower()
        fw = "".join(chr(ord(c) + 0xFEE0) for c in "0" + local)  # digit lebar-penuh
        for variant in ["0062 " + local, "+62 0" + local, fw]:
            r2 = requests.post(f"{API}/customers", headers=owner, timeout=20,
                               json={"name": "Ganda", "phone": variant})
            assert r2.status_code == 409, (variant, r2.status_code, r2.text)
        r3 = requests.post(f"{API}/customers", headers=owner, timeout=20,
                           json={"name": "Ganda email", "email": email.upper()})
        assert r3.status_code == 409, r3.text
    finally:
        db.customers.delete_many({"$or": [{"id": cid}, {"name": {"$in": ["Ganda", "Ganda email"]},
                                                         "created_at": {"$gte": "2026"}}]})


def test_public_identity_uses_phone_not_unverified_email():
    """A1-14: email tak terverifikasi dulu menempelkan pesanan ke pelanggan lain."""
    db = _db()
    tag = _tag()
    email = f"korban.{tag}@contoh.id"
    db.customers.insert_one({"id": f"cus_{tag}", "name": "Korban", "phone": _phone(tag),
                             "phone_normalized": "", "email": email})
    other_phone = "0858" + tag[-6:] + "77"
    try:
        from services.identity import ensure_customer, normalize_phone

        async def go(mdb):
            return await ensure_customer(mdb, name="Penyusup", phone=other_phone, email=email)
        cust, created = _run(go)
        assert created and cust["id"] != f"cus_{tag}"
    finally:
        db.customers.delete_many({"id": f"cus_{tag}"})
        db.customers.delete_many({"phone_normalized": normalize_phone(other_phone)})


# ------------------------------------------------------------------------------------- L-54
def test_parallel_inbound_webhook_same_id_creates_one_message_lead_and_reply():
    """R4-18/W01: webhook OpenWA yang sama ×5 bersamaan → dulu 5 pesan, 5 lead, 1–4 auto-reply."""
    db = _db()
    tag = _tag()
    phone = _phone(tag)
    from services.identity import normalize_phone
    norm = normalize_phone(phone)
    mid = f"wamid.{tag}"
    try:
        from services.whatsapp import handle_inbound

        async def go(mdb):
            return await asyncio.gather(*[handle_inbound(mdb, phone, "Halo, mau sewa", provider_msg_id=mid)
                                          for _ in range(5)])
        res = _run(go)
        assert sum(1 for r in res if r["status"] == "received") == 1, res
        convs = list(db.conversations.find({"contact_phone_normalized": norm}))
        assert len(convs) == 1
        assert db.messages.count_documents({"wa_message_id": mid, "direction": "in"}) == 1
        assert db.leads.count_documents({"phone_normalized": norm}) == 1
        assert db.messages.count_documents({"conversation_id": convs[0]["id"], "source": "auto_reply"}) <= 1
        assert db.events.count_documents({"type": "wa.inbound", "ref_id": convs[0]["id"]}) == 1
    finally:
        _purge_phone(db, norm)


def test_parallel_inbound_new_number_different_formats_one_conversation_one_lead():
    """B-10/E-29: format nomor beda = percakapan beda; pesan paralel beda id = lead ganda."""
    db = _db()
    tag = _tag()
    phone = _phone(tag)
    from services.identity import normalize_phone
    norm = normalize_phone(phone)
    variants = [phone, "62" + phone[1:], "+62 " + phone[1:4] + "-" + phone[4:8] + "-" + phone[8:],
                "0062" + phone[1:]]
    try:
        from services.whatsapp import handle_inbound

        async def go(mdb):
            return await asyncio.gather(*[handle_inbound(mdb, v, f"pesan {i}", provider_msg_id=f"wamid.{tag}.{i}")
                                          for i, v in enumerate(variants)])
        res = _run(go)
        assert all(r["status"] == "received" for r in res), res
        assert db.conversations.count_documents({"contact_phone_normalized": norm}) == 1
        assert db.leads.count_documents({"phone_normalized": norm}) == 1
    finally:
        _purge_phone(db, norm)


# ------------------------------------------------------------------------------------- L-57
def _rule(db, tag, phone):
    etype = f"test.fixmaster.{tag}"
    db.automation_rules.insert_one({
        "id": f"aur_{tag}", "name": f"Uji {tag}", "event_type": etype, "enabled": True, "system": False,
        "conditions": [], "actions": [{"type": "send_wa", "params": {"to": phone, "text": "Uji klaim"}}]})
    return etype


def test_automation_claims_run_before_sending_wa():
    """R1-02: aksi WA dulu berjalan SEBELUM klaim dedupe → dua pemroses = WA ganda."""
    db = _db()
    tag = _tag()
    phone = _phone(tag)
    from services.identity import normalize_phone
    etype = _rule(db, tag, phone)
    ev = {"id": f"evt_{tag}", "type": etype, "payload": {}, "processed": False, "created_at": _iso(datetime.now(timezone.utc))}
    db.events.insert_one(dict(ev))
    try:
        from services.automation import process_event

        async def go(mdb):
            return await asyncio.gather(*[process_event(mdb, dict(ev)) for _ in range(4)])
        assert sum(_run(go)) == 1
        runs = list(db.automation_runs.find({"rule_id": f"aur_{tag}"}))
        # status akhir (bukan `running`); sukses/gagal kirim bergantung provider WA aktif
        assert len(runs) == 1 and runs[0]["status"] in ("success", "failed")
        conv = db.conversations.find_one({"contact_phone_normalized": normalize_phone(phone)})
        assert db.messages.count_documents({"conversation_id": conv["id"], "direction": "out"}) == 1
    finally:
        db.automation_rules.delete_many({"id": f"aur_{tag}"})
        db.automation_runs.delete_many({"rule_id": f"aur_{tag}"})
        _purge_refs(db, [f"evt_{tag}"])
        db.events.delete_many({"id": f"evt_{tag}"})
        _purge_phone(db, normalize_phone(phone))


def test_event_sweeper_retries_unprocessed_event_once():
    """R1-02: event `processed=False` (crash di antara insert & proses) dulu tak pernah diproses."""
    db = _db()
    tag = _tag()
    phone = _phone(tag)
    from services.identity import normalize_phone
    etype = _rule(db, tag, phone)
    now = datetime.now(timezone.utc)
    db.events.insert_one({"id": f"evt_{tag}", "type": etype, "payload": {}, "processed": False,
                          "created_at": _iso(now - timedelta(minutes=10)),
                          "claimed_at": _iso(now - timedelta(minutes=10)), "attempts": 1})
    try:
        from services.events import sweep_pending
        _run(lambda mdb: sweep_pending(mdb))
        ev = db.events.find_one({"id": f"evt_{tag}"})
        assert ev["processed"] is True
        _run(lambda mdb: sweep_pending(mdb))
        assert db.automation_runs.count_documents({"rule_id": f"aur_{tag}"}) == 1
    finally:
        db.automation_rules.delete_many({"id": f"aur_{tag}"})
        db.automation_runs.delete_many({"rule_id": f"aur_{tag}"})
        db.events.delete_many({"id": f"evt_{tag}"})
        _purge_phone(db, normalize_phone(phone))


# ------------------------------------------------------------------------------------- L-55
def test_departure_confirmation_resent_after_reschedule_and_reschedule_back():
    """A1-32: kunci `…:{booking_id}` dulu menelan WA konfirmasi setelah jadwal ulang, dan jadwal
    ulang kembali ke jam semula (A→B→A) tidak memancarkan event."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    veh = db.vehicles.find_one({"status": {"$nin": ["sold", "inactive"]}}, {"_id": 0, "id": 1, "name": 1})
    drv = db.drivers.find_one({"archived": {"$ne": True}}, {"_id": 0, "id": 1, "name": 1})
    if not veh or not drv:
        pytest.skip("seed tanpa armada/sopir")
    y = random.randint(2070, 2095)
    a_s, a_e = f"{y}-03-01T01:00:00+00:00", f"{y}-03-02T01:00:00+00:00"
    b_s, b_e = f"{y}-03-05T01:00:00+00:00", f"{y}-03-06T01:00:00+00:00"
    bid = f"bk_{tag}"
    db.bookings.insert_one({"id": bid, "code": f"TST-{tag}".upper(), "status": "confirmed", "customer_name": "Uji",
                            "vehicle_id": veh["id"], "vehicle_name": veh.get("name"), "driver_id": drv["id"],
                            "driver_name": drv.get("name"), "start_datetime": a_s, "end_datetime": a_e,
                            "total_amount": 1000000, "paid_amount": 0, "payment_status": "belum_bayar"})
    try:
        url = f"{API}/dispatch/{bid}/confirm-departure"
        assert requests.post(url, headers=owner, timeout=20).status_code == 200
        assert requests.post(url, headers=owner, timeout=20).status_code == 200  # klik ganda
        assert db.events.count_documents({"type": "booking.departure_confirmed", "ref_id": bid}) == 1
        for s, e in ((b_s, b_e), (a_s, a_e)):
            r = requests.post(f"{API}/bookings/{bid}/reschedule", headers=owner, timeout=30,
                              json={"start_datetime": s, "end_datetime": e, "reprice": False})
            assert r.status_code == 200, r.text
        assert db.events.count_documents({"type": "booking.rescheduled", "ref_id": bid}) == 2
        assert requests.post(url, headers=owner, timeout=20).status_code == 200
        assert db.events.count_documents({"type": "booking.departure_confirmed", "ref_id": bid}) == 2
    finally:
        db.bookings.delete_many({"id": bid})
        _purge_refs(db, [bid])


# ------------------------------------------------------------------------------------- L-56
def test_review_request_falls_back_to_customer_phone_and_marks_skipped():
    db = _db()
    tag = _tag()
    phone = _phone(tag)
    db.customers.insert_one({"id": f"cus_{tag}", "name": "Uji Ulasan", "phone": phone, "phone_normalized": ""})
    with_phone = {"id": f"bk_{tag}a", "code": f"TST-{tag}A", "customer_id": f"cus_{tag}", "status": "completed",
                  "customer_name": "Uji Ulasan"}
    without = {"id": f"bk_{tag}b", "code": f"TST-{tag}B", "customer_id": None, "status": "completed",
               "customer_name": "Tanpa Nomor"}
    from services.identity import normalize_phone
    try:
        from services.reviews import request_and_send

        async def go(mdb):
            return await request_and_send(mdb, with_phone), await request_and_send(mdb, without)
        a, b = _run(go)
        assert a["request"]["phone"] == phone and a["send"].get("reason") != "nomor kosong"
        delivered = a["send"].get("status") in ("sent", "delivered", "read")  # bergantung provider WA
        assert a["request"]["status"] == ("sent" if delivered else "skipped")
        assert b["request"]["status"] == "skipped" and b["send"]["reason"] == "nomor kosong"
    finally:
        db.review_requests.delete_many({"booking_id": {"$in": [with_phone["id"], without["id"]]}})
        db.customers.delete_many({"id": f"cus_{tag}"})
        _purge_phone(db, normalize_phone(phone))


# ------------------------------------------------------------------------------------- L-58
def test_public_submit_same_key_replays_same_booking_in_hold_path():
    """R4-19/W04: kunci sama ×N dulu → 1 booking + (N-1) × 400 "dipesan orang lain"."""
    db = _db()
    tag = _tag()
    vid = f"veh_{tag}"
    db.vehicles.insert_one({"id": vid, "code": f"TV-{tag}", "name": f"Uji {tag}", "type": "hiace", "capacity": 14,
                            "status": "available", "ownership": "owned", "publish_to_web": True})
    start = datetime.now(timezone.utc).replace(microsecond=0, second=0, minute=0) + timedelta(days=random.randint(60, 150))
    phone = _phone(tag)
    payload = {"service": "daily_rental", "vehicle_id": vid, "name": "Uji Idem", "phone": phone,
               "start_datetime": _iso(start), "end_datetime": _iso(start + timedelta(days=1)),
               "pax": 2, "idempotency_key": f"web-{tag}"}
    from services.identity import normalize_phone
    try:
        from services import booking_public as bp

        async def go(mdb):
            return await asyncio.gather(*[bp.create_booking(mdb, dict(payload)) for _ in range(5)],
                                        return_exceptions=True)
        res = _run(go)
        assert not [r for r in res if isinstance(r, Exception)], res
        assert len({r["code"] for r in res}) == 1
        assert db.bookings.count_documents({"vehicle_id": vid}) == 1
        assert db.bookings.find_one({"vehicle_id": vid})["status"] == "hold"
    finally:
        _purge_refs(db, [b["id"] for b in db.bookings.find({"vehicle_id": vid}, {"id": 1})])
        db.bookings.delete_many({"vehicle_id": vid})
        db.vehicles.delete_many({"id": vid})
        _purge_phone(db, normalize_phone(phone))


def test_public_request_form_accepts_idempotency_key():
    db = _db()
    tag = _tag()
    phone = _phone(tag)
    start = datetime.now(timezone.utc) + timedelta(days=90)
    body = {"name": "Uji Form", "phone": phone, "start_datetime": _iso(start),
            "end_datetime": _iso(start + timedelta(days=2)), "idempotency_key": f"req-{tag}"}
    from services.identity import normalize_phone
    try:
        r1 = requests.post(f"{API}/public/booking", json=body, timeout=20)
        r2 = requests.post(f"{API}/public/booking", json=body, timeout=20)
        if 429 in (r1.status_code, r2.status_code):
            pytest.skip("rate-limit publik")
        assert r1.status_code == 200 and r2.status_code == 200, (r1.text, r2.text)
        assert r1.json()["code"] == r2.json()["code"] and r2.json()["duplicate"] is True
        assert db.bookings.count_documents({"public_idempotency_key": f"req-{tag}"}) == 1
    finally:
        _purge_refs(db, [b["id"] for b in db.bookings.find({"public_idempotency_key": f"req-{tag}"}, {"id": 1})])
        db.bookings.delete_many({"public_idempotency_key": f"req-{tag}"})
        _purge_phone(db, normalize_phone(phone))


# ------------------------------------------------------------------------------- L-60 / S-10
def test_archiving_driver_keeps_history_disables_account_and_blocks_assignment():
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    uid, did = f"usr_{tag}", f"drv_{tag}"
    db.users.insert_one({"id": uid, "name": f"Sopir {tag}", "email": f"{tag}@uji.local", "role": "driver",
                         "status": "active", "phone": ""})
    db.sessions.insert_one({"token": f"sess_{tag}", "user_id": uid})
    db.drivers.insert_one({"id": did, "name": f"Sopir {tag}", "status": "offline", "user_id": uid})
    db.trips.insert_one({"id": f"trp_{tag}", "driver_id": did, "status": "completed"})
    try:
        r = requests.delete(f"{API}/drivers/{did}", headers=owner, timeout=20)
        assert r.status_code == 200, r.text
        assert r.json()["archived"] is True and r.json()["account_disabled"] is True
        assert db.drivers.find_one({"id": did})["archived"] is True  # rujukan trip tak menggantung
        assert db.users.find_one({"id": uid})["status"] == "inactive"
        assert not db.sessions.find_one({"user_id": uid})
        ids = [d["id"] for d in requests.get(f"{API}/drivers", headers=owner, timeout=20).json()]
        assert did not in ids
        from fastapi import HTTPException
        from services.availability import find_driver_conflicts
        with pytest.raises(HTTPException):
            _run(lambda mdb: find_driver_conflicts(mdb, did, "2090-01-01T00:00:00+00:00", "2090-01-02T00:00:00+00:00"))
        assert requests.post(f"{API}/drivers/{did}/restore", headers=owner, timeout=20).status_code == 200
        assert db.drivers.find_one({"id": did})["archived"] is False
    finally:
        db.trips.delete_many({"id": f"trp_{tag}"})
        db.drivers.delete_many({"id": did})
        db.sessions.delete_many({"user_id": uid})
        db.users.delete_many({"id": uid})


def test_driver_account_mapping_has_no_name_fallback_and_links_unique_phone():
    """S-10: akun sopir dulu dipetakan lewat NAMA → sopir bernama sama melihat trip sopir lain."""
    db = _db()
    tag = _tag()
    phone = _phone(tag)
    db.drivers.insert_one({"id": f"drv_{tag}a", "name": f"Agus {tag}", "phone": "", "status": "offline"})
    db.drivers.insert_one({"id": f"drv_{tag}b", "name": f"Budi {tag}", "phone": "+62 " + phone[1:], "status": "offline"})
    by_name = {"id": f"usr_{tag}a", "name": f"Agus {tag}", "role": "driver", "phone": ""}
    by_phone = {"id": f"usr_{tag}b", "name": "Nama Lain", "role": "driver", "phone": phone}
    try:
        from pymongo.errors import DuplicateKeyError
        from services.rbac_scope import resolve_driver

        async def go(mdb):
            return await resolve_driver(mdb, by_name), await resolve_driver(mdb, by_phone)
        a, b = _run(go)
        assert a is None
        assert b and b["id"] == f"drv_{tag}b"
        assert db.drivers.find_one({"id": f"drv_{tag}b"})["user_id"] == by_phone["id"]  # tautan eksplisit
        with pytest.raises(DuplicateKeyError):  # indeks unik drivers.user_id
            db.drivers.update_one({"id": f"drv_{tag}a"}, {"$set": {"user_id": by_phone["id"]}})
    finally:
        db.drivers.delete_many({"id": {"$in": [f"drv_{tag}a", f"drv_{tag}b"]}})


# ------------------------------------------------------------------------------------- L-61
def test_customer_delete_archives_keeping_references_and_restores_on_return():
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    phone = _phone(tag)
    r = requests.post(f"{API}/customers", headers=owner, timeout=20, json={"name": f"Uji {tag}", "phone": phone})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    db.leads.insert_one({"id": f"led_{tag}", "customer_name": "x", "linked_customer_id": cid, "stage": "new"})
    db.quotations.insert_one({"id": f"quo_{tag}", "customer_id": cid, "status": "draft"})
    try:
        r = requests.delete(f"{API}/customers/{cid}", headers=owner, timeout=20)
        assert r.status_code == 200 and r.json()["archived"] is True, r.text
        assert db.customers.find_one({"id": cid})  # rujukan lead/penawaran tidak menggantung
        listed = [c["id"] for c in requests.get(f"{API}/customers", headers=owner, timeout=20).json()]
        assert cid not in listed
        r = requests.post(f"{API}/customers", headers=owner, timeout=20, json={"name": f"Kembali {tag}", "phone": phone})
        assert r.status_code == 200 and r.json()["id"] == cid and r.json()["restored"] is True
    finally:
        db.leads.delete_many({"id": f"led_{tag}"})
        db.quotations.delete_many({"id": f"quo_{tag}"})
        db.customers.delete_many({"id": cid})


def test_vehicle_workshop_and_lead_deletes_do_not_leave_dangling_references():
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    db.vehicles.insert_one({"id": f"veh_{tag}", "code": f"TV-{tag}", "name": "Uji", "status": "inactive"})
    db.trips.insert_one({"id": f"trp_{tag}", "vehicle_id": f"veh_{tag}", "status": "completed"})
    db.vehicles.insert_one({"id": f"veh_{tag}x", "code": f"TX-{tag}", "name": "Uji kosong", "status": "inactive"})
    db.workshops.insert_one({"id": f"wsh_{tag}", "name": f"Bengkel {tag}", "active": True})
    db.maintenance_records.insert_one({"id": f"mnt_{tag}", "vehicle_id": f"veh_{tag}", "workshop_id": f"wsh_{tag}",
                                       "status": "done"})
    db.leads.insert_one({"id": f"led_{tag}", "customer_name": "Uji", "stage": "new"})
    db.quotations.insert_one({"id": f"quo_{tag}", "lead_id": f"led_{tag}", "status": "draft"})
    db.leads.insert_one({"id": f"led_{tag}b", "customer_name": "Uji B", "stage": "new"})
    db.conversations.insert_one({"id": f"cnv_{tag}", "channel": "internal", "lead_id": f"led_{tag}b"})
    try:
        r = requests.delete(f"{API}/vehicles/veh_{tag}", headers=owner, timeout=20)
        assert r.status_code == 400 and "trip" in r.json()["detail"], r.text
        assert requests.delete(f"{API}/vehicles/veh_{tag}x", headers=owner, timeout=20).status_code == 200
        r = requests.delete(f"{API}/workshops/wsh_{tag}", headers=owner, timeout=20)
        assert r.status_code == 200 and r.json()["archived"] is True
        assert db.workshops.find_one({"id": f"wsh_{tag}"})["active"] is False
        assert f"wsh_{tag}" not in [w["id"] for w in requests.get(f"{API}/workshops", headers=owner, timeout=20).json()]
        assert requests.delete(f"{API}/leads/led_{tag}", headers=owner, timeout=20).status_code == 400
        assert requests.delete(f"{API}/leads/led_{tag}b", headers=owner, timeout=20).status_code == 200
        assert db.conversations.find_one({"id": f"cnv_{tag}"})["lead_id"] is None
    finally:
        db.vehicles.delete_many({"id": {"$in": [f"veh_{tag}", f"veh_{tag}x"]}})
        db.trips.delete_many({"id": f"trp_{tag}"})
        db.maintenance_records.delete_many({"id": f"mnt_{tag}"})
        db.workshops.delete_many({"id": f"wsh_{tag}"})
        db.leads.delete_many({"id": {"$in": [f"led_{tag}", f"led_{tag}b"]}})
        db.quotations.delete_many({"id": f"quo_{tag}"})
        db.conversations.delete_many({"id": f"cnv_{tag}"})


# ------------------------------------------------------------------------------- L-62 / L-65
def test_total_trips_derived_and_group_counts_as_one_transaction():
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    cid = f"cus_{tag}"
    db.customers.insert_one({"id": cid, "name": f"Uji {tag}", "phone": "", "total_trips": 0})
    kids = [{"id": f"bk_{tag}{i}", "customer_id": cid, "status": "completed", "group_id": f"grp_{tag}",
             "group_index": i + 1, "start_datetime": "2026-01-01T01:00:00+00:00", "paid_amount": 0} for i in range(3)]
    single = {"id": f"bk_{tag}s", "customer_id": cid, "status": "completed",
              "start_datetime": "2026-02-01T01:00:00+00:00", "paid_amount": 0}
    db.bookings.insert_many([dict(k) for k in kids] + [dict(single)])
    try:
        r = requests.get(f"{API}/customers/{cid}", headers=owner, timeout=20)
        assert r.status_code == 200 and r.json()["total_trips"] == 2, r.text
        from services.growth import rfm_for_customer
        rfm = _run(lambda mdb: rfm_for_customer(mdb, {"id": cid, "created_at": "2025-01-01T00:00:00+00:00"}))
        assert rfm["frequency"] == 2  # rombongan 3 unit = 1 transaksi (dulu 4)
    finally:
        db.bookings.delete_many({"customer_id": cid})
        db.customers.delete_many({"id": cid})


def test_group_booking_conversion_reported_once_with_summed_value():
    db = _db()
    tag = _tag()
    gid = f"grp_{tag}"
    db.bookings.insert_many([
        {"id": f"bk_{tag}1", "group_id": gid, "group_index": 1, "status": "confirmed", "total_amount": 1000000},
        {"id": f"bk_{tag}2", "group_id": gid, "group_index": 2, "status": "confirmed", "total_amount": 1500000},
        {"id": f"bk_{tag}3", "group_id": gid, "group_index": 3, "status": "cancelled", "total_amount": 900000}])
    try:
        from services.conversion_hooks import build_conversion
        kind, ref, kw = _run(lambda mdb: build_conversion(mdb, "booking.confirmed", {"booking_id": f"bk_{tag}1"}))
        assert kind == "booking" and ref == gid and kw["value"] == 2500000
    finally:
        db.bookings.delete_many({"group_id": gid})


def test_channel_roas_uses_real_booking_revenue_not_lead_estimate():
    db = _db()
    tag = _tag()
    ch = f"uji_{tag}"
    now = datetime.now(timezone.utc)
    cid = f"cus_{tag}"
    db.leads.insert_one({"id": f"led_{tag}", "channel": ch, "stage": "won", "value": 9999999,
                         "converted_customer_id": cid, "created_at": _iso(now - timedelta(hours=2))})
    db.bookings.insert_one({"id": f"bk_{tag}", "customer_id": cid, "status": "confirmed", "total_amount": 1500000,
                            "paid_amount": 500000, "created_at": _iso(now - timedelta(hours=1))})
    try:
        from services.analytics import channels_roi, parse_range
        out = _run(lambda mdb: channels_roi(mdb, parse_range(days=7), spend_map={ch: 500000}))
        row = next(c for c in out["channels"] if c["channel"] == ch)
        assert row["revenue"] == 1500000 and row["estimated_value"] == 9999999
        assert row["roas"] == 3.0 and row["orders"] == 1
    finally:
        db.leads.delete_many({"id": f"led_{tag}"})
        db.bookings.delete_many({"id": f"bk_{tag}"})


# ------------------------------------------------------------------------------------- L-64
def test_status_dictionary_is_single_source():
    from services import availability, reports, schedule_share, statuses, trips
    assert set(availability.ACTIVE_BOOKING_STATUSES) == set(statuses.BOOKING_ACTIVE)
    assert schedule_share.SHAREABLE_STATUSES == statuses.BOOKING_STATUSES
    assert trips.CLOSED_BOOKING_STATUSES == statuses.BOOKING_CLOSED
    assert not hasattr(reports, "BOOKING_STATUSES") or reports.BOOKING_STATUSES == statuses.BOOKING_STATUSES
    js = (ROOT / "frontend" / "src" / "lib" / "statusLabels.js").read_text(encoding="utf-8")

    def keys(name):
        body = re.search(rf"export const {name} = \{{(.*?)\n\}};", js, re.S).group(1)
        return tuple(re.findall(r"^\s+([a-z_]+):", body, re.M))
    assert keys("BOOKING_STATUS") == statuses.BOOKING_STATUSES
    assert keys("PAYMENT_STATUS") == statuses.PAYMENT_STATUSES


def test_report_by_status_includes_hold_pending_and_lead_stage_is_not_coerced():
    owner = _login("owner@demo.local")
    r = requests.get(f"{API}/reports/summary", headers=owner, timeout=30)
    assert r.status_code == 200
    from services.statuses import BOOKING_STATUSES
    got = [row["status"] for row in r.json()["bookings_by_status"]]
    assert got[:len(BOOKING_STATUSES)] == list(BOOKING_STATUSES) and "draft" not in got
    r = requests.post(f"{API}/leads", headers=owner, timeout=20,
                      json={"customer_name": "Uji stage", "phone": "", "stage": "hot"})
    assert r.status_code == 400 and "Tahap lead" in r.json()["detail"], r.text
