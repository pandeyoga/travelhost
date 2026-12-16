"""routers/auth.py — autentikasi (login/me/logout).
Kontrak: POST /api/auth/login -> {"token":"sess_...","user":{...}} (field = `token`).

E0/G7: rate-limit kegagalan login (anti brute-force) + migrasi transparan hash
legacy SHA256 -> bcrypt saat login berhasil.
E0/G3: audit login berhasil/gagal/diblokir/ditolak + logout.

S-07 ronde 2: MFA TOTP owner (default NONAKTIF — KP-21). Bila `mfa_enabled`, login dgn sandi benar tanpa
`otp` → 401 `{"detail": {"code": "mfa_required", ...}}`; `otp` salah → 401 `mfa_invalid` (dihitung sbg
kegagalan; ≥10/15 menit per akun → 429). Kelola: GET /auth/mfa · POST /auth/mfa/setup|enable|disable|
backup-codes (owner saja, wajib sandi/kode).
"""
import asyncio
from datetime import datetime, timedelta, timezone

from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import Field

from core_utils import hash_password, needs_rehash, new_token, now_iso, safe_doc, verify_password
from db import get_db
from dependencies import get_current_user, require_role
from schemas import APIModel, LoginRequest
from services import mfa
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
# S-07 ronde 2: tebakan kode MFA (sandi sudah benar) dibatasi per akun.
_MFA_FAIL_LIMIT = 10
_MFA_FAIL_WINDOW = 900.0
OWNER = require_role("owner")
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

    if user.get("mfa_enabled"):
        await _check_mfa(db, user, body.otp, email, ip, fkey, akey)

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


async def _check_mfa(db, user, otp, email, ip, fkey, akey):
    """Langkah kedua login owner ber-MFA. Lolos → kembali; selain itu raise 401/429."""
    code = (otp or "").strip()
    if not code:
        raise HTTPException(status_code=401, detail={
            "code": "mfa_required",
            "message": "Masukkan kode 6 digit dari aplikasi autentikator (atau satu kode cadangan)."})
    mkey = f"mfa:{user['id']}"
    if await ratelimit.failure_count_db(db, mkey, _MFA_FAIL_WINDOW) >= _MFA_FAIL_LIMIT:
        await record(db, actor=_actor(user), action="login_blocked", entity_type="auth",
                     entity_id=user.get("id"), summary=f"Login diblokir (kode MFA salah berulang): {email} @ {ip}")
        raise HTTPException(status_code=429, detail="Terlalu banyak kode MFA salah. Coba lagi 15 menit lagi.")
    ok, kind = await mfa.verify_login_code(db, user, code)
    if not ok:
        for key, window in ((mkey, _MFA_FAIL_WINDOW), (fkey, _LOGIN_FAIL_WINDOW), (akey, _ACCT_FAIL_WINDOW)):
            await ratelimit.note_failure_db(db, key, window)
        await record(db, actor=_actor(user), action="login_failed", entity_type="auth",
                     entity_id=user.get("id"), summary=f"Login GAGAL (kode MFA salah): {email} @ {ip}")
        raise HTTPException(status_code=401, detail={
            "code": "mfa_invalid", "message": "Kode autentikator salah atau sudah dipakai."})
    await ratelimit.clear_failures_db(db, mkey)
    if kind == "backup":
        left = len((await db.users.find_one({"id": user["id"]}, {"_id": 0, "mfa_backup_hashes": 1}) or {})
                   .get("mfa_backup_hashes") or [])
        await record(db, actor=_actor(user), action="mfa_backup_used", entity_type="auth",
                     entity_id=user.get("id"), summary=f"Login memakai kode cadangan MFA (sisa {left}): {email}")


# ---------------------------------------------------------------- MFA owner (S-07 ronde 2)
class MfaPassword(APIModel):
    password: str = Field(max_length=200)


class MfaCode(APIModel):
    code: str = Field(min_length=6, max_length=20)


class MfaDisable(APIModel):
    password: str = Field(max_length=200)
    code: str = Field(min_length=6, max_length=20)


async def _fresh_user(db, user) -> dict:
    u = await db.users.find_one({"id": user["id"]}, {"_id": 0})
    if not u:
        raise HTTPException(status_code=404, detail="Akun tidak ditemukan")
    return u


async def _require_password(u: dict, password: Optional[str]):
    """Konfirmasi sandi utk ubah MFA. Dibatasi 5 salah/15 menit per akun (sesi curian tak bisa dipakai
    menebak sandi lewat endpoint ini)."""
    db = get_db()
    key = f"mfa-pw:{u['id']}"
    if await ratelimit.failure_count_db(db, key, _MFA_FAIL_WINDOW) >= 5:
        raise HTTPException(status_code=429, detail="Terlalu banyak kata sandi salah. Coba lagi 15 menit lagi.")
    ok = await asyncio.to_thread(verify_password, password or "", u.get("password_hash") or _DUMMY_HASH)
    if not ok:
        await ratelimit.note_failure_db(db, key, _MFA_FAIL_WINDOW)
        raise HTTPException(status_code=403, detail="Kata sandi salah")


@router.get("/auth/mfa")
async def mfa_status(user=Depends(OWNER)):
    return mfa.status_view(await _fresh_user(get_db(), user))


