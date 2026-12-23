"""services/group_public.py — HALAMAN PUBLIK status grup multi-unit + bukti transfer grup (H-11).

- Token turunan HMAC-SHA256 BERVERSI: `"{versi}.{sig}"`, sig = HMAC(K, "grp|{gid}|{versi}"). Token TIDAK
  disimpan di DB (dump DB tidak membocorkan tautan); dirotasi dengan `public_token_version += 1`.
  K = HKDF dari `SETTINGS_ENCRYPTION_KEY_B64` bila kunci vault diprovisi; bila belum (instalasi kecil),
  rahasia acak 32 byte dibuat sekali di `settings` (pola media_lib) — default sementara (S-09).
- Kedaluwarsa: 30 hari setelah unit terakhir selesai/batal → 410. Token salah/tidak dikenal → 404.
- Payload ALLOWLIST (R5 §5.2): kode GRP, status turunan, unit (armada, jadwal, kota jemput, status), Σ total/
  terbayar/sisa/DP grup, batas hold, rekening tujuan, status bukti. TANPA telepon/alamat pelanggan, sopir,
  id internal, catatan internal, maupun URL bukti.
- Bukti transfer grup: `payment_proofs` dengan `group_id` (dan `booking_id = group_id` sehingga indeks unik
  "satu bukti menunggu" R4-04 berlaku per grup). Verifikasi ops → `group_payments` berkunci `proof:{id}`
  (uang yang tak muat = titipan, tidak ditolak).
"""
import base64
import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

from core_utils import money, new_id, now_iso, safe_doc
from services.audit import record
from services.events import emit
from services import booking_groups as grp
from services.booking_groups import GroupError

TOKEN_TTL_DAYS_AFTER_END = 30
_KEY = {"v": None}
STATUS_MESSAGE = {
    "hold": "Unit-unit Anda sudah kami tahan. Selesaikan DP grup sebelum batas waktu, lalu unggah bukti transfer.",
    "confirmed": "Pesanan grup Anda sudah dikonfirmasi. Terima kasih!",
    "ongoing": "Perjalanan sedang berlangsung. Selamat jalan!",
    "completed": "Perjalanan selesai. Terima kasih telah memakai layanan kami!",
    "cancelled": "Pesanan grup ini sudah dibatalkan.",
}


async def _key(db) -> bytes:
    if _KEY["v"]:
        return _KEY["v"]
    raw = (os.environ.get("SETTINGS_ENCRYPTION_KEY_B64") or "").strip()
    master = None
    if raw:
        try:
            master = base64.b64decode(raw)
        except Exception:  # noqa: BLE001 — kunci rusak → jatuh ke rahasia settings (bukan gagal terbuka)
            master = None
    if master and len(master) == 32:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF
        _KEY["v"] = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                         info=b"rahaza-group-public-token-v1").derive(master)
        return _KEY["v"]
    import secrets
    doc = await db.settings.find_one_and_update(
        {"key": "group_token_secret"}, {"$setOnInsert": {"key": "group_token_secret", "value": secrets.token_hex(32)}},
        upsert=True, return_document=True)
    if not doc or not doc.get("value"):
        doc = await db.settings.find_one({"key": "group_token_secret"}, {"_id": 0})
    _KEY["v"] = str(doc["value"]).encode()
    return _KEY["v"]


def _sig(key: bytes, gid: str, version: int) -> str:
    mac = hmac.new(key, f"grp|{gid}|{int(version)}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")[:32]


async def public_token(db, g: dict) -> str:
    v = int(g.get("public_token_version") or 1)
    return f"{v}.{_sig(await _key(db), g['id'], v)}"


async def status_link(db, g: dict) -> str:
    """Tautan halaman status grup untuk WA (absolut bila PUBLIC_SITE_URL diset)."""
    from urllib.parse import quote
    from services.reviews import site_url
    base = site_url()
    if not base:
        return ""
    return f"{base}/booking/group?code={quote(str(g.get('code') or ''))}&token={quote(await public_token(db, g))}"


