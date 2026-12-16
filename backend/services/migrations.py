"""services/migrations.py — kerangka migrasi data BERVERSI (audit 2026-12-16, L-79 / R1-07).

Dulu perbaikan data lama ditulis sebagai blok heuristik di `server.py::_startup` (bersihkan
`dedupe_key` null, lepas indeks lama `partner_settlements`, …) yang dijalankan di SETIAP boot tanpa
catatan: tak ada yang tahu migrasi mana yang sudah berjalan di produksi, kapan, dan apa hasilnya.
Skrip `scripts/migrate_*.py` bahkan tidak ikut ke image.

Aturan kerangka ini:
  * Setiap migrasi punya NAMA unik berawalan tanggal (`YYYY-MM-DD-…`) dan fungsi IDEMPOTEN
    `async fn(db) -> dict` (hasil ringkas, disimpan).
  * Status dicatat di koleksi `schema_migrations` (`_id` = nama): `running` → `done` / `failed`,
    `started_at`, `finished_at`, `result`, `error`, `attempts`.
  * Migrasi sekali-jalan (`repeatable=False`) tidak dijalankan lagi setelah `done`. Yang gagal
    dicoba lagi di boot berikutnya (aman karena idempoten) dan tercatat ERROR di log.
  * Sinkronisasi yang memang harus jalan tiap boot (rule otomasi sistem, backfill akrual fee yang juga
    memulihkan crash di tengah kredit fee) didaftarkan `repeatable=True`: tetap dijalankan tiap boot,
    tetapi kini tercatat (jumlah jalan, hasil terakhir).
  * `phase="pre"` dijalankan SEBELUM blok pembuatan indeks di `server.py` (mis. melepas indeks lama
    yang bentrok, menggabungkan data kembar sebelum indeks unik dibuat); `phase="post"` sesudahnya.
  * Klaim memakai `lock_until` (10 menit) sehingga beberapa proses yang boot bersamaan tidak menjalankan
    migrasi yang sama berbarengan.
Menambah migrasi baru = tambahkan fungsi + satu baris `Migration(...)` di `MIGRATIONS` (urutan = urutan jalan).
Migrasi TIDAK boleh menggagalkan boot: kegagalan dicatat, aplikasi tetap hidup.
"""
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

logger = logging.getLogger("travel_fleet.migrations")

COLL = "schema_migrations"
LOCK_MINUTES = 10


@dataclass(frozen=True)
class Migration:
    name: str
    fn: Callable[..., Awaitable[dict]]
    phase: str = "pre"
    repeatable: bool = False
    doc: str = ""


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.isoformat()


# --------------------------------------------------------------------------- migrasi sekali-jalan
async def m_events_unset_null_dedupe_key(db) -> dict:
    """B-02: event lama dgn `dedupe_key: null` memblokir event tanpa kunci berikutnya (indeks unik sparse
    tetap mengindeks null). Penulis event kini tak menulis field itu bila kosong."""
    res = await db.events.update_many({"dedupe_key": {"$type": "null"}}, {"$unset": {"dedupe_key": ""}})
    return {"modified": res.modified_count}


async def m_partner_settlements_drop_unique_subcharter(db) -> dict:
    """Pelunasan PARSIAL per sub-charter sah → indeks unik lama `subcharter_id_1` dilepas (keunikan kini
    hanya untuk pelunasan-akhir `settle_of`). Harus sebelum `create_index("subcharter_id")` non-unik."""
    info = await db.partner_settlements.index_information()
    if (info.get("subcharter_id_1") or {}).get("unique"):
        await db.partner_settlements.drop_index("subcharter_id_1")
        return {"dropped": True}
    return {"dropped": False}


