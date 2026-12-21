"""services/ratelimit.py — Rate limiter in-memory (Phase 8 / A3, diperluas E0/G7).

- allow(): sliding-window per-key utk endpoint publik (/api/public/*) dari spam/abuse.
- note_failure()/failure_count()/clear_failures(): pelacakan KEGAGALAN login
  (anti brute-force). Hanya kegagalan yang dihitung; login sukses membersihkan budget,
  sehingga login sah berulang (mis. testing) tidak terkena limit.
In-memory (cukup utk satu instance, tanpa dependency eksternal).
"""
import time
from collections import defaultdict, deque
from threading import Lock

_HITS = defaultdict(deque)
_FAILS = defaultdict(deque)
_LOCK = Lock()


def allow(key: str, limit: int, window: float) -> bool:
    """True bila masih di bawah `limit` request dalam `window` detik (sliding)."""
    now = time.time()
    cutoff = now - window
    with _LOCK:
        dq = _HITS[key]
        while dq and dq[0] < cutoff:
            dq.popleft()
        if len(dq) >= limit:
            return False
        dq.append(now)
        if len(_HITS) > 10000:  # cegah growth tak terbatas utk key idle
            for k in [k for k, v in list(_HITS.items()) if not v]:
                _HITS.pop(k, None)
        return True


def note_failure(key: str, window: float = 300.0) -> None:
    """Catat satu kegagalan login utk `key` (mis. ip+email)."""
    now = time.time()
    cutoff = now - window
    with _LOCK:
        dq = _FAILS[key]
        while dq and dq[0] < cutoff:
            dq.popleft()
        dq.append(now)
        if len(_FAILS) > 10000:
            for k in [k for k, v in list(_FAILS.items()) if not v]:
                _FAILS.pop(k, None)


def failure_count(key: str, window: float = 300.0) -> int:
    """Jumlah kegagalan login dalam `window` detik terakhir."""
    now = time.time()
    cutoff = now - window
    with _LOCK:
        dq = _FAILS[key]
        while dq and dq[0] < cutoff:
            dq.popleft()
        return len(dq)


def clear_failures(key: str) -> None:
    with _LOCK:
        _FAILS.pop(key, None)


_PRIVATE_NETS = ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
                 "100.64.0.0/10", "::1/128", "fc00::/7", "fe80::/10")


def _trusted_nets():
    """S-07: proxy tepercaya dari env `TRUSTED_PROXY` (daftar IP/CIDR dipisah koma; `private` = rentang
    privat/loopback, mis. jaringan Docker tempat Caddy berada). Kosong = TIDAK ada proxy tepercaya."""
    import ipaddress
    import os
    raw = (os.environ.get("TRUSTED_PROXY") or "").strip()
    nets = []
    for part in [p.strip() for p in raw.split(",") if p.strip()]:
        for item in (_PRIVATE_NETS if part.lower() == "private" else (part,)):
            try:
                nets.append(ipaddress.ip_network(item, strict=False))
            except ValueError:
                continue
    return nets


def _in(nets, host: str) -> bool:
    import ipaddress
    try:
        addr = ipaddress.ip_address(str(host or "").strip())
    except ValueError:
        return False
    return any(addr.version == n.version and addr in n for n in nets)


def client_ip(request) -> str:
    """IP klien (S-07, audit 2026-12-16).

    Dulu hop pertama `X-Forwarded-For` diambil dari SIAPA PUN → penyerang memalsukan IP (lolos batas
    laju, mengotori jejak audit, atau mengunci akun orang lain lewat IP bersama). Sekarang header itu
    hanya dipercaya bila peer langsung adalah proxy tepercaya (`TRUSTED_PROXY`), dan dibaca dari
    KANAN: alamat pertama yang bukan proxy tepercaya = klien. Tanpa `TRUSTED_PROXY` dipakai alamat
    peer (`request.client.host`; di Docker, uvicorn `--proxy-headers` sudah mengisinya dari Caddy,
    yang membuang XFF kiriman klien tak tepercaya)."""
    peer = request.client.host if getattr(request, "client", None) else ""
    nets = _trusted_nets()
    xff = request.headers.get("x-forwarded-for") if nets and _in(nets, peer) else None
    if xff:
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        for hop in reversed(hops):
            if not _in(nets, hop):
                return hop
        if hops:
            return hops[0]
    return peer or "unknown"


