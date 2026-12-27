"""services/revenue.py — SATU sumber angka pendapatan & biaya untuk semua layar keuangan.

Permintaan klien (2026-12-23): DP ditahan dulu, lalu seluruh nilai booking menjadi pendapatan saat booking LUNAS,
supaya DP November untuk perjalanan Desember tidak membuat laporan November/Desember selisih.

Tiga aturan (`BASES`):
  settled  pendapatan saat lunas (bawaan). DP = "DP ditahan" sampai lunas.
  cash     uang dihitung pada tanggal diterima (cocok dengan mutasi bank / Arus Kas).
  accrual  pendapatan saat perjalanan selesai (untuk konsultan; lihat ACCRUAL_NOTE di finance_automation).

Pendapatan `settled` DIHITUNG dari riwayat bertanggal, tidak disimpan sebagai salinan: baris `payments` (tidak
pernah diubah nominalnya), `adjustments[]`, `finance_log[]` (harga/jadwal berubah), `cancelled_at`, dan
`ar_written_off_at`. Karena setiap kejadian punya tanggal sendiri, kejadian bulan ini tidak mengubah bulan lalu.
Bulan yang sudah dilaporkan dijaga lewat kunci bulan (services.finance_controls.assert_open).

Tanggal dievaluasi per HARI kalender WIB: salah catat yang dibalik di hari yang sama tidak meninggalkan jejak.
"""
from core_utils import money, now_iso
from services.geo import business_date, parse_iso

BASES = ("settled", "cash", "accrual")
MONTH_RULES = ("departure", "paid_off")


def day(value) -> str:
    """'YYYY-MM-DD' WIB dari ISO/datetime; tanggal murni apa adanya; kosong bila tak terbaca."""
    s = str(value or "")
    if len(s) == 10:
        return s
    d = business_date(value) if value else None
    return d.isoformat() if d else ""


def finance_log_entry(booking: dict, updates: dict, at: str):
    """Entri `finance_log` bila perubahan ini menggeser total atau jadwal booking (None bila tidak). Tanpa entri ini
    harga/jadwal lama hilang dan pendapatan bulan yang sudah lewat ikut berubah."""
    old_t, new_t = money(booking.get("total_amount")), money(updates.get("total_amount", booking.get("total_amount")))
    old_s, new_s = booking.get("start_datetime"), updates.get("start_datetime", booking.get("start_datetime"))
    entry = {"at": at}
    if old_t != new_t:
        entry.update({"total_from": old_t, "total_to": new_t})
    if parse_iso(old_s) != parse_iso(new_s):
        entry.update({"start_from": old_s, "start_to": new_s})
    return entry if len(entry) > 1 else None


def with_finance_log(booking: dict, updates: dict) -> dict:
    """Operasi Mongo utk mengubah booking + mencatat harga/jadwal lamanya."""
    entry = finance_log_entry(booking, updates, now_iso())
    return {"$set": updates, **({"$push": {"finance_log": entry}} if entry else {})}


def payment_day(p: dict) -> str:
    """Hari uang ini menjadi pembayaran BOOKING. Titipan grup/kredit pelanggan: saat dipakai (`applied_on`), bukan
    saat uangnya dulu diterima (tanggal kas tetap `paid_at`)."""
    return day(p.get("applied_on") or p.get("paid_at"))


def departure_day(b: dict) -> str:
    """Hari berangkat yang berlaku untuk pengakuan: jadwal ulang diikuti selama perjalanan lama BELUM berangkat."""
    moves = sorted((x for x in b.get("finance_log") or [] if x.get("start_to")), key=lambda x: str(x.get("at")))
    if not moves:
        return day(b.get("start_datetime"))
    start = day(moves[0].get("start_from"))
    for m in moves:
        if start and start <= day(m.get("at")):
            break
        start = day(m.get("start_to"))
    return start


