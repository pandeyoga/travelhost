"""services/driver_fee_ledger.py — pembukuan FEE SOPIR per keberangkatan (keputusan 2026-10-28).

Dulu fee baru menjadi biaya saat DICAIRKAN (expense gaji_driver dibuat ketika pencairan dibayar,
tanpa trip_id): laba bulan trip terlalu tinggi, fee tak pernah mengurangi laba per trip/unit,
dan expense itu bisa dihapus sehingga P&L kehilangan biaya. Kini:

  1) Trip selesai → `accrue_fee`: expense gaji_driver (source="driver_fee") AKRUAL, terkait
     trip/booking/unit, `paid=False`. Masuk P&L bulan trip, laba trip & laba per unit.
  2) Pencairan dibayar → TIDAK membuat expense baru (anti dobel). `settle` menandai expense
     fee lunas FIFO sejauh total pencairan dibayar menutupinya. Arus kas membaca pencairan
     langsung (services.finance_automation.cashflow) — kas keluar tetap di tanggal transfer.
  3) `backfill` (idempotent, saat startup): fee lama tanpa expense. Bagian yang SUDAH dibiayakan
     oleh expense pencairan model lama (FIFO) ditandai `expensed_by="legacy_withdrawal"`;
     sisanya dibuatkan akrual. Total biaya tidak pernah dobel.
"""
from core_utils import money, new_id, now_iso

SOURCE = "driver_fee"


async def accrue_fee(db, entry: dict, trip: dict = None, *, created_at: str = None) -> str:
    """Expense akrual utk satu fee entry (idempotent per entry). Return expense_id."""
    existing = await db.expenses.find_one({"driver_fee_entry_id": entry["id"]}, {"_id": 0, "id": 1})
    if existing:
        return existing["id"]
    trip = trip or await db.trips.find_one({"id": entry.get("trip_id")}, {"_id": 0}) or {}
    exp = {
        "id": new_id("exp"), "category": "gaji_driver", "amount": money(entry.get("amount")),
        "trip_id": entry.get("trip_id"), "booking_id": entry.get("booking_id"),
        "booking_code": entry.get("booking_code"), "vehicle_id": trip.get("vehicle_id"),
        "driver_id": entry.get("driver_id"), "driver_fee_entry_id": entry["id"], "source": SOURCE,
        "note": f"Fee keberangkatan {entry.get('driver_name') or ''} · {entry.get('booking_code') or '-'}".strip(),
        "paid": False, "paid_at": None, "created_at": created_at or entry.get("created_at") or now_iso(),
    }
    await db.expenses.insert_one(dict(exp))
    await db.driver_fee_entries.update_one({"id": entry["id"]},
                                           {"$set": {"expense_id": exp["id"], "expensed_by": "accrual"}})
    if exp["trip_id"]:
        from services.finance import recompute_trip_profit
        await recompute_trip_profit(db, exp["trip_id"])  # INV-5: laba trip ikut fee sopir
    return exp["id"]


async def _legacy_cash(db, driver_id: str) -> int:
    """Σ expense pencairan MODEL LAMA (dibuat saat bayar pencairan, ber-withdrawal_id)."""
    rows = await db.expenses.aggregate([
        {"$match": {"driver_id": driver_id, "withdrawal_id": {"$nin": [None, ""]}}},
        {"$group": {"_id": None, "t": {"$sum": {"$ifNull": ["$amount", 0]}}}}]).to_list(1)
    return money(rows[0]["t"]) if rows else 0


