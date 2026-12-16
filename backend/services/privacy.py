"""services/privacy.py — alat siklus hidup data pribadi (S-14, UU PDP — perlu dikonfirmasi ke konsultan).

Tiga hal yang dulu tidak ada sama sekali:

1. **Hak subjek data** (akses & penghapusan, UU 27/2022 Ps. 5-13 & 43-44 menurut pembacaan auditor):
   * `export_customer` — satu berkas JSON berisi data seorang pelanggan di semua koleksi (profil,
     lead, booking, pembayaran, invoice, penawaran, percakapan & pesan non-internal, metadata bukti
     transfer, permintaan ulasan). Token/kredensial tidak ikut.
   * `anonymize_customer` — identitas pelanggan (nama, telepon, email, alamat, catatan, isi chat)
     diganti/dikosongkan di semua koleksi. Angka & nomor dokumen keuangan TETAP (kewajiban pembukuan;
     retensi UU KUP perlu dikonfirmasi ke konsultan). Ditolak bila masih ada booking aktif.
2. **Retensi** jejak GPS, payload event, dan notifikasi yang sudah dibaca — pengaturan
   `settings.privacy_retention`. Job harian **DEFAULT NONAKTIF** (default sementara — keputusan pemilik
   KP-12/K-05; masa simpan bawaan 90/365/180 hari adalah usulan auditor, perlu dikonfirmasi ke konsultan).
   Payload event DIKOSONGKAN (bukan dihapus) supaya kunci idempotensi `dedupe_key` tetap ada dan
   otomasi lama tidak terpicu ulang.
"""
import logging
from datetime import datetime, timedelta, timezone

from core_utils import now_iso, safe_doc

logger = logging.getLogger("travel_fleet.privacy")

RETENTION_KEY = "privacy_retention"
DEFAULT_RETENTION = {"enabled": False, "gps_days": 90, "events_days": 365, "notifications_days": 180}
MIN_DAYS = 30
ACTIVE_BOOKING = ("pending", "hold", "confirmed", "ongoing")
_TOKEN_FIELDS = ("public_token", "chat_token", "token", "token_hash", "storage_path", "thumb_path")


class PrivacyError(ValueError):
    pass


# --------------------------------------------------------------------------- retensi
async def get_retention(db) -> dict:
    doc = await db.settings.find_one({"key": RETENTION_KEY}, {"_id": 0}) or {}
    val = doc.get("value") if isinstance(doc.get("value"), dict) else {}
    out = {**DEFAULT_RETENTION, **{k: v for k, v in val.items() if k in DEFAULT_RETENTION}}
    out["enabled"] = bool(out["enabled"])
    for k in ("gps_days", "events_days", "notifications_days"):
        try:
            out[k] = max(MIN_DAYS, int(out[k]))
        except (TypeError, ValueError):
            out[k] = DEFAULT_RETENTION[k]
    out["last_run_at"] = val.get("last_run_at")
    out["last_result"] = val.get("last_result")
    out["note"] = ("Masa simpan bawaan adalah usulan auditor — perlu dikonfirmasi ke konsultan hukum "
                   "(UU PDP / kewajiban pembukuan) sebelum diaktifkan.")
    return out


async def save_retention(db, patch: dict, actor: str) -> dict:
    cur = await get_retention(db)
    val = {k: cur[k] for k in DEFAULT_RETENTION}
    for k in DEFAULT_RETENTION:
        if k in (patch or {}) and patch[k] is not None:
            if k == "enabled":
                val[k] = bool(patch[k])
            else:
                try:
                    days = int(patch[k])
                except (TypeError, ValueError):
                    raise PrivacyError(f"{k} harus berupa angka hari") from None
                if days < MIN_DAYS:
                    raise PrivacyError(f"{k} minimal {MIN_DAYS} hari")
                val[k] = days
    val.update({"last_run_at": cur.get("last_run_at"), "last_result": cur.get("last_result"),
                "updated_at": now_iso(), "updated_by": actor})
    await db.settings.update_one({"key": RETENTION_KEY}, {"$set": {"key": RETENTION_KEY, "value": val}},
                                 upsert=True)
    return await get_retention(db)


def _cutoff(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=int(days))).isoformat()


