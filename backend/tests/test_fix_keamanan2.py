"""Regresi perbaikan domain KEAMANAN ronde 2 (audit data 2026-12-16, sisa S-07/S-09/S-12/S-13/S-17/S-18).

Pola sama dgn test_fix_keamanan.py / test_audit_fixes_r6b.py: butuh backend hidup + seed demo. Ekspektasi
terbalik — tiap tes menyebut perilaku lama yang rusak dan memastikan perilaku baru. Data uji ber-id acak,
dibersihkan di finally. IP uji diisolasi lewat X-Forwarded-For (uvicorn dev mempercayai XFF dari localhost).
"""
import asyncio
import json
import logging
import os
import random
import re
import subprocess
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


def _login(email, ip=None):
    try:
        r = requests.post(f"{API}/auth/login", json={"email": email, "password": DEMO_PW}, timeout=20,
                          headers={"X-Forwarded-For": ip} if ip else None)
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
    return f"kmb{random.randint(10000, 99999)}"


def _fake_ip():
    return f"198.51.{random.randint(101, 199)}.{random.randint(2, 250)}"


def _wait(fn, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.15)
    return None


def _booking(tag, **extra):
    now = datetime.now(timezone.utc)
    doc = {"id": f"bk_{tag}", "code": f"TK2-{tag}".upper(), "status": "confirmed", "customer_id": f"cus_{tag}",
           "customer_name": f"Uji {tag}", "contact_phone": "081277770000", "public_token": f"tok{tag}secretxxxxxx",
           "start_datetime": (now + timedelta(days=5)).isoformat(),
           "end_datetime": (now + timedelta(days=6)).isoformat(), "total_amount": 1500000, "paid_amount": 0,
           "source": "web_booking", "service": "daily_rental"}
    doc.update(extra)
    return doc


# ----------------------------------------------------------------------------------------- S-12
def test_public_token_hidden_from_erp_responses_and_ops_get_link_endpoint():
    """S-12: `public_token` (kredensial halaman status pelanggan) dulu ikut GET /api/bookings & detail
    — juga ke peran lain. Kini dibuang dari respons ERP; ops memintanya lewat endpoint beraudit."""
    db = _db()
    owner = _login("owner@demo.local")
    mkt = _login("marketing@demo.local")
    tag = _tag()
    bk = _booking(tag)
    db.bookings.insert_one(dict(bk))
    try:
        r = requests.get(f"{API}/bookings", params={"customer_id": bk["customer_id"]}, headers=owner, timeout=20)
        assert r.status_code == 200, r.text
        assert [b["id"] for b in r.json()] == [bk["id"]]
        assert bk["public_token"] not in r.text and "public_token" not in r.json()[0]
        r = requests.get(f"{API}/bookings/{bk['id']}", headers=owner, timeout=20)
        assert r.status_code == 200 and bk["public_token"] not in r.text
        r = requests.get(f"{API}/dispatch/{bk['id']}/detail", headers=owner, timeout=20)
        if r.status_code == 200:
            assert bk["public_token"] not in r.text

        assert requests.get(f"{API}/bookings/{bk['id']}/public-link", headers=mkt, timeout=20).status_code == 403
        r = requests.get(f"{API}/bookings/{bk['id']}/public-link", headers=owner, timeout=20)
        assert r.status_code == 200, r.text
        link = r.json()
        assert link["token"] == bk["public_token"] and link["expired"] is False
        assert link["path"] == f"/booking/status?code={bk['code']}&token={bk['public_token']}"
        assert _wait(lambda: db.audit_logs.find_one({"action": "share_link", "entity_id": bk["id"]}))

        # ensure_token dgn dokumen hasil safe_doc (tanpa token) dulu MENIMPA token → tautan WA pelanggan mati.
        from core_utils import safe_doc
        from services import booking_public as bp
        stripped = safe_doc(db.bookings.find_one({"id": bk["id"]}, {"_id": 0}))
        assert "public_token" not in stripped
        assert _run(lambda d: bp.ensure_token(d, stripped)) == bk["public_token"]
        assert db.bookings.find_one({"id": bk["id"]})["public_token"] == bk["public_token"]

        r = requests.post(f"{API}/bookings/{bk['id']}/public-link/rotate", headers=owner, timeout=20)
        assert r.status_code == 200, r.text
        new_tok = r.json()["token"]
        assert new_tok and new_tok != bk["public_token"]
        assert requests.get(f"{API}/public/booking/{bk['code']}", params={"token": bk["public_token"]},
                            timeout=20).status_code == 404
        # S-17: token lewat header (tidak tercatat di log akses); `?token=` lama tetap diterima.
        assert requests.get(f"{API}/public/booking/{bk['code']}", headers={"X-Status-Token": new_tok},
                            timeout=20).status_code == 200
        assert requests.get(f"{API}/public/booking/{bk['code']}", params={"token": new_tok},
                            timeout=20).status_code == 200
    finally:
        db.bookings.delete_many({"id": bk["id"]})
        db.audit_logs.delete_many({"entity_id": bk["id"]})


