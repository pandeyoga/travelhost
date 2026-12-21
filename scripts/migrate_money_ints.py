#!/usr/bin/env python3
"""migrate_money_ints.py — L-70 (audit 2026-12-16): normalisasi nilai uang `float` → rupiah INTEGER.

DRY-RUN SECARA BAWAAN: hanya MENGHITUNG & MENAMPILKAN nilai float yang akan dibulatkan (per koleksi.field:
jumlah float, berapa yang benar-benar berubah nilainya, total selisih, contoh dokumen). Tidak menulis apa pun
kecuali diberi `--apply` secara eksplisit.

Bedanya dengan `migrate_money_to_int.py` (RC-11, dipakai seed_reset.sh):
  - dry-run dulu (laporan dampak) — `--apply` wajib eksplisit;
  - pembulatan SETENGAH KE ATAS (`core_utils.round_half_up`, sama dgn `Math.round` FE; dulu `round()` Python
    = half-to-even → 2,5 jadi 2);
  - cakupan field lebih luas (invoice, alokasi, pelunasan mitra, fee sopir, pencairan, titipan grup, kredit
    pelanggan, akrual biaya);
  - tulis ber-CAS (nilai lama harus masih sama) → aman dijalankan saat aplikasi hidup; membaca lewat kursor
    (tanpa memuat seluruh koleksi).

Pemakaian:
  python scripts/migrate_money_ints.py                       # dry-run (MONGO_URL/DB_NAME dari env / backend/.env)
  python scripts/migrate_money_ints.py --mongo-url mongodb://… --db nama_db --examples 5
  python scripts/migrate_money_ints.py --apply               # benar-benar menulis (setelah membaca laporan dry-run)
Kode keluar: 0 (dry-run selalu 0; --apply 0 bila semua tulis sukses, 2 bila ada CAS yang kalah → jalankan ulang).
"""
import argparse
import os
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Field uang TOP-LEVEL per koleksi.
TOP_FIELDS = {
    "bookings": ["total_amount", "paid_amount", "base_price", "dp_amount", "cancellation_fee", "refund_amount",
                 "reallocated_amount", "paid_at_cancel", "ar_written_off_amount", "package_share"],
    "payments": ["amount", "received_amount", "credit_amount"],
    "invoices": ["amount", "subtotal", "paid_before", "dp_amount", "outstanding_after", "allocated_amount"],
    "invoice_allocations": ["amount", "balance_after"],
    "expenses": ["amount", "paid_amount"],
    "expense_archive": ["amount", "paid_amount"],
    "maintenance_records": ["cost"],
    "trips": ["revenue", "profit", "driver_fee_rate", "driver_fee_total"],
    "driver_payouts": ["total", "gross", "bonus_total", "deduction_total", "base_salary", "commission_trip",
                       "commission_pct", "allowance_km", "total_revenue", "fee_total"],
    "driver_fee_entries": ["amount", "rate", "settled_amount"],
    "driver_withdrawals": ["amount"],
    "partner_settlements": ["amount"],
    "subcharters": ["cost", "amount"],
    "group_payments": ["amount", "unapplied_amount", "titipan_refunded", "titipan_reversed"],
    "customer_credits": ["amount", "remaining", "refunded"],
    "quotations": ["subtotal", "total", "dp_amount"],
    "leads": ["value", "quotation_amount"],
    "packages": ["price_from"],
}
# Field uang di dalam ARRAY (list of dict): {koleksi: {array_field: [kunci_nominal]}}
ARRAY_FIELDS = {
    "bookings": {"add_ons": ["amount", "price"], "adjustments": ["amount"], "price_breakdown": ["amount"]},
    "driver_payouts": {"bonuses": ["amount"], "deductions": ["amount"]},
    "quotations": {"items": ["amount", "price"]},
    "invoices": {"items": ["amount", "price", "total"]},
    "group_payments": {"plan": ["amount"]},
}


