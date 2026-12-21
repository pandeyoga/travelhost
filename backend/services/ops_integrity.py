"""services/ops_integrity.py — integritas data OPERASIONAL (perbaikan audit 2026-12-16, domain operasional).

Isi:
- `ensure_indexes(db)`: constraint DB yang dulu hanya dijaga kode aplikasi —
  L-43 satu trip AKTIF per booking (unik parsial `trips.booking_id`), L-71 kode rute antar-jemput kosong
  tidak lagi disimpan sebagai `""` (indeks unik-sparse menganggap `""` sebagai nilai → rute kedua 500).
- `biz_dates_or_400(...)`: L-49 tanggal/periode bisnis wajib ISO sebelum masuk DB (dulu teks bebas).
- `cancel_fields(...)`: L-68 bentuk & aktor pembatalan SERAGAM di semua jalur batal.
"""
from fastapi import HTTPException

from core_utils import now_iso
from services.geo import is_business_date

ACTIVE_TRIP_STATUSES = ["standby", "to_pickup", "on_trip"]

# Jenis pembatalan (field `cancel_kind`) — satu kamus untuk laporan & tampilan.
CANCEL_KINDS = {
    "admin": "Dibatalkan admin",
    "rejected": "Permintaan ditolak",
    "customer": "Dibatalkan pelanggan",
    "hold_expired": "Hold DP kedaluwarsa",
    "group": "Grup dibatalkan",
}
SYSTEM_ACTOR = "system"
CUSTOMER_ACTOR = "pelanggan"


async def ensure_indexes(db):
    # L-71: rute lama berkode "" → unset (indeks unik-sparse hanya melewati field yang TIDAK ADA).
    await db.transfer_routes.update_many({"code": ""}, {"$unset": {"code": ""}})
    # L-43/E-55: satu trip aktif per booking. Data lama yang sudah ganda membuat indeks GAGAL dibuat
    # (tercatat ERROR di log, indeks lain tetap) → selesaikan duplikat (lihat docs/audit/perbaikan/operasional.md).
    await db.trips.create_index(
        "booking_id", unique=True, name="booking_id_active_trip_unique",
        partialFilterExpression={"booking_id": {"$type": "string"}, "status": {"$in": ACTIVE_TRIP_STATUSES}})


def biz_dates_or_400(**fields) -> None:
    """L-49: tolak tanggal non-ISO ('31/12/2026', '2026-13-01', teks) dengan 400 berALASAN.
    Kosong/None = sah (field opsional). Nama argumen dipakai sebagai label field di pesan."""
    for name, value in fields.items():
        if value is None or not isinstance(value, str):
            if value is not None:
                raise HTTPException(status_code=400, detail=f"{name}: format tanggal tidak valid")
            continue
        if not is_business_date(value):
            raise HTTPException(status_code=400, detail=(
                f"{name}: format tanggal '{value[:40]}' tidak valid — pakai YYYY-MM-DD "
                "atau tanggal-waktu ISO (mis. 2026-12-31T08:00+07:00)"))


def actor_fields(user, prefix: str) -> dict:
    """Aktor SELALU user id + snapshot nama (L-68/B-25: dulu campur email & id)."""
    user = user or {}
    return {f"{prefix}_by": user.get("id"), f"{prefix}_by_name": user.get("name") or user.get("email") or ""}


def cancel_fields(kind: str, reason: str = "", user=None, actor: str = None, ts: str = None) -> dict:
    """L-68/E-54: field pembatalan seragam untuk SEMUA jalur (admin, tolak, pelanggan, hold hangus, grup).

    Dulu: admin `cancellation_reason`+user id; pelanggan `cancel_reason`+"pelanggan"; penyapu hanya
    `hold_expired_at` (tanpa `cancelled_at`/alasan). Kini selalu: status, cancelled_at, cancelled_by
    (user id | "pelanggan" | "system"), cancelled_by_name, cancellation_reason, cancel_kind."""
    if actor is None:
        by = (user or {}).get("id")
        by_name = (user or {}).get("name") or (user or {}).get("email") or ""
    else:
        by = actor
        by_name = {SYSTEM_ACTOR: "Sistem", CUSTOMER_ACTOR: "Pelanggan"}.get(actor, actor)
    return {
        "status": "cancelled",
        "cancelled_at": ts or now_iso(),
        "cancelled_by": by,
        "cancelled_by_name": by_name,
        "cancellation_reason": (reason or CANCEL_KINDS.get(kind, "Dibatalkan")).strip()[:400],
        "cancel_kind": kind,
    }


async def refresh_active_snapshot(db, ref_field: str, ref_id: str, name_field: str, name: str) -> int:
    """L-63/E-49 (keputusan K-10 opsi a): snapshot nama di pesanan AKTIF mengikuti nama master baru
    (tampilan operasional, WA, papan dispatch); pesanan selesai/batal TETAP snapshot beku karena
    riwayat & dokumen legal yang sudah terbit tidak boleh berubah. Dulu rename master tak menyentuh
    pesanan apa pun → nama basi di jadwal & WA."""
    if not (ref_id and name):
        return 0
    res = await db.bookings.update_many(
        {ref_field: ref_id, "status": {"$nin": ["completed", "cancelled"]}, name_field: {"$ne": name}},
        {"$set": {name_field: name}})
    return res.modified_count