async def m_media_folders_unique_parent_name(db) -> dict:
    """L-82 / R4-31: dua unggahan bukti pertama / dua impor konten bersamaan membuat folder kembar
    ("Bukti Pembayaran" ×2). Gabungkan kembar (aset & subfolder pindah ke folder TERTUA — tak ada aset
    yang dihapus), lalu pasang indeks UNIK (parent_id, name) agar cari-atau-buat jadi atomik."""
    from services.media_lib import FOLDERS, MAX_FOLDER_DEPTH, MEDIA, ROOT
    norm = await db[FOLDERS].update_many({"parent_id": {"$type": "null"}}, {"$set": {"parent_id": ROOT}})
    norm2 = await db[FOLDERS].update_many({"parent_id": {"$exists": False}}, {"$set": {"parent_id": ROOT}})
    merged = moved_assets = 0
    for _ in range(MAX_FOLDER_DEPTH + 3):  # subfolder yang dipindah bisa membentuk kembar baru → ulangi
        groups = await db[FOLDERS].aggregate([
            {"$group": {"_id": {"p": "$parent_id", "n": "$name"}, "ids": {"$push": "$id"}, "c": {"$sum": 1}}},
            {"$match": {"c": {"$gt": 1}}}]).to_list(None)
        if not groups:
            break
        for g in groups:
            docs = await db[FOLDERS].find({"id": {"$in": g["ids"]}}, {"_id": 0, "id": 1, "created_at": 1}) \
                .sort([("created_at", 1), ("id", 1)]).to_list(None)
            keep, extra = docs[0]["id"], [d["id"] for d in docs[1:]]
            r = await db[MEDIA].update_many({"folder_id": {"$in": extra}}, {"$set": {"folder_id": keep}})
            moved_assets += r.modified_count
            await db[FOLDERS].update_many({"parent_id": {"$in": extra}}, {"$set": {"parent_id": keep}})
            await db[FOLDERS].delete_many({"id": {"$in": extra}})
            merged += len(extra)
    info = await db[FOLDERS].index_information()
    old = info.get("parent_id_1_name_1")
    if old and not old.get("unique"):
        await db[FOLDERS].drop_index("parent_id_1_name_1")
    await db[FOLDERS].create_index([("parent_id", 1), ("name", 1)], unique=True, name="parent_id_1_name_1")
    return {"merged_folders": merged, "moved_assets": moved_assets,
            "normalized_parent": norm.modified_count + norm2.modified_count}


async def m_media_assets_unique_import_key(db) -> dict:
    """L-82 / R4-31: impor konten 2× bersamaan → 13–15 foto kembar ber-`import_key` sama. Aset kembar
    TIDAK dihapus (URL-nya mungkin sudah tertulis di halaman) — hanya dilepas dari kuncinya
    (`import_key_duplicate_of`), lalu indeks unik-parsial dipasang (aset aktif saja)."""
    from services.media_lib import MEDIA
    groups = await db[MEDIA].aggregate([
        {"$match": {"import_key": {"$type": "string"}, "deleted": False}},
        {"$group": {"_id": "$import_key", "ids": {"$push": "$id"}, "c": {"$sum": 1}}},
        {"$match": {"c": {"$gt": 1}}}]).to_list(None)
    released = 0
    for g in groups:
        docs = await db[MEDIA].find({"id": {"$in": g["ids"]}}, {"_id": 0, "id": 1, "created_at": 1}) \
            .sort([("created_at", 1), ("id", 1)]).to_list(None)
        extra = [d["id"] for d in docs[1:]]
        r = await db[MEDIA].update_many({"id": {"$in": extra}},
                                        {"$set": {"import_key_duplicate_of": g["_id"]},
                                         "$unset": {"import_key": ""}})
        released += r.modified_count
    await db[MEDIA].create_index("import_key", unique=True, name="import_key_active_unique",
                                 partialFilterExpression={"import_key": {"$type": "string"}, "deleted": False})
    return {"duplicate_keys": len(groups), "released_assets": released}


# --------------------------------------------------------------------------- sinkronisasi tiap boot
async def r_automation_system_rules(db) -> dict:
    from services.automation import sync_system_rules
    return await sync_system_rules(db)


