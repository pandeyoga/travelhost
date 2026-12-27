"""services/finance_controls.py — pengaturan kontrol keuangan (pemisahan tugas, kunci idempoten,
ambang meterai) + indeks keuangan tambahan.

Default sementara (keputusan pemilik KP-02/K-02 & KP-04/K-04 belum diambil — lihat
docs/audit/perbaikan/keuangan.md):
  - `sod_strict` False: pembayar/penyetuju ≠ pembuat, KECUALI pelakunya owner (usaha satu orang tetap
    jalan). True = owner pun wajib orang berbeda.
  - `require_idempotency_key` False: POST /payments tanpa kunci tetap diterima (integrasi lama);
    frontend selalu mengirim kunci per niat bayar.
  - `stamp_duty_threshold` 5.000.000: dokumen penerimaan uang bernominal LEBIH DARI ambang ditandai
    wajib meterai (UU 10/2020) — perlu dikonfirmasi ke konsultan.

Aturan pendapatan (permintaan klien 2026-12-23, services.revenue):
  - `revenue_basis` "settled": DP ditahan, pendapatan saat booking lunas. Dipakai SEMUA layar keuangan.
  - `revenue_month_rule` "departure": lunas lebih dulu dari bulan berangkat → dihitung pada bulan berangkat;
    "paid_off" = persis bulan lunas.
  - `cost_follows_booking` True: biaya booking (sewa mitra, BBM) tidak dihitung sebelum pendapatannya.
  - `books_closed_through` "YYYY-MM": bulan s.d. ini terkunci (K-05). Kosong = tidak ada yang dikunci.
"""
from datetime import date, datetime, time, timedelta, timezone

from fastapi import HTTPException

from core_utils import money, now_iso
from services.geo import BUSINESS_TZ, business_date, business_month, is_business_date, parse_input_dt

CONTROLS_KEY = "finance_controls"
DEFAULTS = {"sod_strict": False, "require_idempotency_key": False, "stamp_duty_threshold": 5_000_000,
            "revenue_basis": "settled", "revenue_month_rule": "departure", "cost_follows_booking": True,
            "books_closed_through": ""}


async def get_controls(db) -> dict:
    doc = await db.settings.find_one({"key": CONTROLS_KEY}, {"_id": 0}) or {}
    val = doc.get("value") or {}
    out = dict(DEFAULTS)
    for k in DEFAULTS:
        if val.get(k) is not None:
            out[k] = val[k]
    out["sod_strict"] = bool(out["sod_strict"])
    out["require_idempotency_key"] = bool(out["require_idempotency_key"])
    out["stamp_duty_threshold"] = max(money(out["stamp_duty_threshold"]), 0)
    out["cost_follows_booking"] = bool(out["cost_follows_booking"])
    return out


REVENUE_RULES = {"revenue_basis": ("settled", "cash", "accrual"), "revenue_month_rule": ("departure", "paid_off")}
MAX_BACKDATE_DAYS = 400


async def set_controls(db, patch: dict, user) -> dict:
    cur = await get_controls(db)
    for key, allowed in REVENUE_RULES.items():
        if (patch or {}).get(key) is not None and patch[key] not in allowed:
            raise HTTPException(status_code=400, detail=f"{key} harus salah satu dari: {', '.join(allowed)}")
    changed = [k for k in (*REVENUE_RULES, "cost_follows_booking") if (patch or {}).get(k) not in (None, cur[k])]
    if changed and cur["books_closed_through"]:  # aturan baru mengubah angka SEMUA bulan, termasuk yang terkunci
        raise HTTPException(status_code=409, detail=(
            f"Bulan s.d. {cur['books_closed_through']} sudah dikunci — buka kuncinya dulu sebelum mengubah aturan pendapatan"))
    cur.update({k: v for k, v in (patch or {}).items() if k in DEFAULTS and v is not None})
    await db.settings.update_one({"key": CONTROLS_KEY}, {"$set": {
        "key": CONTROLS_KEY, "value": cur, "updated_at": now_iso(), "updated_by": (user or {}).get("id")}},
        upsert=True)
    return await get_controls(db)


async def assert_open(db, value, label: str = "Transaksi") -> None:
    """K-05/KU-08: tolak (409) perubahan yang menyentuh bulan terkunci. `value` = tanggal kejadian (ISO/tanggal)."""
    closed = (await get_controls(db))["books_closed_through"]
    if closed and value and business_month(value) <= closed:
        raise HTTPException(status_code=409, detail=(
            f"{label}: bulan {business_month(value)} sudah dikunci (terkunci s.d. {closed}). "
            "Catat di bulan berjalan, atau minta owner membuka kunci bulan"))