def _queries(cfg: dict) -> dict:
    return {
        "gps": ("locations", {"timestamp": {"$lt": _cutoff(cfg["gps_days"])}}),
        "events": ("events", {"created_at": {"$lt": _cutoff(cfg["events_days"])},
                              "payload_purged_at": {"$exists": False}}),
        "notifications": ("notification_tasks", {"created_at": {"$lt": _cutoff(cfg["notifications_days"])},
                                                 "status": {"$in": ["read", "dismissed", "done"]}}),
    }


async def run_retention(db, *, dry_run: bool = False, force: bool = False) -> dict:
    """Jalankan retensi. Tanpa `force` hanya bila diaktifkan owner DAN belum jalan 24 jam terakhir."""
    cfg = await get_retention(db)
    if not cfg["enabled"] and not dry_run:
        return {"enabled": False, "skipped": "retensi nonaktif (default) — aktifkan di Pengaturan Privasi"}
    if not dry_run and not force and cfg.get("last_run_at"):
        try:
            last = datetime.fromisoformat(str(cfg["last_run_at"]))
            if datetime.now(timezone.utc) - last < timedelta(hours=24):
                return {"enabled": True, "skipped": "sudah dijalankan < 24 jam lalu"}
        except ValueError:
            pass
    result = {"enabled": cfg["enabled"], "dry_run": dry_run}
    for name, (coll, q) in _queries(cfg).items():
        if dry_run:
            result[name] = await db[coll].count_documents(q)
        elif name == "events":
            res = await db[coll].update_many(q, {"$set": {"payload": {}, "payload_purged_at": now_iso()}})
            result[name] = int(res.modified_count)
        else:
            res = await db[coll].delete_many(q)
            result[name] = int(res.deleted_count)
    if not dry_run:
        await db.settings.update_one({"key": RETENTION_KEY},
                                     {"$set": {"value.last_run_at": now_iso(),
                                               "value.last_result": {k: result.get(k) for k in _queries(cfg)}}},
                                     upsert=True)
        logger.info("retensi data pribadi: %s", result)
    return result


# --------------------------------------------------------------------------- hak subjek
def _variants(phone: str) -> list:
    from services.identity import normalize_phone
    raw = str(phone or "").strip()
    norm = normalize_phone(raw) if raw else ""
    return [v for v in {raw, norm} if v]


async def _scope(db, customer_id: str) -> dict:
    cust = await db.customers.find_one({"id": customer_id}, {"_id": 0})
    if not cust:
        raise PrivacyError("Pelanggan tidak ditemukan")
    phones = _variants(cust.get("phone"))
    norm = cust.get("phone_normalized") or ""
    lead_q = [{"converted_customer_id": customer_id}, {"linked_customer_id": customer_id},
              {"customer_id": customer_id}]
    if norm:
        lead_q.append({"phone_normalized": norm})
    leads = await db.leads.find({"$or": lead_q}, {"_id": 0}).to_list(500)
    bookings = await db.bookings.find({"customer_id": customer_id}, {"_id": 0}).to_list(2000)
    bids = [b["id"] for b in bookings]
    conv_q = [{"customer_id": customer_id}]
    if leads:
        conv_q.append({"lead_id": {"$in": [ld["id"] for ld in leads]}})
    if phones:
        conv_q.append({"contact_phone": {"$in": phones}})
    convs = await db.conversations.find({"$or": conv_q}, {"_id": 0}).to_list(500)
    return {"customer": cust, "leads": leads, "bookings": bookings, "booking_ids": bids,
            "conversations": convs}


def _strip(rows):
    out = []
    for r in rows or []:
        out.append({k: v for k, v in dict(r).items() if k not in _TOKEN_FIELDS})
    return safe_doc(out)


