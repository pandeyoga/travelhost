"""services/quotations.py — Quotation Lifecycle helper (Phase 9 / B2).

Status: draft → sent → accepted → converted (atau rejected/expired).
Nomor QUO-<YYYY>-#### via counters atomik (INV-8/INV-17).
Item harga dibangun dari Pricing Engine (B1) atau manual.

normalize_phone: normalisasi ringan ke +62 (disempurnakan & dipakai dedupe
penuh pada B4 Identity/Dedupe).
"""
from datetime import datetime, timezone

from services.counters import next_free_code
from services.geo import business_date
from services.identity import normalize_phone  # noqa: F401 — re-export (B4): satu sumber normalisasi

# `converting` = klaim sementara saat konversi (CAS, L-37); `booking_cancelled` = booking hasil konversi
# batal semua (L-67 — dulu tetap "Jadi Booking" walau pesanannya dibatalkan).
QUO_STATUS = {"draft", "sent", "accepted", "rejected", "expired", "converting", "converted", "booking_cancelled"}
QUO_STATUS_LABEL = {
    "draft": "Draft", "sent": "Terkirim", "accepted": "Diterima",
    "rejected": "Ditolak", "expired": "Kedaluwarsa", "converting": "Sedang Dikonversi",
    "converted": "Jadi Booking", "booking_cancelled": "Booking Batal",
}
EXPIRABLE = ("draft", "sent")


async def next_quotation_number(db) -> str:
    """Nomor penawaran unik dgn reset tahunan: QUO-<YYYY>-0001 (atomik)."""
    year = business_date().year  # tahun WIB (E-26: 1 Jan 00.30 WIB dulu bernomor tahun lalu)
    return await next_free_code(db, f"quotation:{year}", lambda n: f"QUO-{year}-{n:04d}", "quotations", "number")


def valid_until_iso(days: int = 7) -> str:
    from datetime import timedelta
    return (datetime.now(timezone.utc) + timedelta(days=max(int(days or 7), 1))).isoformat()


def normalize_valid_until(value):
    """L-37/L-49: masa berlaku = akhir hari WIB bila diisi tanggal saja ('2026-12-20' → 20 Des 23.59.59
    WIB); tanggal-waktu → UTC kanonik. None bila tak terbaca (pemanggil menolak 400)."""
    from datetime import datetime as _dt, timedelta
    from services.geo import BUSINESS_TZ, parse_input_dt
    s = str(value or "").strip()
    if len(s) == 10:
        try:
            d = _dt.fromisoformat(s)
        except ValueError:
            return None
        end = _dt(d.year, d.month, d.day, tzinfo=BUSINESS_TZ) + timedelta(days=1, seconds=-1)
        return end.astimezone(timezone.utc).isoformat()
    dt = parse_input_dt(s)
    return dt.isoformat() if dt else None


def is_past_valid(quo: dict, now=None) -> bool:
    from services.geo import parse_iso
    vu = parse_iso(quo.get("valid_until"))
    return bool(vu and vu < (now or datetime.now(timezone.utc)))


async def expire_due(db) -> int:
    """L-37/E-22: status `expired` dulu tak pernah ditulis — penawaran lewat masa berlaku tetap "Terkirim"
    dan bisa diterima/dikonversi dgn harga basi. Dipanggil saat daftar/detail/terima (murah, idempoten)."""
    now = datetime.now(timezone.utc).isoformat()
    res = await db.quotations.update_many(
        {"status": {"$in": list(EXPIRABLE)}, "valid_until": {"$type": "string", "$lt": now}},
        {"$set": {"status": "expired", "expired_at": now, "updated_at": now}})
    return res.modified_count


async def sync_on_booking_cancel(db, booking: dict, ts: str = None) -> None:
    """L-67/R2-12: penawaran `converted` & lead `won` ikut nasib booking hasil konversi. Saat SEMUA booking
    dari penawaran itu batal → penawaran `booking_cancelled`; lead `won` tanpa penawaran lain yang masih
    jadi booking → `lost` (alasan: booking dibatalkan). Dulu KPI konversi/tingkat menang menggelembung."""
    from services.crm import log_activity
    ts = ts or datetime.now(timezone.utc).isoformat()
    q = None
    if booking.get("quotation_id"):
        q = await db.quotations.find_one({"id": booking["quotation_id"]}, {"_id": 0})
    if not q:
        q = await db.quotations.find_one({"booking_id": booking["id"]}, {"_id": 0})
    if not q and booking.get("group_id"):
        q = await db.quotations.find_one({"booking_group_id": booking["group_id"]}, {"_id": 0})
    if not q or q.get("status") != "converted":
        return
    if q.get("booking_group_id"):
        live = await db.bookings.count_documents({"group_id": q["booking_group_id"], "status": {"$ne": "cancelled"}})
    else:
        ids = [i for i in ([q.get("booking_id")] + list(q.get("booking_ids") or [])) if i]
        live = await db.bookings.count_documents({"id": {"$in": ids}, "status": {"$ne": "cancelled"}})
    if live:
        return
    done = await db.quotations.update_one({"id": q["id"], "status": "converted"}, {"$set": {
        "status": "booking_cancelled", "booking_cancelled_at": ts, "updated_at": ts}})
    if not done.modified_count or not q.get("lead_id"):
        return
    lead = await db.leads.find_one({"id": q["lead_id"]}, {"_id": 0, "stage": 1})
    if (lead or {}).get("stage") != "won":
        return
    if await db.quotations.find_one({"lead_id": q["lead_id"], "status": "converted", "id": {"$ne": q["id"]}},
                                    {"_id": 0, "id": 1}):
        return  # lead masih punya penawaran lain yang jadi booking aktif
    reason = f"Booking {booking.get('group_code') or booking.get('code') or ''} dibatalkan".replace("  ", " ")
    res = await db.leads.update_one({"id": q["lead_id"], "stage": "won"}, {"$set": {
        "stage": "lost", "lost_at": ts, "lost_reason": reason, "last_activity_at": ts}})
    if res.modified_count:
        await log_activity(db, q["lead_id"], None, "stage_change", text=f"Otomatis: {reason}",
                           from_stage="won", to_stage="lost")