async def r_driver_fee_accrual_backfill(db) -> dict:
    """Fee sopir lama → biaya akrual per trip; juga memulihkan crash di antara kredit fee & akrual (R4-16)."""
    from services.driver_fee_ledger import backfill
    return {"expenses_created": await backfill(db)}


MIGRATIONS = [
    Migration("2026-07-01-events-unset-null-dedupe-key", m_events_unset_null_dedupe_key, "pre"),
    Migration("2026-12-16-partner-settlements-drop-unique-subcharter",
              m_partner_settlements_drop_unique_subcharter, "pre"),
    Migration("2026-12-16-media-folders-unique-parent-name", m_media_folders_unique_parent_name, "pre"),
    Migration("2026-12-16-media-assets-unique-import-key", m_media_assets_unique_import_key, "pre"),
    Migration("sync-automation-system-rules", r_automation_system_rules, "post", repeatable=True),
    Migration("sync-driver-fee-accrual-backfill", r_driver_fee_accrual_backfill, "post", repeatable=True),
]
assert len({m.name for m in MIGRATIONS}) == len(MIGRATIONS), "nama migrasi wajib unik"


async def _claim(db, m: Migration):
    now = _now()
    flt = {"_id": m.name, "$or": [{"lock_until": {"$exists": False}}, {"lock_until": {"$lt": _iso(now)}}]}
    if not m.repeatable:
        flt["status"] = {"$ne": "done"}
    try:
        return await db[COLL].find_one_and_update(
            flt, {"$set": {"name": m.name, "phase": m.phase, "repeatable": m.repeatable, "status": "running",
                           "started_at": _iso(now), "lock_until": _iso(now + timedelta(minutes=LOCK_MINUTES))},
                  "$inc": {"attempts": 1}},
            upsert=True, return_document=ReturnDocument.AFTER)
    except DuplicateKeyError:  # sudah selesai, atau sedang dijalankan proses lain
        return None


async def run_pending(db, phase: str, migrations=None) -> list:
    """Jalankan migrasi fase `phase` yang belum selesai (dan semua yang repeatable). Tidak melempar."""
    out = []
    for m in (migrations if migrations is not None else MIGRATIONS):
        if m.phase != phase:
            continue
        try:
            claimed = await _claim(db, m)
        except Exception as exc:  # noqa: BLE001 — DB tak terjangkau saat boot: catat, jangan gagalkan boot
            logger.error("MIGRASI %s tak bisa diklaim (fase %s dihentikan): %s", m.name, phase, exc)
            out.append({"name": m.name, "status": "error", "error": str(exc)})
            break
        if not claimed:
            continue
        try:
            result = await m.fn(db) or {}
            await db[COLL].update_one({"_id": m.name}, {
                "$set": {"status": "done", "finished_at": _iso(_now()), "result": result, "error": None},
                "$unset": {"lock_until": ""}, "$inc": {"runs": 1}})
            if not m.repeatable or any(v for v in result.values() if isinstance(v, (int, bool)) and v):
                logger.info("migrasi %s selesai: %s", m.name, result)
            out.append({"name": m.name, "status": "done", "result": result})
        except Exception as exc:  # noqa: BLE001 — migrasi gagal tak boleh menggagalkan boot
            logger.error("MIGRASI GAGAL %s: %s", m.name, exc)
            try:
                await db[COLL].update_one({"_id": m.name}, {
                    "$set": {"status": "failed", "finished_at": _iso(_now()), "error": str(exc)[:500]},
                    "$unset": {"lock_until": ""}})
            except Exception:  # noqa: BLE001
                pass
            out.append({"name": m.name, "status": "failed", "error": str(exc)})
    return out


async def status(db) -> list:
    rows = {d["_id"]: d async for d in db[COLL].find({})}
    return [{"name": m.name, "phase": m.phase, "repeatable": m.repeatable,
             **{k: v for k, v in (rows.get(m.name) or {"status": "pending"}).items() if k != "_id"}}
            for m in MIGRATIONS]