def settled_timeline(b: dict, pays: list, rule: str = "departure") -> list:
    """Pendapatan satu booking menurut aturan "saat lunas": [{date, amount, kind}] urut tanggal.

    Target yang diakui pada akhir tiap hari:
      batal            → uang yang ditahan (terbayar − refund yang diputuskan)
      piutang dihapus  → uang yang terlanjur diterima (sisanya tidak akan datang)
      lunas            → total booking
      belum lunas      → tetap seperti sebelumnya (biaya tambahan sesudah lunas), atau 0 bila pembayaran dibalik
    `rule="departure"`: tidak lebih awal dari hari berangkat; `paid_off`: persis hari lunas."""
    days = {}

    def at(d):
        return days.setdefault(d, {"paid": 0, "bill": 0, "close": None})
    for p in pays:
        d = payment_day(p)
        if d and p.get("apply_state") != "pending":
            at(d)["paid"] += money(p.get("amount"))
    changes = [(day(a.get("at")), money(a.get("amount"))) for a in b.get("adjustments") or []]
    changes += [(day(x.get("at")), money(x.get("total_to")) - money(x.get("total_from")))
                for x in b.get("finance_log") or [] if "total_to" in x]
    changes = [(d, n) for d, n in changes if d]
    for d, n in changes:
        at(d)["bill"] += n
    cancel = (day(b.get("cancelled_at")) or max(days, default="")) if b.get("status") == "cancelled" else ""
    written = day(b.get("ar_written_off_at"))
    if cancel:
        at(cancel)["close"] = "denda"
    elif written:
        at(written)["close"] = "hapus_buku"

    paid = done = 0
    bill = money(b.get("total_amount")) - sum(n for _, n in changes)
    closed, rows = None, []
    for d in sorted(days):
        ev = days[d]
        paid += ev["paid"]
        bill += ev["bill"]
        closed = closed or ev["close"]
        if closed:
            target = max(paid, 0)
        elif bill > 0 and paid >= bill:
            target = bill
        else:
            target = done if paid >= done else 0
        if target != done:
            kind = "koreksi" if target < done else closed or ("tambahan" if done else "lunas")
            rows.append({"date": d, "amount": target - done, "kind": kind})
            done = target
    return _not_before_departure(rows, departure_day(b), cancel) if rule == "departure" else rows


def _not_before_departure(rows: list, start: str, cancel: str) -> list:
    """Geser pengakuan ke hari berangkat bila lunas lebih dulu. Pengurangan (batal/pembalik) lebih dulu menghapus
    pengakuan yang tanggalnya masih di depan — uangnya belum pernah dilaporkan sebagai pendapatan."""
    floor = min(start, cancel) if start and cancel else start or cancel
    out = []
    for r in rows:
        if r["amount"] > 0:
            out.append({**r, "date": max(r["date"], floor)})
            continue
        left = -r["amount"]
        for o in reversed(out):
            if left and o["amount"] > 0 and o["date"] >= r["date"]:
                cut = min(left, o["amount"])
                o["amount"] -= cut
                left -= cut
                if cancel:
                    o["kind"] = "denda"
        if left:
            out.append({**r, "amount": -left})
    return sorted((o for o in out if o["amount"]), key=lambda o: o["date"])


# ---------------------------------------------------------------------------- pembukuan dari DB
class Books:
    """Data mentah sekali baca untuk satu permintaan laporan (dipakai bersama oleh KPI, tren, rincian, per unit)."""

    def __init__(self, bookings, pays, expenses, maintenance, trip_vehicle, trip_booking, *, basis, rule, costs_follow):
        self.bookings, self.pays, self.expenses, self.maintenance = bookings, pays, expenses, maintenance
        self.trip_vehicle, self.trip_booking = trip_vehicle, trip_booking
        self.basis, self.rule, self.costs_follow = basis, rule, costs_follow
        self._settled = None

    @property
    def settled(self) -> dict:
        if self._settled is None:
            self._settled = {bid: settled_timeline(b, self.pays.get(bid, []), self.rule)
                             for bid, b in self.bookings.items() if self.pays.get(bid)}
        return self._settled


_BOOKING_FIELDS = {"_id": 0, "id": 1, "code": 1, "customer_name": 1, "vehicle_id": 1, "vehicle_name": 1, "status": 1,
                   "total_amount": 1, "start_datetime": 1, "end_datetime": 1, "cancelled_at": 1, "cancellation_fee": 1,
                   "paid_amount": 1, "adjustments": 1, "finance_log": 1, "ar_written_off_at": 1,
                   "ar_written_off_amount": 1, "group_code": 1}