def _expires_at(g: dict, kids: list):
    s = grp.derive_group(g, kids)["status"]
    if s not in ("completed", "cancelled"):
        return None
    last = [str(k.get("cancelled_at") or k.get("hold_expired_at") or k.get("end_datetime") or "") for k in kids]
    last = [x for x in last if x]
    from services.geo import parse_iso
    dt = parse_iso(max(last)) if last else None
    return (dt + timedelta(days=TOKEN_TTL_DAYS_AFTER_END)) if dt else None


async def group_by_token(db, code: str, token: str) -> dict:
    tok = str(token or "").strip()
    g = await db.booking_groups.find_one({"code": str(code or "").strip().upper()[:20], "state": "active"},
                                         {"_id": 0}) if tok else None
    if not g or g.get("finance_mode") == grp.FINANCE_LEGACY or "." not in tok:
        raise GroupError("Tautan status grup tidak valid", status_code=404)
    ver, _, sig = tok.partition(".")
    cur = int(g.get("public_token_version") or 1)
    if not ver.isdigit() or int(ver) != cur or not hmac.compare_digest(sig.encode(), _sig(await _key(db), g["id"], cur).encode()):
        raise GroupError("Tautan status grup tidak valid", status_code=404)
    exp = _expires_at(g, await grp._children(db, g["id"]))
    if exp and exp < datetime.now(timezone.utc):
        raise GroupError("Tautan status grup sudah kedaluwarsa", status_code=410)
    return g


async def rotate_token(db, gid: str, user) -> dict:
    g = await grp.group_or_404(db, gid)
    await db.booking_groups.update_one({"id": gid}, {"$inc": {"public_token_version": 1}})
    await record(db, actor=user, action="update", entity_type="booking_group", entity_id=gid,
                 summary=f"Cabut & buat ulang tautan status publik {g.get('code')}")
    return await admin_link(db, gid)


async def admin_link(db, gid: str) -> dict:
    g = await grp.group_or_404(db, gid)
    if g.get("finance_mode") == grp.FINANCE_LEGACY:
        raise GroupError("Rombongan lama (per unit) tidak punya halaman status grup", status_code=409)
    tok = await public_token(db, g)
    return {"code": g.get("code"), "token": tok, "url": await status_link(db, g),
            "path": f"/booking/group?code={g.get('code')}&token={tok}", "version": int(g.get("public_token_version") or 1)}


async def lookup(db, code: str, phone: str):
    """Kode GRP + nomor WhatsApp pelanggan → token (tanpa akun)."""
    from services.booking_public import normalize_phone
    g = await db.booking_groups.find_one({"code": str(code or "").strip().upper()[:20], "state": "active",
                                          "finance_mode": {"$ne": grp.FINANCE_LEGACY}}, {"_id": 0})
    norm = normalize_phone(phone)
    if not g or not norm:
        return None
    cust = await db.customers.find_one({"id": g.get("customer_id")}, {"_id": 0, "phone": 1, "phone_normalized": 1}) or {}
    if norm not in {normalize_phone(cust.get("phone")), str(cust.get("phone_normalized") or "")} - {""}:
        return None
    return g


