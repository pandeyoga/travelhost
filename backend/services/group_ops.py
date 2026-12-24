"""services/group_ops.py — operasi grup multi-dokumen yang punya RENCANA tersimpan (`group_ops`).

- H-10 batal sebagian unit dengan realokasi uang antar-unit (R5 §7.4 `plan_cancellation`):
  uang unit batal → tutup dendanya dulu (`retained = min(terbayar, denda)`) → sisanya DIPINDAH ke unit yang
  tersisa (DP dulu, lalu yang berangkat paling awal; pasangan baris `realokasi` −x/+x, `cash_effect=none`,
  Σ=0, INV-G4) → yang tak tertampung DIKEMBALIKAN (refund, `cash_effect=out`). Tanpa refund palsu & tanpa
  pembayaran palsu: kas grup tidak berubah oleh realokasi.
- H-14 jadwal ulang SUBSET unit, semua-atau-tidak, di bawah kunci armada (lama+baru, urut) lalu sopir (urut);
  harga ulang opsional; mode PAKET dibagi ulang berbobot tarif (`split_package`, INV-G16).
Rencana disimpan SEBELUM diterapkan; tiap langkah idempoten (CAS status, kunci baris `gp:{id}:{n}`), jadi
operasi yang terputus dilanjutkan oleh klik ulang (kunci idempoten sama) atau penyapu (`resume_op`).
"""
from contextlib import AsyncExitStack

from fastapi import HTTPException

from core_utils import money, new_id, now_iso
from services.audit import record
from services.availability import (assert_vehicle_bookable, driver_lock, find_conflicts, find_driver_conflicts,
                                   find_maintenance_conflicts, vehicle_lock)
from services.events import emit
from services import booking_groups as grp
from services.booking_groups import GroupError, rp
from services.revenue import with_finance_log

CANCELLABLE = ("hold", "confirmed")