# === RC-10: pelacakan KEGAGALAN login PERSISTEN (Mongo + TTL) ===
# Versi in-memory di atas hilang saat restart & tak lintas-worker. Untuk anti brute-force
# yang andal (multi-worker / setelah restart), simpan kegagalan di koleksi `login_failures`
# (TTL index dibuat di server startup). Hitungan difilter berdasarkan `ts` dalam window,
# jadi tetap benar walau TTL cleanup Mongo tertunda beberapa detik.
from datetime import datetime as _dt_rl, timedelta as _td_rl, timezone as _tz_rl


async def note_failure_db(db, key: str, window: float = 300.0) -> None:
    """Catat satu kegagalan login (persisten)."""
    now = _dt_rl.now(_tz_rl.utc)
    await db.login_failures.insert_one(
        {"key": key, "ts": now, "expire_at": now + _td_rl(seconds=window)})


async def failure_count_db(db, key: str, window: float = 300.0) -> int:
    """Jumlah kegagalan login dalam `window` detik terakhir (persisten)."""
    cutoff = _dt_rl.now(_tz_rl.utc) - _td_rl(seconds=window)
    return await db.login_failures.count_documents({"key": key, "ts": {"$gte": cutoff}})


async def clear_failures_db(db, key: str) -> None:
    """Bersihkan budget kegagalan (dipanggil saat login sukses)."""
    await db.login_failures.delete_many({"key": key})


# === S-18 ronde 2: batas laju PUBLIK persisten (Mongo, koleksi `rate_limits` ber-TTL) ===
# `allow()` di atas in-memory: hilang saat restart/deploy dan tidak berbagi antar-worker → penyerang
# cukup menunggu restart (atau memukul worker lain) untuk mendapat kuota baru. Endpoint publik sensitif
# (lookup pesanan, unggah bukti, lead, chat, ulasan) kini memakai penghitung jendela-geser di Mongo:
# ember tetap per jendela (`$inc` atomik, upsert) + perkiraan geser dari ember sebelumnya
# (estimasi = n_sebelumnya × sisa_porsi + n_sekarang). DB bermasalah → jatuh ke `allow()` in-memory
# (fail-open terkendali, dicatat ERROR) agar formulir pelanggan tidak mati karena limiter.
import logging as _logging_rl

_rl_logger = _logging_rl.getLogger("travel_fleet.ratelimit")
RATE_COLL = "rate_limits"


async def allow_db(db, key: str, limit: int, window: float) -> bool:
    """True bila `key` masih di bawah `limit` permintaan per `window` detik (persisten, lintas restart)."""
    from pymongo import ReturnDocument
    from pymongo.errors import DuplicateKeyError
    w = max(1, int(window))
    now = time.time()
    bucket = int(now // w)
    frac = (now - bucket * w) / w
    expire = _dt_rl.fromtimestamp((bucket + 2) * w, tz=_tz_rl.utc)
    try:
        for attempt in (0, 1):
            try:
                cur = await db[RATE_COLL].find_one_and_update(
                    {"_id": f"{key}|{w}|{bucket}"},
                    {"$inc": {"n": 1}, "$setOnInsert": {"key": key, "expire_at": expire}},
                    upsert=True, return_document=ReturnDocument.AFTER)
                break
            except DuplicateKeyError:  # dua upsert pertama bersamaan — ulangi sekali
                if attempt:
                    raise
        prev = await db[RATE_COLL].find_one({"_id": f"{key}|{w}|{bucket - 1}"}, {"n": 1})
        estimate = int((prev or {}).get("n") or 0) * (1.0 - frac) + int((cur or {}).get("n") or 0)
        return estimate <= limit
    except Exception as exc:  # noqa: BLE001
        _rl_logger.error("rate limit DB gagal (%s) — pakai limiter in-memory: %s", key, exc)
        return allow(key, limit, window)


async def ensure_indexes(db):
    await db[RATE_COLL].create_index("expire_at", expireAfterSeconds=0)