# ----------------------------------------------------------------------------------------- S-13
def test_audit_entries_are_hash_chained_and_tampering_is_detected():
    """S-13: jejak audit dulu bisa diubah/dihapus/disisipkan langsung di DB tanpa jejak. Kini rantai hash
    (`seq`/`prev_hash`/`hash`) + GET /api/audit-logs/verify (owner) menunjuk entri yang rusak."""
    db = _db()
    owner = _login("owner@demo.local")
    ops = _login("ops@demo.local")
    tag = _tag()
    from services import audit

    async def write(d):
        for i in range(3):
            # snapshot bertipe asing (set/datetime) dulu membuat insert gagal → entri hilang diam-diam
            await audit.record(d, actor={"id": "usr_test", "name": "Penguji"}, action="update",
                               entity_type="uji", entity_id=f"{tag}-{i}",
                               before={"x": i, "s": {1, 2}}, after={"x": i + 1, "t": datetime.now(timezone.utc)},
                               summary=f"uji rantai {tag} #{i}")
    _run(write)
    rows = list(db.audit_logs.find({"entity_id": {"$regex": f"^{tag}-"}}, {"_id": 0}).sort("seq", 1))
    try:
        assert len(rows) == 3 and all(isinstance(r.get("seq"), int) and len(r.get("hash", "")) == 64 for r in rows)
        assert rows[0]["after"]["x"] == 1 and isinstance(rows[0]["after"]["t"], str)
        for r in rows:
            assert audit.entry_hash(r) == r["hash"]
            prev = db.audit_logs.find_one({"seq": r["seq"] - 1}, {"_id": 0, "hash": 1})
            assert r["prev_hash"] == (prev or {}).get("hash", audit.GENESIS_HASH)
        first, last = rows[0]["seq"], rows[-1]["seq"]
        params = {"from_seq": first, "limit": last - first + 1}
        assert requests.get(f"{API}/audit-logs/verify", headers=ops, params=params, timeout=20).status_code == 403
        r = requests.get(f"{API}/audit-logs/verify", headers=owner, params=params, timeout=30)
        assert r.status_code == 200, r.text
        assert r.json()["breaks_total"] == 0 and r.json()["checked"] == last - first + 1

        mid = rows[1]
        db.audit_logs.update_one({"id": mid["id"]}, {"$set": {"summary": "diubah diam-diam"}})
        res = requests.get(f"{API}/audit-logs/verify", headers=owner, params=params, timeout=30).json()
        assert {"seq": mid["seq"], "problem": "hash_mismatch"}.items() <= res["breaks"][0].items()
        db.audit_logs.update_one({"id": mid["id"]}, {"$set": {"summary": mid["summary"]}})

        db.audit_logs.delete_one({"id": mid["id"]})
        res = requests.get(f"{API}/audit-logs/verify", headers=owner, params=params, timeout=30).json()
        assert any(b["problem"] == "missing" and b["seq"] == mid["seq"] for b in res["breaks"])
        db.audit_logs.insert_one(dict(mid))
        res = requests.get(f"{API}/audit-logs/verify", headers=owner, params=params, timeout=30).json()
        assert res["breaks_total"] == 0

        before_unchained = res["unchained_after_start"]
        db.audit_logs.insert_one({"id": f"aud_{tag}fake", "action": "login", "entity_id": f"{tag}-fake",
                                  "summary": "disisipkan langsung", "timestamp": datetime.now(timezone.utc).isoformat()})
        res = requests.get(f"{API}/audit-logs/verify", headers=owner, params=params, timeout=30).json()
        assert res["unchained_after_start"] == before_unchained + 1 and res["ok"] is False
    finally:
        db.audit_logs.delete_many({"entity_id": {"$regex": f"^{tag}-"}})


