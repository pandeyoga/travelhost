"""services/availability.py — engine ANTI DOUBLE-BOOKING (INV-4).

Aturan: untuk vehicle_id sama, tidak boleh ada 2 booking berstatus aktif
(confirmed/ongoing) yang rentang [start,end] saling tumpang-tindih.

Fungsi murni `overlaps()` mudah diuji terpisah (POC). `find_conflicts()` memakai DB.

RC-16 (race/TOCTOU): karena cek `find_conflicts()` (baca) dan `insert`/`update` (tulis)
TIDAK atomik dan MongoDB di sini standalone (tanpa transaksi), pola baca-lalu-tulis
rawan balapan: N request paralel utk armada+waktu sama bisa sama-sama lolos cek lalu
sama-sama menulis → double-booking. `vehicle_lock()` menyediakan MUTEX per-armada
(koleksi `booking_locks`, `_id` unik) agar bagian kritis (cek-final + tulis) berjalan
serial per armada. Ada takeover lock basi + TTL index sebagai jaring pengaman crash.
"""
import asyncio
import logging
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from pymongo.errors import DuplicateKeyError

from services.geo import parse_iso, window_bounds

from services.statuses import BOOKING_ACTIVE

logger = logging.getLogger("travel_fleet")

ACTIVE_BOOKING_STATUSES = set(BOOKING_ACTIVE)  # E18: 'hold' mereservasi armada (DP-gate) — SSOT L-64

# --- MUTEX per-armada (anti-TOCTOU RC-16) ---
_LOCK_STALE_SECONDS = 20      # lock lebih tua dari ini dianggap basi (holder crash) → boleh diambil alih
_LOCK_ACQUIRE_TIMEOUT = 8.0   # batas tunggu total saat berebut lock
_LOCK_POLL = 0.03
# L-46/R1-16: SEWA (lease) diperpanjang selama pemegang masih hidup. Dulu `acquired_at` tak pernah
# diperbarui → bagian kritis > 20 dtk (grup 30 unit, DB lambat) dianggap basi & diambil alih proses
# lain → dua proses di bagian kritis bersamaan. Kini detak tiap ~5 dtk menyegarkan `acquired_at`;
# pengambilalihan hanya terjadi bila pemegang benar-benar mati (berhenti berdetak).
_LOCK_HEARTBEAT = 5.0


async def _acquire_lock(db, key: str, busy_detail: str) -> tuple:
    """Mutex generik (koleksi `booking_locks`, `_id` unik + takeover lock basi + TTL).
    Mengembalikan (key, owner) — R5-06: pelepasan hanya oleh PEMILIK (dulu holder lambat yang
    lock-nya sudah diambil alih menghapus lock pemegang baru → dua proses masuk bersamaan)."""
    deadline = time.monotonic() + _LOCK_ACQUIRE_TIMEOUT
    owner = uuid.uuid4().hex
    while True:
        now = datetime.now(timezone.utc)
        try:
            await db.booking_locks.insert_one({"_id": key, "acquired_at": now, "owner": owner})
            return key, owner
        except DuplicateKeyError:
            # Takeover lock basi (holder mungkin crash sebelum release / sebelum TTL jalan).
            await db.booking_locks.delete_one(
                {"_id": key, "acquired_at": {"$lt": now - timedelta(seconds=_LOCK_STALE_SECONDS)}})
            if time.monotonic() > deadline:
                # Fail-safe: jangan blok selamanya; sinyalkan sibuk agar klien retry.
                from fastapi import HTTPException
                raise HTTPException(status_code=409, detail=busy_detail)
            await asyncio.sleep(_LOCK_POLL)


async def _release_lock(db, held: tuple) -> None:
    key, owner = held
    try:
        res = await db.booking_locks.delete_one({"_id": key, "owner": owner})
        if not res.deleted_count:
            logger.warning("kunci %s sudah tidak dimiliki saat dilepas (diambil alih/kedaluwarsa)", key)
    except Exception:  # noqa: BLE001 — release tidak boleh menutupi error bisnis
        pass