async def transaction_date(db, value, label: str) -> str:
    """KU-03: tanggal kejadian uang dari formulir → ISO UTC. Kosong/hari ini = sekarang; tanggal lampau = 12.00 WIB
    hari itu. Ditolak: tak terbaca, di masa depan, bulan terkunci, atau lebih lama dari MAX_BACKDATE_DAYS (salah tahun)."""
    raw = str(value or "").strip()
    if not raw:
        return now_iso()
    dt = parse_input_dt(raw) if is_business_date(raw) else None
    if not dt:
        raise HTTPException(status_code=400, detail=f"{label} tidak valid (format YYYY-MM-DD)")
    today, d = business_date(), business_date(dt)
    if d > today or dt > datetime.now(timezone.utc) + timedelta(minutes=5):
        raise HTTPException(status_code=400, detail=f"{label} tidak boleh di masa depan")
    await assert_open(db, dt.isoformat(), label)
    if d < today - timedelta(days=MAX_BACKDATE_DAYS):
        raise HTTPException(status_code=400, detail=f"{label} lebih dari {MAX_BACKDATE_DAYS} hari lalu — periksa tahunnya")
    if len(raw) > 10:
        return dt.isoformat()
    return now_iso() if d == today else noon_wib(d)


def noon_wib(d: date) -> str:
    return datetime.combine(d, time(12), BUSINESS_TZ).astimezone(timezone.utc).isoformat()


async def set_closed_through(db, period: str) -> dict:
    """Kunci bulan s.d. `period` (YYYY-MM) atau buka semua (kosong). Bulan berjalan tidak bisa dikunci."""
    if period and period >= business_month():
        raise HTTPException(status_code=400, detail="Hanya bulan yang sudah lewat yang bisa dikunci")
    cur = {**await get_controls(db), "books_closed_through": period or ""}
    await db.settings.update_one({"key": CONTROLS_KEY}, {"$set": {"key": CONTROLS_KEY, "value": cur, "updated_at": now_iso()}},
                                 upsert=True)
    return await get_controls(db)


async def assert_segregation(db, user: dict, maker_id, action: str) -> None:
    """S-11/K-02: pelaku `action` (bayar/setujui) ≠ pembuat (`maker_id`). Owner dikecualikan kecuali
    `sod_strict`. Data lama tanpa pembuat tercatat tidak diblokir."""
    if not maker_id or (user or {}).get("id") != maker_id:
        return
    ctl = await get_controls(db)
    if (user or {}).get("role") == "owner" and not ctl["sod_strict"]:
        return
    who = "pengguna lain" if ctl["sod_strict"] else "pengguna lain atau owner"
    raise HTTPException(status_code=403, detail=(
        f"Pemisahan tugas: {action} harus dilakukan {who}, bukan pembuatnya"))


def stamp_duty_required(amount, threshold: int) -> bool:
    """Bea meterai: dokumen penerimaan uang bernominal LEBIH DARI ambang (UU 10/2020 — perlu
    dikonfirmasi ke konsultan; siapa menanggung = keputusan pemilik KP-04)."""
    return threshold > 0 and money(amount) > threshold


async def ensure_indexes(db):
    """Indeks keuangan tambahan (dipanggil sekali dari blok indeks server.py). Tiap indeks berdiri
    sendiri: satu gagal (mis. data lama ganda) tidak melewatkan sisanya — kegagalan dicatat ERROR."""
    import logging
    log = logging.getLogger("travel_fleet")
    specs = [
        # L-16/R4-07: satu payout per (sopir, periode) — lapis DB di bawah kunci per sopir.
        (db.driver_payouts, [("driver_id", 1), ("period_start", 1), ("period_end", 1)],
         {"unique": True, "name": "uniq_payout_period"}),
        # L-72/R4-13: satu biaya gaji per payout (approve & perbaikan approve-terputus bersamaan).
        (db.expenses, "payout_id", {"unique": True, "name": "uniq_expense_payout",
                                    "partialFilterExpression": {"payout_id": {"$type": "string"}}}),
        # L-30: arsip biaya & perawatan yang "dihapus" (retensi dokumen, bukan hapus permanen).
        (db.expense_archive, "id", {"unique": True}),
        (db.maintenance_archive, "id", {"unique": True}),
        # L-18: satu pembalik per pembayaran asal; L-19: daftar refund per status.
        (db.payments, "reverses", {"unique": True, "partialFilterExpression": {"reverses": {"$type": "string"}}}),
        (db.payments, [("type", 1), ("refund_status", 1)], {}),
    ]
    for coll, keys, opts in specs:
        try:
            await coll.create_index(keys, **opts)
        except Exception as exc:  # noqa: BLE001
            log.error("INDEKS GAGAL dibuat (%s %s): %s", coll.name, keys, exc)