class _BrokenColl:
    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        if name == "insert_one":
            async def boom(*a, **k):
                raise RuntimeError("simulasi: database audit tidak bisa ditulis")
            return boom
        return getattr(self._real, name)


class _FlakyDB:
    def __init__(self, real):
        self._real, self.broken = real, True

    def __getattr__(self, name):
        coll = getattr(self._real, name)
        return _BrokenColl(coll) if (name == "audit_logs" and self.broken) else coll

    def __getitem__(self, name):
        return self.__getattr__(name)


def test_audit_write_failure_is_counted_notified_and_retried():
    """S-13/E-64: gagal tulis audit dulu hanya ditelan (WARNING) → jejak hilang tanpa alarm. Kini dihitung,
    owner/ops dinotifikasi, entri diantre lalu ditulis ulang saat DB pulih — aksi bisnis tetap jalan."""
    db = _db()
    tag = _tag()
    from services import audit
    hour_key = f"audit-write-failed:{datetime.now(timezone.utc).strftime('%Y%m%d%H')}"
    had_notif = db.notification_tasks.find_one({"dedupe_key": hour_key}) is not None
    health_before = (db.settings.find_one({"key": "audit_health"}) or {}).get("value", {}).get("write_failures", 0)

    async def scenario(d):
        flaky = _FlakyDB(d)
        n0 = audit.chain_status()["write_failures"]
        await audit.record(flaky, actor={"name": "Penguji"}, action="update", entity_type="uji",
                           entity_id=f"{tag}-a", summary=f"gagal dulu {tag}")  # tidak raise
        st = audit.chain_status()
        assert st["write_failures"] == n0 + 1 and st["pending_retry"] >= 1
        flaky.broken = False
        await audit.record(flaky, actor={"name": "Penguji"}, action="update", entity_type="uji",
                           entity_id=f"{tag}-b", summary=f"sesudah pulih {tag}")
        return audit.chain_status()
    try:
        st = _run(scenario)
        assert st["pending_retry"] == 0
        a = db.audit_logs.find_one({"entity_id": f"{tag}-a"})
        b = db.audit_logs.find_one({"entity_id": f"{tag}-b"})
        assert a and b and a["seq"] < b["seq"], "entri yang gagal harus ditulis ulang (urutan terjaga)"
        health = db.settings.find_one({"key": "audit_health"})["value"]
        assert health["write_failures"] == health_before + 1 and tag in health["last_failure"]
        assert db.notification_tasks.find_one({"dedupe_key": hour_key, "type": "audit_write_failed"})
    finally:
        db.audit_logs.delete_many({"entity_id": {"$in": [f"{tag}-a", f"{tag}-b"]}})
        if health_before:
            db.settings.update_one({"key": "audit_health"}, {"$set": {"value.write_failures": health_before}})
        else:
            db.settings.delete_one({"key": "audit_health"})
        if not had_notif:
            db.notification_tasks.delete_one({"dedupe_key": hour_key})


