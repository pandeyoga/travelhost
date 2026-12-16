"""services/audit.py — Audit Log Engine (Phase 8 / A1).

Catat aksi sensitif (CRUD master, keuangan, pengaturan, hapus) ke koleksi
`audit_logs` secara append-only. **Defensif**: kegagalan menulis audit TIDAK
pernah menggagalkan request bisnis (selalu di-try/except).

Skema (sinkron docs/03_DATA_MODEL.md §audit_logs):
  id, actor_id, action, entity_type, entity_id, before, after, timestamp
  (+ actor_name, actor_role, summary untuk keterbacaan di UI).

S-13 ronde 2 — **rantai hash tahan ubah**: setiap entri baru membawa `seq` (berurutan, indeks unik),
`prev_hash` (= `hash` entri `seq-1`; entri pertama = 64 nol) dan `hash` = sha256 atas JSON kanonik
seluruh field entri (kecuali `_id`/`hash`, kunci diurutkan) — termasuk `prev_hash`. Mengubah, menghapus,
atau menyisipkan entri di tengah membuat `verify_chain` (GET /api/audit-logs/verify, owner) menunjuk
`seq` yang rusak. Entri lama (sebelum fitur ini) tidak ber-`seq` dan dilaporkan terpisah (`legacy`).
Batas: pemegang akses tulis DB bisa menulis ulang SELURUH ekor rantai → catat `head.hash` hasil
verifikasi di luar server (jangkar) secara berkala.

Kegagalan menulis audit TIDAK lagi hilang diam-diam: log ERROR, penghitung (`audit_health` di
`settings` + `chain_status()`), notifikasi in-app owner/ops (maks 1/jam), dan entri yang gagal
diantre di memori lalu dicoba lagi pada penulisan audit berikutnya. Aksi bisnis tetap tidak diblokir.
"""
import asyncio
import hashlib
import json
import logging
import random
import weakref
from collections import deque
from contextvars import ContextVar
from datetime import datetime, timezone

from pymongo.errors import DuplicateKeyError

from core_utils import new_id, now_iso

logger = logging.getLogger("travel_fleet.audit")

# S-13: IP klien per-request, diisi middleware services/http_guards dengan aturan proxy tepercaya
# (services/ratelimit.client_ip) — BUKAN dari header X-Forwarded-For mentah kiriman klien.
REQUEST_IP: ContextVar = ContextVar("audit_request_ip", default="")

# Field yang tak relevan / sensitif untuk snapshot audit.
_SKIP = {"_id", "password_hash", "updated_at", "chat_token", "token_hash", "public_token",
         "mfa_secret_enc", "mfa_pending_enc", "mfa_backup_hashes", "mfa_last_step"}

# Batas panjang teks audit (INV-CLEAN-01 / BUG-0127).
# Kenapa: `summary` disusun dari nama entitas yang dikirim pengguna. Saat penjaga adversarial
# (atau penyerang) menembak nama 60.000 karakter, satu baris audit ikut membengkak jadi 60.016
# karakter — tabel Audit Log melebar tak terkendali, ekspor jadi raksasa, dan tak ada satu pun
# error di log. Audit adalah CATATAN, bukan tempat menyimpan payload: cukup dipotong.
_SUMMARY_MAX = 300
_VALUE_MAX = 2000


def _clip(value, limit: int):
    """Potong teks panjang (rekursif untuk dict/list snapshot) + beri penanda jelas."""
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + f"…[dipotong, {len(value)} karakter]"
    if isinstance(value, dict):
        return {k: _clip(v, limit) for k, v in value.items()}
    if isinstance(value, list):
        return [_clip(v, limit) for v in value[:200]]
    return value


def _clean(doc):
    if not isinstance(doc, dict):
        return doc
    out = {k: v for k, v in doc.items() if k not in _SKIP}
    out.pop("password_hash", None)  # jaminan: hash tak pernah masuk audit
    return out