async def public_payload(db, g: dict) -> dict:
    from services import booking_flow as bf
    kids = await grp._children(db, g["id"])
    s = grp.derive_group(g, kids)
    proofs = await db.payment_proofs.find({"group_id": g["id"]}, {"_id": 0}).sort("created_at", -1).to_list(20)
    flow = await bf.get_flow(db)
    waiting = any(p.get("status") == "pending" for p in proofs)
    exp = _expires_at(g, kids)
    return {
        "code": g.get("code"), "status": s["status"], "message": STATUS_MESSAGE.get(s["status"], ""),
        "unit_count": s["unit_count"], "active_units": s["active_units"],
        "units": [{"index": k.get("group_index"), "vehicle_name": k.get("vehicle_name"),
                   "vehicle_type": k.get("requested_vehicle_type"), "start_datetime": k.get("start_datetime"),
                   "end_datetime": k.get("end_datetime"), "origin": k.get("origin") or "",
                   "destination": k.get("destination") or "", "status": k.get("status")} for k in kids],
        "total_amount": s["total_amount"], "paid_amount": s["paid_amount"], "outstanding": s["outstanding"],
        "dp_required": s["dp_required"], "dp_outstanding": s["dp_outstanding"],
        "retained_cancelled": s.get("retained_cancelled") or 0,  # denda unit batal yang ditahan (uang pelanggan)
        "hold_expires_at": g.get("hold_expires_at") if s["status"] == "hold" else None,
        "payment": flow.get("payment"),
        "can_upload_proof": s["status"] in ("hold", "confirmed", "ongoing") and s["outstanding"] > 0 and not waiting,
        "proofs": [{"id": p.get("id"), "status": p.get("status"), "amount_claimed": money(p.get("amount_claimed")),
                    "created_at": p.get("created_at"), "reject_reason": p.get("reject_reason") or ""} for p in proofs],
        "link_expires_at": exp.isoformat() if exp else None,
    }


async def attach_group_proof(db, g: dict, *, data: bytes, content_type: str, filename: str,
                             amount_claimed=0, sender_name="", bank="", note="") -> dict:
    from pymongo.errors import DuplicateKeyError
    from services import booking_public as bp
    from services import media_lib as ml
    from services import media_store as ms
    payload = await public_payload(db, g)
    if not payload["can_upload_proof"]:
        raise GroupError("Bukti transfer tidak bisa diunggah sekarang (sudah lunas, dibatalkan, atau bukti "
                         "sebelumnya masih diverifikasi)")
    if not data:
        raise GroupError("Berkas bukti pembayaran kosong")
    if len(data) > bp.PROOF_MAX_BYTES:
        raise GroupError(f"Ukuran bukti maksimal {bp.PROOF_MAX_BYTES // (1024 * 1024)} MB")
    kind, _ext, _limit = ms.classify(content_type)
    if kind != "image":
        raise GroupError("Bukti pembayaran harus berupa foto/tangkapan layar (jpg/png/webp)")
    if money(amount_claimed) < 0:
        raise GroupError("Nominal transfer tidak boleh negatif")
    try:
        meta = ms.upload_bytes(data, content_type, filename=filename or "bukti-bayar", folder="bukti-bayar")
    except ms.MediaError as exc:
        raise GroupError(str(exc)) from None
    asset = await ml.register_asset(
        db, meta, {"email": f"publik:{g.get('code')}"}, folder_id=await bp._proof_folder_id(db),
        alt=f"Bukti pembayaran {g.get('code')}", source="payment_proof", extra={"group_id": g["id"]})
    doc = {"id": new_id("ppf"), "booking_id": g["id"], "group_id": g["id"], "scope": "group",
           "booking_code": g.get("code"), "customer_name": g.get("customer_name"),
           "media_id": asset["id"], "media_url": ml.media_url(asset["id"], asset.get("version", 1)),
           "amount_claimed": money(amount_claimed) or payload["dp_outstanding"] or payload["outstanding"],
           "sender_name": str(sender_name or "")[:120], "bank": str(bank or "")[:60], "note": str(note or "")[:400],
           "status": "pending", "verified_by": "", "verified_at": None, "reject_reason": "", "created_at": now_iso()}
    try:
        await db.payment_proofs.insert_one(dict(doc))
    except DuplicateKeyError:  # unggah paralel — indeks unik (booking_id=group_id, status=pending)
        await db[ml.MEDIA].update_one({"id": asset["id"]}, {"$set": {"deleted": True}})
        raise GroupError("Bukti transfer sebelumnya masih kami verifikasi.") from None
    await emit(db, "booking.payment_proof_uploaded", {
        "booking_id": g["id"], "group_id": g["id"], "code": g.get("code"), "customer_name": g.get("customer_name"),
        "amount": float(doc["amount_claimed"]), "proof_id": doc["id"],
    }, source="public", ref_type="booking_group", ref_id=g["id"], dedupe_key=f"booking.proof:{doc['id']}")
    return safe_doc({k: v for k, v in doc.items() if k not in ("media_url", "media_id", "booking_id")})


