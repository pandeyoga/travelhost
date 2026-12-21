"""db.py — Motor (async MongoDB) client + accessor.
Env: MONGO_URL, DB_NAME (jangan di-hardcode).

Daya tahan tulis (audit 2026-12-16, L-74 / R1-09): bawaan driver `w:1` mengakui tulisan begitu masuk
MEMORI mongod (journal disinkron ±100 ms kemudian) — crash keras di jendela itu bisa menghilangkan
pembayaran yang sudah "tercatat" di UI/WA. Kini bawaan klien `w="majority"` + `journal=True`:
  * standalone (sekarang): diakui setelah tertulis ke journal di disk;
  * replica set 1 node (opsional, `deploy/enable_replset.sh`): sama, plus transaksi & retryable writes.
Opsi di MONGO_URL (`?w=...&journal=...`) tetap menang; matikan lewat `MONGO_WRITE_CONCERN=1` /
`MONGO_JOURNAL=0` bila memang perlu (mis. uji beban).
"""
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from dotenv import load_dotenv
from motor.motor_asyncio import AsyncIOMotorClient

load_dotenv(Path(__file__).parent / ".env")

_MONGO_URL = os.environ["MONGO_URL"]
_DB_NAME = os.environ.get("DB_NAME", "app_db")


def durability_options(url: str, env=os.environ) -> dict:
    """Opsi write concern bawaan untuk klien aplikasi (tak menimpa opsi yang ditulis di URL)."""
    query = {k.lower() for k in parse_qs(urlsplit(url).query)}
    opts = {}
    if "w" not in query:
        w = (env.get("MONGO_WRITE_CONCERN") or "majority").strip()
        opts["w"] = int(w) if w.isdigit() else w
    if "journal" not in query and "j" not in query:
        opts["journal"] = (env.get("MONGO_JOURNAL") or "1").strip().lower() not in ("0", "false", "no")
        if opts.get("w") == 0:  # w:0 (tanpa pengakuan) tak boleh digabung journal=True
            opts["journal"] = False
    return opts


_client = AsyncIOMotorClient(_MONGO_URL, **durability_options(_MONGO_URL))
db = _client[_DB_NAME]


def get_db():
    """Kembalikan handle database kanonik."""
    return db


def close():
    _client.close()
