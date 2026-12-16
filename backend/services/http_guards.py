"""services/http_guards.py — pagar HTTP lintas-endpoint (audit 2026-12-16: S-13, S-17, S-18).

Satu middleware ASGI murni (tanpa BaseHTTPMiddleware → tidak memecah streaming/Range video):

* **IP klien untuk audit (S-13).** Dihitung sekali per request dengan aturan proxy tepercaya
  (`services.ratelimit.client_ip`) lalu dititipkan ke `services.audit.REQUEST_IP`, sehingga setiap
  entri audit membawa IP yang tidak bisa dipalsukan lewat header klien mentah.
* **Batas ukuran body (S-18).** Dulu tanpa batas: multipart di-spool ke disk lalu dibaca penuh ke
  memori SEBELUM cek token/rate-limit. Sekarang `Content-Length` di atas batas → 413 seketika, dan
  body tanpa `Content-Length` (chunked) dihitung saat dibaca → 413 begitu melewati batas.
  Batas: unggahan multipart `MAX_UPLOAD_BODY_BYTES` (bawaan 60 MB = video 50 MB + kelonggaran),
  body lain `MAX_BODY_BYTES` (bawaan 10 MB).
* **Header keamanan dasar (S-17)** untuk respons API: `nosniff`, `X-Frame-Options: SAMEORIGIN`,
  `Referrer-Policy`. CSP/HSTS untuk situs ditambahkan di Caddy (`deploy/render_caddyfile.sh`).
* **Redaksi kredensial di log akses (S-17 ronde 2).** Log akses uvicorn dulu mencatat URL lengkap:
  `?token=` halaman status/GPS, `sig` media bertanda tangan, `key` webhook OpenWA, token path share/
  ulasan/chat. Filter `AccessLogRedactor` mengganti nilainya dengan `REDACTED` (regex sama dgn filter
  log Caddy di `deploy/render_caddyfile.sh`).
* **Jejak audit yang dulu bolong (S-13)**, tanpa menyentuh router domain lain:
  - `POST /api/bookings` (buat booking ERP) dan `PATCH /api/bookings/{id}` (ganti sopir/rute/catatan)
    dicatat ke `audit_logs` setelah respons 2xx (sebelum/sesudah untuk PATCH);
  - ekspor & unduhan berisi data pribadi/keuangan SELALU dicatat;
  - baca massal daftar PII (pelanggan, lead, percakapan, booking) dicatat paling sering sekali per
    pengguna per jalur per 15 menit (cukup untuk deteksi kebocoran, tanpa membanjiri log).
"""
import json
import logging
import os
import re
import time

from fastapi import HTTPException

from services.audit import REQUEST_IP, record

logger = logging.getLogger("travel_fleet.http_guards")

MAX_BODY_BYTES = int(os.environ.get("MAX_BODY_BYTES") or 10 * 1024 * 1024)
MAX_UPLOAD_BODY_BYTES = int(os.environ.get("MAX_UPLOAD_BODY_BYTES") or 60 * 1024 * 1024)

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"SAMEORIGIN"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
]

_BOOKING_CREATE = re.compile(r"^/api/bookings/?$")
_BOOKING_PATCH = re.compile(r"^/api/bookings/(?P<id>[A-Za-z0-9_\-]+)/?$")
# Ekspor/unduhan berisi PII atau angka keuangan → selalu dicatat.
_EXPORTS = re.compile(r"^/api/(finance/export|reports/[a-z\-/]*export|analytics/export|"
                      r"bookings/calendar/export|invoices/[^/]+/export|master/export|"
                      r"payroll/payouts/[^/]+/slip|privacy/customers/[^/]+/export)/?$")
# Baca massal daftar PII → dicatat dengan throttle per (pengguna, jalur).
_BULK_PII = re.compile(r"^/api/(customers|leads|conversations|bookings|payment-proofs|"
                       r"bookings/payment-proofs)/?$")
_BULK_THROTTLE_SECONDS = 900
_BULK_SEEN: dict = {}


