"""Regresi perbaikan domain KEAMANAN (audit data 2026-12-16, register S: S-04 sisa, S-07 sisa, S-09, S-12..S-18).

Pola sama dgn test_audit_fixes_r6b.py: butuh backend hidup + seed demo. Ekspektasi terbalik — tiap tes
menyebut perilaku lama yang rusak dan memastikan perilaku baru. Data uji ber-id acak, dibersihkan di finally.
"""
import asyncio
import base64
import hashlib
import hmac
import io
import json
import os
import random
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

ENV = {**dotenv_values(ROOT / "backend" / ".env"), **os.environ}
API = (ENV.get("REACT_APP_BACKEND_URL") or "http://127.0.0.1:8001").rstrip("/") + "/api"
DEMO_PW = "demo12345"  # konvensi kata sandi akun demo seed (sama dgn tes repo lain)


def _login(email):
    try:
        r = requests.post(f"{API}/auth/login", json={"email": email, "password": DEMO_PW}, timeout=20)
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
    return f"kmn{random.randint(10000, 99999)}"


def _fake_ip():
    return f"198.51.100.{random.randint(2, 250)}"


def _png() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


def _wait_audit(db, query, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        doc = db.audit_logs.find_one(query, {"_id": 0})
        if doc:
            return doc
        time.sleep(0.15)
    return None


# ----------------------------------------------------------------------------------------- S-07
def test_session_token_stored_as_hash_and_legacy_session_rehashed():
    """S-07: token sesi dulu disimpan plaintext (backup bocor = sesi aktif bocor). Kini hanya sha256;
    sesi lama (plaintext) tetap berlaku lalu langsung di-rehash — tanpa logout massal."""
    db = _db()
    r = requests.post(f"{API}/auth/login", json={"email": "ops@demo.local", "password": DEMO_PW}, timeout=20)
    if r.status_code != 200:
        pytest.skip("login ops gagal")
    tok = r.json()["token"]
    h = hashlib.sha256(tok.encode()).hexdigest()
    assert db.sessions.find_one({"token": tok}) is None
    assert db.sessions.find_one({"token_hash": h}) is not None
    uid = db.users.find_one({"email": "ops@demo.local"})["id"]
    legacy = f"sess_legacy{_tag()}{random.randint(10**8, 10**9)}"
    exp = datetime.now(timezone.utc) + timedelta(days=1)
    db.sessions.insert_one({"token": legacy, "user_id": uid, "created_at": exp.isoformat(),
                            "expires_at": exp.isoformat(), "expires_dt": exp})
    try:
        hdr = {"Authorization": f"Bearer {legacy}"}
        assert requests.get(f"{API}/auth/me", headers=hdr, timeout=20).status_code == 200
        doc = db.sessions.find_one({"token_hash": hashlib.sha256(legacy.encode()).hexdigest()})
        assert doc is not None and "token" not in doc
        assert requests.get(f"{API}/auth/me", headers=hdr, timeout=20).status_code == 200
        assert requests.post(f"{API}/auth/logout", headers=hdr, timeout=20).status_code == 200
        assert requests.get(f"{API}/auth/me", headers=hdr, timeout=20).status_code == 401
    finally:
        db.sessions.delete_many({"$or": [{"token": legacy},
                                         {"token_hash": hashlib.sha256(legacy.encode()).hexdigest()}]})


class _Req:
    def __init__(self, peer, xff=None):
        self.client = type("C", (), {"host": peer})()
        self.headers = {"x-forwarded-for": xff} if xff else {}


def test_client_ip_only_trusts_forwarded_for_from_trusted_proxy(monkeypatch):
    """S-07/S-13: IP dulu diambil dari hop pertama X-Forwarded-For kiriman SIAPA PUN (lolos batas laju,
    jejak audit palsu, kunci akun orang lain). Kini header hanya dipercaya dari proxy tepercaya."""
    from services.ratelimit import client_ip
    monkeypatch.delenv("TRUSTED_PROXY", raising=False)
    assert client_ip(_Req("203.0.113.5", "1.2.3.4")) == "203.0.113.5"
    monkeypatch.setenv("TRUSTED_PROXY", "private")
    assert client_ip(_Req("203.0.113.5", "1.2.3.4")) == "203.0.113.5"       # peer publik: abaikan XFF
    assert client_ip(_Req("172.18.0.3", "1.2.3.4")) == "1.2.3.4"           # Caddy di jaringan Docker
    # klien memalsukan hop kiri; proxy menambahkan IP asli di kanan → yang dipakai IP asli
    assert client_ip(_Req("10.0.0.2", "6.6.6.6, 1.2.3.4, 10.0.0.9")) == "1.2.3.4"
    monkeypatch.setenv("TRUSTED_PROXY", "10.0.0.0/8")
    assert client_ip(_Req("172.18.0.3", "1.2.3.4")) == "172.18.0.3"


def test_password_spray_from_one_ip_is_blocked():
    """S-07: satu IP mencoba banyak akun berbeda (password spray) dulu tidak dibatasi sama sekali."""
    db = _db()
    ip = _fake_ip()  # uvicorn dev mempercayai XFF dari localhost → IP uji terisolasi dari tes lain
    hdr = {"X-Forwarded-For": ip}
    tag = _tag()
    try:
        first = requests.post(f"{API}/auth/login", headers=hdr, timeout=20,
                              json={"email": f"spray0.{tag}@x.test", "password": "salahsalah"})
        assert first.status_code == 401
        if not db.login_failures.find_one({"key": f"login-ip:{ip}"}):
            pytest.skip("backend tidak berjalan di belakang proxy lokal (IP uji tak bisa diisolasi)")
        for i in range(1, 10):
            assert requests.post(f"{API}/auth/login", headers=hdr, timeout=20,
                                 json={"email": f"spray{i}.{tag}@x.test", "password": "salahsalah"}).status_code == 401
        r = requests.post(f"{API}/auth/login", headers=hdr, timeout=20,
                          json={"email": "owner@demo.local", "password": DEMO_PW})
        assert r.status_code == 429, r.text
        # IP lain tidak terdampak
        assert requests.post(f"{API}/auth/login", headers={"X-Forwarded-For": _fake_ip()}, timeout=20,
                             json={"email": "owner@demo.local", "password": DEMO_PW}).status_code == 200
    finally:
        db.login_failures.delete_many({"key": {"$regex": f"^login(-ip|-acct)?:.*{tag}|^login-ip:{ip}$"}})
        db.login_failures.delete_many({"key": f"login-ip:{ip}"})


# ----------------------------------------------------------------------------------------- S-13
def test_erp_booking_create_patch_and_payout_patch_are_audited():
    """S-13: buat booking ERP, PATCH booking, dan PATCH payout dulu tanpa satu pun entri audit."""
    db = _db()
    owner = _login("owner@demo.local")
    cust = db.customers.find_one({}, {"_id": 0})
    veh = list(db.vehicles.find({}, {"_id": 0}))
    bk = None
    for i, v in enumerate(veh):
        day = random.randint(1, 27)
        r = requests.post(f"{API}/bookings", headers=owner, timeout=20, json={
            "customer_id": cust["id"], "vehicle_id": v["id"], "base_price": 1000000,
            "start_datetime": f"2035-03-{day:02d}T01:00:00+00:00",
            "end_datetime": f"2035-03-{day:02d}T11:00:00+00:00"})
        if r.ok:
            bk = r.json()
            break
    assert bk, "tak ada armada kosong"
    tag = _tag()
    payout = {"id": f"dpo_{tag}", "driver_id": "drv_x", "driver_name": "Uji", "status": "draft",
              "bonuses": [], "deductions": [], "notes": "", "gross": 100000, "bonus_total": 0,
              "deduction_total": 0, "total": 100000, "items": [], "created_at": "2035-01-01T00:00:00+00:00"}
    db.driver_payouts.insert_one(dict(payout))
    try:
        doc = _wait_audit(db, {"entity_type": "booking", "entity_id": bk["id"], "action": "create"})
        assert doc and doc.get("actor_role") == "owner" and doc.get("ip"), doc
        assert requests.patch(f"{API}/bookings/{bk['id']}", headers=owner, timeout=20,
                              json={"notes": f"catatan {tag}"}).status_code == 200
        doc = _wait_audit(db, {"entity_type": "booking", "entity_id": bk["id"], "action": "update"})
        assert doc and doc["after"].get("notes") == f"catatan {tag}"
        r = requests.patch(f"{API}/payroll/payouts/{payout['id']}", headers=owner, timeout=20,
                           json={"bonuses": [{"label": "lembur", "amount": 50000}]})
        assert r.status_code == 200, r.text
        doc = _wait_audit(db, {"entity_type": "driver_payout", "entity_id": payout["id"], "action": "update"})
        assert doc and doc["before"].get("total") == 100000 and doc["after"].get("total") == r.json()["total"]
        assert doc["after"]["bonuses"] == [{"label": "lembur", "amount": 50000.0}]
    finally:
        db.bookings.delete_one({"id": bk["id"]})
        db.driver_payouts.delete_one({"id": payout["id"]})


def test_exports_and_bulk_pii_reads_are_audited():
    """S-13: ekspor keuangan/laporan & baca massal PII dulu 0 entri audit (T13)."""
    db = _db()
    ops = _login("ops@demo.local")
    since = datetime.now(timezone.utc).isoformat()
    r = requests.get(f"{API}/finance/export", headers=ops, timeout=30)
    assert r.status_code == 200, r.text
    doc = _wait_audit(db, {"action": "export", "entity_id": "/api/finance/export", "timestamp": {"$gte": since}})
    assert doc and doc.get("actor_role") == "ops_admin"
    assert requests.get(f"{API}/customers", headers=ops, timeout=20).status_code == 200
    window = (datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat()
    assert _wait_audit(db, {"action": "bulk_read", "entity_id": "/api/customers", "actor_role": "ops_admin",
                            "timestamp": {"$gte": window}})


# ----------------------------------------------------------------------------------------- S-15
def test_uploads_mount_serves_only_public_folders_and_pod_requires_login():
    """S-15: dulu seluruh folder uploads (POD, media privat, gambar dokumen lama) tersaji tanpa login."""
    up = ROOT / "backend" / "uploads"
    tag = _tag()
    pod = up / "pod" / f"{tag}_{random.randint(10**6, 10**7)}.png"
    media = up / "media" / f"{tag}.png"
    pod.parent.mkdir(parents=True, exist_ok=True)
    media.parent.mkdir(parents=True, exist_ok=True)
    pod.write_bytes(_png())
    media.write_bytes(_png())
    try:
        assert requests.get(f"{API}/uploads/pod/{pod.name}", timeout=20).status_code == 401
        assert requests.get(f"{API}/uploads/media/{media.name}", timeout=20).status_code == 404
        owner = _login("owner@demo.local")
        r = requests.get(f"{API}/uploads/pod/{pod.name}", headers=owner, timeout=20)
        assert r.status_code == 200 and r.headers.get("cache-control") == "private, no-store"
        assert requests.get(f"{API}/uploads/pod/..%2F..%2Fserver.py", headers=owner, timeout=20).status_code == 404
        cms = next((p for p in (up / "cms").glob("*.png")), None) if (up / "cms").is_dir() else None
        if cms:  # konten situs lama tetap publik
            assert requests.get(f"{API}/uploads/cms/{cms.name}", timeout=20).status_code == 200
    finally:
        pod.unlink(missing_ok=True)
        media.unlink(missing_ok=True)


# ----------------------------------------------------------------------------------------- S-18
def test_request_body_size_is_limited():
    """S-18: tanpa batas ukuran body — multipart di-spool & dibaca penuh sebelum cek apa pun."""
    big = b"x" * (10 * 1024 * 1024 + 16)
    r = requests.post(f"{API}/auth/login", data=big, headers={"Content-Type": "application/json"}, timeout=60)
    assert r.status_code == 413

    def chunks():  # tanpa Content-Length (chunked) → dihitung saat dibaca
        for _ in range(11):
            yield b"y" * (1024 * 1024)
    r = requests.post(f"{API}/auth/login", data=chunks(), headers={"Content-Type": "application/json"}, timeout=60)
    assert r.status_code == 413
    assert requests.post(f"{API}/auth/login", json={"email": "a@b.c", "password": "x"},
                         timeout=20).status_code in (401, 422)


# ----------------------------------------------------------------------------------------- S-17
def test_security_headers_and_cors_not_wildcard():
    """S-17: dulu tanpa X-Frame-Options/nosniff di API; CORS '*' walau PUBLIC_SITE_URL diset."""
    r = requests.get(f"{API}/", timeout=20)
    assert r.headers.get("x-frame-options") == "SAMEORIGIN"
    assert r.headers.get("x-content-type-options") == "nosniff"
    site = (ENV.get("PUBLIC_SITE_URL") or "").rstrip("/")
    if not site or (ENV.get("CORS_ORIGINS") or "*") != "*":
        pytest.skip("CORS uji butuh CORS_ORIGINS='*' + PUBLIC_SITE_URL (pola backend uji)")
    pre = {"Access-Control-Request-Method": "POST"}
    bad = requests.options(f"{API}/auth/login", headers={**pre, "Origin": "https://evil.example"}, timeout=20)
    assert bad.headers.get("access-control-allow-origin") not in ("*", "https://evil.example")
    ok = requests.options(f"{API}/auth/login", headers={**pre, "Origin": site}, timeout=20)
    assert ok.headers.get("access-control-allow-origin") == site


def test_wa_webhook_requires_signature_vault_secrets_and_owner_only_config():
    """S-17/S-09/S-16: webhook Meta dulu menerima payload TANPA tanda tangan bila app_secret kosong,
    menerima verify_token bawaan "rahaza-wa-verify", token/app_secret disimpan plaintext di settings,
    dan marketing boleh mengganti kredensial/penyedia WA."""
    db = _db()
    owner = _login("owner@demo.local")
    mkt = _login("marketing@demo.local")
    orig = db.settings.find_one({"key": "wa_config"}, {"_id": 0})
    try:
        assert requests.patch(f"{API}/wa/config", headers=mkt, timeout=20, json={"provider": "mock"}).status_code == 403
        assert requests.post(f"{API}/wa/openwa/restart", headers=mkt, timeout=20).status_code == 403
        assert requests.get(f"{API}/wa/config", headers=mkt, timeout=20).json().get("can_edit") is False
        # provider meta tanpa app_secret → webhook ditolak
        db.settings.update_one({"key": "wa_config"}, {"$set": {"key": "wa_config", "value": {
            "provider": "meta_cloud", "meta": {"phone_number_id": "1", "verify_token": ""}}}}, upsert=True)
        body = json.dumps({"from": "6281200000000", "text": "halo"}).encode()
        assert requests.post(f"{API}/wa/webhook", data=body, timeout=20).status_code == 403
        assert requests.get(f"{API}/wa/webhook", timeout=20, params={
            "hub.mode": "subscribe", "hub.verify_token": "rahaza-wa-verify", "hub.challenge": "x"}).status_code == 403
        secret = f"appsecret-{_tag()}"
        r = requests.patch(f"{API}/wa/config", headers=owner, timeout=20,
                           json={"provider": "meta_cloud", "meta": {"app_secret": secret, "access_token": "tok-uji"}})
        if r.status_code == 400:
            assert "SETTINGS_ENCRYPTION_KEY_B64" in r.text  # fail-closed tanpa kunci vault
            stored = db.settings.find_one({"key": "wa_config"})["value"]["meta"]
            assert "app_secret" not in stored or not stored.get("app_secret")
            pytest.skip("backend tanpa kunci vault — jalur simpan terenkripsi tidak bisa diuji")
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["meta"]["app_secret_set"] and out["meta"]["access_token_set"]
        vt = out["meta"]["verify_token"]
        assert vt and vt != "rahaza-wa-verify"  # dibuat acak
        stored = db.settings.find_one({"key": "wa_config"})["value"]["meta"]
        assert "app_secret" not in stored and "access_token" not in stored
        assert stored.get("app_secret_enc") and stored.get("access_token_enc")
        assert secret not in json.dumps(stored)
        sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        assert requests.post(f"{API}/wa/webhook", data=body, timeout=20,
                             headers={"X-Hub-Signature-256": "sha256=00"}).status_code == 403
        assert requests.post(f"{API}/wa/webhook", data=body, timeout=20,
                             headers={"X-Hub-Signature-256": sig}).status_code == 200
        assert requests.get(f"{API}/wa/webhook", timeout=20, params={
            "hub.mode": "subscribe", "hub.verify_token": vt, "hub.challenge": "ok123"}).text == "ok123"
    finally:
        if orig:
            db.settings.replace_one({"key": "wa_config"}, orig, upsert=True)
        else:
            db.settings.delete_one({"key": "wa_config"})


def test_legacy_plaintext_wa_token_migrates_to_vault(monkeypatch):
    """S-09: token WA Meta lama plaintext di settings dipindah ke vault saat startup (sekali)."""
    db = _db()
    orig = db.settings.find_one({"key": "wa_config"}, {"_id": 0})
    monkeypatch.setenv("SETTINGS_ENCRYPTION_KEY_B64", base64.b64encode(os.urandom(32)).decode())
    db.settings.update_one({"key": "wa_config"}, {"$set": {"key": "wa_config", "value": {
        "provider": "meta_cloud", "meta": {"phone_number_id": "9", "access_token": "plain-tok",
                                           "app_secret": "plain-sec", "verify_token": "rahaza-wa-verify"}}}},
        upsert=True)
    try:
        from services import whatsapp as wa
        assert _run(wa.migrate_meta_secrets) is True
        meta = db.settings.find_one({"key": "wa_config"})["value"]["meta"]
        assert "access_token" not in meta and "app_secret" not in meta
        assert meta["verify_token"] != "rahaza-wa-verify"
        cfg = _run(wa.get_config)
        assert cfg["meta"]["access_token"] == "plain-tok" and cfg["meta"]["app_secret"] == "plain-sec"
        assert _run(wa.migrate_meta_secrets) is False  # idempoten
    finally:
        if orig:
            db.settings.replace_one({"key": "wa_config"}, orig, upsert=True)
        else:
            db.settings.delete_one({"key": "wa_config"})


# ----------------------------------------------------------------------------------------- S-12
def test_status_token_expires_and_lookup_is_limited_per_code():
    """S-12: token status dulu berlaku selamanya; lookup kode+telepon hanya dibatasi per IP."""
    db = _db()
    tag = _tag()
    now = datetime.now(timezone.utc)
    old = {"id": f"bk_{tag}o", "code": f"TSO-{tag}".upper(), "status": "completed", "customer_name": "Uji",
           "contact_phone": "081299990000", "public_token": f"tok{tag}oldxxxxxxxxxx",
           "start_datetime": (now - timedelta(days=42)).isoformat(),
           "end_datetime": (now - timedelta(days=40)).isoformat(), "total_amount": 1, "source": "web_booking"}
    new = {**old, "id": f"bk_{tag}n", "code": f"TSN-{tag}".upper(), "public_token": f"tok{tag}newxxxxxxxxxx",
           "status": "confirmed", "start_datetime": (now + timedelta(days=3)).isoformat(),
           "end_datetime": (now + timedelta(days=4)).isoformat()}
    db.bookings.insert_many([dict(old), dict(new)])
    try:
        assert requests.get(f"{API}/public/booking/{old['code']}", params={"token": old["public_token"]},
                            timeout=20).status_code == 404
        assert requests.get(f"{API}/public/booking/{new['code']}", params={"token": new["public_token"]},
                            timeout=20).status_code == 200
        r = requests.post(f"{API}/public/booking/lookup", timeout=20,
                          json={"code": old["code"], "phone": old["contact_phone"]},
                          headers={"X-Forwarded-For": _fake_ip()})
        assert r.status_code == 404
        for i in range(10):  # IP berganti tiap percobaan — dulu tidak pernah dibatasi
            requests.post(f"{API}/public/booking/lookup", timeout=20,
                          json={"code": new["code"], "phone": f"0812000{i:05d}"},
                          headers={"X-Forwarded-For": _fake_ip()})
        r = requests.post(f"{API}/public/booking/lookup", timeout=20,
                          json={"code": new["code"], "phone": new["contact_phone"]},
                          headers={"X-Forwarded-For": _fake_ip()})
        assert r.status_code == 429, r.text
    finally:
        db.bookings.delete_many({"id": {"$in": [old["id"], new["id"]]}})
        db.login_failures.delete_many({"key": {"$in": [f"lookup-code:{old['code']}", f"lookup-code:{new['code']}"]}})


# ----------------------------------------------------------------------------------------- S-14
def test_broadcast_and_campaign_only_reach_contacts_with_recorded_consent():
    """S-14: siaran & kampanye dulu hanya melewati opt-out → kontak tanpa persetujuan ikut dikirimi."""
    db = _db()
    owner = _login("owner@demo.local")
    tag = _tag()
    leads = [{"id": f"led_{tag}{i}", "customer_name": f"Uji {i}", "phone": f"08123{tag[-5:]}{i}",
              "source": f"src{tag}", "stage": "new", "marketing_consent": c, "created_at": "2035-01-01"}
             for i, c in enumerate((True, False))] + [
             {"id": f"led_{tag}9", "customer_name": "Uji tanpa field", "phone": "081200000009",
              "source": f"src{tag}", "stage": "new", "created_at": "2035-01-01"}]
    db.leads.insert_many([dict(x) for x in leads])
    bid = None
    try:
        r = requests.post(f"{API}/broadcasts", headers=owner, timeout=20,
                          json={"title": f"Uji {tag}", "message": "Promo", "segment_source": f"src{tag}"})
        assert r.status_code == 200, r.text
        bid = r.json()["id"]
        assert r.json()["recipients_count"] == 1
        from services import campaigns as cmp
        n, members = _run(lambda db_: cmp._members_for(db_, {"audience": "lead", "segment_snapshot": {
            "audience": "lead", "criteria": {"source": f"src{tag}"}}}))
        assert [m["target_id"] for m in members] == [f"led_{tag}0"]
    finally:
        db.leads.delete_many({"id": {"$in": [x["id"] for x in leads]}})
        if bid:
            db.broadcasts.delete_one({"id": bid})


def test_consent_is_never_assumed():
    """S-14: lead-ads, klik-iklan-WA, dan konversi booking tanpa lead dulu dianggap setuju (True)."""
    from services.ads import parse_lead_payload
    from services.conversion_hooks import _consent_of
    assert parse_lead_payload("meta", {"name": "A", "phone": "0812"})["marketing_consent"] is False
    assert parse_lead_payload("meta", {"field_data": [{"name": "persetujuan", "values": ["Ya"]}],
                                       "phone": "0812"})["marketing_consent"] is True
    assert _consent_of(None, {}) is False
    assert _consent_of(None, {"marketing_consent": True}) is True
    assert _consent_of({"marketing_consent": False}, {"marketing_consent": True}) is False
    src = (ROOT / "backend" / "services" / "whatsapp.py").read_text()
    assert '"marketing_consent": True' not in src


def test_owner_can_export_and_anonymize_customer_data():
    """S-14: tidak ada alat hak subjek data (ekspor/hapus) — DELETE customer hanya bila tanpa booking."""
    db = _db()
    owner = _login("owner@demo.local")
    mkt = _login("marketing@demo.local")
    tag = _tag()
    cid, bkid, cvid = f"cus_{tag}", f"bk_{tag}", f"cnv_{tag}"
    phone = f"0819{random.randint(10**7, 10**8 - 1)}"
    db.customers.insert_one({"id": cid, "name": f"Pelanggan {tag}", "phone": phone, "email": f"{tag}@x.test",
                             "address": "Jl. Rahasia 1", "notes": "VIP", "created_at": "2035-01-01"})
    db.bookings.insert_one({"id": bkid, "code": f"TSA-{tag}".upper(), "customer_id": cid, "status": "completed",
                            "customer_name": f"Pelanggan {tag}", "contact_phone": phone, "total_amount": 2000000,
                            "public_token": f"tok{tag}xxxxxxxxxxxx", "start_datetime": "2035-01-01T00:00:00+00:00",
                            "end_datetime": "2035-01-02T00:00:00+00:00"})
    db.conversations.insert_one({"id": cvid, "channel": "web", "customer_id": cid, "contact_name": f"Pelanggan {tag}",
                                 "contact_phone": phone, "chat_token": f"ct{tag}", "created_at": "2035-01-01"})
    db.messages.insert_one({"id": f"msg_{tag}", "conversation_id": cvid, "sender": "customer",
                            "body": "nomor KTP saya 3201xxxx", "internal": False, "created_at": "2035-01-01"})
    try:
        assert requests.get(f"{API}/privacy/customers/{cid}/export", headers=mkt, timeout=20).status_code == 403
        r = requests.get(f"{API}/privacy/customers/{cid}/export", headers=owner, timeout=20)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["customer"]["phone"] == phone and data["bookings"][0]["id"] == bkid
        assert data["messages"][0]["body"].startswith("nomor KTP")
        assert "public_token" not in json.dumps(data) and "chat_token" not in json.dumps(data)
        assert _wait_audit(db, {"action": "export", "entity_type": "customer_pii", "entity_id": cid})
        assert requests.post(f"{API}/privacy/customers/{cid}/anonymize", headers=owner, json={},
                             timeout=20).status_code == 400
        r = requests.post(f"{API}/privacy/customers/{cid}/anonymize", headers=owner,
                          json={"confirm": "ANONIMKAN"}, timeout=20)
        assert r.status_code == 200, r.text
        c = db.customers.find_one({"id": cid})
        assert c["phone"] == "" and c["email"] == "" and c["address"] == "" and c["name"].startswith("Anonim-")
        b = db.bookings.find_one({"id": bkid})
        assert b["customer_name"] == c["name"] and b["total_amount"] == 2000000 and "public_token" not in b
        assert "KTP" not in db.messages.find_one({"id": f"msg_{tag}"})["body"]
        assert db.conversations.find_one({"id": cvid})["contact_phone"] == ""
    finally:
        db.customers.delete_one({"id": cid})
        db.bookings.delete_one({"id": bkid})
        db.conversations.delete_one({"id": cvid})
        db.messages.delete_many({"conversation_id": cvid})


def test_retention_job_is_disabled_by_default_and_purges_only_when_enabled():
    """S-14: GPS/event/notifikasi disimpan selamanya. Retensi kini ada, DEFAULT NONAKTIF (KP-12)."""
    db = _db()
    owner = _login("owner@demo.local")
    orig = db.settings.find_one({"key": "privacy_retention"}, {"_id": 0})
    db.settings.delete_one({"key": "privacy_retention"})
    tag = _tag()
    old_ts = (datetime.now(timezone.utc) - timedelta(days=200)).isoformat()
    db.locations.insert_one({"id": f"loc_{tag}", "vehicle_id": "veh_x", "lat": 0, "lng": 0, "timestamp": old_ts})
    db.events.insert_one({"id": f"evt_{tag}", "type": "lead.created", "payload": {"phone": "0812"},
                          "created_at": (datetime.now(timezone.utc) - timedelta(days=400)).isoformat()})
    try:
        r = requests.get(f"{API}/privacy/retention", headers=owner, timeout=20)
        assert r.status_code == 200 and r.json()["enabled"] is False
        from services.privacy import run_retention
        assert _run(run_retention).get("skipped")  # jalur scheduler: nonaktif = tidak menghapus apa pun
        assert db.locations.find_one({"id": f"loc_{tag}"})
        assert requests.post(f"{API}/privacy/retention/run", headers=owner, json={"dry_run": False},
                             timeout=20).status_code == 400
        assert requests.put(f"{API}/privacy/retention", headers=owner, json={"gps_days": 5},
                            timeout=20).status_code == 400  # minimal 30 hari
        assert requests.put(f"{API}/privacy/retention", headers=owner, json={"enabled": True},
                            timeout=20).json()["enabled"] is True
        r = requests.post(f"{API}/privacy/retention/run", headers=owner, json={"dry_run": False}, timeout=20)
        assert r.status_code == 200 and r.json()["gps"] >= 1
        assert db.locations.find_one({"id": f"loc_{tag}"}) is None
        ev = db.events.find_one({"id": f"evt_{tag}"})
        assert ev and ev["payload"] == {} and ev.get("payload_purged_at")  # dedupe tetap, PII hilang
    finally:
        db.locations.delete_one({"id": f"loc_{tag}"})
        db.events.delete_one({"id": f"evt_{tag}"})
        db.settings.delete_one({"key": "privacy_retention"})
        if orig:
            db.settings.insert_one(orig)


# ----------------------------------------------------------------------------------------- S-16
def test_marketing_promo_cap_and_chat_token_hidden_from_admin():
    """S-16: marketing dulu bisa membuat promo 100%; chat_token pelanggan terkirim ke admin."""
    db = _db()
    owner = _login("owner@demo.local")
    mkt = _login("marketing@demo.local")
    tag = _tag().upper()
    made = []
    try:
        r = requests.post(f"{API}/content/promos", headers=mkt, timeout=20, json={
            "code": f"M80{tag}", "title": "Uji", "discount_type": "percent", "discount_value": 80, "active": False})
        assert r.status_code == 403, r.text
        r = requests.post(f"{API}/content/promos", headers=mkt, timeout=20, json={
            "code": f"M40{tag}", "title": "Uji", "discount_type": "percent", "discount_value": 40, "active": False})
        assert r.status_code == 200, r.text
        made.append(r.json()["id"])
        assert requests.put(f"{API}/content/promos/{made[-1]}", headers=mkt, timeout=20,
                            json={"discount_value": 90}).status_code == 403
        r = requests.post(f"{API}/content/promos", headers=owner, timeout=20, json={
            "code": f"O80{tag}", "title": "Uji", "discount_type": "percent", "discount_value": 80, "active": False})
        assert r.status_code == 200, r.text
        made.append(r.json()["id"])
        assert requests.put(f"{API}/governance/promo-policy", headers=mkt, timeout=20,
                            json={"max_percent_non_owner": 100}).status_code == 403
        convs = requests.get(f"{API}/conversations", headers=owner, timeout=20).json()
        rows = convs if isinstance(convs, list) else (convs.get("items") or convs.get("data") or [])
        assert rows and all("chat_token" not in c for c in rows)
        web = db.conversations.find_one({"chat_token": {"$type": "string"}}, {"_id": 0, "id": 1})
        if web:
            assert "chat_token" not in requests.get(f"{API}/conversations/{web['id']}", headers=owner,
                                                    timeout=20).text
    finally:
        db.promos.delete_many({"id": {"$in": made}})


# ----------------------------------------------------------------------------------------- S-04
def test_signature_and_stamp_images_private_logo_public():
    """S-04 sisa: gambar dokumen (TTD/cap/logo) dulu SEMUA tersaji publik via /api/public/media/{id}."""
    db = _db()
    owner = _login("owner@demo.local")
    made = []
    try:
        ids = {}
        for role in ("signature", "logo"):
            r = requests.post(f"{API}/doc-assets", headers=owner, timeout=20, data={"role": role},
                              files={"file": ("x.png", _png(), "image/png")})
            assert r.status_code == 200, r.text
            made.append(r.json())
            ids[role] = r.json()
        sig, logo = ids["signature"], ids["logo"]
        assert "sig=" in sig["url"] and "sig=" not in logo["url"]
        raw_sig = sig["url"].split("?")[0]
        base = API[:-4]
        assert requests.get(f"{base}{raw_sig}", timeout=20).status_code == 404
        r = requests.get(f"{base}{sig['url']}", timeout=20)
        assert r.status_code == 200 and r.headers.get("cache-control") == "private, no-store"
        assert requests.get(f"{base}{logo['url']}", timeout=20).status_code == 200
        listed = {a["id"]: a for a in requests.get(f"{API}/doc-assets", headers=owner, timeout=20).json()}
        assert "sig=" in listed[sig["id"]]["url"] and requests.get(f"{base}{listed[sig['id']]['url']}",
                                                                    timeout=20).status_code == 200
    finally:
        from services import media_store as ms
        for rec in made:
            m = db.media_assets.find_one({"id": rec.get("media_id")}) or {}
            for p in (m.get("storage_path"), m.get("thumb_path")):
                if p:
                    try:
                        ms.remove(p)
                    except Exception:  # noqa: BLE001
                        pass
            db.media_assets.delete_one({"id": rec.get("media_id")})
            db.doc_assets.delete_one({"id": rec.get("id")})


def test_legacy_doc_asset_roles_backfilled_from_layout():
    """S-04: aset dokumen lama tanpa peran → peran diisi dari pemakaian di layout (TTD = privat)."""
    db = _db()
    tag = _tag()
    lay_code = f"__uji_{tag}"
    db.doc_assets.insert_many([{"id": f"dimg_{tag}s", "media_id": f"med_{tag}s", "url": f"/api/public/media/med_{tag}s"},
                               {"id": f"dimg_{tag}l", "media_id": f"med_{tag}l", "url": f"/api/public/media/med_{tag}l"}])
    db.media_assets.insert_many([{"id": f"med_{tag}s", "source": "documents", "deleted": False},
                                 {"id": f"med_{tag}l", "source": "documents", "deleted": False}])
    db.document_layouts.insert_one({"id": f"dl_{tag}", "code": lay_code, "layout": {
        "brand": {"logo_file_id": f"dimg_{tag}l"}, "signatures": [{"sign_file_id": f"dimg_{tag}s"}]}})
    try:
        from services.media_lib import backfill_doc_roles, is_private_media
        _run(backfill_doc_roles)
        assert db.doc_assets.find_one({"id": f"dimg_{tag}s"})["role"] == "signature"
        assert db.doc_assets.find_one({"id": f"dimg_{tag}l"})["role"] == "logo"
        assert is_private_media(db.media_assets.find_one({"id": f"med_{tag}s"})) is True
        assert is_private_media(db.media_assets.find_one({"id": f"med_{tag}l"})) is False
        assert requests.get(f"{API}/public/media/med_{tag}s", timeout=20).status_code == 404
    finally:
        db.doc_assets.delete_many({"id": {"$in": [f"dimg_{tag}s", f"dimg_{tag}l"]}})
        db.media_assets.delete_many({"id": {"$in": [f"med_{tag}s", f"med_{tag}l"]}})
        db.document_layouts.delete_one({"code": lay_code})