async def _proof(db, gid: str, proof_id: str) -> dict:
    p = await db.payment_proofs.find_one({"id": proof_id, "group_id": gid}, {"_id": 0})
    if not p:
        raise GroupError("Bukti pembayaran tidak ditemukan", status_code=404)
    return p


async def verify_group_proof(db, gid: str, proof_id: str, *, amount=None, method=None, note=None, paid_at=None, user=None) -> dict:
    """Sahkan bukti grup → `group_payments` berkunci `proof:{id}` (replay aman); kelebihan = titipan."""
    from types import SimpleNamespace
    proof = await _proof(db, gid, proof_id)
    if proof.get("status") == "verified":
        return {"verified": True, "already": True, "proof": safe_doc(proof)}
    if proof.get("status") != "pending":
        raise GroupError("Bukti ini sudah ditolak — minta pelanggan mengunggah ulang")
    amt = money(amount if amount is not None else proof.get("amount_claimed"))
    if amt <= 0:
        raise GroupError("Nominal pembayaran harus lebih dari 0 — isi nominal sesuai bukti")
    from services.finance_controls import transaction_date
    on = await transaction_date(db, paid_at, "Tanggal transfer") if paid_at else None
    gp = await grp.record_group_payment(db, gid, SimpleNamespace(
        amount=amt, method=method or "transfer", note=(note or f"Verifikasi bukti transfer {proof_id}")[:400],
        idempotency_key=f"proof:{proof_id}", accept_unapplied=True, withholding=None, paid_at=on,
        bank_ref=(proof.get("sender_name") or "")[:64]), user, proof_id=proof_id)
    await db.payment_proofs.update_one({"id": proof_id, "status": "pending"}, {"$set": {
        "status": "verified", "verified_by": (user or {}).get("email") or (user or {}).get("id"),
        "verified_at": now_iso(), "amount_verified": amt, "group_payment_id": gp.get("id"), "reject_reason": ""}})
    g = await grp.group_or_404(db, gid)
    await record(db, actor=user, action="update", entity_type="booking_group", entity_id=gid,
                 summary=f"Verifikasi bukti transfer grup {g.get('code')} — {grp.rp(amt)}")
    return {"verified": True, "already": False, "group_payment": gp}


async def reject_group_proof(db, gid: str, proof_id: str, reason: str, user) -> dict:
    proof = await _proof(db, gid, proof_id)
    if proof.get("status") == "verified":
        raise GroupError("Bukti ini sudah diverifikasi — tidak bisa ditolak")
    if proof.get("status") == "rejected":
        return {"rejected": True, "proof_id": proof_id, "already": True}
    won = await db.payment_proofs.update_one({"id": proof_id, "status": "pending"}, {"$set": {
        "status": "rejected", "reject_reason": (reason or "")[:240],
        "verified_by": (user or {}).get("email") or (user or {}).get("id"), "verified_at": now_iso()}})
    if not won.matched_count:
        raise GroupError("Bukti baru saja diproses — muat ulang", status_code=409)
    g = await grp.group_or_404(db, gid)
    url = await status_link(db, g)
    await record(db, actor=user, action="update", entity_type="booking_group", entity_id=gid,
                 summary=f"Tolak bukti transfer grup {g.get('code')}: {(reason or '')[:80]}")
    await emit(db, "booking.payment_proof_rejected", {
        "booking_id": None, "group_id": gid, "code": g.get("code"), "customer_name": g.get("customer_name"),
        "phone": await grp._customer_phone(db, g), "reason": (reason or "")[:240], "status_url": url,
        "status_hint": (f"Silakan unggah ulang bukti transfer di halaman status grup: {url}" if url
                        else "Silakan kirim ulang bukti transfer dengan membalas pesan ini."),
    }, source="booking_groups", ref_type="booking_group", ref_id=gid, dedupe_key=f"booking.proof_rejected:{proof_id}")
    return {"rejected": True, "proof_id": proof_id}