# ----------------------------------------------------------------------------------------- S-17
def test_access_logs_redact_tokens_uvicorn_and_caddy(tmp_path):
    """S-17: token status/GPS, tanda tangan media & key webhook di query string (dan token path share)
    dulu tercatat apa adanya di log akses uvicorn & Caddy."""
    from services.http_guards import AccessLogRedactor, redact_url
    assert redact_url("/api/public/booking/BK-1?token=abc&x=1") == "/api/public/booking/BK-1?token=REDACTED&x=1"
    assert redact_url("/api/gps/webhook?id=1&token=gpssecret") == "/api/gps/webhook?id=1&token=REDACTED"
    assert redact_url("/api/public/media/m?exp=1&sig=deadbeef") == "/api/public/media/m?exp=1&sig=REDACTED"
    assert redact_url("/api/wa/openwa-webhook?key=k1") == "/api/wa/openwa-webhook?key=REDACTED"
    assert redact_url("/api/wa/webhook?hub.verify_token=v&hub.challenge=9") == \
        "/api/wa/webhook?hub.verify_token=REDACTED&hub.challenge=9"
    assert redact_url("/api/public/track/tok123") == "/api/public/track/REDACTED"
    assert redact_url("/api/public/chat/ctok?x=1") == "/api/public/chat/REDACTED?x=1"
    assert redact_url("/api/bookings?limit=50&status=hold") == "/api/bookings?limit=50&status=hold"
    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                            ("1.2.3.4:5", "GET", "/api/public/booking/X?token=rahasia", "1.1", 200), None)
    assert AccessLogRedactor().filter(rec) and "rahasia" not in rec.getMessage()
    assert any(isinstance(f, AccessLogRedactor) for f in logging.getLogger("uvicorn.access").filters)

    # Caddy (mode domain): format filter dgn regex yang sama; LOG_REDACT=0 = format lama.
    script = ROOT / "deploy" / "render_caddyfile.sh"
    (tmp_path / "render_caddyfile.sh").write_text(script.read_text())
    (tmp_path / ".env").write_text("DOMAIN=example.test\nERP_DOMAIN=erp.example.test\n")
    env = {**os.environ, "CADDY_VALIDATE": "0"}
    subprocess.run(["bash", str(tmp_path / "render_caddyfile.sh")], check=True, env=env, capture_output=True)
    out = (tmp_path / "Caddyfile.generated").read_text()
    assert "format filter" in out and "request>headers>Referer regexp" in out
    m = re.search(r'request>uri regexp "([^"]+)" "\$\{1\}REDACTED"', out)
    assert m, out
    caddy_re = re.compile(m.group(1))
    assert caddy_re.sub(r"\1REDACTED", "/booking/status?code=BK-1&token=zz") == "/booking/status?code=BK-1&token=REDACTED"
    assert caddy_re.sub(r"\1REDACTED", "/schedule/abc") == "/schedule/REDACTED"
    subprocess.run(["bash", str(tmp_path / "render_caddyfile.sh")], check=True, capture_output=True,
                   env={**env, "LOG_REDACT": "0"})
    assert "format filter" not in (tmp_path / "Caddyfile.generated").read_text()


