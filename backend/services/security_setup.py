"""services/security_setup.py — langkah startup perbaikan keamanan audit 2026-12-16 (idempoten).

Satu pintu dipanggil dari blok indeks `server.py`; tiap langkah berdiri sendiri (gagal satu tidak
menggagalkan yang lain, dicatat ERROR):
  * S-07: token sesi → hash (+ indeks `token_hash`, migrasi sesi lama tanpa logout massal);
  * S-09: token/app_secret WhatsApp Meta plaintext lama → vault terenkripsi (bila kunci vault ada);
  * S-04: isi peran aset dokumen lama (logo publik; TTD/cap/lainnya privat).
  * S-13 ronde 2: indeks rantai hash `audit_logs.seq` (unik parsial) + `timestamp`;
  * S-18 ronde 2: koleksi batas laju publik persisten `rate_limits` (TTL `expire_at`).
"""
import logging

logger = logging.getLogger("travel_fleet.security_setup")


async def ensure_indexes(db):
    from services import audit, media_lib, ratelimit, session_tokens
    from services import whatsapp as wa
    for label, step in (("session_tokens", session_tokens.ensure_indexes),
                        ("wa_secrets_to_vault", wa.migrate_meta_secrets),
                        ("doc_asset_roles", media_lib.backfill_doc_roles),
                        ("audit_chain", audit.ensure_indexes),
                        ("rate_limits", ratelimit.ensure_indexes)):
        try:
            await step(db)
        except Exception as exc:  # noqa: BLE001
            logger.error("startup keamanan '%s' gagal: %s", label, exc)
