"""services/relations.py — SATU registri relasi antar-koleksi (FK) yang mesin-terbaca.

Kenapa ada (audit 2026-12-16, L-75 / R2-09)
-------------------------------------------
Dulu ada tiga "kebenaran" relasi yang saling bertentangan:
  * `scripts/verify_schema.py` — daftar FK sendiri: setiap rujukan menggantung = MERAH;
  * `scripts/verify_data_integrity.py` INV-25 — hanya booking AKTIF yang wajib punya sopir;
  * penjaga hapus di router (`delete_driver`, `delete_partner`, …) — SENGAJA mengizinkan master
    dihapus selama yang merujuk tinggal dokumen RIWAYAT (booking selesai/batal, payout lunas) yang
    menyimpan snapshot nama.
Akibatnya tindakan sah (hapus sopir yang hanya punya riwayat) memerahkan gate, sementara rujukan
menggantung pada dokumen AKTIF tidak tertangkap. Registri ini menyatukan ketiganya: pemeriksa
(`verify_schema`, `verify_data_integrity`, pemantau produksi) membaca kebijakan dari sini, dan tes
`backend/tests/test_fix_infra.py` memastikan penjaga hapus menegakkan kebijakan yang sama.

Kebijakan `on_delete` (apa yang terjadi pada rujukan bila TARGET dihapus):
  * ``restrict``        — target tak boleh dihapus selama dirujuk dokumen mana pun. Rujukan
                          menggantung = PELANGGARAN.
  * ``restrict_active`` — hanya dokumen *aktif* (lihat ``active``) yang menahan penghapusan target.
                          Dokumen riwayat boleh merujuk target yang sudah dihapus — snapshot nama
                          (``snapshot``) yang dipakai untuk tampilan. Menggantung pada dokumen AKTIF =
                          PELANGGARAN; pada dokumen riwayat tanpa snapshot = PERINGATAN.

Modul ini murni data + fungsi baca (tanpa tulis); aman dipakai skrip baca-saja.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

RESTRICT = "restrict"
RESTRICT_ACTIVE = "restrict_active"

ACTIVE_BOOKING = ("pending", "hold", "confirmed", "ongoing")
ACTIVE_TRIP = ("standby", "to_pickup", "on_trip")


@dataclass(frozen=True)
class Rel:
    coll: str
    field: str
    target: str
    required: bool = False
    on_delete: str = RESTRICT
    # dokumen "aktif": {"field": "status", "in": [...]} atau {"field": "status", "nin": [...]}
    active: Optional[dict] = None
    snapshot: Optional[str] = None
    # FK wajib boleh kosong bila dokumen memenuhi predikat ini (bukan bypass; lihat 03_DATA_MODEL)
    required_unless: Optional[dict] = None
    # penjaga hapus yang menegakkan kebijakan ini (dokumentasi + tes keselarasan)
    guard: Optional[str] = None
    note: str = field(default="", compare=False)


def _matches(doc: dict, cond: Optional[dict]) -> bool:
    if not cond:
        return False
    val = doc.get(cond["field"])
    if "in" in cond:
        return val in cond["in"]
    if "nin" in cond:
        return val not in cond["nin"]
    return False


def is_active(rel: Rel, doc: dict) -> bool:
    """Dokumen menahan penghapusan target? `restrict` → selalu; `restrict_active` → sesuai filter."""
    if rel.on_delete != RESTRICT_ACTIVE:
        return True
    return _matches(doc, rel.active)


def active_query(rel: Rel) -> dict:
    """Filter Mongo dokumen yang MENAHAN penghapusan target (dipakai penjaga hapus/tes)."""
    if rel.on_delete != RESTRICT_ACTIVE or not rel.active:
        return {}
    f = rel.active["field"]
    if "in" in rel.active:
        return {f: {"$in": list(rel.active["in"])}}
    return {f: {"$nin": list(rel.active["nin"])}}


_DRV_GUARD = "routers/drivers.py:delete_driver"
_VEH_GUARD = "routers/vehicles.py:delete_vehicle"
_CUS_GUARD = "routers/customers.py:delete_customer"
_PTN_GUARD = "routers/partners.py:delete_partner"

RELATIONS: list[Rel] = [
    # ---- pelanggan
    Rel("bookings", "customer_id", "customers", True, RESTRICT, guard=_CUS_GUARD),
    Rel("invoices", "customer_id", "customers", False, RESTRICT, note="invoice selalu ber-booking"),
    Rel("quotations", "customer_id", "customers", False, RESTRICT_ACTIVE,
        active={"field": "status", "in": ("draft", "sent")}, snapshot="customer_name",
        note="penawaran terbuka untuk pelanggan terhapus = celah L-61 (penjaga hapus belum memeriksa)"),
    Rel("leads", "converted_customer_id", "customers", False, RESTRICT_ACTIVE, snapshot="customer_name"),
    Rel("leads", "linked_customer_id", "customers", False, RESTRICT_ACTIVE, snapshot="customer_name"),
    # ---- armada
    Rel("bookings", "vehicle_id", "vehicles", True, RESTRICT, guard=_VEH_GUARD,
        required_unless={"field": "status", "in": ("pending", "draft", "cancelled")},
        note="armada ditetapkan saat approve (permintaan web E19)"),
    Rel("trips", "vehicle_id", "vehicles", False, RESTRICT),
    Rel("trip_shares", "vehicle_id", "vehicles", False, RESTRICT),
    Rel("subcharters", "vehicle_id", "vehicles", False, RESTRICT_ACTIVE,
        active={"field": "status", "nin": ("cancelled", "completed")}, snapshot="vehicle_label"),
    Rel("maintenance_records", "vehicle_id", "vehicles", True, RESTRICT_ACTIVE,
        active={"field": "status", "in": ("scheduled", "in_progress")}, snapshot="vehicle_name",
        note="perawatan terjadwal untuk armada terhapus = celah L-61 (penjaga hapus belum memeriksa)"),
    # ---- sopir: dokumen riwayat menyimpan snapshot driver_name (penjaga hapus sengaja mengizinkan)
    Rel("bookings", "driver_id", "drivers", False, RESTRICT_ACTIVE,
        active={"field": "status", "in": ACTIVE_BOOKING}, snapshot="driver_name", guard=_DRV_GUARD),
    Rel("trips", "driver_id", "drivers", False, RESTRICT_ACTIVE,
        active={"field": "status", "in": ACTIVE_TRIP}, snapshot="driver_name"),
    Rel("driver_payouts", "driver_id", "drivers", True, RESTRICT_ACTIVE,
        active={"field": "status", "in": ("approved",)}, snapshot="driver_name", guard=_DRV_GUARD),
    Rel("driver_withdrawals", "driver_id", "drivers", True, RESTRICT_ACTIVE,
        active={"field": "status", "in": ("requested",)}, snapshot="driver_name", guard=_DRV_GUARD),
    Rel("driver_fee_entries", "driver_id", "drivers", True, RESTRICT_ACTIVE, snapshot="driver_name",
        guard=_DRV_GUARD, note="ditahan lewat SALDO (fee - cair - diajukan > 0), bukan per dokumen"),
    # ---- mitra
    Rel("subcharters", "partner_id", "partners", True, RESTRICT_ACTIVE,
        active={"field": "status", "nin": ("cancelled",)}, snapshot="partner_name", guard=_PTN_GUARD),
    Rel("partner_settlements", "partner_id", "partners", True, RESTRICT_ACTIVE, snapshot="partner_name"),
    Rel("vehicles", "partner_id", "partners", False, RESTRICT, guard=_PTN_GUARD),
    # ---- transaksi & turunan booking (booking tidak dihapus permanen di alur normal)
    Rel("payments", "booking_id", "bookings", True),
    Rel("trips", "booking_id", "bookings", True),
    Rel("expenses", "booking_id", "bookings", False),
    Rel("expenses", "trip_id", "trips", False),
    Rel("invoices", "booking_id", "bookings", True),
    Rel("subcharters", "booking_id", "bookings", True),
    Rel("subcharters", "expense_id", "expenses", False),
    Rel("partner_settlements", "subcharter_id", "subcharters", False),
    Rel("payment_proofs", "booking_id", "bookings", True),
    Rel("payment_proofs", "media_id", "media_assets", False),
    Rel("notification_tasks", "booking_id", "bookings", False),
    Rel("quotations", "booking_id", "bookings", False),
    Rel("bookings", "route_id", "transfer_routes", False),
    Rel("driver_payouts", "expense_id", "expenses", False),
    Rel("driver_payouts", "approver_id", "users", False),
    # ---- operasional & CRM
    Rel("locations", "trip_id", "trips", False),
    Rel("trip_shares", "trip_id", "trips", True),
    Rel("trip_shares", "created_by", "users", False),
    Rel("schedule_shares", "created_by", "users", False),
    Rel("messages", "conversation_id", "conversations", True),
    Rel("conversations", "assigned_to", "users", False),
    Rel("leads", "assigned_to", "users", False),
    Rel("lead_activities", "lead_id", "leads", True),
    Rel("lead_activities", "user_id", "users", False),
    Rel("quotations", "lead_id", "leads", False),
    Rel("maintenance_records", "workshop_id", "workshops", False),
]


def relations_for_target(target: str) -> list[Rel]:
    return [r for r in RELATIONS if r.target == target]


async def blocking_references(db, target: str, target_id: str) -> list[str]:
    """Rujukan yang MENURUT REGISTRI menahan penghapusan `target_id` (baca-saja).

    Dipakai tes keselarasan penjaga hapus; penjaga hapus di router boleh memanggilnya sebagai
    pemeriksaan tambahan. Relasi yang ditahan lewat saldo (driver_fee_entries) tidak dihitung di sini.
    """
    out = []
    for rel in relations_for_target(target):
        if rel.on_delete == RESTRICT_ACTIVE and not rel.active:
            continue
        q = {rel.field: target_id, **active_query(rel)}
        n = await db[rel.coll].count_documents(q, limit=1)
        if n:
            out.append(f"{rel.coll}.{rel.field}")
    return out


async def check(db, limit: Optional[int] = None) -> list[dict]:
    """Periksa SEMUA relasi pada DB mana pun (BACA-SAJA). Satu baris hasil per relasi:
    `dangling` (pelanggaran), `history_ok` (riwayat ber-snapshot yang sah), `history_no_snapshot`
    (peringatan), `missing_required` (pelanggaran), `exempt` (FK wajib kosong yang sah)."""
    ids_cache: dict[str, set] = {}
    rows = []
    for rel in RELATIONS:
        if rel.target not in ids_cache:
            ids_cache[rel.target] = {d["id"] for d in await db[rel.target].find(
                {}, {"_id": 0, "id": 1}).to_list(limit) if d.get("id")}
        ref_ids = ids_cache[rel.target]
        res = {"rel": rel, "checked": 0, "dangling": [], "history_ok": 0, "history_no_snapshot": [],
               "missing_required": [], "exempt": 0}
        proj = {"_id": 0, "id": 1, rel.field: 1}
        for extra in (rel.snapshot, (rel.active or {}).get("field"), (rel.required_unless or {}).get("field")):
            if extra:
                proj[extra] = 1
        async for d in db[rel.coll].find({}, proj):
            res["checked"] += 1
            val = d.get(rel.field)
            if val in (None, "", []):
                if rel.required:
                    if _matches(d, rel.required_unless):
                        res["exempt"] += 1
                    else:
                        res["missing_required"].append(d.get("id"))
                continue
            if val in ref_ids:
                continue
            if rel.on_delete == RESTRICT_ACTIVE and not is_active(rel, d):
                if rel.snapshot and not d.get(rel.snapshot):
                    res["history_no_snapshot"].append(f"{d.get('id')}.{rel.field}={val}")
                else:
                    res["history_ok"] += 1
                continue
            res["dangling"].append(f"{d.get('id')}.{rel.field}={val}")
        rows.append(res)
    return rows