async def settle(db, driver_id: str, withdrawal_id: str = None) -> int:
    """Lunasi expense fee FIFO sejauh Σ pencairan dibayar menutupinya. Return jumlah expense berubah.

    L-25/E-68: pelunasan PARSIAL dicatat (`paid_amount` per expense; dulu entri yang hanya tertutup
    sebagian tetap terbaca utang penuh). L-27/R2-18: alokasi eksplisit pencairan ↔ entri fee
    (`withdrawals.settled_entries`, `fee_entries.settled_by`) — dulu implisit FIFO nominal tanpa tautan.
    Idempoten (ditulis ulang dari nol tiap panggilan; dipanggil juga saat startup — L-72/R4-16)."""
    wds = await db.driver_withdrawals.find({"driver_id": driver_id, "status": "paid"},
                                           {"_id": 0, "id": 1, "amount": 1, "paid_at": 1, "created_at": 1,
                                            "settled_entries": 1}).to_list(None)
    wds.sort(key=lambda w: (str(w.get("paid_at") or ""), str(w.get("created_at") or "")))
    entries = await db.driver_fee_entries.find({"driver_id": driver_id}, {"_id": 0}).sort("created_at", 1).to_list(None)
    by_entry = {e["id"]: [] for e in entries}
    by_wd = {w["id"]: [] for w in wds}
    i, rem_e = 0, (money(entries[0].get("amount")) if entries else 0)
    for w in wds:
        rem_w = money(w.get("amount"))
        while rem_w > 0 and i < len(entries):
            take = min(rem_w, rem_e)
            if take > 0:
                by_entry[entries[i]["id"]].append({"withdrawal_id": w["id"], "amount": take})
                by_wd[w["id"]].append({"entry_id": entries[i]["id"], "amount": take})
            rem_w -= take
            rem_e -= take
            if rem_e <= 0:
                i += 1
                rem_e = money(entries[i].get("amount")) if i < len(entries) else 0
    for w in wds:
        if w.get("settled_entries") != by_wd[w["id"]]:
            await db.driver_withdrawals.update_one({"id": w["id"]}, {"$set": {"settled_entries": by_wd[w["id"]]}})
    marked = 0
    for e in entries:
        alloc = by_entry[e["id"]]
        covered = sum(a["amount"] for a in alloc)
        if e.get("settled_by", []) != alloc or e.get("settled_amount", 0) != covered:
            await db.driver_fee_entries.update_one({"id": e["id"]}, {"$set": {"settled_by": alloc, "settled_amount": covered}})
        if not e.get("expense_id"):
            continue
        exp = await db.expenses.find_one({"id": e["expense_id"]}, {"_id": 0, "paid": 1, "paid_amount": 1, "paid_at": 1})
        if not exp:
            continue
        patch = {}
        if exp.get("paid_amount") != covered:
            patch["paid_amount"] = covered
        if covered >= money(e.get("amount")) > 0 and not exp.get("paid"):
            patch.update({"paid": True, "paid_at": exp.get("paid_at") or now_iso(),
                          "settled_by_withdrawal": alloc[-1]["withdrawal_id"] if alloc else withdrawal_id})
        if patch:
            await db.expenses.update_one({"id": e["expense_id"]}, {"$set": patch})
            marked += 1
    return marked


async def backfill(db) -> int:
    """Migrasi idempotent fee lama → akrual (lihat docstring modul). Return expense dibuat."""
    created = 0
    for driver_id in await db.driver_fee_entries.distinct("driver_id", {"expensed_by": {"$exists": False}}):
        covered = await _legacy_cash(db, driver_id)
        done = await db.driver_fee_entries.find(
            {"driver_id": driver_id, "expensed_by": "legacy_withdrawal"}, {"_id": 0, "amount": 1}).to_list(10000)
        covered -= sum(money(d.get("amount")) for d in done)
        todo = await db.driver_fee_entries.find(
            {"driver_id": driver_id, "expensed_by": {"$exists": False}}, {"_id": 0}).sort("created_at", 1).to_list(10000)
        for e in todo:
            amount = money(e.get("amount"))
            if covered >= amount:  # sudah dibiayakan oleh expense pencairan lama
                covered -= amount
                await db.driver_fee_entries.update_one({"id": e["id"]}, {"$set": {"expensed_by": "legacy_withdrawal"}})
                continue
            covered = 0
            await accrue_fee(db, e)
            created += 1
        await settle(db, driver_id)
    # L-72/R4-16: pencairan yang ditandai dibayar tetapi pelunasan akrualnya terputus (crash setelah CAS)
    # diperbaiki saat startup (settle idempoten).
    for driver_id in await db.driver_withdrawals.distinct("driver_id", {"status": "paid"}):
        await settle(db, driver_id)
    return created


async def unpaid_accrued(db, driver_id: str = None) -> int:
    """Fee sopir yang sudah dibiayakan tapi belum dicairkan (utang ke sopir) — dikurangi pelunasan parsial (L-25)."""
    q = {"source": SOURCE, "paid": False}
    if driver_id:
        q["driver_id"] = driver_id
    rows = await db.expenses.aggregate([{"$match": q}, {"$group": {"_id": None, "t": {"$sum": {
        "$subtract": ["$amount", {"$ifNull": ["$paid_amount", 0]}]}}}}]).to_list(1)
    return money(rows[0]["t"]) if rows else 0


PROTECTED_KEYS = ("payout_id", "withdrawal_id", "driver_fee_entry_id", "subcharter_id")


def is_system_expense(doc: dict) -> bool:
    """Expense otomatis (payroll, pencairan lama, fee sopir, sewa mitra) — diubah lewat modulnya.
    Dulu bisa dihapus bebas: pencairan tetap 'dibayar' & saldo sopir berkurang, P&L kehilangan biaya."""
    return any(doc.get(k) for k in PROTECTED_KEYS) or doc.get("source") == SOURCE
