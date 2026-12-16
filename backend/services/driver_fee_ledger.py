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
  4) L-27: koreksi = ENTRI BARU, bukan ubah/hapus: `reversal` (negatif, `reverses` unik), `adjustment` (±,
     owner, alasan), `transfer` (fee pindah ke sopir baru saat sopir booking SELESAI dikoreksi, `transfer_of`
     unik). Fee yang sudah dicairkan hanya dibalik dengan penyesuaian eksplisit (`allow_settled`).
"""
from core_utils import money, new_id, now_iso

SOURCE = "driver_fee"


async def accrue_fee(db, entry: dict, trip: dict = None, *, created_at: str = None) -> str:
    """Expense akrual utk satu fee entry (idempotent per entry). Return expense_id."""
    existing = await db.expenses.find_one({"driver_fee_entry_id": entry["id"]}, {"_id": 0, "id": 1})
    if existing:
        return existing["id"]
    trip_key = entry.get("trip_id") or entry.get("trip_ref")  # L-27: entri pindah/pembalik memakai `trip_ref`
    trip = trip or (await db.trips.find_one({"id": trip_key}, {"_id": 0}) if trip_key else None) or {}
    amount = money(entry.get("amount"))
    label = {"reversal": "Pembalik fee", "transfer": "Fee (pindah sopir)", "adjustment": "Penyesuaian fee"}.get(
        entry.get("kind"), "Fee keberangkatan")
    exp = {
        "id": new_id("exp"), "category": "gaji_driver", "amount": amount,
        "trip_id": trip_key, "booking_id": entry.get("booking_id"),
        "booking_code": entry.get("booking_code"), "vehicle_id": trip.get("vehicle_id"),
        "driver_id": entry.get("driver_id"), "driver_fee_entry_id": entry["id"], "source": SOURCE,
        "note": f"{label} {entry.get('driver_name') or ''} · {entry.get('booking_code') or entry.get('reason') or '-'}".strip(),
        "paid": False, "paid_at": None, "created_at": created_at or entry.get("created_at") or now_iso(),
    }
    if amount < 0:  # L-27: entri negatif (pembalik/potongan) = pengurang biaya, bukan utang ke sopir
        exp.update({"paid": True, "paid_amount": amount, "paid_at": exp["created_at"]})
    await db.expenses.insert_one(dict(exp))
    await db.driver_fee_entries.update_one({"id": entry["id"]},
                                           {"$set": {"expense_id": exp["id"], "expensed_by": "accrual"}})
    if exp["trip_id"] and trip:
        from services.finance import recompute_trip_profit
        await recompute_trip_profit(db, exp["trip_id"])  # INV-5: laba trip ikut fee sopir
    return exp["id"]


async def _legacy_cash(db, driver_id: str) -> int:
    """Σ expense pencairan MODEL LAMA (dibuat saat bayar pencairan, ber-withdrawal_id)."""
    rows = await db.expenses.aggregate([
        {"$match": {"driver_id": driver_id, "withdrawal_id": {"$nin": [None, ""]}}},
        {"$group": {"_id": None, "t": {"$sum": {"$ifNull": ["$amount", 0]}}}}]).to_list(1)
    return money(rows[0]["t"]) if rows else 0


def _fifo_items(entries: list) -> tuple:
    """L-27: entri buku sopir → (item FIFO positif dgn jumlah EFEKTIF, sumber pelunasan non-kas).
    - `reversal` (ber-`reverses`) mengurangi entri targetnya (tidak di-FIFO sendiri);
    - `adjustment` negatif = potongan → sumber pelunasan non-kas (menutup entri FIFO sebelum pencairan);
    - selebihnya (earned lama tanpa `kind`, `transfer`, `adjustment` positif) = item FIFO."""
    reversed_amt = {}
    for e in entries:
        if e.get("kind") == "reversal" and e.get("reverses"):
            reversed_amt[e["reverses"]] = reversed_amt.get(e["reverses"], 0) + abs(money(e.get("amount")))
    items, sources = [], []
    for e in entries:
        amt = money(e.get("amount"))
        if e.get("kind") == "reversal":
            continue
        if amt < 0:
            sources.append({"adjustment_id": e["id"], "amount": -amt})
            continue
        items.append((e, max(amt - reversed_amt.get(e["id"], 0), 0)))
    return items, sources, reversed_amt


async def settle(db, driver_id: str, withdrawal_id: str = None) -> int:
    """Lunasi expense fee FIFO sejauh Σ pencairan dibayar menutupinya. Return jumlah expense berubah.

    L-25/E-68: pelunasan PARSIAL dicatat (`paid_amount` per expense; dulu entri yang hanya tertutup
    sebagian tetap terbaca utang penuh). L-27/R2-18: alokasi eksplisit pencairan ↔ entri fee
    (`withdrawals.settled_entries`, `fee_entries.settled_by`) — dulu implisit FIFO nominal tanpa tautan.
    L-27 (sisa): entri pembalik mengurangi entri targetnya (expense target ditutup oleh pembaliknya);
    potongan (adjustment negatif) menutup entri FIFO lebih dulu sebagai sumber non-kas.
    Idempoten (ditulis ulang dari nol tiap panggilan; dipanggil juga saat startup — L-72/R4-16)."""
    wds = await db.driver_withdrawals.find({"driver_id": driver_id, "status": "paid"},
                                           {"_id": 0, "id": 1, "amount": 1, "paid_at": 1, "created_at": 1,
                                            "settled_entries": 1}).to_list(None)
    wds.sort(key=lambda w: (str(w.get("paid_at") or ""), str(w.get("created_at") or "")))
    entries = await db.driver_fee_entries.find({"driver_id": driver_id}, {"_id": 0}).sort("created_at", 1).to_list(None)
    items, adj_sources, reversed_amt = _fifo_items(entries)
    by_entry = {e["id"]: [] for e in entries}
    by_wd = {w["id"]: [] for w in wds}
    sources = adj_sources + [{"withdrawal_id": w["id"], "amount": money(w.get("amount"))} for w in wds]
    i, rem_e = 0, (items[0][1] if items else 0)
    for src in sources:
        rem_w = src["amount"]
        while rem_w > 0 and i < len(items):
            take = min(rem_w, rem_e)
            if take > 0:
                ent = items[i][0]
                if "withdrawal_id" in src:
                    by_entry[ent["id"]].append({"withdrawal_id": src["withdrawal_id"], "amount": take})
                    by_wd[src["withdrawal_id"]].append({"entry_id": ent["id"], "amount": take})
                else:
                    by_entry[ent["id"]].append({"adjustment_id": src["adjustment_id"], "amount": take})
            rem_w -= take
            rem_e -= take
            if rem_e <= 0:
                i += 1
                rem_e = items[i][1] if i < len(items) else 0
    for w in wds:
        if w.get("settled_entries") != by_wd[w["id"]]:
            await db.driver_withdrawals.update_one({"id": w["id"]}, {"$set": {"settled_entries": by_wd[w["id"]]}})
    marked = 0
    for e in entries:
        alloc = by_entry[e["id"]]
        covered = sum(a["amount"] for a in alloc)
        if e.get("kind") != "reversal" and money(e.get("amount")) >= 0 and (
                e.get("settled_by", []) != alloc or e.get("settled_amount", 0) != covered):
            await db.driver_fee_entries.update_one({"id": e["id"]}, {"$set": {"settled_by": alloc, "settled_amount": covered}})
        if not e.get("expense_id") or e.get("kind") == "reversal" or money(e.get("amount")) < 0:
            continue
        exp = await db.expenses.find_one({"id": e["expense_id"]}, {"_id": 0, "paid": 1, "paid_amount": 1, "paid_at": 1})
        if not exp:
            continue
        patch = {}
        rev = reversed_amt.get(e["id"], 0)
        target_paid = covered + rev  # bagian yang dibalik = ditutup oleh expense pembaliknya (bukan utang)
        if exp.get("paid_amount") != target_paid:
            patch["paid_amount"] = target_paid
        if target_paid >= money(e.get("amount")) > 0 and not exp.get("paid"):
            patch.update({"paid": True, "paid_at": exp.get("paid_at") or now_iso(),
                          "settled_by_withdrawal": alloc[-1].get("withdrawal_id") if alloc else withdrawal_id})
            if rev:
                patch["closed_by_reversal"] = True
        if patch:
            await db.expenses.update_one({"id": e["expense_id"]}, {"$set": patch})
            marked += 1
    return marked


async def available(db, driver_id: str) -> int:
    """Saldo fee tersedia = Σ entri (termasuk pembalik/potongan negatif) − dicairkan − sedang diajukan."""
    e_rows = await db.driver_fee_entries.aggregate([
        {"$match": {"driver_id": driver_id}},
        {"$group": {"_id": None, "t": {"$sum": {"$ifNull": ["$amount", 0]}}}}]).to_list(1)
    w_rows = await db.driver_withdrawals.aggregate([
        {"$match": {"driver_id": driver_id, "status": {"$in": ["paid", "requested"]}}},
        {"$group": {"_id": None, "t": {"$sum": {"$ifNull": ["$amount", 0]}}}}]).to_list(1)
    return money(e_rows[0]["t"] if e_rows else 0) - money(w_rows[0]["t"] if w_rows else 0)


async def _add_entry(db, *, driver_id: str, amount: int, kind: str, reason: str, user, reverses: str = None,
                     transfer_of: str = None, trip_ref: str = None, booking_id: str = None,
                     booking_code: str = None, transfer_to: str = None) -> dict:
    from fastapi import HTTPException
    from pymongo.errors import DuplicateKeyError
    drv = await db.drivers.find_one({"id": driver_id}, {"_id": 0, "name": 1}) or {}
    entry = {"id": new_id("dfe"), "driver_id": driver_id, "driver_name": drv.get("name"), "kind": kind,
             "amount": money(amount), "reason": (reason or "")[:300], "reverses": reverses, "transfer_of": transfer_of,
             "trip_ref": trip_ref, "booking_id": booking_id, "booking_code": booking_code, "transfer_to": transfer_to,
             "status": "earned" if money(amount) > 0 else "adjusted",
             "created_by": (user or {}).get("id"), "created_by_name": (user or {}).get("name"), "created_at": now_iso()}
    entry = {k: v for k, v in entry.items() if v is not None}
    try:
        await db.driver_fee_entries.insert_one(dict(entry))
    except DuplicateKeyError:
        if reverses or transfer_of:  # sudah ada (klik ulang / lanjutan setelah crash) → pakai yang ada
            key = {"reverses": reverses} if reverses else {"transfer_of": transfer_of}
            prior = await db.driver_fee_entries.find_one(key, {"_id": 0})
            if prior:
                if not prior.get("expense_id"):
                    await accrue_fee(db, prior)
                return prior
        raise HTTPException(status_code=409, detail="Entri fee yang sama sudah tercatat") from None
    await accrue_fee(db, entry)
    return entry


async def adjust(db, body, user) -> dict:
    """L-27: penyesuaian fee sopir ber-alasan (owner). Potongan yang membuat saldo tersedia minus (sopir
    berutang) hanya bila `allow_negative` (eksplisit)."""
    from fastapi import HTTPException
    from services.audit import record
    from services.availability import named_lock
    amount = money(body.amount)
    if amount == 0:
        raise HTTPException(status_code=400, detail="Nominal penyesuaian tidak boleh 0")
    if not await db.drivers.find_one({"id": body.driver_id}, {"_id": 1}):
        raise HTTPException(status_code=404, detail="Driver tidak ditemukan")
    async with named_lock(db, f"driver-fee:{body.driver_id}", "Saldo fee sedang diproses, coba lagi sebentar"):
        if amount < 0 and not getattr(body, "allow_negative", False):
            avail = await available(db, body.driver_id)
            if avail + amount < 0:
                raise HTTPException(status_code=409, detail=(
                    f"Potongan melebihi saldo tersedia (Rp {avail:,}) — sertakan allow_negative bila sopir memang "
                    "berutang (dipotong dari fee berikutnya)").replace(",", "."))
        entry = await _add_entry(db, driver_id=body.driver_id, amount=amount, kind="adjustment",
                                 reason=body.reason.strip(), user=user)
        await settle(db, body.driver_id)
    await record(db, actor=user, action="adjust", entity_type="driver_fee", entity_id=entry["id"], after=entry,
                 summary=f"Penyesuaian fee {entry.get('driver_name') or body.driver_id} Rp {amount:,}: {body.reason.strip()[:80]}".replace(",", "."))
    return entry


async def _reverse_locked(db, entry: dict, reason: str, user, *, allow_settled: bool, transfer_to: str = None) -> dict:
    from fastapi import HTTPException
    if entry.get("kind") == "reversal" or money(entry.get("amount")) <= 0:
        raise HTTPException(status_code=400, detail="Hanya entri fee positif yang bisa dibalik")
    prior = await db.driver_fee_entries.find_one({"reverses": entry["id"]}, {"_id": 0})
    if prior:
        return prior
    if not allow_settled:
        settled = money(entry.get("settled_amount"))
        if settled > 0:
            raise HTTPException(status_code=409, detail=(
                f"Fee ini sudah dicairkan Rp {settled:,} — pembalik hanya dengan penyesuaian eksplisit "
                "(allow_settled: saldo sopir menjadi minus & dipotong dari fee berikutnya)").replace(",", "."))
        avail = await available(db, entry["driver_id"])
        if avail < money(entry.get("amount")):
            raise HTTPException(status_code=409, detail=(
                f"Saldo tersedia sopir (Rp {avail:,}) lebih kecil dari fee ini — ada pengajuan/pencairan berjalan; "
                "gunakan allow_settled bila tetap dibalik").replace(",", "."))
    return await _add_entry(db, driver_id=entry["driver_id"], amount=-money(entry.get("amount")), kind="reversal",
                            reason=reason, user=user, reverses=entry["id"],
                            trip_ref=entry.get("trip_id") or entry.get("trip_ref"), transfer_to=transfer_to,
                            booking_id=entry.get("booking_id"), booking_code=entry.get("booking_code"))


async def reverse_entry(db, entry_id: str, body, user) -> dict:
    """L-27: entri PEMBALIK fee (owner, alasan) — entri negatif berpasangan (`reverses`, unik), bukan hapus.
    Fee yang sudah dicairkan hanya bisa dibalik dengan `allow_settled` (saldo minus = utang sopir)."""
    from fastapi import HTTPException
    from services.audit import record
    from services.availability import named_lock
    entry = await db.driver_fee_entries.find_one({"id": entry_id}, {"_id": 0})
    if not entry:
        raise HTTPException(status_code=404, detail="Entri fee tidak ditemukan")
    async with named_lock(db, f"driver-fee:{entry['driver_id']}", "Saldo fee sedang diproses, coba lagi sebentar"):
        entry = await db.driver_fee_entries.find_one({"id": entry_id}, {"_id": 0})
        rev = await _reverse_locked(db, entry, body.reason.strip(), user,
                                    allow_settled=bool(getattr(body, "allow_settled", False)))
        await settle(db, entry["driver_id"])
    await record(db, actor=user, action="reverse", entity_type="driver_fee", entity_id=entry_id, after=rev,
                 summary=f"Balik fee {entry.get('driver_name') or ''} Rp {money(entry.get('amount')):,} "
                         f"({entry.get('booking_code') or '-'}): {body.reason.strip()[:80]}".replace(",", "."))
    return rev


async def transfer_completed_trip_fee(db, booking: dict, new_driver: dict, reason: str, user, *,
                                      allow_settled: bool = False) -> dict:
    """L-27 (R2-18): sopir booking SELESAI dikoreksi → fee trip dipindah: entri PEMBALIK untuk sopir lama +
    entri `transfer` (unik per entri asal) untuk sopir baru; trip & booking menunjuk sopir baru. Fee yang sudah
    dicairkan / trip yang sudah masuk payroll ditolak kecuali `allow_settled`. Kunci saldo kedua sopir (urut).
    Idempoten: diulang setelah crash melanjutkan langkah yang belum terjadi."""
    from contextlib import AsyncExitStack
    from fastapi import HTTPException
    from services.availability import named_lock
    trips = await db.trips.find({"booking_id": booking["id"], "status": "completed"}, {"_id": 0}).to_list(10)
    trip_ids = [t["id"] for t in trips]
    # Entri fee positif trip ini: asal (`trip_id`) + hasil pindah sebelumnya (`trip_ref`, kind transfer).
    entries = [e for e in await db.driver_fee_entries.find(
        {"$or": [{"trip_id": {"$in": trip_ids}}, {"trip_ref": {"$in": trip_ids}}], "kind": {"$ne": "reversal"}},
        {"_id": 0}).sort("created_at", 1).to_list(50) if money(e.get("amount")) > 0] if trip_ids else []
    old_ids = {booking.get("driver_id")} | {t.get("driver_id") for t in trips} | {e["driver_id"] for e in entries}
    old_ids.discard(None)
    old_ids.discard(new_driver["id"])
    if not allow_settled and any(t.get("payout_id") for t in trips):
        raise HTTPException(status_code=409, detail=(
            "Trip booking ini sudah masuk payroll yang disetujui — koreksi hanya dengan penyesuaian eksplisit (allow_settled)"))
    moved = []
    async with AsyncExitStack() as stack:
        for did in sorted(old_ids | {new_driver["id"]}):
            await stack.enter_async_context(named_lock(db, f"driver-fee:{did}", "Saldo fee sedang diproses, coba lagi sebentar"))
        for e in entries:
            if e["driver_id"] == new_driver["id"]:
                continue
            rev = await db.driver_fee_entries.find_one({"reverses": e["id"]}, {"_id": 0})
            if rev and (rev.get("transfer_to") != new_driver["id"]
                        or await db.driver_fee_entries.find_one({"transfer_of": e["id"]}, {"_id": 1})):
                continue  # sudah dibalik sebelumnya (koreksi lain/pembalik manual) atau sudah dipindah
            if not rev:
                rev = await _reverse_locked(db, e, f"Pindah ke {new_driver.get('name')}: {reason}", user,
                                            allow_settled=allow_settled, transfer_to=new_driver["id"])
            new = await _add_entry(db, driver_id=new_driver["id"], amount=money(e.get("amount")), kind="transfer",
                                   reason=f"Pindah dari {e.get('driver_name') or e['driver_id']}: {reason}", user=user,
                                   transfer_of=e["id"], trip_ref=e.get("trip_id") or e.get("trip_ref"),
                                   booking_id=e.get("booking_id"),
                                   booking_code=e.get("booking_code"))
            moved.append({"from_entry": e["id"], "reversal": rev["id"], "to_entry": new["id"], "amount": money(e.get("amount"))})
        for tid in trip_ids:
            await db.trips.update_one({"id": tid}, {"$set": {"driver_id": new_driver["id"], "driver_name": new_driver.get("name"),
                                                             "driver_corrected_at": now_iso()}})
        await db.bookings.update_one({"id": booking["id"], "status": "completed"},
                                     {"$set": {"driver_id": new_driver["id"], "driver_name": new_driver.get("name")},
                                      "$push": {"driver_corrections": {"from": sorted(old_ids), "to": new_driver["id"],
                                                                       "reason": reason[:300], "by": (user or {}).get("id"),
                                                                       "at": now_iso()}}})
        for did in old_ids | {new_driver["id"]}:
            await settle(db, did)
    if trip_ids:
        from services.finance import recompute_trip_profit
        for tid in trip_ids:
            await recompute_trip_profit(db, tid)
    return {"booking_id": booking["id"], "from_driver_ids": sorted(old_ids), "to_driver_id": new_driver["id"],
            "moved": moved}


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