async def load(db, *, rule: str = None, costs_follow: bool = None) -> Books:
    from services.finance_automation import _MAINT_REALIZED, realized_date
    from services.finance_controls import get_controls
    ctl = await get_controls(db)
    bookings = {b["id"]: b async for b in db.bookings.find({}, _BOOKING_FIELDS)}
    pays = {}
    async for p in db.payments.find({"apply_state": {"$ne": "pending"}}, {
            "_id": 0, "id": 1, "booking_id": 1, "amount": 1, "type": 1, "cash_effect": 1, "paid_at": 1, "applied_on": 1,
            "refund_status": 1, "refund_paid_at": 1}):
        pays.setdefault(p.get("booking_id"), []).append(p)
    expenses = await db.expenses.find({}, {
        "_id": 0, "id": 1, "booking_id": 1, "booking_code": 1, "trip_id": 1, "vehicle_id": 1, "category": 1, "amount": 1,
        "note": 1, "expense_date": 1, "created_at": 1}).to_list(None)
    maintenance = [{**m, "date": day(realized_date(m))} async for m in db.maintenance_records.find(_MAINT_REALIZED, {
        "_id": 0, "id": 1, "vehicle_id": 1, "vehicle_name": 1, "title": 1, "cost": 1, "completed_at": 1, "created_at": 1,
        "scheduled_date": 1})]
    trip_vehicle, trip_booking = {}, {}
    async for t in db.trips.find({}, {"_id": 0, "id": 1, "vehicle_id": 1, "booking_id": 1}):
        trip_vehicle[t["id"]], trip_booking[t["id"]] = t.get("vehicle_id"), t.get("booking_id")
    return Books(bookings, pays, expenses, maintenance, trip_vehicle, trip_booking, basis=ctl["revenue_basis"],
                 rule=rule or ctl["revenue_month_rule"],
                 costs_follow=ctl["cost_follows_booking"] if costs_follow is None else costs_follow)


def _is_cash(p: dict) -> bool:
    """Definisi kas yang sama dengan services.finance.cash_payments_match."""
    return p.get("cash_effect") not in (False, "none") and not (p.get("type") == "refund" and p.get("refund_status") == "pending")


def _cash_day(p: dict) -> str:
    return day(p.get("refund_paid_at") if p.get("refund_status") == "paid" and p.get("refund_paid_at") else p.get("paid_at"))


def _within(d: str, lo, hi) -> bool:
    return bool(d) and (lo is None or d >= lo) and (hi is None or d <= hi)


def revenue_rows(bk: Books, basis: str, lo: str = None, hi: str = None) -> list:
    """Baris pendapatan [{booking_id, date, amount, kind}] pada rentang hari WIB [lo, hi] (dua-duanya termasuk)."""
    out = []
    if basis == "cash":
        for bid, pays in bk.pays.items():
            out += [{"booking_id": bid, "date": _cash_day(p), "amount": money(p.get("amount")), "kind": p.get("type") or "settlement"}
                    for p in pays if _is_cash(p)]
    elif basis == "accrual":
        for bid, b in bk.bookings.items():
            if b.get("status") == "completed":
                out.append({"booking_id": bid, "date": day(b.get("end_datetime")), "amount": money(b.get("total_amount")), "kind": "selesai"})
            elif b.get("status") == "cancelled":
                fee = money(b.get("cancellation_fee")) or max(money(b.get("paid_amount")), 0)
                out.append({"booking_id": bid, "date": day(b.get("cancelled_at")), "amount": fee, "kind": "denda"})
    else:
        for bid, rows in bk.settled.items():
            out += [{"booking_id": bid, **r} for r in rows]
    return [r for r in out if _within(r["date"], lo, hi)]


def _cost_release_day(bk: Books, bid: str) -> str:
    """Hari biaya booking boleh masuk laba-rugi "saat lunas": saat pendapatannya pertama kali diakui; booking batal
    tanpa uang tersisa / piutang dihapus tanpa DP → tanggal batal/penghapusan. Kosong = masih menunggu."""
    net = 0
    rows = bk.settled.get(bid) or []
    for i, r in enumerate(rows):
        net += r["amount"]
        if net > 0 and (i + 1 == len(rows) or rows[i + 1]["date"][:7] != r["date"][:7]):
            return next(x["date"] for x in rows if x["date"][:7] == r["date"][:7])
    b = bk.bookings[bid]
    return day(b.get("cancelled_at")) if b.get("status") == "cancelled" else day(b.get("ar_written_off_at"))


