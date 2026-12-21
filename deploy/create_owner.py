"""Buat/perbarui akun owner dari env OWNER_EMAIL/OWNER_PASSWORD (dijalankan di container backend).
Idempoten: bila email sudah ada, kata sandi & role diperbarui.

`--reset-mfa` (S-07 ronde 2): HANYA mematikan MFA akun OWNER_EMAIL (aplikasi autentikator & kode cadangan
hilang) + mencabut semua sesinya; kata sandi tidak diubah. Tercatat di audit (`mfa_reset`)."""
import asyncio
import os
import sys

sys.path.insert(0, "/app/backend")
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402
from core_utils import hash_password, new_id, now_iso  # noqa: E402


async def reset_mfa():
    email = (os.environ.get("OWNER_EMAIL") or "").strip().lower()
    if not email:
        print("OWNER_EMAIL belum diisi — dilewati.")
        return 1
    db = AsyncIOMotorClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
    user = await db.users.find_one({"email": email}, {"_id": 0, "id": 1, "name": 1, "role": 1})
    if not user:
        print(f"Akun {email} tidak ditemukan.")
        return 1
    await db.users.update_one({"id": user["id"]}, {
        "$set": {"mfa_enabled": False},
        "$unset": {"mfa_secret_enc": "", "mfa_backup_hashes": "", "mfa_last_step": "", "mfa_enabled_at": "",
                   "mfa_pending_enc": "", "mfa_pending_at": ""}})
    await db.sessions.delete_many({"user_id": user["id"]})
    from services.audit import record
    await record(db, actor={"name": "deploy/create_owner.py"}, action="mfa_reset", entity_type="auth",
                 entity_id=user["id"], summary=f"MFA direset lewat konsol server: {email} (semua sesi dicabut)")
    print(f"MFA akun {email} dimatikan & semua sesinya dicabut. Aktifkan lagi di Pengaturan setelah login.")
    return 0


async def main():
    if "--reset-mfa" in sys.argv[1:]:
        return await reset_mfa()
    email = (os.environ.get("OWNER_EMAIL") or "").strip().lower()
    password = os.environ.get("OWNER_PASSWORD") or ""
    if not email or len(password) < 8:
        print("OWNER_EMAIL/OWNER_PASSWORD belum diisi (min 8 karakter) — dilewati.")
        return 0
    db = AsyncIOMotorClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
    doc = {"name": os.environ.get("OWNER_NAME") or "Pemilik", "email": email,
           "password_hash": hash_password(password), "role": "owner", "status": "active"}
    existing = await db.users.find_one({"email": email})
    if existing:
        await db.users.update_one({"email": email}, {"$set": doc})
        print(f"Akun owner diperbarui: {email}")
    else:
        await db.users.insert_one({"id": new_id("usr"), "phone": "", "created_at": now_iso(), **doc})
        print(f"Akun owner dibuat: {email}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
