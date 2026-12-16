"""services/master_data.py — integritas DATA MASTER & PESAN (perbaikan audit 2026-12-16, domain master).

Isi:
  * `ensure_indexes(db)` — indeks unik/parsial yang dulu hanya dijaga kode:
      - `messages.wa_message_id` (pesan MASUK)            → L-54: webhook paralel = 1 pesan
      - `conversations(channel, contact_phone_normalized)` → L-54/L-59: 1 percakapan per nomor
      - `drivers.user_id` (non-kosong)                     → S-10: 1 akun = 1 sopir
      - `events(processed, created_at)`                    → L-57: penyapu event tertunda
      - `automation_runs(status, created_at)`              → L-57: penyapu run terputus
    Tiap indeks dibuat terpisah: data lama yang ganda membuat INDEKS ITU gagal (tercatat ERROR,
    jalankan `scripts/migrate_master_identity.py` untuk laporannya) tanpa menggagalkan yang lain.
  * `ref_counts(db, specs)` — hitung rujukan per koleksi (pagar hapus/arsip master, L-61).
  * `ARCHIVED_FILTER` — penyaring baku "bukan arsip" untuk daftar master.
"""
import logging

logger = logging.getLogger("travel_fleet.master_data")

# Dokumen master yang diarsipkan (soft-delete) tetap ada agar rujukan riwayat tidak menggantung,
# tetapi disembunyikan dari daftar & pilihan baru.
ARCHIVED_FILTER = {"archived": {"$ne": True}}


async def _one(coll, keys, label, **kw):
    try:
        await coll.create_index(keys, **kw)
    except Exception as exc:  # noqa: BLE001 — data lama ganda: catat, jangan gagalkan boot
        logger.error("INDEKS GAGAL dibuat (%s): %s — jalankan scripts/migrate_master_identity.py", label, exc)


async def ensure_indexes(db):
    await _one(db.messages, [("wa_message_id", 1)], "messages.wa_message_id UNIK (masuk)",
               unique=True, name="wa_message_id_in_unique",
               partialFilterExpression={"direction": "in", "wa_message_id": {"$gt": ""}})
    await _one(db.conversations, [("channel", 1), ("contact_phone_normalized", 1)],
               "conversations(channel, contact_phone_normalized) UNIK",
               unique=True, name="channel_phone_norm_unique",
               partialFilterExpression={"contact_phone_normalized": {"$gt": ""}})
    await _one(db.drivers, [("user_id", 1)], "drivers.user_id UNIK",
               unique=True, name="user_id_unique", partialFilterExpression={"user_id": {"$gt": ""}})
    await _one(db.customers, [("email", 1)], "customers.email")
    await _one(db.events, [("processed", 1), ("created_at", 1)], "events(processed, created_at)")
    await _one(db.automation_runs, [("status", 1), ("created_at", 1)], "automation_runs(status, created_at)")


async def ref_counts(db, specs) -> dict:
    """specs: [(label, collection, query)] → {label: n} (hanya yang > 0)."""
    out = {}
    for label, coll, query in specs:
        n = await db[coll].count_documents(query, limit=1000)
        if n:
            out[label] = n
    return out


def refs_text(counts: dict) -> str:
    return ", ".join(f"{n} {label}" for label, n in counts.items())