# S-17 ronde 2 — sinkron dgn REDACT_RE di deploy/render_caddyfile.sh.
_REDACT_RE = re.compile(r"((?:[?&](?:token|t|sig|key|api_key|access_token|hub[.]verify_token)=)"
                        r"|(?:/(?:chat|reviews?|track|schedule)/))[^&#/?\s\"]+", re.IGNORECASE)


def redact_url(value: str) -> str:
    """Ganti nilai kredensial di URL/path dengan REDACTED (untuk log)."""
    return _REDACT_RE.sub(r"\1REDACTED", value) if isinstance(value, str) else value


class AccessLogRedactor(logging.Filter):
    """Filter logging: argumen string record (uvicorn.access: client, method, path, versi, status)
    disaring `redact_url` sebelum diformat."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.args, tuple) and record.args:
                record.args = tuple(redact_url(a) if isinstance(a, str) else a for a in record.args)
            elif isinstance(record.msg, str):
                record.msg = redact_url(record.msg)
        except Exception:  # noqa: BLE001 — filter log tak boleh membuang baris log
            pass
        return True


def install_log_redaction(names=("uvicorn.access",)) -> None:
    """Pasang filter redaksi (idempoten). Dipanggil saat modul dimuat (setelah uvicorn mengatur logging)."""
    for name in names:
        lg = logging.getLogger(name)
        if not any(isinstance(f, AccessLogRedactor) for f in lg.filters):
            lg.addFilter(AccessLogRedactor())


install_log_redaction()


def body_limit_for(content_type: str) -> int:
    return MAX_UPLOAD_BODY_BYTES if "multipart/form-data" in (content_type or "").lower() else MAX_BODY_BYTES


def _header(scope, name: bytes) -> str:
    for k, v in scope.get("headers") or []:
        if k == name:
            return v.decode("latin1")
    return ""


async def _send_json(send, status: int, detail: str):
    body = json.dumps({"detail": detail}).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode()), *SECURITY_HEADERS]})
    await send({"type": "http.response.body", "body": body})


async def _actor(db, scope) -> dict:
    auth = _header(scope, b"authorization")
    if not auth.startswith("Bearer "):
        return {}
    from services.session_tokens import find_session
    sess = await find_session(db, auth.split(" ", 1)[1].strip())
    if not sess:
        return {}
    u = await db.users.find_one({"id": sess.get("user_id")},
                                {"_id": 0, "id": 1, "name": 1, "role": 1, "email": 1}) or {}
    return {"id": u.get("id"), "name": u.get("name") or u.get("email"), "role": u.get("role")}


def _bulk_due(actor_id: str, path: str) -> bool:
    now = time.time()
    key = f"{actor_id}|{path}"
    if now - _BULK_SEEN.get(key, 0) < _BULK_THROTTLE_SECONDS:
        return False
    _BULK_SEEN[key] = now
    if len(_BULK_SEEN) > 5000:
        for k in [k for k, t in list(_BULK_SEEN.items()) if now - t > _BULK_THROTTLE_SECONDS]:
            _BULK_SEEN.pop(k, None)
    return True


_BOOKING_FIELDS = ("id", "code", "status", "customer_id", "customer_name", "vehicle_id", "driver_id",
                   "start_datetime", "end_datetime", "total_amount", "origin", "destination", "notes",
                   "driver_name")


def _slim(doc) -> dict:
    return {k: doc.get(k) for k in _BOOKING_FIELDS if isinstance(doc, dict) and k in doc}


class GuardMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        from starlette.requests import Request
        from services.ratelimit import client_ip
        ip_token = REQUEST_IP.set(client_ip(Request(scope)))
        try:
            await self._handle(scope, receive, send)
        finally:
            REQUEST_IP.reset(ip_token)

    async def _handle(self, scope, receive, send):
        method = scope.get("method", "GET")
        path = scope.get("path", "")
        limit = body_limit_for(_header(scope, b"content-type"))
        declared = _header(scope, b"content-length")
        if declared.isdigit() and int(declared) > limit:
            return await _send_json(send, 413, f"Ukuran data melebihi batas {limit // (1024 * 1024)} MB")

        received = {"n": 0}

        async def limited_receive():
            message = await receive()
            if message.get("type") == "http.request":
                received["n"] += len(message.get("body") or b"")
                if received["n"] > limit:
                    raise HTTPException(status_code=413,
                                        detail=f"Ukuran data melebihi batas {limit // (1024 * 1024)} MB")
            return message

        audit_kind = None
        booking_id = None
        if method == "POST" and _BOOKING_CREATE.match(path):
            audit_kind = "booking_create"
        elif method == "PATCH" and _BOOKING_PATCH.match(path):
            audit_kind, booking_id = "booking_patch", _BOOKING_PATCH.match(path).group("id")
        elif method == "GET" and _EXPORTS.match(path):
            audit_kind = "export"
        elif method == "GET" and _BULK_PII.match(path):
            audit_kind = "bulk"

        before = None
        if audit_kind == "booking_patch":
            from db import get_db
            try:
                before = await get_db().bookings.find_one({"id": booking_id}, {"_id": 0})
            except Exception:  # noqa: BLE001
                before = None

        state = {"status": 0, "chunks": [], "size": 0}
        capture = audit_kind in ("booking_create", "booking_patch")

        async def guarded_send(message):
            if message.get("type") == "http.response.start":
                state["status"] = int(message.get("status") or 0)
                headers = list(message.get("headers") or [])
                present = {k.lower() for k, _ in headers}
                headers.extend(h for h in SECURITY_HEADERS if h[0] not in present)
                message = {**message, "headers": headers}
            elif capture and message.get("type") == "http.response.body" and state["size"] < 262144:
                chunk = message.get("body") or b""
                state["chunks"].append(chunk)
                state["size"] += len(chunk)
            await send(message)

        await self.app(scope, limited_receive, guarded_send)
        if audit_kind and 200 <= state["status"] < 300:
            try:
                await self._audit(audit_kind, scope, path, before, b"".join(state["chunks"]))
            except Exception as exc:  # noqa: BLE001 — audit tak boleh menggagalkan respons
                logger.warning("audit http (%s) gagal: %s", audit_kind, exc)

    async def _audit(self, kind, scope, path, before, body: bytes):
        from db import get_db
        if kind == "bulk":  # throttle dicek DULU (tanpa query DB) — daftar dibuka sangat sering
            import hashlib
            who = hashlib.sha256(_header(scope, b"authorization").encode()).hexdigest()[:24]
            if not _bulk_due(who, path):
                return
        db = get_db()
        actor = await _actor(db, scope)
        if kind == "booking_create":
            doc = json.loads(body or b"{}")
            await record(db, actor=actor, action="create", entity_type="booking", entity_id=doc.get("id"),
                         after=_slim(doc),
                         summary=f"Buat booking ERP {doc.get('code') or ''} "
                                 f"(Rp {int(doc.get('total_amount') or 0):,}) — {doc.get('status')}")
        elif kind == "booking_patch":
            doc = json.loads(body or b"{}")
            await record(db, actor=actor, action="update", entity_type="booking", entity_id=doc.get("id"),
                         before=_slim(before or {}), after=_slim(doc),
                         summary=f"Ubah booking {doc.get('code') or doc.get('id') or ''}")
        elif kind == "export":
            qs = (scope.get("query_string") or b"").decode("latin1")[:200]
            await record(db, actor=actor, action="export", entity_type="data_export", entity_id=path,
                         summary=f"Ekspor/unduh {path}{'?' + qs if qs else ''}")
        elif kind == "bulk":
            qs = (scope.get("query_string") or b"").decode("latin1")[:200]
            await record(db, actor=actor, action="bulk_read", entity_type="pii_list", entity_id=path,
                         summary=f"Baca daftar {path}{'?' + qs if qs else ''}")


async def read_limited(upload, limit: int) -> bytes:
    """S-18: baca UploadFile paling banyak `limit` byte (+1 utk deteksi) — dulu `await f.read()`
    memuat SELURUH berkas ke memori sebelum ukurannya dicek. Lebih dari batas → 400."""
    data = await upload.read(int(limit) + 1)
    if len(data) > int(limit):
        raise HTTPException(status_code=400,
                            detail=f"Ukuran berkas maksimal {max(1, int(limit) // (1024 * 1024))} MB")
    return data
