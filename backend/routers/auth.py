"""routers/auth.py — autentikasi (login/me/logout).
Kontrak: POST /api/auth/login -> {"token":"sess_...","user":{...}} (field = `token`).

E0/G7: rate-limit kegagalan login (anti brute-force) + migrasi transparan hash
legacy SHA256 -> bcrypt saat login berhasil.
E0/G3: audit login berhasil/gagal/diblokir/ditolak + logout.
"""
import asyncio
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from core_utils import hash_password, needs_rehash, new_token, now_iso, safe_doc, verify_password
from db import get_db
from dependencies import get_current_user
from schemas import LoginRequest
from services import ratelimit
from services import session_tokens as st
from services.audit import record

router = APIRouter(prefix="/api", tags=["auth"])

_SESSION_DAYS = 7
_LOGIN_FAIL_LIMIT = 8          # maksimum kegagalan per (ip+email)
_LOGIN_FAIL_WINDOW = 300.0     # dalam 5 menit (sliding)
# R3-05: batas per AKUN (lintas IP) — dulu hanya per (ip+email): ganti IP = tebak sandi tanpa batas.
_ACCT_FAIL_LIMIT = 30
_ACCT_FAIL_WINDOW = 900.0
# S-07: password spray — satu IP mencoba BANYAK akun berbeda (batas per ip+email & per akun tak
# menangkapnya). Ambang dihitung dari jumlah EMAIL berbeda yang gagal dari satu IP dalam jendela.
_SPRAY_DISTINCT_LIMIT = 10
_SPRAY_WINDOW = 900.0
# Hash dummy agar waktu respons email tak terdaftar ≈ email terdaftar (enumerasi akun via waktu).
_DUMMY_HASH = hash_password("dummy-password-for-timing")


def _actor(user):
    return {"id": user.get("id"), "name": user.get("name"), "role": user.get("role")}


@router.post("/auth/login")
async def login(body: LoginRequest, request: Request):
    db = get_db()
    email = (body.email or "").lower().strip()
    ip = ratelimit.client_ip(request)
    fkey = f"login:{ip}:{email}"

    # Rate-limit: blokir sementara bila kegagalan beruntun melampaui ambang (RC-10: persisten).
    akey = f"login-acct:{email}"
    skey = f"login-ip:{ip}"
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=_SPRAY_WINDOW)
    spray = await db.login_failures.distinct("email", {"key": skey, "ts": {"$gte": cutoff}})
    if len(spray) >= _SPRAY_DISTINCT_LIMIT and email not in spray:
        await record(db, actor={"name": email}, action="login_blocked", entity_type="auth",
                     entity_id=email, summary=f"Login diblokir (password spray dari {ip}: {len(spray)} akun)")
        raise HTTPException(status_code=429,
                            detail="Terlalu banyak percobaan masuk dari jaringan ini. Coba lagi nanti.")
    if await ratelimit.failure_count_db(db, fkey, _LOGIN_FAIL_WINDOW) >= _LOGIN_FAIL_LIMIT:
        await record(db, actor={"name": email}, action="login_blocked", entity_type="auth",
                     entity_id=email, summary=f"Login diblokir sementara (rate-limit): {email} @ {ip}")
        raise HTTPException(status_code=429,
                            detail="Terlalu banyak percobaan masuk. Coba lagi beberapa menit.")
    acct_fails = await ratelimit.failure_count_db(db, akey, _ACCT_FAIL_WINDOW)
    if acct_fails >= _ACCT_FAIL_LIMIT:
        # Batas per AKUN = PERLAMBATAN, bukan blokir: blokir per akun bisa dipakai siapa saja untuk
        # mengunci akun owner (verifikasi adversarial R3-05). Tebak sandi lintas IP tetap mahal.
        await asyncio.sleep(min(10.0, 2.0 + (acct_fails - _ACCT_FAIL_LIMIT) * 0.25))

    user = await db.users.find_one({"email": email})
    # bcrypt ±240 ms dijalankan di thread pool — dulu menahan event loop (semua request lain ikut
    # tertunda selama setiap percobaan login; R3-05/TS-1).
    ok = await asyncio.to_thread(verify_password, body.password,
                                 (user or {}).get("password_hash") or _DUMMY_HASH)
    if not user or not ok:
        await ratelimit.note_failure_db(db, fkey, _LOGIN_FAIL_WINDOW)
        await ratelimit.note_failure_db(db, akey, _ACCT_FAIL_WINDOW)
        now_dt = datetime.now(timezone.utc)
        await db.login_failures.insert_one({"key": skey, "email": email, "ts": now_dt,
                                            "expire_at": now_dt + timedelta(seconds=_SPRAY_WINDOW)})
        await record(db, actor={"name": email}, action="login_failed", entity_type="auth",
                     entity_id=email, summary=f"Login GAGAL: {email} @ {ip}")
        raise HTTPException(status_code=401, detail="Email atau kata sandi salah")

    if user.get("status") != "active":
        await record(db, actor=_actor(user), action="login_denied", entity_type="auth",
                     entity_id=user.get("id"), summary=f"Login ditolak (akun nonaktif): {email}")
        raise HTTPException(status_code=403, detail="Akun nonaktif, hubungi admin")

    # G7: migrasi transparan hash legacy -> bcrypt saat verifikasi berhasil.
    if needs_rehash(user.get("password_hash", "")):
        try:
            await db.users.update_one(
                {"id": user["id"]}, {"$set": {"password_hash": hash_password(body.password)}})
        except Exception:
            pass  # migrasi opsional; jangan gagalkan login

    await ratelimit.clear_failures_db(db, fkey)
    await ratelimit.clear_failures_db(db, akey)
    token = new_token()
    expires_dt = datetime.now(timezone.utc) + timedelta(days=_SESSION_DAYS)
    expires_at = expires_dt.isoformat()
    # S-07: hanya HASH token yang disimpan (backup/DB bocor ≠ sesi aktif bocor).
    await db.sessions.insert_one(st.session_doc(
        token, user_id=user["id"], created_at=now_iso(),
        expires_at=expires_at, expires_dt=expires_dt))  # RC-09: field Date utk TTL index
    await record(db, actor=_actor(user), action="login", entity_type="auth",
                 entity_id=user.get("id"), summary=f"Login berhasil: {email} @ {ip}")
    user.pop("password_hash", None)  # jangan pernah kirim hash ke klien
    return {"token": token, "user": safe_doc(user)}


@router.get("/auth/me")
async def me(user=Depends(get_current_user)):
    return user


@router.post("/auth/logout")
async def logout(authorization: str = Header(default=None)):
    db = get_db()
    if authorization and authorization.startswith("Bearer "):
        token = authorization.split(" ", 1)[1].strip()
        session = await st.find_session(db, token)
        await st.delete_session(db, token)
        if session:
            u = await db.users.find_one({"id": session.get("user_id")}, {"_id": 0})
            if u:
                await record(db, actor=_actor(u), action="logout", entity_type="auth",
                             entity_id=u.get("id"), summary=f"Logout: {u.get('email')}")
    return {"ok": True}
