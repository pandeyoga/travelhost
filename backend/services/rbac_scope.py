"""services/rbac_scope.py — pembatasan CAKUPAN DATA (row-level) per peran.

INV-RBAC-05 (kelas bug RBAC-SCOPE, ditemukan sesi E28 saat audit RBAC-CAL-01):
`require_section` hanya menjaga **pintu modul**. Setelah pintu terbuka, query masih
mengembalikan SELURUH baris. Akibatnya driver yang sah membuka modul Booking melihat
semua booking armada — lengkap dengan nama pelanggan, nominal total & terbayar —
padahal SSOT `docs/05_NAVIGATION_MAP.md` §3 menyatakan:

  | Booking | ✅ Full | ✅ Full | 👁️ trip miliknya |
  | Driver  | ✅ Full | ✅ Full | 👁️ profil sendiri |

Modul ini SSOT pemetaan user->driver + penyaring query, dipakai oleh
`routers/bookings.py`, `routers/drivers.py`, dan `routers/driver.py` (satu jalur,
tak ada duplikasi logika yang bisa melenceng antar-endpoint).
"""

import logging

from pymongo.errors import DuplicateKeyError

logger = logging.getLogger("travel_fleet.rbac_scope")

MANAGER_ROLES = ("owner", "ops_admin")
# S-10 / K-09: pengaturan `settings.driver_account_mapping.phone_fallback`.
# DEFAULT SEMENTARA = True (keputusan pemilik K-09): akun sopir lama yang belum ditautkan tetap bisa
# bekerja lewat kecocokan telepon yang UNIK, lalu langsung DITAUTKAN permanen. Set False untuk
# fail-closed penuh (akun tak tertaut = 0 trip) setelah semua akun ditautkan
# (`scripts/migrate_master_identity.py --apply` membantu menautkan).
DEFAULT_PHONE_FALLBACK = True


def is_manager(user) -> bool:
    return (user or {}).get("role") in MANAGER_ROLES


async def _phone_fallback_enabled(db) -> bool:
    doc = await db.settings.find_one({"key": "driver_account_mapping"}, {"_id": 0, "value": 1}) or {}
    val = (doc.get("value") or {}).get("phone_fallback")
    return DEFAULT_PHONE_FALLBACK if val is None else bool(val)


async def _link_by_unique_phone(db, user):
    """Fallback TERVERIFIKASI: telepon ter-normalisasi akun peran driver cocok dengan TEPAT SATU
    sopir aktif yang belum tertaut, dan tidak dipakai akun driver lain → tautkan `user_id`
    (eksplisit, dijaga indeks unik parsial `drivers.user_id`). Ambigu → None (fail-closed)."""
    from core_utils import now_iso
    from services.identity import normalize_phone
    uid = user.get("id")
    norm = normalize_phone(user.get("phone"))
    if not uid or not norm or user.get("role") != "driver" or not await _phone_fallback_enabled(db):
        return None
    cands = [d async for d in db.drivers.find(
        {"user_id": {"$in": [None, ""]}, "archived": {"$ne": True}, "phone": {"$nin": [None, ""]}},
        {"_id": 0}) if normalize_phone(d.get("phone")) == norm]
    if len(cands) != 1:
        return None
    twins = [u async for u in db.users.find(
        {"role": "driver", "id": {"$ne": uid}, "phone": {"$nin": [None, ""]}}, {"_id": 0, "phone": 1})
        if normalize_phone(u.get("phone")) == norm]
    if twins:
        return None
    drv = cands[0]
    try:
        res = await db.drivers.update_one(
            {"id": drv["id"], "user_id": {"$in": [None, ""]}},
            {"$set": {"user_id": uid, "user_linked_at": now_iso(), "user_linked_via": "auto_phone"}})
    except DuplicateKeyError:  # akun ini sudah tertaut ke sopir lain
        return None
    if not res.modified_count:
        return None
    logger.info("akun %s ditautkan otomatis ke sopir %s (telepon unik)", uid, drv["id"])
    return {**drv, "user_id": uid}


async def resolve_driver(db, user):
    """Cari dokumen `drivers` milik user yang login — TAUTAN EKSPLISIT `user_id`.

    S-10 (audit 2026-12-16): dulu fallback telepon (tanpa normalisasi) lalu NAMA → sopir bernama
    pasaran sama ("Agus") melihat & menjalankan trip sopir lain. Fallback nama DIHAPUS; fallback
    telepon hanya bila unik & lalu ditautkan permanen (`_link_by_unique_phone`). Sopir yang
    diarsipkan tidak pernah dipetakan.
    """
    if not user or not user.get("id"):
        return None
    drv = await db.drivers.find_one({"user_id": user.get("id"), "archived": {"$ne": True}}, {"_id": 0})
    if drv:
        return drv
    return await _link_by_unique_phone(db, user)


async def own_driver_id(db, user):
    drv = await resolve_driver(db, user)
    return drv.get("id") if drv else None


async def scope_bookings_query(db, user, query: dict) -> dict:
    """Batasi query bookings ke trip milik driver yang login.

    Driver tanpa dokumen `drivers` terpaut => sengaja dikunci ke sentinel yang tak
    pernah cocok (fail-closed), BUKAN dibiarkan melihat semuanya.
    """
    if is_manager(user):
        return query
    if (user or {}).get("role") == "driver":
        query = dict(query)
        query["driver_id"] = await own_driver_id(db, user) or "__tanpa_driver__"
    return query


async def can_view_booking(db, user, booking) -> bool:
    if is_manager(user):
        return True
    if (user or {}).get("role") == "driver":
        return bool(booking) and booking.get("driver_id") and booking.get("driver_id") == await own_driver_id(db, user)
    return False


async def scope_drivers_query(db, user, query: dict) -> dict:
    """Driver hanya melihat profilnya sendiri (SSOT: '👁️ profil sendiri')."""
    if is_manager(user):
        return query
    if (user or {}).get("role") == "driver":
        query = dict(query)
        query["id"] = await own_driver_id(db, user) or "__tanpa_driver__"
    return query


async def can_view_driver(db, user, driver_id: str) -> bool:
    if is_manager(user):
        return True
    if (user or {}).get("role") == "driver":
        return driver_id == await own_driver_id(db, user)
    return False


async def driver_trip_scope(db, user) -> dict:
    """Trip & armada milik sopir yang login. `vehicles` = armada trip AKTIF/terjadwal (utk posisi
    live). Dipakai locations & gps (R3-02: dulu GPS seluruh armada terbaca sopir)."""
    me = await own_driver_id(db, user) or "__tanpa_driver__"
    trips = await db.trips.find({"driver_id": me}, {"_id": 0, "id": 1, "vehicle_id": 1, "status": 1}).to_list(2000)
    active = [t for t in trips if t.get("status") in ("standby", "to_pickup", "on_trip")]
    return {"trips": {t["id"] for t in trips}, "vehicles": {t.get("vehicle_id") for t in active if t.get("vehicle_id")}}