def half_up(v: float) -> int:
    return int(Decimal(repr(float(v))).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def is_float(v) -> bool:
    return isinstance(v, float) and not isinstance(v, bool) and v == v and v not in (float("inf"), float("-inf"))


class Stat:
    def __init__(self):
        self.floats = 0        # nilai bertipe float (termasuk 150000.0)
        self.changed = 0       # float yang NILAINYA berubah setelah dibulatkan (punya pecahan)
        self.delta = Decimal(0)
        self.examples = []


def scan(db, coll: str, apply: bool, n_examples: int) -> tuple:
    tops = TOP_FIELDS.get(coll, [])
    arrs = ARRAY_FIELDS.get(coll, {})
    proj = {f: 1 for f in tops}
    proj.update({a: 1 for a in arrs})
    proj["id"] = 1
    stats, writes, lost = {}, 0, 0
    for d in db[coll].find({}, proj):
        setter, cas = {}, {"_id": d["_id"]}
        for f in tops:
            v = d.get(f)
            if is_float(v):
                st = stats.setdefault(f, Stat())
                new = half_up(v)
                st.floats += 1
                if new != v:
                    st.changed += 1
                    st.delta += abs(Decimal(repr(v)) - new)
                    if len(st.examples) < n_examples:
                        st.examples.append(f"{d.get('id') or d['_id']}: {v!r} → {new}")
                setter[f], cas[f] = new, v
        for a, keys in arrs.items():
            arr = d.get(a)
            if not isinstance(arr, list):
                continue
            touched, new_arr = False, []
            for item in arr:
                if not isinstance(item, dict):
                    new_arr.append(item)
                    continue
                it = dict(item)
                for k in keys:
                    v = it.get(k)
                    if is_float(v):
                        st = stats.setdefault(f"{a}[].{k}", Stat())
                        new = half_up(v)
                        st.floats += 1
                        if new != v:
                            st.changed += 1
                            st.delta += abs(Decimal(repr(v)) - new)
                            if len(st.examples) < n_examples:
                                st.examples.append(f"{d.get('id') or d['_id']}: {a}[].{k} {v!r} → {new}")
                        it[k] = new
                        touched = True
                new_arr.append(it)
            if touched:
                setter[a], cas[a] = new_arr, arr
        if setter and apply:
            res = db[coll].update_one(cas, {"$set": setter})
            if res.modified_count:
                writes += 1
            else:
                lost += 1  # nilai berubah di sela baca & tulis (aplikasi hidup) → jalankan ulang
    return stats, writes, lost


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="L-70: normalisasi uang float → rupiah integer (dry-run bawaan)")
    ap.add_argument("--mongo-url", default=None)
    ap.add_argument("--db", default=None)
    ap.add_argument("--apply", action="store_true", help="BENAR-BENAR menulis (tanpa ini hanya laporan)")
    ap.add_argument("--examples", type=int, default=3, help="contoh dokumen per field (default 3)")
    ap.add_argument("--only", nargs="*", default=None, help="batasi ke koleksi tertentu")
    args = ap.parse_args(argv)
    try:
        from dotenv import dotenv_values
        env = {**dotenv_values(ROOT / "backend" / ".env"), **os.environ}
    except Exception:  # noqa: BLE001
        env = dict(os.environ)
    url = args.mongo_url or env.get("MONGO_URL") or "mongodb://localhost:27017"
    name = args.db or env.get("DB_NAME") or "test_database"
    from pymongo import MongoClient
    db = MongoClient(url)[name]
    mode = "APPLY (menulis)" if args.apply else "DRY-RUN (tidak menulis)"
    print(f"== migrate_money_ints — {mode} — db={name}")
    total_floats = total_changed = total_writes = total_lost = 0
    total_delta = Decimal(0)
    for coll in sorted(TOP_FIELDS.keys() | ARRAY_FIELDS.keys()):
        if args.only and coll not in args.only:
            continue
        stats, writes, lost = scan(db, coll, args.apply, args.examples)
        total_writes += writes
        total_lost += lost
        if not stats:
            continue
        for field, st in sorted(stats.items()):
            total_floats += st.floats
            total_changed += st.changed
            total_delta += st.delta
            print(f"  {coll}.{field}: {st.floats} float, {st.changed} berubah nilai, Σ|selisih| = {st.delta}")
            for ex in st.examples:
                print(f"      contoh {ex}")
    print(f"== total: {total_floats} nilai float, {total_changed} berubah nilai saat dibulatkan, "
          f"Σ|selisih| = {total_delta}")
    if args.apply:
        print(f"== ditulis: {total_writes} dokumen; CAS kalah: {total_lost}")
        return 2 if total_lost else 0
    print("== DRY-RUN: tidak ada yang ditulis. Jalankan dengan --apply setelah laporan ini ditinjau.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