def _diff(before, after):
    """Hanya field yang berubah (untuk action=update) agar audit ringkas."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        return _clean(before), _clean(after)
    b, a = {}, {}
    for k in (set(before) | set(after)):
        if k in _SKIP:
            continue
        if before.get(k) != after.get(k):
            b[k] = before.get(k)
            a[k] = after.get(k)
    return b, a


GENESIS_HASH = "0" * 64
_HASH_EXCLUDE = ("_id", "hash")
_CHAIN_RETRIES = 25
_LOCK_TIMEOUT = 3.0
_PENDING_MAX = 500
_PENDING_TRIES = 20
_LOCKS: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()  # satu kunci per event loop
_PENDING: deque = deque(maxlen=_PENDING_MAX)
_FLUSHING = {"on": False}
_STATS = {"write_failures": 0, "unchained_writes": 0, "last_failure_at": None, "last_failure": "",
          "pending_dropped": 0}


def canonical(entry: dict) -> bytes:
    """JSON kanonik entri (tanpa `_id`/`hash`) — dasar hash rantai."""
    body = {k: v for k, v in entry.items() if k not in _HASH_EXCLUDE}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      default=str).encode("utf-8")


def entry_hash(entry: dict) -> str:
    return hashlib.sha256(canonical(entry)).hexdigest()


def _normalize(doc: dict) -> dict:
    """Bulatkan ke tipe JSON murni SEBELUM di-hash & disimpan → isi yang dibaca balik dari Mongo identik
    dgn yang di-hash (datetime/ObjectId/Decimal/set di snapshot jadi string; dulu tipe asing → gagal tulis)."""
    return json.loads(json.dumps(doc, default=str))


async def _last_link(db):
    return await db.audit_logs.find_one({"seq": {"$type": "number"}}, {"_id": 0, "seq": 1, "hash": 1},
                                        sort=[("seq", -1)])


async def _insert_chained(db, doc: dict) -> dict:
    """Sisipkan entri di ujung rantai. Kunci in-process + indeks unik `seq` (CAS lintas worker)."""
    for _ in range(_CHAIN_RETRIES):
        last = await _last_link(db)
        entry = {**doc, "seq": int(last["seq"]) + 1 if last else 1,
                 "prev_hash": (last or {}).get("hash") or GENESIS_HASH}
        entry["hash"] = entry_hash(entry)
        try:
            await db.audit_logs.insert_one(dict(entry))
            return entry
        except DuplicateKeyError as exc:
            if "seq" not in str(exc):  # id kembar (mustahil praktis) ≠ balapan rantai
                raise
            await asyncio.sleep(random.uniform(0.001, 0.02))  # worker lain mengambil seq ini
    raise RuntimeError("rantai audit sibuk (seq terus bentrok)")


def _chain_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _LOCKS.get(loop)
    if lock is None:
        lock = _LOCKS[loop] = asyncio.Lock()
    return lock


async def _write(db, doc: dict) -> None:
    """Tulis berantai; kunci tak kunjung didapat/rantai sibuk → tetap tulis TANPA rantai (ditandai &
    dihitung) agar jejak tidak hilang. Kegagalan DB → raise ke pemanggil (ditangani `record`)."""
    lock = _chain_lock()
    try:
        await asyncio.wait_for(lock.acquire(), timeout=_LOCK_TIMEOUT)
    except asyncio.TimeoutError:
        locked = False
    else:
        locked = True
    try:
        if locked:
            try:
                await _insert_chained(db, doc)
                return
            except RuntimeError as exc:
                reason = str(exc)
        else:
            reason = "kunci rantai audit tak didapat"
        _STATS["unchained_writes"] += 1
        logger.error("AUDIT TANPA RANTAI %s %s: %s", doc.get("action"), doc.get("entity_id"), reason)
        await db.audit_logs.insert_one({**doc, "chain_error": reason})
    finally:
        if locked:
            lock.release()


async def _flush_pending(db) -> None:
    if _FLUSHING["on"]:  # pemanggil paralel tak boleh menulis entri antrean yang sama dua kali
        return
    _FLUSHING["on"] = True
    try:
        while _PENDING:
            item = _PENDING[0]
            item["tries"] += 1
            if item["tries"] > _PENDING_TRIES:  # gagal terus (bukan sekadar DB putus) → lepas, catat
                _PENDING.popleft()
                _STATS["pending_dropped"] += 1
                logger.error("AUDIT DIBUANG setelah %s percobaan: %s", _PENDING_TRIES,
                             json.dumps(item["doc"], ensure_ascii=False)[:2000])
                continue
            await _write(db, item["doc"])  # gagal → raise; sisa antrean tetap utk percobaan berikutnya
            _PENDING.popleft()
    finally:
        _FLUSHING["on"] = False


async def _report_failure(db, doc: dict, exc: Exception) -> None:
    """Penghitung persisten + notifikasi owner/ops (dedupe per jam). Best-effort, tak pernah raise."""
    try:
        now = datetime.now(timezone.utc)
        await asyncio.wait_for(db.settings.update_one(
            {"key": "audit_health"},
            {"$inc": {"value.write_failures": 1},
             "$set": {"value.last_failure_at": now.isoformat(),
                      "value.last_failure": f"{doc.get('action')} {doc.get('entity_type')} {doc.get('entity_id')}"[:200],
                      "value.last_error": str(exc)[:300]}},
            upsert=True), timeout=2.0)
        from services.notifications import create_task
        await asyncio.wait_for(create_task(db, f"audit-write-failed:{now.strftime('%Y%m%d%H')}", {
            "type": "audit_write_failed", "title": "Jejak audit gagal dicatat",
            "body": "Satu atau lebih entri audit gagal ditulis (aksi bisnis tetap berjalan). Entri diantre "
                    "untuk dicoba lagi; periksa log server (AUDIT GAGAL DICATAT) & kesehatan database.",
            "target_role": "manager", "ref_type": "audit", "ref_id": doc.get("id")}), timeout=2.0)
    except Exception:  # noqa: BLE001 — DB kemungkinan sedang bermasalah; log ERROR sudah ditulis
        pass


def chain_status() -> dict:
    """Penghitung proses ini (sejak start) — ditampilkan di hasil verifikasi rantai."""
    return {**_STATS, "pending_retry": len(_PENDING)}


async def record(db, *, actor=None, action="", entity_type="", entity_id="",
                 before=None, after=None, summary=None):
    """Tulis satu entri audit. Tidak pernah raise (audit != alur bisnis)."""
    doc = None
    try:
        if action == "update" and before is not None and after is not None:
            before, after = _diff(before, after)
        else:
            before, after = _clean(before), _clean(after)
        actor = actor or {}
        doc = _normalize({
            "id": new_id("aud"),
            "actor_id": actor.get("id"),
            "actor_name": _clip(actor.get("name"), 120),
            "actor_role": actor.get("role"),
            "action": action,
            "entity_type": entity_type,
            "entity_id": _clip(entity_id, 120),
            "before": _clip(before, _VALUE_MAX),
            "after": _clip(after, _VALUE_MAX),
            "summary": _clip(summary or f"{action} {entity_type} {entity_id}".strip(),
                             _SUMMARY_MAX),
            "ip": REQUEST_IP.get() or None,
            "timestamp": now_iso(),
        })
        if _PENDING:  # entri yang dulu gagal ditulis duluan (urutan rantai mengikuti urutan kejadian)
            try:
                await _flush_pending(db)
            except Exception as exc:  # noqa: BLE001
                logger.error("AUDIT: antrean %s entri belum bisa ditulis ulang: %s", len(_PENDING), exc)
        await _write(db, doc)
    except Exception as exc:  # noqa: BLE001 — audit tak boleh menggagalkan bisnis
        # L-72/E-64 + S-13 ronde 2: dulu ditelan diam-diam → kini ERROR lengkap, penghitung, notifikasi
        # owner/ops, dan entri diantre untuk ditulis ulang (bukan hilang).
        _STATS["write_failures"] += 1
        _STATS["last_failure_at"] = now_iso()
        _STATS["last_failure"] = f"{action} {entity_type} {entity_id}"[:200]
        logger.error("AUDIT GAGAL DICATAT %s %s %s: %s — %s", action, entity_type, entity_id,
                     (summary or "")[:200], exc, exc_info=True)
        if doc is not None:
            if len(_PENDING) >= _PENDING_MAX:
                _STATS["pending_dropped"] += 1
            _PENDING.append({"doc": doc, "tries": 0})
            await _report_failure(db, doc, exc)


async def verify_chain(db, from_seq: int = 1, limit: int = 200000) -> dict:
    """Periksa rantai hash audit (baca-saja). Laporan: entri hilang (seq loncat), isi diubah (hash
    tak cocok), sambungan putus (prev_hash ≠ hash entri sebelumnya), dan entri tanpa rantai yang
    muncul SETELAH rantai dimulai (mis. disisipkan langsung ke DB)."""
    from_seq = max(1, int(from_seq or 1))
    breaks, checked, expect_seq, last = [], 0, from_seq, None
    if from_seq == 1:
        expected_prev = GENESIS_HASH
    else:
        anchor = await db.audit_logs.find_one({"seq": from_seq - 1}, {"_id": 0, "hash": 1})
        expected_prev = (anchor or {}).get("hash")
        if not anchor:
            breaks.append({"seq": from_seq - 1, "problem": "missing", "detail": "entri jangkar sebelum rentang hilang"})
    cursor = db.audit_logs.find({"seq": {"$gte": from_seq}}, {"_id": 0}).sort("seq", 1).limit(int(limit))
    async for e in cursor:
        seq = int(e.get("seq") or 0)
        if seq != expect_seq:
            breaks.append({"seq": expect_seq, "problem": "missing",
                           "detail": f"entri seq {expect_seq}..{seq - 1} hilang/dihapus"})
            expected_prev = None
        if expected_prev is not None and e.get("prev_hash") != expected_prev:
            breaks.append({"seq": seq, "id": e.get("id"), "problem": "prev_mismatch",
                           "detail": "sambungan ke entri sebelumnya tidak cocok"})
        if entry_hash(e) != e.get("hash"):
            breaks.append({"seq": seq, "id": e.get("id"), "problem": "hash_mismatch",
                           "detail": "isi entri berubah setelah dicatat"})
        expected_prev, expect_seq, last, checked = e.get("hash"), seq + 1, e, checked + 1
    head = await _last_link(db)
    first = await db.audit_logs.find_one({"seq": {"$type": "number"}}, {"_id": 0, "timestamp": 1},
                                         sort=[("seq", 1)])
    unchained = legacy = 0
    if first:
        unchained = await db.audit_logs.count_documents({"seq": {"$exists": False},
                                                         "timestamp": {"$gte": first.get("timestamp")}})
        legacy = await db.audit_logs.count_documents({"seq": {"$exists": False},
                                                      "timestamp": {"$lt": first.get("timestamp")}})
    else:
        legacy = await db.audit_logs.count_documents({"seq": {"$exists": False}})
    health = await db.settings.find_one({"key": "audit_health"}, {"_id": 0, "value": 1}) or {}
    truncated = bool(last and head and int(last["seq"]) < int(head["seq"]))
    return {
        "ok": not breaks and not unchained,
        "checked": checked, "from_seq": from_seq, "last_seq": int(last["seq"]) if last else None,
        "next_from_seq": int(last["seq"]) + 1 if truncated else None,
        "head": {"seq": int(head["seq"]), "hash": head.get("hash")} if head else None,
        "breaks_total": len(breaks), "breaks": breaks[:100],
        "unchained_after_start": unchained, "legacy_unchained": legacy,
        "write_failures_total": int((health.get("value") or {}).get("write_failures") or 0),
        "last_write_failure_at": (health.get("value") or {}).get("last_failure_at"),
        "process": chain_status(),
    }


async def ensure_indexes(db):
    await db.audit_logs.create_index("seq", unique=True, name="seq_unique",
                                     partialFilterExpression={"seq": {"$type": "number"}})
    await db.audit_logs.create_index([("timestamp", -1)])
