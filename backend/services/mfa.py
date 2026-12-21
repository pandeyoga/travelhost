"""services/mfa.py — MFA TOTP untuk akun owner (S-07 ronde 2, audit 2026-12-16).

Default NONAKTIF (default sementara — keputusan pemilik KP-21 / K-R3-5): owner menyalakannya sendiri di
Pengaturan › Keamanan akun. Setelah aktif, login owner butuh kode 6 digit dari aplikasi autentikator
(Google Authenticator, Authy, 1Password, dst.) atau satu kode cadangan sekali pakai.

Desain:
  * TOTP RFC 6238 (SHA-1, 6 digit, langkah 30 detik, toleransi ±1 langkah) — tanpa dependensi baru.
  * Rahasia TOTP disimpan TERENKRIPSI lewat `services/secrets_vault` (`users.mfa_secret_enc`;
    INV-SEC-01: plaintext tak pernah ke Mongo). Tanpa kunci vault → MFA tidak bisa diaktifkan (400).
  * Anti-replay: langkah TOTP terakhir yang dipakai (`mfa_last_step`) disimpan atomik; kode yang sama
    (atau lebih lama) ditolak.
  * 10 kode cadangan, hanya HASH sha256 yang disimpan (`mfa_backup_hashes`); dipakai = `$pull` atomik.
  * Semua field `mfa_*` rahasia dibuang `safe_doc` (core_utils._SENSITIVE) & snapshot audit.
"""
import base64
import hashlib
import hmac
import logging
import os
import secrets
import struct
import time
from urllib.parse import quote

logger = logging.getLogger("travel_fleet.mfa")

ISSUER = "RahazaTrans"
STEP_SECONDS = 30
DIGITS = 6
DRIFT_STEPS = 1
BACKUP_COUNT = 10
_BACKUP_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # tanpa 0/O/1/I agar tak tertukar saat diketik


def new_secret() -> str:
    return base64.b32encode(os.urandom(20)).decode().rstrip("=")


def _key(secret_b32: str) -> bytes:
    s = str(secret_b32 or "").strip().replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def totp_at(secret_b32: str, step: int, digits: int = DIGITS) -> str:
    mac = hmac.new(_key(secret_b32), struct.pack(">Q", int(step)), hashlib.sha1).digest()
    off = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def current_step(now: float = None) -> int:
    return int((time.time() if now is None else now) // STEP_SECONDS)


def match_step(secret_b32: str, code: str, last_step: int = -1, now: float = None):
    """Langkah TOTP yang cocok dgn `code` (dalam toleransi & lebih baru dari `last_step`), atau None."""
    code = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(code) != DIGITS:
        return None
    cur = current_step(now)
    for step in range(cur - DRIFT_STEPS, cur + DRIFT_STEPS + 1):
        if step > int(last_step if last_step is not None else -1) and \
                hmac.compare_digest(totp_at(secret_b32, step), code):
            return step
    return None


def otpauth_uri(secret_b32: str, account: str) -> str:
    label = quote(f"{ISSUER}:{account}")
    return (f"otpauth://totp/{label}?secret={secret_b32}&issuer={quote(ISSUER)}"
            f"&algorithm=SHA1&digits={DIGITS}&period={STEP_SECONDS}")


def normalize_backup(code: str) -> str:
    return "".join(ch for ch in str(code or "").upper() if ch.isalnum())


def hash_backup(code: str) -> str:
    return hashlib.sha256(normalize_backup(code).encode()).hexdigest()


def new_backup_codes(n: int = BACKUP_COUNT) -> list:
    out = []
    for _ in range(n):
        raw = "".join(secrets.choice(_BACKUP_ALPHABET) for _ in range(10))
        out.append(f"{raw[:5]}-{raw[5:]}")
    return out


def encrypt_secret(secret_b32: str) -> str:
    from services import secrets_vault as vault
    return vault.encrypt(secret_b32)


def decrypt_secret(cipher: str) -> str:
    from services import secrets_vault as vault
    return vault.decrypt(cipher)


async def verify_totp(db, user: dict, code: str, *, field: str = "mfa_secret_enc") -> bool:
    """Cocokkan kode TOTP + catat langkahnya secara atomik (anti-replay lintas request/worker)."""
    try:
        secret = decrypt_secret(user.get(field) or "")
    except Exception as exc:  # noqa: BLE001 — kunci vault hilang/berganti: hanya kode cadangan yang bisa
        logger.error("MFA: rahasia TOTP %s tak bisa didekripsi: %s", user.get("email"), exc)
        return False
    if not secret:
        return False
    last = user.get("mfa_last_step")
    step = match_step(secret, code, -1 if last is None else int(last))
    if step is None:
        return False
    won = await db.users.update_one(
        {"id": user["id"], "$or": [{"mfa_last_step": {"$exists": False}}, {"mfa_last_step": None},
                                   {"mfa_last_step": {"$lt": step}}]},
        {"$set": {"mfa_last_step": step}})
    return bool(won.matched_count)


async def use_backup_code(db, user: dict, code: str) -> bool:
    norm = normalize_backup(code)
    if len(norm) != 10:
        return False
    h = hash_backup(norm)
    res = await db.users.update_one({"id": user["id"], "mfa_backup_hashes": h},
                                    {"$pull": {"mfa_backup_hashes": h}})
    return bool(res.modified_count)


async def verify_login_code(db, user: dict, code: str):
    """(ok, jenis) — jenis 'totp' | 'backup' | ''."""
    raw = str(code or "").strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    if len(digits) == DIGITS and len(normalize_backup(raw)) == DIGITS:
        return (await verify_totp(db, user, digits)), "totp"
    ok = await use_backup_code(db, user, raw)
    return ok, ("backup" if ok else "")


def status_view(user: dict) -> dict:
    from services import secrets_vault as vault
    return {"enabled": bool(user.get("mfa_enabled")), "enabled_at": user.get("mfa_enabled_at"),
            "pending": bool(user.get("mfa_pending_enc")) and not user.get("mfa_enabled"),
            "backup_codes_remaining": len(user.get("mfa_backup_hashes") or []),
            "vault_ready": vault.vault_ready(), "issuer": ISSUER}
