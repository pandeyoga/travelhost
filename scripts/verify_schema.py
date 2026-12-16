#!/usr/bin/env python3
"""
verify_schema.py — FIELD-LEVEL + FK REFERENTIAL INTEGRITY + ID-PREFIX GATE
==========================================================================
Menutup lubang yang TIDAK ditangkap verify_contract (cuma nama koleksi):
  S1  ID-PREFIX: tiap dokumen punya `id` berprefiks benar (usr_, veh_, bk_, ...).
  S2  FK INTEGRITY: referensi antar-koleksi menunjuk dokumen yang BENAR-BENAR ada
      (cegah "menggantung" → render 500 / data hantu).
  S3  TYPE SANITY: field numerik benar-benar numerik (amount, capacity, dst).
WAJIB jalan di DB clean-seed (sesudah seed). Skip rapi bila koleksi kosong (Phase 0 tanpa seed).
Usage: cd /app && python scripts/verify_schema.py
Exit 0 = valid/skip. !=0 = SCHEMA/FK VIOLATION.
"""
import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / "backend" / ".env")
except Exception:
    pass
G, Y, R, C, B, X = "\033[92m", "\033[93m", "\033[91m", "\033[96m", "\033[1m", "\033[0m"
MONGO_URL = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
DB_NAME = os.environ.get("DB_NAME", "app_db")
results = {"pass": 0, "warn": 0, "fail": 0}

# id-prefix kanonik (sinkron docs/03_DATA_MODEL.md). None = tak memakai pola id berprefiks.
PREFIX = {
    "users": "usr_", "vehicles": "veh_", "drivers": "drv_", "customers": "cus_",
    "leads": "led_", "conversations": "cnv_", "messages": "msg_", "bookings": "bk_",
    "trips": "trp_", "locations": "loc_", "payments": "pay_", "expenses": "exp_",
    "invoices": "inv_", "notification_tasks": "ntf_", "broadcasts": "brd_",
    "maintenance_records": "mnt_", "destinations": "dst_", "articles": "art_",
    "pickup_points": "pkp_",
    "cities": "cty_",
    "site_pages": "pge_",
    "testimonials": "tst_", "lead_activities": "lac_", "trip_shares": "shr_",
    "schedule_shares": "ssh_",
    "quotations": "quo_", "packages": "pkg_", "promos": "pro_",
    "events": "evt_", "automation_rules": "aur_", "automation_runs": "arn_",
    "segments": "seg_", "sequences": "seq_", "sequence_enrollments": "enr_",
    "campaigns": "cmp_", "campaign_recipients": "cre_",
    "workshops": "wsh_",
    "service_types": "svt_",
    "driver_payouts": "dpo_",
    # Pemesanan online publik: rute antar-jemput bandara + bukti transfer pelanggan.
    "transfer_routes": "trt_",
    "payment_proofs": "ppf_",
    # CMS-CW2: token pratinjau konten (CMS-05) + permintaan ulasan pelanggan (CMS-07).
    "content_previews": "cpv_",
    "review_requests": "rvq_",
    # CMS-CW3: riwayat versi (CMS-10), tempat sampah (CMS-11), pengalihan URL (CMS-12).
    "content_versions": "cvr_",
    "content_trash": "ctr_",
    "content_redirects": "crd_",
    # L-80: hasil pemantauan integritas terjadwal (services/integrity_monitor.py).
    "integrity_runs": "irn_",
}
# koleksi yang TIDAK pakai id berprefiks (punya kunci sendiri)
# `content_stats` dikunci pasangan (kind, slug) — bukan id berprefiks (lihat BUG-0128:
# mesin bersih-bersih WAJIB bisa menghapus dokumen tanpa field `id`).
# `schema_migrations` dikunci `_id` = nama migrasi (services/migrations.py, L-79).
NO_PREFIX = {"sessions", "settings", "user_onboarding", "audit_logs", "content_stats", "schema_migrations"}

# FK — SSOT: `backend/services/relations.py` (L-75 / R2-09). Dulu daftar FK di sini bertentangan
# dengan penjaga hapus di router: hapus sopir yang hanya punya booking SELESAI (sah, snapshot nama
# tersimpan) memerahkan gate, sementara INV-25 hanya memeriksa booking aktif. Kini kebijakan tiap
# relasi (restrict / restrict_active + snapshot) dibaca dari satu registri yang juga diuji terhadap
# penjaga hapus (`backend/tests/test_fix_infra.py`).
sys.path.insert(0, str(ROOT / "backend"))
from services.relations import check as check_relations  # noqa: E402