def cost_rows(bk: Books, basis: str, lo: str = None, hi: str = None, *, maintenance: bool = True) -> list:
    """Baris biaya [{id, date, amount, category, booking_id, vehicle_id, held}]. Aturan "saat lunas": biaya yang terkait
    booking tidak dihitung lebih awal dari pendapatannya (`held` = masih menunggu, tanpa rentang)."""
    out, release = [], {}
    follow = basis == "settled" and bk.costs_follow
    for e in bk.expenses:
        bid = e.get("booking_id") or bk.trip_booking.get(e.get("trip_id"))
        b = bk.bookings.get(bid) or {}
        d, held = day(e.get("expense_date") or e.get("created_at")), False
        if follow and b:
            if bid not in release:
                release[bid] = _cost_release_day(bk, bid)
            held = not release[bid]
            if release[bid][:7] > d[:7]:
                d = release[bid]
        out.append({"id": e["id"], "date": d, "amount": money(e.get("amount")), "category": e.get("category") or "other",
                    "booking_id": bid if b else None, "note": e.get("note") or "", "held": held,
                    "vehicle_id": e.get("vehicle_id") or bk.trip_vehicle.get(e.get("trip_id")) or b.get("vehicle_id")})
    if maintenance:
        out += [{"id": m["id"], "date": m["date"], "amount": money(m.get("cost")), "category": "perawatan", "booking_id": None,
                 "note": m.get("title") or "", "held": False, "vehicle_id": m.get("vehicle_id")} for m in bk.maintenance]
    if basis == "accrual":
        out += [{"id": bid, "date": day(b["ar_written_off_at"]), "amount": money(b.get("ar_written_off_amount")),
                 "category": "piutang_dihapus", "booking_id": bid, "note": "Piutang dihapuskan", "held": False,
                 "vehicle_id": b.get("vehicle_id")} for bid, b in bk.bookings.items() if b.get("ar_written_off_at")]
    return [r for r in out if not r["held"] and _within(r["date"], lo, hi)]


def month_bounds(period: str) -> tuple:
    return f"{period}-01", f"{period}-31"


def total(rows: list) -> int:
    return sum(r["amount"] for r in rows)


def by_month(rows: list) -> dict:
    out = {}
    for r in rows:
        out[r["date"][:7]] = out.get(r["date"][:7], 0) + r["amount"]
    return out


HELD_REASON = {"belum_lunas": "Belum lunas", "menunggu_berangkat": "Lunas, menunggu bulan berangkat",
               "lewat_belum_lunas": "Sudah berangkat, belum lunas"}


def held_rows(bk: Books, until: str) -> list:
    """DP ditahan per booking pada akhir hari `until`: sudah diterima, belum menjadi pendapatan."""
    out = []
    for bid, pays in bk.pays.items():
        b = bk.bookings.get(bid)
        if not b:
            continue
        paid = sum(money(p.get("amount")) for p in pays if _within(payment_day(p), None, until))
        left = paid - total([r for r in bk.settled.get(bid, []) if r["date"] <= until])
        if not left:
            continue
        due = next((r["date"] for r in bk.settled.get(bid, []) if r["date"] > until and r["amount"] > 0), "")
        start = departure_day(b)
        waiting = paid >= money(b.get("total_amount")) > 0 and start > until
        reason = "menunggu_berangkat" if waiting else "lewat_belum_lunas" if start and start <= until else "belum_lunas"
        out.append({"booking_id": bid, "code": b.get("code"), "customer_name": b.get("customer_name"),
                    "start_datetime": b.get("start_datetime"), "total_amount": money(b.get("total_amount")), "paid": paid,
                    "held": left, "reason": reason, "reason_label": HELD_REASON[reason], "recognized_on": due or None})
    return sorted(out, key=lambda r: -r["held"])


def bridge(bk: Books, period: str) -> dict:
    """Penghubung kas ↔ pendapatan satu bulan:
    DP ditahan awal + uang diterima + dari titipan + potongan PPh 23 + refund (−) − jadi pendapatan = DP ditahan akhir."""
    lo, hi = month_bounds(period)
    out = {"opening": 0, "received": 0, "from_credit": 0, "withheld_tax": 0, "refunds": 0, "recognized": 0, "closing": 0}
    for bid, pays in bk.pays.items():
        if bid not in bk.bookings:
            continue
        for p in pays:
            d, n = payment_day(p), money(p.get("amount"))
            if not d or d > hi:
                continue
            key = ("opening" if d < lo else "refunds" if p.get("type") == "refund" else "from_credit" if p.get("applied_on")
                   else "withheld_tax" if p.get("type") == "pph23" else "received")
            out[key] += n
        for r in bk.settled.get(bid, []):
            if r["date"] < lo:
                out["opening"] -= r["amount"]
            elif r["date"] <= hi:
                out["recognized"] += r["amount"]
    out["closing"] = sum(out[k] for k in ("opening", "received", "from_credit", "withheld_tax", "refunds")) - out["recognized"]
    return out


def held_costs(bk: Books, until: str) -> list:
    """Biaya booking yang sudah keluar s.d. `until` tetapi belum masuk laba-rugi "saat lunas"."""
    if not bk.costs_follow:
        return []
    raw = {r["id"]: r for r in cost_rows(bk, "cash", None, until, maintenance=False) if r["booking_id"]}
    done = {r["id"] for r in cost_rows(bk, "settled", None, until, maintenance=False)}
    return [r for i, r in raw.items() if i not in done]