def split_package(total: int, weights: list, order: list) -> list:
    """Harga paket dibagi BERBOBOT tarif (largest remainder, integer, tanpa float). Sisa rupiah → pecahan
    terbesar, seri → urutan `order` (berangkat paling awal). Bobot kosong semua → bagi rata. Σ = total."""
    n = len(weights)
    w = [max(int(x or 0), 0) for x in weights]
    tot_w = sum(w)
    if tot_w <= 0:
        w, tot_w = [1] * n, n
    shares = [total * wi // tot_w for wi in w]
    rest = total - sum(shares)
    rank = {idx: r for r, idx in enumerate(order)}
    for i in sorted(range(n), key=lambda i: (-(total * w[i] % tot_w), rank.get(i, i)))[:rest]:
        shares[i] += 1
    return shares


# ---------------------------------------------------------------- batal sebagian (H-10)

def plan_cancellation(children: list, cancel_ids: list, fees: dict, reallocate: bool = True) -> dict:
    """Fungsi murni: rencana denda → realokasi (DP dulu di unit tersisa) → refund."""
    want = set(cancel_ids)
    cancel = grp._order([c for c in children if c["id"] in want])
    rest = [c for c in children if c["id"] not in want]
    units = []
    for c in cancel:
        paid, fee = money(c.get("paid_amount")), money(fees.get(c["id"], 0))
        retained = min(paid, fee)
        units.append({"booking_id": c["id"], "code": c.get("code"), "vehicle_name": c.get("vehicle_name"),
                      "status": c.get("status"), "paid": paid, "fee": fee, "retained": retained,
                      "movable": paid - retained, "moved_out": 0, "refund": 0})
    pool = sum(u["movable"] for u in units) if reallocate else 0
    lines, _unplaced = grp.plan_allocation(pool, rest)
    srcs = [[u["booking_id"], u["movable"]] for u in units if u["movable"] > 0] if reallocate else []
    moves, si = [], 0
    for ln in lines:
        need = ln["amount"]
        while need > 0 and si < len(srcs):
            take = min(need, srcs[si][1])
            moves.append({"from": srcs[si][0], "to": ln["booking_id"], "to_code": ln.get("code"),
                          "amount": take, "covers": ln["type"]})
            srcs[si][1] -= take
            need -= take
            if srcs[si][1] == 0:
                si += 1
    for u in units:
        u["moved_out"] = sum(m["amount"] for m in moves if m["from"] == u["booking_id"])
        u["refund"] = u["movable"] - u["moved_out"]
    return {"units": units, "moves": moves, "reallocate": bool(reallocate),
            "fee_total": sum(u["fee"] for u in units), "retained_total": sum(u["retained"] for u in units),
            "realloc_total": sum(m["amount"] for m in moves), "refund_total": sum(u["refund"] for u in units)}


def _simulate_after(g: dict, children: list, plan: dict) -> dict:
    sim = {c["id"]: dict(c) for c in children}
    for u in plan["units"]:
        sim[u["booking_id"]].update({"status": "cancelled", "paid_amount": u["retained"]})
    for m in plan["moves"]:
        sim[m["to"]]["paid_amount"] = money(sim[m["to"]].get("paid_amount")) + m["amount"]
    return grp.derive_group(g, list(sim.values()))


async def _validate_cancel(db, g: dict, kids: list, body) -> tuple:
    from services.refs import PAYMENT_METHODS, must_be_choice
    ids = list(dict.fromkeys(body.booking_ids or []))
    if not ids:
        raise GroupError("Pilih minimal satu unit yang dibatalkan")
    by = {k["id"]: k for k in kids}
    for bid in ids:
        k = by.get(bid)
        if not k:
            raise GroupError(f"Unit {bid} bukan bagian dari grup {g.get('code')}")
        if k.get("status") not in CANCELLABLE:
            why = {"ongoing": "sedang berjalan — selesaikan trip dulu", "completed": "sudah selesai",
                   "cancelled": "sudah dibatalkan"}.get(k.get("status"), f"berstatus {k.get('status')}")
            raise GroupError(f"Unit {k.get('code')} {why}")
    on_road = await db.trips.find_one({"booking_id": {"$in": ids}, "status": {"$in": ["to_pickup", "on_trip"]}},
                                      {"_id": 0, "booking_id": 1})
    if on_road:
        raise GroupError(f"Unit {by[on_road['booking_id']].get('code')}: perjalanan sedang berlangsung — selesaikan trip dulu")
    fees = {}
    for f in body.fees or []:
        fd = f.model_dump() if hasattr(f, "model_dump") else dict(f)
        if fd.get("booking_id") not in ids:
            raise GroupError("Denda hanya untuk unit yang dibatalkan")
        fees[fd["booking_id"]] = money(fd.get("fee"))
    if await grp.pending_group_proof(db, g["id"]) or await db.payment_proofs.find_one(
            {"booking_id": {"$in": ids}, "status": "pending"}, {"_id": 1}):
        raise GroupError("Ada bukti transfer yang menunggu verifikasi — verifikasi atau tolak dulu sebelum membatalkan")
    method = must_be_choice(getattr(body, "refund_method", None), PAYMENT_METHODS,
                            field_label="Metode pengembalian", default="transfer")
    reallocate = getattr(body, "reallocate", True) is not False
    return ids, fees, reallocate, method


async def preview_cancel_units(db, gid: str, body) -> dict:
    g = await grp.group_or_404(db, gid)
    grp.require_finance_group(g)
    kids = await grp._children(db, gid)
    ids, fees, reallocate, method = await _validate_cancel(db, g, kids, body)
    plan = plan_cancellation(kids, ids, fees, reallocate)
    return {**plan, "refund_method": method, "before": grp.derive_group(g, kids),
            "after": _simulate_after(g, kids, plan)}


async def cancel_units(db, gid: str, body, user) -> dict:
    idem = (getattr(body, "idempotency_key", None) or "").strip() or None
    async with grp.group_op(db, gid, "cancel_units"):
        g = await grp.group_or_404(db, gid)
        grp.require_finance_group(g)
        prior = await _prior_op(db, gid, idem, "cancel_units")
        if prior:
            await _run(db, g, prior, user)
            return await grp.group_detail(db, gid)
        kids = await grp._children(db, gid)
        ids, fees, reallocate, method = await _validate_cancel(db, g, kids, body)
        plan = plan_cancellation(kids, ids, fees, reallocate)
        op = await _insert_op(db, g, "cancel_units", plan, idem, user, {
            "booking_ids": ids, "fees": fees, "reallocate": reallocate, "refund_method": method,
            "reason": (getattr(body, "reason", "") or "").strip()[:400],
            "realloc_gp_id": new_id("gpy") if plan["moves"] else None,
            "refund_gp_id": new_id("gpy") if plan["refund_total"] else None})
        await _run(db, g, op, user)
    return await grp.group_detail(db, gid)


async def _post_lines(db, g, op, gp_id, kind, amount, lines, method, cash_effect, ptype, user):
    """Satu `group_payments` (reallocation/refund) + barisnya; idempoten per id & kunci baris."""
    from pymongo.errors import DuplicateKeyError
    from services.payments_core import post_group_line
    ts = op["created_at"]
    try:
        await db.group_payments.insert_one({
            "id": gp_id, "group_id": g["id"], "group_code": g.get("code"), "kind": kind, "amount": amount,
            "method": method, "note": f"{'Realokasi' if kind == 'reallocation' else 'Refund'} batal unit {g.get('code')}",
            "state": "planned", "plan": lines, "op_id": op["id"], "idempotency_key": None,
            "recorded_by": op.get("actor"), "paid_at": ts, "business_date": grp.wib_date(ts),
            "recorded_at": ts, "created_at": ts, "event_at": ts})
    except DuplicateKeyError:
        pass
    for ln in lines:
        await post_group_line(db, booking_id=ln["booking_id"], amount=ln["amount"], ptype=ptype, method=method,
                              cash_effect=cash_effect, key=f"gp:{gp_id}:{ln['line_no']}", user=user,
                              note=f"{ln['note']} ({g.get('code')})",
                              extra={"group_id": g["id"], "group_payment_id": gp_id, "line_no": ln["line_no"],
                                     "group_op_id": op["id"], "paid_at": ts,
                                     # L-19/S-11 (sama dgn batal booking tunggal): refund batal unit = KEPUTUSAN;
                                     # kas keluar baru saat ditandai ditransfer + bukti di menu Refund
                                     # (POST /finance/refunds/{id}/pay, pentransfer ≠ pemutus). Dulu langsung
                                     # dianggap terkirim: tanpa bukti, tak tampil di antrean refund.
                                     **({"refund_status": "pending"} if kind == "refund" else {})})
    await db.group_payments.update_one({"id": gp_id, "state": "planned"},
                                       {"$set": {"state": "applied", "applied_at": now_iso()}})


async def _run_cancel(db, g: dict, op: dict, user) -> None:
    from services.booking_cancel import post_cancellation
    from services.group_docs import void_group_invoices
    from services.trips import release_booking_resources
    plan, prm, ts = op["plan"], op["params"], op["created_at"]
    reason = prm.get("reason") or f"Dibatalkan dari grup {g.get('code')}"
    actor = op.get("actor")
    for u in plan["units"]:  # 1) transisi status (CAS) — armada langsung bebas
        await db.bookings.update_one(
            {"id": u["booking_id"], "group_id": g["id"], "status": {"$in": list(CANCELLABLE)}},
            {"$set": {"status": "cancelled", "cancellation_reason": reason, "cancellation_fee": u["fee"],
                      "refund_amount": u["refund"], "reallocated_amount": u["moved_out"], "cancelled_at": ts,
                      "cancelled_by": actor, "paid_at_cancel": u["retained"], "refund_posted": True,
                      "group_op_id": op["id"]}})
    ids = [u["booking_id"] for u in plan["units"]]
    if await db.bookings.count_documents({"id": {"$in": ids}, "status": "cancelled", "group_op_id": op["id"]}) != len(ids):
        # Status unit berubah di sela rencana & penerapan (mis. trip keburu dimulai) → uang TIDAK dipindah.
        raise GroupError("Status unit berubah sebelum pembatalan diterapkan — operasi ditandai perlu ditinjau",
                         status_code=409)
    if plan["moves"]:  # 2) realokasi berpasangan (Σ=0, non-kas)
        lines = []
        for m in plan["moves"]:
            lines.append({"line_no": len(lines) + 1, "booking_id": m["from"], "amount": -m["amount"],
                          "note": f"Realokasi ke {m.get('to_code')}"})
            lines.append({"line_no": len(lines) + 1, "booking_id": m["to"], "amount": m["amount"],
                          "note": "Realokasi dari unit batal"})
        await _post_lines(db, g, op, prm["realloc_gp_id"], "reallocation", 0, lines, "internal", "none",
                          "realokasi", user)
    if plan["refund_total"]:  # 3) refund sisa yang tak tertampung (kas keluar)
        lines = [{"line_no": i + 1, "booking_id": u["booking_id"], "amount": -u["refund"], "note": "Refund batal unit"}
                 for i, u in enumerate([u for u in plan["units"] if u["refund"] > 0])]
        await _post_lines(db, g, op, prm["refund_gp_id"], "refund", -plan["refund_total"], lines,
                          prm.get("refund_method") or "transfer", "out", "refund", user)
    for u in plan["units"]:  # 4) pembukuan per unit: void tagihan unit, invoice denda jujur, lepas armada
        bk = await db.bookings.find_one({"id": u["booking_id"]}, {"_id": 0})
        if not bk or bk.get("cancel_posted_at"):
            continue
        await post_cancellation(db, bk, reason=reason, cfee=float(u["fee"]), refund=0.0, paid=float(u["retained"]),
                                ts=ts, user=user)
        await release_booking_resources(db, bk)
        await db.bookings.update_one({"id": bk["id"]}, {"$set": {"cancel_posted_at": now_iso()}})
    await grp.evaluate_dp_gate(db, g, user)  # 5) unit tersisa yang DP-nya kini cukup → dikonfirmasi serentak
    await void_group_invoices(db, g, f"Komposisi grup berubah (batal {len(plan['units'])} unit)", user=user)


async def _event_cancel(db, g: dict, op: dict) -> None:
    plan = op["plan"]
    kids = await grp._children(db, g["id"])
    first = next((k for k in kids if k["id"] == plan["units"][0]["booking_id"]), kids[0] if kids else {})
    codes = ", ".join(u["code"] or "" for u in plan["units"])
    await emit(db, "booking.cancelled", {
        "booking_id": first.get("id"), "group_id": g["id"], "code": g.get("code"),
        "customer_name": g.get("customer_name"), "phone": await grp._customer_phone(db, g),
        "destination": first.get("destination") or "tujuan Anda", "start_datetime": first.get("start_datetime"),
        "vehicle_name": f"{len(plan['units'])} unit ({codes})", "cancelled_units": codes,
        "cancellation_reason": op["params"].get("reason") or "", "cancellation_fee": float(plan["fee_total"]),
        "refund_amount": float(plan["refund_total"]), "reallocated_amount": float(plan["realloc_total"]),
    }, source="booking_groups", ref_type="booking_group", ref_id=g["id"],
        dedupe_key=f"booking.cancelled:groupop:{op['id']}")


# ---------------------------------------------------------------- jadwal ulang subset (H-14)

async def _plan_reschedule(db, g: dict, kids: list, body) -> dict:
    from services.pricing import dp_amount_for, get_dp_percent, get_pricing_rules
    from services.geo import parse_iso
    entries = body.units or []
    if not entries:
        raise GroupError("Pilih minimal satu unit yang dijadwal ulang")
    by = {k["id"]: k for k in kids}
    moved = {}
    for i, e in enumerate(entries):
        k = by.get(e.booking_id)
        if not k:
            raise GroupError(f"Unit {e.booking_id} bukan bagian dari grup {g.get('code')}")
        if e.booking_id in moved:
            raise GroupError(f"Unit {k.get('code')} disebut dua kali")
        if k.get("status") not in CANCELLABLE:
            raise GroupError(f"Unit {k.get('code')} berstatus {k.get('status')} — hanya unit hold/terkonfirmasi "
                             "yang bisa dijadwal ulang")
        s_iso = grp.aware_iso(e.start_datetime, f"{k.get('code')} mulai")
        e_iso = grp.aware_iso(e.end_datetime, f"{k.get('code')} selesai")
        if parse_iso(e_iso) <= parse_iso(s_iso):
            raise GroupError(f"{k.get('code')}: tanggal selesai harus setelah mulai")
        vid = (e.vehicle_id or "").strip() or k.get("vehicle_id")
        vehicle = await db.vehicles.find_one({"id": vid}, {"_id": 0})
        if not vehicle:
            raise GroupError(f"{k.get('code')}: armada tidak ditemukan")
        if vid != k.get("vehicle_id"):
            assert_vehicle_bookable(vehicle)
        moved[e.booking_id] = {"start": s_iso, "end": e_iso, "vehicle": vehicle}
    active = [k for k in kids if k.get("status") != "cancelled"]
    sched = {k["id"]: (moved[k["id"]]["start"] if k["id"] in moved else k.get("start_datetime"),
                       moved[k["id"]]["end"] if k["id"] in moved else k.get("end_datetime"),
                       moved[k["id"]]["vehicle"]["id"] if k["id"] in moved else k.get("vehicle_id"),
                       k.get("driver_id")) for k in active}
    for i, a in enumerate(active):  # bentrok ANTAR-unit dengan jadwal baru (INV-G13)
        for b in active[i + 1:]:
            sa, sb = sched[a["id"]], sched[b["id"]]
            if not grp._overlap(parse_iso(sa[0]), parse_iso(sa[1]), parse_iso(sb[0]), parse_iso(sb[1])):
                continue
            if sa[2] == sb[2]:
                raise GroupError(f"{a.get('code')} & {b.get('code')} memakai armada sama dengan waktu tumpang tindih")
            if sa[3] and sa[3] == sb[3]:
                raise GroupError(f"{a.get('code')} & {b.get('code')} memakai sopir sama dengan waktu tumpang tindih")
    reprice = bool(getattr(body, "reprice", False))
    rounding = (await get_pricing_rules(db)).get("rounding")
    pct = g.get("dp_percent") if g.get("dp_percent") is not None else await get_dp_percent(db)
    updates = {}
    if reprice and g.get("pricing_mode") == "package":
        weights = []
        for k in active:
            if k["id"] in moved:
                m = moved[k["id"]]
                weights.append(await grp._auto_base(db, m["vehicle"], m["start"], m["end"]))
            else:
                weights.append(money(k.get("package_weight")) or money(k.get("base_price")))
        pkg = sum(money(k.get("package_share") or k.get("base_price")) for k in active)
        order = sorted(range(len(active)), key=lambda i: (sched[active[i]["id"]][0], int(active[i].get("group_index") or 0)))
        for k, share, wt in zip(active, split_package(pkg, weights, order), weights):
            addons = money(k.get("total_amount")) - money(k.get("base_price"))
            updates[k["id"]] = {"base_price": share, "package_share": share, "package_weight": wt,
                                "total_amount": share + addons}
    elif reprice:
        for bid, m in moved.items():
            k = by[bid]
            base = await grp._auto_base(db, m["vehicle"], m["start"], m["end"])
            if base <= 0:
                raise GroupError(f"{k.get('code')}: tarif otomatis tidak tersedia — jadwal ulang tanpa harga ulang")
            addons = money(k.get("total_amount")) - money(k.get("base_price"))
            updates[bid] = {"base_price": base, "total_amount": base + addons}
    rows = []
    for k in active:
        new = dict(updates.get(k["id"]) or {})
        if k["id"] in moved:
            m = moved[k["id"]]
            new.update({"start_datetime": m["start"], "end_datetime": m["end"], "vehicle_id": m["vehicle"]["id"],
                        "vehicle_name": m["vehicle"].get("name")})
        if not new:
            continue
        total = money(new.get("total_amount", k.get("total_amount")))
        if total < money(k.get("paid_amount")):
            raise GroupError(f"{k.get('code')}: harga baru {rp(total)} di bawah yang sudah dibayar "
                             f"{rp(k.get('paid_amount'))} — jadwal ulang tanpa harga ulang atau batalkan unit")
        if "total_amount" in new and k.get("status") == "hold":
            new["dp_amount"] = dp_amount_for(total, pct, rounding)
        rows.append({"booking_id": k["id"], "code": k.get("code"), "moved": k["id"] in moved,
                     "old": {"start_datetime": k.get("start_datetime"), "end_datetime": k.get("end_datetime"),
                             "vehicle_id": k.get("vehicle_id"), "total_amount": money(k.get("total_amount"))},
                     "new": new})
    return {"units": rows, "reprice": reprice}


async def preview_reschedule(db, gid: str, body) -> dict:
    g = await grp.group_or_404(db, gid)
    grp.require_finance_group(g)
    kids = await grp._children(db, gid)
    plan = await _plan_reschedule(db, g, kids, body)
    sim = {k["id"]: dict(k) for k in kids}
    for r in plan["units"]:
        sim[r["booking_id"]].update(r["new"])
    return {**plan, "before": grp.derive_group(g, kids), "after": grp.derive_group(g, list(sim.values()))}


async def reschedule_units(db, gid: str, body, user) -> dict:
    idem = (getattr(body, "idempotency_key", None) or "").strip() or None
    async with grp.group_op(db, gid, "reschedule"):
        g = await grp.group_or_404(db, gid)
        grp.require_finance_group(g)
        prior = await _prior_op(db, gid, idem, "reschedule")
        if prior:
            await _run(db, g, prior, user)
            return await grp.group_detail(db, gid)
        kids = await grp._children(db, gid)
        plan = await _plan_reschedule(db, g, kids, body)
        op = await _insert_op(db, g, "reschedule", plan, idem, user,
                              {"reason": (getattr(body, "reason", "") or "").strip()[:400]})
        await _run(db, g, op, user)
    return await grp.group_detail(db, gid)


async def _run_reschedule(db, g: dict, op: dict, user) -> None:
    from services.group_docs import void_group_invoices
    from services.trips import recompute_trip_fee, sync_trip_revenue
    rows = op["plan"]["units"]
    moved = [r for r in rows if r["moved"]]
    vids = {r["old"]["vehicle_id"] for r in moved} | {r["new"]["vehicle_id"] for r in moved}
    kids = {k["id"]: k for k in await grp._children(db, g["id"])}
    dids = {kids[r["booking_id"]].get("driver_id") for r in moved if kids.get(r["booking_id"], {}).get("driver_id")}
    async with AsyncExitStack() as locks:  # armada (lama+baru, urut) lalu sopir (urut) — INV-G13/H-19
        for vid in sorted(v for v in vids if v):
            await locks.enter_async_context(vehicle_lock(db, vid))
        for did in sorted(dids):
            await locks.enter_async_context(driver_lock(db, did))
        for r in moved:  # cek otoritatif DI DALAM kunci; unit grup sendiri sudah dicek antar-unit di rencana
            n, bk = r["new"], kids.get(r["booking_id"]) or {}
            if bk.get("start_datetime") == n["start_datetime"] and bk.get("end_datetime") == n["end_datetime"] \
                    and bk.get("vehicle_id") == n["vehicle_id"]:
                continue  # sudah diterapkan (lanjutan setelah crash)
            conf = [c for c in await find_conflicts(db, n["vehicle_id"], n["start_datetime"], n["end_datetime"],
                                                    exclude_id=r["booking_id"]) if c.get("group_id") != g["id"]]
            if conf:
                raise GroupError(f"{r['code']}: armada bentrok {conf[0].get('code')}")
            maint = await find_maintenance_conflicts(db, n["vehicle_id"], n["start_datetime"], n["end_datetime"])
            if maint:
                raise GroupError(f"{r['code']}: armada dalam masa perawatan")
            if bk.get("driver_id"):
                dconf = [c for c in await find_driver_conflicts(db, bk["driver_id"], n["start_datetime"],
                                                                 n["end_datetime"], exclude_booking_id=r["booking_id"])
                         if c.get("group_id") != g["id"]]
                if dconf:
                    raise GroupError(f"{r['code']}: sopir bentrok {dconf[0].get('code')}")
        for r in rows:
            n = dict(r["new"])
            if "total_amount" in n:
                paid = money((kids.get(r["booking_id"]) or {}).get("paid_amount"))
                from services.finance import derive_payment_status
                n["payment_status"] = derive_payment_status(paid, money(n["total_amount"]))
            if r["moved"]:
                n["rescheduled_at"] = now_iso()
            await db.bookings.update_one({"id": r["booking_id"], "status": {"$nin": ["cancelled", "completed"]}},
                                         with_finance_log(kids.get(r["booking_id"]) or {}, {**n, "group_op_id": op["id"]}))
    for r in rows:
        if r["moved"]:
            await db.trips.update_many({"booking_id": r["booking_id"], "status": {"$in": ["standby", "to_pickup"]}},
                                       {"$set": {"vehicle_id": r["new"]["vehicle_id"]}})
            await recompute_trip_fee(db, r["booking_id"], r["new"]["start_datetime"], r["new"]["end_datetime"])
        fresh = await db.bookings.find_one({"id": r["booking_id"]}, {"_id": 0})
        if fresh:
            await sync_trip_revenue(db, fresh)
    if any("total_amount" in r["new"] for r in rows):
        await void_group_invoices(db, g, "Harga grup berubah (jadwal ulang)", user=user)
        await grp.evaluate_dp_gate(db, g, user)


async def _event_reschedule(db, g: dict, op: dict) -> None:
    moved = [r for r in op["plan"]["units"] if r["moved"]]
    if not moved:
        return
    old_s = min(r["old"]["start_datetime"] for r in moved)
    new_s = min(r["new"]["start_datetime"] for r in moved)
    kids = await grp._children(db, g["id"])
    lead = next((k for k in kids if k["id"] == moved[0]["booking_id"]), {})
    await emit(db, "booking.rescheduled", {
        "booking_id": lead.get("id"), "group_id": g["id"], "code": g.get("code"),
        "customer_name": g.get("customer_name"), "phone": await grp._customer_phone(db, g),
        "destination": lead.get("destination") or "tujuan Anda",
        "vehicle_name": f"{len(moved)} unit ({', '.join(r['code'] for r in moved)})",
        "old_start": old_s, "new_start": new_s, "old_end": max(r["old"]["end_datetime"] for r in moved),
        "new_end": max(r["new"]["end_datetime"] for r in moved), "reason": op["params"].get("reason") or "",
    }, source="booking_groups", ref_type="booking_group", ref_id=g["id"],
        dedupe_key=f"booking.rescheduled:groupop:{op['id']}")


# ---------------------------------------------------------------- mesin rencana tersimpan

async def _prior_op(db, gid: str, idem, kind: str):
    if not idem:
        return None
    prior = await db.group_ops.find_one({"idempotency_key": idem}, {"_id": 0})
    if prior and (prior.get("group_id") != gid or prior.get("kind") != kind):
        raise GroupError("Kunci idempoten sudah dipakai untuk operasi lain", status_code=409)
    return prior


async def _insert_op(db, g: dict, kind: str, plan: dict, idem, user, params: dict) -> dict:
    from pymongo.errors import DuplicateKeyError
    op = {"id": new_id("gop"), "group_id": g["id"], "group_code": g.get("code"), "kind": kind, "state": "planned",
          "plan": plan, "params": params, "idempotency_key": idem, "actor": (user or {}).get("id"),
          "actor_name": (user or {}).get("name"), "created_at": now_iso(), "finished_at": None, "event_at": None}
    try:
        await db.group_ops.insert_one(dict(op))
    except DuplicateKeyError:
        raise GroupError("Operasi dengan kunci ini sedang diproses — muat ulang", status_code=409) from None
    return op


async def _run(db, g: dict, op: dict, user) -> None:
    """Terapkan rencana (idempoten). Gagal validasi di dalam kunci (mis. armada keburu dipakai) → op `failed`
    pada percobaan pertama, `needs_review` bila sudah sebagian diterapkan."""
    if op.get("state") == "applied":
        await _deliver_event(db, g, op)
        return
    if op.get("state") in ("failed", "needs_review"):
        raise GroupError(f"Operasi ini berstatus {op['state']}: {op.get('error') or '-'}", status_code=409)
    first = op.get("state") == "planned"
    await db.group_ops.update_one({"id": op["id"], "state": "planned"},
                                  {"$set": {"state": "applying", "started_at": now_iso()}})
    try:
        if op["kind"] == "cancel_units":
            await _run_cancel(db, g, op, user)
        else:
            await _run_reschedule(db, g, op, user)
    except HTTPException as exc:
        state = "failed" if first and op["kind"] == "reschedule" else "needs_review"
        await db.group_ops.update_one({"id": op["id"]}, {"$set": {"state": state, "error": str(exc.detail)[:300]}})
        raise
    await db.group_ops.update_one({"id": op["id"], "state": "applying"},
                                  {"$set": {"state": "applied", "finished_at": now_iso()}})
    label = "Batal unit" if op["kind"] == "cancel_units" else "Jadwal ulang"
    p = op["plan"]
    await record(db, actor=user or {}, action="cancel" if op["kind"] == "cancel_units" else "reschedule",
                 entity_type="booking_group", entity_id=g["id"],
                 summary=(f"{label} grup {g.get('code')}: " + ", ".join(u.get("code") or "" for u in p["units"])
                          + (f" — denda {rp(p['fee_total'])}, realokasi {rp(p['realloc_total'])}, refund {rp(p['refund_total'])}"
                             if op["kind"] == "cancel_units" else (" (harga ulang)" if p.get("reprice") else ""))))
    await _deliver_event(db, g, {**op, "state": "applied"})


async def _deliver_event(db, g: dict, op: dict) -> None:
    if op.get("event_at"):
        return
    if op["kind"] == "cancel_units":
        await _event_cancel(db, g, op)
    else:
        await _event_reschedule(db, g, op)
    await db.group_ops.update_one({"id": op["id"], "event_at": None}, {"$set": {"event_at": now_iso()}})


async def resume_op(db, op: dict) -> None:
    """Penyapu: operasi yang terputus (lease habis) dilanjutkan dari rencana tersimpan."""
    async with grp.group_op(db, op["group_id"], f"resume-{op['kind']}", wait=0):
        cur = await db.group_ops.find_one({"id": op["id"]}, {"_id": 0})
        g = await db.booking_groups.find_one({"id": op["group_id"]}, {"_id": 0})
        if cur and g and cur.get("state") in ("planned", "applying"):
            await _run(db, g, cur, {"id": "system", "name": "Penyapu grup"})