class LockHandle:
    """Pegangan kunci yang sedang dipegang. `verify()` = cek pemilik sebelum tulis kritis (token pagar):
    bila sewa hilang (proses tersendat > masa basi lalu diambil alih), tulis DITOLAK (409) alih-alih dua
    proses sama-sama menulis."""

    def __init__(self, db, key: str, owner: str):
        self.db, self.key, self.owner, self.lost = db, key, owner, False

    async def verify(self) -> None:
        mine = await self.db.booking_locks.find_one({"_id": self.key, "owner": self.owner}, {"_id": 1})
        if self.lost or not mine:
            from fastapi import HTTPException
            raise HTTPException(status_code=409, detail="Proses terlalu lama & kunci diambil alih permintaan lain — ulangi")


async def _heartbeat(handle: LockHandle) -> None:
    while True:
        await asyncio.sleep(_LOCK_HEARTBEAT)
        try:
            res = await handle.db.booking_locks.update_one(
                {"_id": handle.key, "owner": handle.owner},
                {"$set": {"acquired_at": datetime.now(timezone.utc)}})
            if not res.matched_count:
                handle.lost = True
                return
        except Exception:  # noqa: BLE001 — DB sesaat tak terjangkau: coba lagi detak berikutnya
            continue


@asynccontextmanager
async def named_lock(db, key: str, busy_detail: str = "Data sedang diproses permintaan lain, coba lagi sebentar"):
    """Mutex per-kunci bebas (mis. `driver-fee:<id>` untuk saldo fee sopir). Sewa diperpanjang selama
    blok berjalan (L-46); `async with named_lock(...) as h: await h.verify()` sebelum tulis kritis."""
    held = await _acquire_lock(db, key, busy_detail)
    handle = LockHandle(db, *held)
    beat = asyncio.create_task(_heartbeat(handle))
    try:
        yield handle
    finally:
        beat.cancel()
        try:
            await beat
        except BaseException:  # noqa: BLE001 — CancelledError dari detak sendiri
            pass
        await _release_lock(db, held)


def vehicle_lock(db, vehicle_id: str):
    """Mutex per-armada. Pakai utk membungkus cek-final ketersediaan + tulis booking."""
    return named_lock(db, f"vehicle:{vehicle_id}", "Armada sedang diproses permintaan lain, coba lagi sebentar")


def driver_lock(db, driver_id: str):
    """RC-16 (dimensi DRIVER): mutex per-sopir — cegah 1 sopir di-assign paralel ke 2
    booking tumpang-tindih (TOCTOU) pada jalur non-atomik (mis. PATCH driver)."""
    return named_lock(db, f"driver:{driver_id}", "Driver sedang diproses permintaan lain, coba lagi sebentar")


def overlaps(a_start, a_end, b_start, b_end) -> bool:
    """True bila rentang [a_start,a_end] dan [b_start,b_end] tumpang-tindih.

    Batas yang bersentuhan (a_end == b_start) TIDAK dianggap overlap.
    Menerima ISO string maupun datetime (dinormalkan ke UTC).
    """
    a_s, a_e = parse_iso(a_start), parse_iso(a_end)
    b_s, b_e = parse_iso(b_start), parse_iso(b_end)
    if not all([a_s, a_e, b_s, b_e]):
        return False
    return a_s < b_e and b_s < a_e


SUBCHARTER_ACTIVE = ("requested", "confirmed")  # sinkron services.subcharter.ACTIVE_STATUSES