async def export_customer(db, customer_id: str) -> dict:
    sc = await _scope(db, customer_id)
    bids = sc["booking_ids"]
    cids = [c["id"] for c in sc["conversations"]]
    by_booking = {"booking_id": {"$in": bids}}
    data = {
        "generated_at": now_iso(),
        "subject": {"type": "customer", "id": customer_id},
        "note": "Ekspor data pribadi (hak akses subjek data, UU PDP — perlu dikonfirmasi ke konsultan).",
        "customer": _strip([sc["customer"]])[0],
        "leads": _strip(sc["leads"]),
        "bookings": _strip(sc["bookings"]),
        "payments": _strip(await db.payments.find(by_booking, {"_id": 0}).to_list(5000)) if bids else [],
        "invoices": _strip(await db.invoices.find(by_booking, {"_id": 0}).to_list(5000)) if bids else [],
        "quotations": _strip(await db.quotations.find({"customer_id": customer_id}, {"_id": 0}).to_list(500)),
        "payment_proofs": _strip(await db.payment_proofs.find(
            by_booking, {"_id": 0, "media_url": 0}).to_list(500)) if bids else [],
        "review_requests": _strip(await db.review_requests.find(by_booking, {"_id": 0}).to_list(500)) if bids else [],
        "conversations": _strip(sc["conversations"]),
        "messages": _strip(await db.messages.find(
            {"conversation_id": {"$in": cids}, "internal": {"$ne": True}}, {"_id": 0}).to_list(20000)) if cids else [],
    }
    return data


async def anonymize_customer(db, customer_id: str, actor: dict) -> dict:
    sc = await _scope(db, customer_id)
    if sc["customer"].get("anonymized_at"):
        raise PrivacyError("Pelanggan ini sudah dianonimkan")
    active = [b.get("code") for b in sc["bookings"] if b.get("status") in ACTIVE_BOOKING]
    if active:
        raise PrivacyError("Masih ada booking aktif (" + ", ".join(str(c) for c in active[:5]) +
                           ") — selesaikan/batalkan dulu sebelum anonimisasi")
    ts = now_iso()
    alias = f"Anonim-{customer_id[-6:]}"
    mark = {"anonymized_at": ts, "anonymized_by": (actor or {}).get("id")}
    counts = {}
    res = await db.customers.update_one({"id": customer_id}, {"$set": {
        "name": alias, "phone": "", "phone_normalized": "", "email": "", "address": "", "notes": "",
        "city": "", "marketing_consent": False, "consent_at": None, "consent_source": None, **mark}})
    counts["customers"] = int(res.modified_count)
    bids = sc["booking_ids"]
    if bids:
        res = await db.bookings.update_many({"id": {"$in": bids}}, {"$set": {
            "customer_name": alias, "contact_name": "", "contact_phone": "", "contact_email": "",
            "notes": "", **mark}, "$unset": {"public_token": ""}})
        counts["bookings"] = int(res.modified_count)
        for coll in ("invoices", "payment_proofs"):
            upd = {"customer_name": alias}
            if coll == "payment_proofs":
                upd.update({"sender_name": "", "note": ""})
            res = await db[coll].update_many({"booking_id": {"$in": bids}}, {"$set": upd})
            counts[coll] = int(res.modified_count)
    lids = [ld["id"] for ld in sc["leads"]]
    if lids:
        res = await db.leads.update_many({"id": {"$in": lids}}, {"$set": {
            "customer_name": alias, "phone": "", "phone_normalized": "", "email": "", "message": "",
            "marketing_consent": False, "consent_at": None, **mark}})
        counts["leads"] = int(res.modified_count)
    res = await db.quotations.update_many({"customer_id": customer_id}, {"$set": {
        "customer_name": alias, "phone": "", "phone_normalized": "", "email": "", "notes": "", **mark}})
    counts["quotations"] = int(res.modified_count)
    cids = [c["id"] for c in sc["conversations"]]
    if cids:
        res = await db.conversations.update_many({"id": {"$in": cids}}, {"$set": {
            "contact_name": alias, "contact_phone": "", "last_message_preview": "", "chat_token": None,
            "subject": "", **mark}})
        counts["conversations"] = int(res.modified_count)
        res = await db.messages.update_many({"conversation_id": {"$in": cids}},
                                            {"$set": {"body": "[dihapus — anonimisasi data pribadi]"}})
        counts["messages"] = int(res.modified_count)
    return {"anonymized": True, "customer_id": customer_id, "alias": alias, "counts": counts,
            "kept": "angka & nomor dokumen keuangan dipertahankan (kewajiban pembukuan — perlu "
                    "dikonfirmasi ke konsultan)"}