# field yang harus numerik bila ada
NUMERIC = {
    "vehicles": ["capacity", "odometer"],
    "bookings": ["base_price", "total_amount", "paid_amount"],
    "payments": ["amount"],
    "expenses": ["amount"],
    "trips": ["revenue", "profit", "distance_km"],
    "locations": ["lat", "lng"],
    "quotations": ["subtotal", "total"],
    "packages": ["days", "price_from"],
    "promos": ["discount_value"],
    "driver_payouts": ["gross", "total"],
    "subcharters": ["cost"],
    "partner_settlements": ["amount"],
}


def line(tag, color, msg, detail=""):
    print(f"  {color}[{tag}]{X} {msg}" + (f"  {color}{detail}{X}" if detail else ""))


async def run():
    print(f"\n{B}{'='*60}{X}\n  SCHEMA + FK INTEGRITY GATE  (DB: {DB_NAME})\n{B}{'='*60}{X}")
    try:
        from motor.motor_asyncio import AsyncIOMotorClient
    except ImportError:
        os.system("pip install motor -q")
        from motor.motor_asyncio import AsyncIOMotorClient
    db = AsyncIOMotorClient(MONGO_URL)[DB_NAME]

    counts = {}
    for col in list(PREFIX.keys()) + list(NO_PREFIX):
        counts[col] = await db[col].count_documents({})
    if sum(counts.values()) == 0:
        print(f"{Y}  DB kosong — belum di-seed. Skip schema gate (Phase 0).{X}\n")
        return 0

    # S1 — id-prefix
    print(f"\n{C}{B}S1 — ID-PREFIX{X}")
    for col, pfx in PREFIX.items():
        if counts.get(col, 0) == 0:
            continue
        docs = await db[col].find({}, {"_id": 0, "id": 1}).to_list(50000)
        bad = [d.get("id") for d in docs if not (isinstance(d.get("id"), str) and d.get("id", "").startswith(pfx))]
        if bad:
            results["fail"] += 1
            line("FAIL", R, f"{col}: {len(bad)} id tanpa prefiks '{pfx}'", str(bad[:3]))
        else:
            results["pass"] += 1
            line("PASS", G, f"{col}: semua id berprefiks '{pfx}' ({counts[col]} dok)")

    # S2 — FK integrity (kebijakan per relasi dari services/relations.py)
    print(f"\n{C}{B}S2 — FK REFERENTIAL INTEGRITY{X}")
    for row in await check_relations(db):
        rel = row["rel"]
        col, field, ref = rel.coll, rel.field, rel.target
        if not row["checked"]:
            continue
        if row["dangling"]:
            results["fail"] += 1
            line("FAIL", R, f"{col}.{field} → {ref}: {len(row['dangling'])} referensi MENGGANTUNG", str(row["dangling"][:3]))
        elif row["missing_required"]:
            results["fail"] += 1
            line("FAIL", R, f"{col}.{field} (→{ref}) wajib tapi kosong: {len(row['missing_required'])}",
                 str(row["missing_required"][:3]))
        else:
            results["pass"] += 1
            notes = []
            if row["exempt"]:
                notes.append(f"{row['exempt']} dikecualikan: {rel.note or rel.required_unless}")
            if row["history_ok"]:
                notes.append(f"{row['history_ok']} riwayat ber-snapshot (target terhapus, sah)")
            line("PASS", G, f"{col}.{field} → {ref} valid" + (f" [{'; '.join(notes)}]" if notes else ""))
        if row["history_no_snapshot"]:
            results["warn"] += 1
            line("WARN", Y, f"{col}.{field} → {ref}: {len(row['history_no_snapshot'])} riwayat tanpa snapshot "
                 f"'{rel.snapshot}'", str(row["history_no_snapshot"][:3]))

    # S3 — numeric sanity
    print(f"\n{C}{B}S3 — TYPE SANITY (numerik){X}")
    for col, fields in NUMERIC.items():
        if counts.get(col, 0) == 0:
            continue
        docs = await db[col].find({}, {"_id": 0}).to_list(50000)
        bad = []
        for d in docs:
            for fld in fields:
                if fld in d and d[fld] is not None and not isinstance(d[fld], (int, float)):
                    bad.append(f"{d.get('id')}.{fld}={d[fld]!r}")
        if bad:
            results["fail"] += 1
            line("FAIL", R, f"{col}: field numerik bertipe salah ({len(bad)})", str(bad[:3]))
        else:
            results["pass"] += 1
            line("PASS", G, f"{col}: tipe numerik OK")

    print(f"\n{B}{'='*60}{X}\n  {G}PASS {results['pass']}{X} | {Y}WARN {results['warn']}{X} | {R}FAIL {results['fail']}{X}\n{B}{'='*60}{X}")
    if results["fail"]:
        print(f"{R}{B}  SCHEMA/FK VIOLATION — perbaiki sebelum lanjut.{X}\n")
        return 1
    print(f"{G}{B}  Skema & FK valid.{X}\n")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