# ----------------------------------------------------------------------------------------- S-18
def test_public_rate_limit_persists_in_mongo():
    """S-18: limiter publik dulu in-memory per IP — hilang saat restart/deploy & tak berbagi antar worker.
    Kini endpoint sensitif (lookup, unggah bukti, lead, chat) dihitung di koleksi `rate_limits` (TTL)."""
    db = _db()
    ip = _fake_ip()
    from services import ratelimit
    info = db.rate_limits.index_information()
    assert any(v.get("key") == [("expire_at", 1)] and v.get("expireAfterSeconds") == 0 for v in info.values())
    bucket = int(time.time() // 60)
    try:
        # Penghitung tersimpan di DB (bukan memori proses) → setelah restart backend tetap berlaku.
        db.rate_limits.insert_one({"_id": f"booking-lookup:{ip}|60|{bucket}", "key": f"booking-lookup:{ip}",
                                   "n": 30, "expire_at": datetime.now(timezone.utc) + timedelta(minutes=3)})
        r = requests.post(f"{API}/public/booking/lookup", json={"code": "TK2-NOPE", "phone": "081200009999"},
                          headers={"X-Forwarded-For": ip}, timeout=20)
        assert r.status_code == 429, r.text
        r = requests.post(f"{API}/public/chat", json={"name": "Uji", "phone": "081200001111", "message": "halo"},
                          headers={"X-Forwarded-For": ip}, timeout=20)
        assert r.status_code != 429
        assert db.rate_limits.find_one({"key": f"chat:{ip}"})["n"] >= 1

        key = f"unit-{ip}"

        async def unit(d):
            got = [await ratelimit.allow_db(d, key, 3, 60) for _ in range(4)]
            ratelimit._HITS.clear()  # "restart": memori proses kosong — batas tetap berlaku
            got.append(await ratelimit.allow_db(d, key, 3, 60))
            return got
        assert _run(unit) == [True, True, True, False, False]
    finally:
        db.rate_limits.delete_many({"key": {"$regex": re.escape(ip)}})
        db.conversations.delete_many({"contact_phone": "081200001111", "channel": "web"})


# ----------------------------------------------------------------------------------------- S-09
def test_docker_networks_isolate_mongo_from_openwa():
    """S-09: Mongo dulu sejaringan dgn sidecar OpenWA (Chromium memproses pesan/media dari internet) →
    kompromi sidecar = baca/tulis seluruh DB. Kini jaringan terpisah; backend satu-satunya jembatan."""
    import yaml
    cfg = yaml.safe_load((ROOT / "deploy" / "docker-compose.yml").read_text())
    svc = cfg["services"]

    def nets(name):
        n = svc[name].get("networks") or ["default"]
        return set(n if isinstance(n, list) else n.keys())
    assert nets("mongo") == {"data"}
    assert nets("openwa") == {"wa"}
    assert {"default", "data", "wa"} <= nets("backend")
    assert "data" not in nets("caddy") | nets("frontend") | nets("openwa")
    assert cfg["networks"]["data"].get("internal") is True
    assert "mongo:27017" in svc["backend"]["environment"]["MONGO_URL"]  # nama host tak berubah
    assert "backend:8001" in svc["openwa"]["environment"]["OPENWA_WEBHOOK"]


# ----------------------------------------------------------------------------------------- S-07 (MFA)
def test_totp_matches_rfc6238_vector_and_rejects_replay():
    from services import mfa
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # "12345678901234567890" (RFC 6238 lampiran B)
    assert mfa.totp_at(secret, 1, digits=8) == "94287082"
    assert mfa.totp_at(secret, 37037037, digits=8) == "14050471"
    now = 1_700_000_000
    step = mfa.current_step(now)
    code = mfa.totp_at(secret, step)
    assert mfa.match_step(secret, code, -1, now=now) == step
    assert mfa.match_step(secret, code, step, now=now) is None          # replay ditolak
    assert mfa.match_step(secret, mfa.totp_at(secret, step + 5), -1, now=now) is None
    codes = mfa.new_backup_codes()
    assert len(codes) == 10 and len(set(codes)) == 10 and all(len(c) == 11 and c[5] == "-" for c in codes)
    assert mfa.hash_backup(codes[0].lower().replace("-", " ")) == mfa.hash_backup(codes[0])


def test_owner_mfa_totp_login_backup_codes_and_disable():
    """S-07: akun owner dulu hanya dilindungi kata sandi (tanpa MFA). Kini MFA TOTP opsional (default
    nonaktif): setelah aktif, login wajib kode; rahasia terenkripsi; kode cadangan sekali pakai."""
    from core_utils import hash_password
    from services import mfa
    db = _db()
    tag = _tag()
    ip = _fake_ip()
    email = f"owner.{tag}@mfa.test"
    uid = f"usr_{tag}"
    db.users.insert_one({"id": uid, "name": f"Owner {tag}", "email": email, "role": "owner", "status": "active",
                         "password_hash": hash_password(DEMO_PW), "phone": "", "created_at": "2035-01-01"})

    def login(otp=None):
        body = {"email": email, "password": DEMO_PW, **({"otp": otp} if otp else {})}
        return requests.post(f"{API}/auth/login", json=body, headers={"X-Forwarded-For": ip}, timeout=20)
    try:
        r = login()
        assert r.status_code == 200, r.text
        hdr = {"Authorization": f"Bearer {r.json()['token']}"}
        other = {"Authorization": f"Bearer {login().json()['token']}"}
        st = requests.get(f"{API}/auth/mfa", headers=hdr, timeout=20).json()
        assert st["enabled"] is False  # default NONAKTIF
        if not st["vault_ready"]:
            pytest.skip("backend tanpa kunci vault — rahasia MFA tidak bisa disimpan (fail-closed)")
        assert requests.get(f"{API}/auth/mfa", headers=_login("ops@demo.local"), timeout=20).status_code == 403
        assert requests.post(f"{API}/auth/mfa/setup", headers=hdr, json={"password": "salah-sandi"},
                             timeout=20).status_code == 403
        r = requests.post(f"{API}/auth/mfa/setup", headers=hdr, json={"password": DEMO_PW}, timeout=20)
        assert r.status_code == 200, r.text
        secret = r.json()["secret"]
        assert r.json()["otpauth_uri"].startswith("otpauth://totp/") and f"secret={secret}" in r.json()["otpauth_uri"]
        assert requests.post(f"{API}/auth/mfa/enable", headers=hdr, json={"code": "000000"},
                             timeout=20).status_code == 400
        step = mfa.current_step()
        r = requests.post(f"{API}/auth/mfa/enable", headers=hdr, json={"code": mfa.totp_at(secret, step)}, timeout=20)
        assert r.status_code == 200, r.text
        backups = r.json()["backup_codes"]
        u = db.users.find_one({"id": uid})
        assert u["mfa_enabled"] is True and u.get("mfa_secret_enc") and len(u["mfa_backup_hashes"]) == 10
        assert secret not in json.dumps(u, default=str) and backups[0] not in json.dumps(u, default=str)
        assert requests.get(f"{API}/auth/me", headers=other, timeout=20).status_code == 401  # sesi lain dicabut
        me = requests.get(f"{API}/auth/me", headers=hdr, timeout=20)
        assert me.status_code == 200 and "mfa_secret_enc" not in me.text and "mfa_backup_hashes" not in me.text
        users = requests.get(f"{API}/users", headers=hdr, timeout=20)
        assert users.status_code == 200 and "mfa_secret_enc" not in users.text

        r = login()
        assert r.status_code == 401 and r.json()["detail"]["code"] == "mfa_required"
        r = login("123456" if mfa.totp_at(secret, step + 1) != "123456" else "654321")
        assert r.status_code == 401 and r.json()["detail"]["code"] == "mfa_invalid"
        assert login(mfa.totp_at(secret, step)).status_code == 401  # kode yg sudah dipakai (replay)
        code = mfa.totp_at(secret, mfa.current_step() + 1)  # langkah berikut (toleransi jam ±1)
        r = login(code)
        assert r.status_code == 200, r.text
        assert login(code).status_code == 401  # replay ditolak
        r = login(backups[0])
        assert r.status_code == 200, r.text
        assert login(backups[0]).status_code == 401  # kode cadangan sekali pakai
        assert _wait(lambda: db.audit_logs.find_one({"action": "mfa_backup_used", "entity_id": uid}))

        assert requests.post(f"{API}/auth/mfa/disable", headers=hdr, json={"password": DEMO_PW, "code": "999999"},
                             timeout=20).status_code == 403
        r = requests.post(f"{API}/auth/mfa/disable", headers=hdr, json={"password": DEMO_PW, "code": backups[1]},
                          timeout=20)
        assert r.status_code == 200 and r.json()["enabled"] is False
        u = db.users.find_one({"id": uid})
        assert not u.get("mfa_secret_enc") and not u.get("mfa_backup_hashes")
        assert login().status_code == 200
    finally:
        db.users.delete_one({"id": uid})
        db.sessions.delete_many({"user_id": uid})
        db.login_failures.delete_many({"key": {"$regex": f"{re.escape(email)}|{uid}|{re.escape(ip)}"}})
