"""services/session_tokens.py — token sesi disimpan sebagai HASH (S-07, audit 2026-12-16).

Dulu `sessions.token` menyimpan token Bearer apa adanya: siapa pun yang memegang salinan DB/backup
(`deploy/backup.sh` tidak terenkripsi) langsung memegang sesi aktif 7 hari setiap pengguna.
Sekarang yang disimpan hanya `token_hash = sha256(token)`; token asli hanya ada di klien.

Migrasi aman (tanpa logout massal):
  * saat startup (`ensure_indexes`) setiap sesi lama yang masih ber-`token` plaintext di-hash di
    tempat (`token_hash` diisi, `token` dibuang) — token di browser pengguna TETAP berlaku;
  * jaring pengaman: bila masih ada sesi lama yang lolos (mis. ditulis proses lain saat migrasi),
    `find_session` menerimanya SEKALI lalu langsung me-rehash dokumennya.
"""
import hashlib
import logging

logger = logging.getLogger("travel_fleet.sessions")


def hash_token(token: str) -> str:
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


def session_doc(token: str, **fields) -> dict:
    """Dokumen sesi baru — TANPA token plaintext."""
    return {"token_hash": hash_token(token), **fields}


async def find_session(db, token: str):
    tok = str(token or "").strip()
    if not tok:
        return None
    h = hash_token(tok)
    session = await db.sessions.find_one({"token_hash": h})
    if session:
        return session
    legacy = await db.sessions.find_one({"token": tok})
    if legacy:  # sesi lama (pra-hash): berlaku sekali, lalu di-rehash
        await db.sessions.update_one({"_id": legacy["_id"]},
                                     {"$set": {"token_hash": h}, "$unset": {"token": ""}})
        legacy["token_hash"] = h
        legacy.pop("token", None)
    return legacy


async def delete_session(db, token: str) -> None:
    tok = str(token or "").strip()
    if not tok:
        return
    await db.sessions.delete_many({"$or": [{"token_hash": hash_token(tok)}, {"token": tok}]})


async def migrate_plaintext(db) -> int:
    """Hash semua token plaintext lama di tempat. Idempoten; tidak memutus sesi siapa pun."""
    n = 0
    async for row in db.sessions.find({"token": {"$type": "string"}}, {"_id": 1, "token": 1}):
        await db.sessions.update_one({"_id": row["_id"]},
                                     {"$set": {"token_hash": hash_token(row["token"])},
                                      "$unset": {"token": ""}})
        n += 1
    if n:
        logger.info("sessions: %s token plaintext di-hash (sesi tetap berlaku)", n)
    return n


async def ensure_indexes(db):
    # Indeks unik lama `token_1` (non-parsial) akan menolak sesi baru (yang tak punya `token`)
    # sebagai duplikat null → lepas dulu, ganti dengan indeks parsial untuk sisa sesi lama.
    try:
        info = await db.sessions.index_information()
        old = info.get("token_1")
        if old and not old.get("partialFilterExpression"):
            await db.sessions.drop_index("token_1")
    except Exception as exc:  # noqa: BLE001
        logger.error("indeks sessions.token lama tak bisa dilepas: %s", exc)
    await migrate_plaintext(db)
    await db.sessions.create_index("token_hash", unique=True,
                                   partialFilterExpression={"token_hash": {"$type": "string"}})
    await db.sessions.create_index("token", name="token_1", unique=True,
                                   partialFilterExpression={"token": {"$type": "string"}})