async def find_conflicts(db, vehicle_id: str, start, end, exclude_id: Optional[str] = None,
                         include_subcharters: bool = True) -> List[dict]:
    """Kembalikan daftar booking aktif yang bentrok dengan rentang [start,end].

    L-12/R2-05 (dua buku reservasi): unit MITRA juga direservasi lewat sub-charter (`subcharters.vehicle_id`).
    Sub-charter aktif yang beririsan ikut dikembalikan (`conflict_kind="subcharter"`, `code` = SC-xxxx) — kecuali
    sub-charter milik booking yang sedang dicek (`exclude_id`): itu reservasi yang sama (unit mitra yang
    melayani booking itu). Semua penulis booking memanggil fungsi ini DI DALAM `vehicle_lock` — penulis
    sub-charter memegang kunci yang sama, jadi kedua buku diserialkan per unit."""
    if not vehicle_id:
        return []
    query = {"vehicle_id": vehicle_id, "status": {"$in": list(ACTIVE_BOOKING_STATUSES)}}
    if exclude_id:
        query["id"] = {"$ne": exclude_id}
    candidates = await db.bookings.find(query, {"_id": 0}).to_list(1000)
    conflicts = []
    for b in candidates:
        if b.get("start_datetime") and b.get("end_datetime") and overlaps(
            start, end, b["start_datetime"], b["end_datetime"]
        ):
            conflicts.append(b)
    if include_subcharters:
        sq = {"vehicle_id": vehicle_id, "status": {"$in": list(SUBCHARTER_ACTIVE)}}
        if exclude_id:
            sq["booking_id"] = {"$ne": exclude_id}
        async for sc in db.subcharters.find(sq, {"_id": 0}):
            if sc.get("start_datetime") and sc.get("end_datetime") and overlaps(
                    start, end, sc["start_datetime"], sc["end_datetime"]):
                conflicts.append({**sc, "conflict_kind": "subcharter"})
    return conflicts


async def is_available(db, vehicle_id: str, start, end, exclude_id: Optional[str] = None) -> bool:
    return len(await find_conflicts(db, vehicle_id, start, end, exclude_id)) == 0


async def find_driver_conflicts(db, driver_id: str, start, end,
                                exclude_booking_id: Optional[str] = None) -> List[dict]:
    """RC-07: daftar booking AKTIF (confirmed/ongoing) milik driver yang rentang
    waktunya tumpang-tindih dengan [start,end]. Analog `find_conflicts` tetapi dimensi
    DRIVER (bukan armada) — cegah 1 sopir di-assign ke 2 trip bentrok waktu.
    """
    if not driver_id:
        return []
    # L-60: sopir yang DIARSIPKAN tak boleh menerima penugasan baru (semua jalur penugasan —
    # buat/rombongan/setujui/konversi/dispatch/jadwal ulang — memanggil fungsi ini).
    if await db.drivers.find_one({"id": driver_id, "archived": True}, {"_id": 1}):
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Sopir ini sudah diarsipkan — pilih sopir lain")
    query = {"driver_id": driver_id, "status": {"$in": list(ACTIVE_BOOKING_STATUSES)}}
    if exclude_booking_id:
        query["id"] = {"$ne": exclude_booking_id}
    candidates = await db.bookings.find(query, {"_id": 0}).to_list(1000)
    conflicts = []
    for b in candidates:
        if b.get("start_datetime") and b.get("end_datetime") and overlaps(
            start, end, b["start_datetime"], b["end_datetime"]
        ):
            conflicts.append(b)
    return conflicts


# === Phase 6: maintenance window memblok availability (INV-21) ===
MAINT_BLOCKING_STATUSES = {"scheduled", "in_progress"}


async def find_maintenance_conflicts(db, vehicle_id: str, start, end) -> List[dict]:
    """Daftar window perawatan (status scheduled/in_progress) yang overlap [start,end]."""
    if not vehicle_id:
        return []
    recs = await db.maintenance_records.find(
        {"vehicle_id": vehicle_id, "status": {"$in": list(MAINT_BLOCKING_STATUSES)}},
        {"_id": 0},
    ).to_list(1000)
    out = []
    for m in recs:
        ms, me = window_bounds(m.get("start_date"), m.get("end_date"))  # hari WIB utuh (E-18)
        if ms and overlaps(start, end, ms, me):
            out.append(m)
    return out


BLOCKED_VEHICLE_STATUSES = {"inactive", "nonaktif", "sold", "terjual", "retired", "dijual"}


def assert_vehicle_bookable(vehicle: dict) -> None:
    """R2-06: lifecycle armada (master) ditegakkan di SEMUA penulis booking — dulu hanya katalog
    publik & dispatch yang menolak unit terjual/nonaktif, sehingga pesanan dikonfirmasi lalu gagal
    baru saat penugasan."""
    from fastapi import HTTPException
    if str((vehicle or {}).get("status") or "").lower() in BLOCKED_VEHICLE_STATUSES:
        raise HTTPException(status_code=400, detail=(
            f"Armada {vehicle.get('name') or ''} berstatus '{vehicle.get('status')}' — tidak bisa dipesan").replace("  ", " "))