@router.post("/auth/mfa/setup")
async def mfa_setup(body: MfaPassword, user=Depends(OWNER)):
    """Langkah 1: buat rahasia baru (belum aktif) → tampilkan QR/kunci untuk aplikasi autentikator."""
    from services import secrets_vault as vault
    db = get_db()
    u = await _fresh_user(db, user)
    await _require_password(u, body.password)
    if u.get("mfa_enabled"):
        raise HTTPException(status_code=409, detail="MFA sudah aktif — nonaktifkan dulu untuk mengganti perangkat")
    if not vault.vault_ready():
        raise HTTPException(status_code=400, detail="Kunci vault (SETTINGS_ENCRYPTION_KEY_B64) belum dipasang — "
                                                    "rahasia MFA tidak bisa disimpan dengan aman")
    secret = mfa.new_secret()
    await db.users.update_one({"id": u["id"]}, {"$set": {"mfa_pending_enc": mfa.encrypt_secret(secret),
                                                         "mfa_pending_at": now_iso()}})
    return {"secret": secret, "otpauth_uri": mfa.otpauth_uri(secret, u.get("email") or u["id"]),
            "issuer": mfa.ISSUER, "digits": mfa.DIGITS, "period": mfa.STEP_SECONDS}


@router.post("/auth/mfa/enable")
async def mfa_enable(body: MfaCode, authorization: str = Header(default=None), user=Depends(OWNER)):
    """Langkah 2: buktikan aplikasi autentikator sudah benar (kode cocok) → aktif + 10 kode cadangan.
    Sesi lain akun ini dicabut (sesi saat ini tetap)."""
    db = get_db()
    u = await _fresh_user(db, user)
    if u.get("mfa_enabled"):
        raise HTTPException(status_code=409, detail="MFA sudah aktif")
    if not u.get("mfa_pending_enc"):
        raise HTTPException(status_code=400, detail="Mulai penyiapan MFA dulu")
    if not await mfa.verify_totp(db, u, body.code, field="mfa_pending_enc"):
        raise HTTPException(status_code=400, detail="Kode tidak cocok — periksa jam ponsel & coba kode terbaru")
    codes = mfa.new_backup_codes()
    await db.users.update_one({"id": u["id"]}, {
        "$set": {"mfa_enabled": True, "mfa_enabled_at": now_iso(), "mfa_secret_enc": u["mfa_pending_enc"],
                 "mfa_backup_hashes": [mfa.hash_backup(c) for c in codes]},
        "$unset": {"mfa_pending_enc": "", "mfa_pending_at": ""}})
    current = (authorization or "").split(" ", 1)[1].strip() if (authorization or "").startswith("Bearer ") else ""
    await db.sessions.delete_many({"user_id": u["id"], "token_hash": {"$ne": st.hash_token(current)}})
    await record(db, actor=_actor(u), action="mfa_enable", entity_type="auth", entity_id=u["id"],
                 summary=f"MFA diaktifkan: {u.get('email')} (sesi lain dicabut)")
    return {"enabled": True, "backup_codes": codes}


@router.post("/auth/mfa/disable")
async def mfa_disable(body: MfaDisable, user=Depends(OWNER)):
    db = get_db()
    u = await _fresh_user(db, user)
    await _require_password(u, body.password)
    if not u.get("mfa_enabled"):
        await db.users.update_one({"id": u["id"]}, {"$unset": {"mfa_pending_enc": "", "mfa_pending_at": ""}})
        return {"enabled": False}
    ok, _kind = await mfa.verify_login_code(db, u, body.code)
    if not ok:
        raise HTTPException(status_code=403, detail="Kode autentikator/cadangan salah")
    await db.users.update_one({"id": u["id"]}, {
        "$set": {"mfa_enabled": False},
        "$unset": {"mfa_secret_enc": "", "mfa_backup_hashes": "", "mfa_last_step": "", "mfa_enabled_at": "",
                   "mfa_pending_enc": "", "mfa_pending_at": ""}})
    await record(db, actor=_actor(u), action="mfa_disable", entity_type="auth", entity_id=u["id"],
                 summary=f"MFA dinonaktifkan: {u.get('email')}")
    return {"enabled": False}


@router.post("/auth/mfa/backup-codes")
async def mfa_regenerate_backup(body: MfaCode, user=Depends(OWNER)):
    """Ganti seluruh kode cadangan (yang lama langsung tidak berlaku). Wajib kode TOTP saat ini."""
    db = get_db()
    u = await _fresh_user(db, user)
    if not u.get("mfa_enabled"):
        raise HTTPException(status_code=400, detail="MFA belum aktif")
    if not await mfa.verify_totp(db, u, body.code):
        raise HTTPException(status_code=403, detail="Kode autentikator salah")
    codes = mfa.new_backup_codes()
    await db.users.update_one({"id": u["id"]}, {"$set": {"mfa_backup_hashes": [mfa.hash_backup(c) for c in codes]}})
    await record(db, actor=_actor(u), action="mfa_backup_regenerated", entity_type="auth", entity_id=u["id"],
                 summary=f"Kode cadangan MFA dibuat ulang: {u.get('email')}")
    return {"backup_codes": codes}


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
