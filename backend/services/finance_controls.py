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
"""
from fastapi import HTTPException

from core_utils import money, now_iso

CONTROLS_KEY = "finance_controls"
DEFAULTS = {"sod_strict": False, "require_idempotency_key": False, "stamp_duty_threshold": 5_000_000}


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
    return out


async def set_controls(db, patch: dict, user) -> dict:
    cur = await get_controls(db)
    cur.update({k: v for k, v in (patch or {}).items() if k in DEFAULTS and v is not None})
    await db.settings.update_one({"key": CONTROLS_KEY}, {"$set": {
        "key": CONTROLS_KEY, "value": cur, "updated_at": now_iso(), "updated_by": (user or {}).get("id")}},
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
