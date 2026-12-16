"""kueri-dampak.py — ukur BESARNYA kerusakan nyata di produksi RahazaTrans (audit data 2026-12-16).

BACA-SAJA: hanya count / sum / distribusi (find dengan proyeksi id/angka, aggregate, count_documents).
Tidak ada insert/update/delete/drop. Tidak mengambil nama, telepon, email, atau isi pesan. Contoh
maksimal 5 id internal per temuan.

Jalankan (di VPS, di luar jam sibuk):
    cd /opt/travel/deploy && docker compose exec -T backend python - < kueri-dampak.py > hasil-kueri.json
Variabel: MONGO_URL & DB_NAME diambil dari env container backend.
Keluaran: JSON {id_temuan: {jumlah, nominal_rupiah?, catatan, contoh_id?}} — kirim berkas itu kembali.
"""
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from pymongo import MongoClient, ReadPreference

URL = os.environ.get("MONGO_URL", "mongodb://127.0.0.1:27017")
DBN = os.environ.get("DB_NAME", "travel")
db = MongoClient(URL, serverSelectionTimeoutMS=8000).get_database(
    DBN, read_preference=ReadPreference.SECONDARY_PREFERRED)
MAXMS = 60_000
OUT = {"_meta": {"db": DBN, "dijalankan_utc": datetime.now(timezone.utc).isoformat(), "versi": "2026-12-16b"}}
WIB = timezone(timedelta(hours=7))


def money(v):
    try:
        return int(round(float(v or 0)))
    except (TypeError, ValueError):
        return 0


def parse(s):
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def put(fid, jumlah, catatan, nominal=None, contoh=None, biaya="indeks"):
    row = {"jumlah": int(jumlah), "catatan": catatan, "biaya": biaya}
    if nominal is not None:
        row["nominal_rupiah"] = int(nominal)
    if contoh:
        row["contoh_id"] = list(contoh)[:5]
    OUT[fid] = row


def run(fid, fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 — satu kueri gagal tidak menghentikan yang lain
        OUT[fid] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}


# Peta kecil yang dipakai banyak kueri (hanya id + angka + status; scan penuh bookings sekali).
BK = {b["id"]: b for b in db.bookings.find({}, {"_id": 0, "id": 1, "status": 1, "paid_amount": 1, "total_amount": 1,
                                                 "group_id": 1, "public_token": 1, "source": 1,
                                                 "start_datetime": 1, "end_datetime": 1, "created_at": 1}
                                           ).max_time_ms(MAXMS)}
PAY_SUM = defaultdict(int)
for p in db.payments.find({}, {"_id": 0, "booking_id": 1, "amount": 1}).max_time_ms(MAXMS):
    PAY_SUM[p.get("booking_id")] += money(p.get("amount"))


def q_cancelled_with_money():
    ids = [b for b, d in BK.items() if d.get("status") == "cancelled" and money(d.get("paid_amount")) > 0]
    fee_bk = set(db.invoices.distinct("booking_id", {"type": "cancellation_fee", "booking_id": {"$in": ids}}))
    ref_bk = set(db.payments.distinct("booking_id", {"type": "refund", "booking_id": {"$in": ids}}))
    bare = [i for i in ids if i not in fee_bk and i not in ref_bk]
    put("E-05/R4-02 batal-dengan-uang-tanpa-refund-atau-denda", len(bare),
        "Booking cancelled dgn paid_amount>0 tanpa invoice denda & tanpa payment refund (uang tak tercatat nasibnya)",
        sum(money(BK[i].get("paid_amount")) for i in bare), bare, "scan bookings")
    put("E-05 batal-dengan-uang-total", len(ids), "Semua booking cancelled dgn paid_amount>0 (termasuk yang tercatat benar)",
        sum(money(BK[i].get("paid_amount")) for i in ids), ids)


def q_open_invoices_cancelled():
    dead = [b for b, d in BK.items() if d.get("status") == "cancelled"]
    rows = list(db.invoices.find({"booking_id": {"$in": dead}, "status": {"$in": ["draft", "sent", "partial", "unpaid"]},
                                  "type": {"$ne": "cancellation_fee"}}, {"_id": 0, "id": 1, "amount": 1}).max_time_ms(MAXMS))
    put("R2-01/E-09 invoice-terbuka-booking-batal", len(rows),
        "Invoice non-denda masih terbuka (bisa ditagih/diingatkan WA) padahal booking batal",
        sum(money(r.get("amount")) for r in rows), [r["id"] for r in rows])


def q_paid_vs_ledger():
    diff = [(b, money(d.get("paid_amount")) - PAY_SUM.get(b, 0)) for b, d in BK.items()
            if money(d.get("paid_amount")) != PAY_SUM.get(b, 0)]
    put("I-03/R4-03 paid_amount≠Σpayments", len(diff), "Booking yang paid_amount-nya tidak sama dgn jumlah catatan pembayaran",
        sum(abs(x) for _, x in diff), [b for b, _ in diff], "scan bookings+payments")


def q_overpaid():
    over = [(b, money(d.get("paid_amount")) - money(d.get("total_amount"))) for b, d in BK.items()
            if d.get("status") != "cancelled" and money(d.get("paid_amount")) > money(d.get("total_amount")) > 0]
    put("R2-03 lebih-bayar", len(over), "paid_amount > total_amount pada booking aktif/selesai (kewajiban refund tak tercatat)",
        sum(x for _, x in over), [b for b, _ in over])


def q_dup_numbers():
    for coll, field in (("bookings", "code"), ("invoices", "number"), ("payments", "receipt_no"), ("quotations", "number")):
        pipe = [{"$match": {field: {"$type": "string", "$ne": ""}}},
                {"$group": {"_id": f"${field}", "n": {"$sum": 1}}}, {"$match": {"n": {"$gt": 1}}},
                {"$count": "dup"}]
        r = list(db[coll].aggregate(pipe, maxTimeMS=MAXMS, allowDiskUse=True))
        put(f"E-12/R4-08 nomor-kembar {coll}.{field}", r[0]["dup"] if r else 0,
            f"Jumlah nilai {field} yang dipakai >1 dokumen (WAJIB dibersihkan sebelum indeks unik aktif)", biaya="scan koleksi")


def q_proofs():
    pend = list(db.payment_proofs.aggregate([{"$match": {"status": "pending"}},
                                             {"$group": {"_id": "$booking_id", "n": {"$sum": 1}}},
                                             {"$match": {"n": {"$gt": 1}}}], maxTimeMS=MAXMS))
    put("R4-04 bukti-pending-ganda", len(pend), "Booking dgn >1 bukti transfer menunggu (indeks unik pending akan gagal dibuat)",
        contoh=[p["_id"] for p in pend])
    ver = list(db.payment_proofs.aggregate([{"$match": {"status": "verified"}},
                                            {"$group": {"_id": {"b": "$booking_id", "a": "$amount_verified"}, "n": {"$sum": 1}}},
                                            {"$match": {"n": {"$gt": 1}}}], maxTimeMS=MAXMS))
    put("R4-04 bukti-terverifikasi-kembar-nominal", len(ver),
        "Booking dgn ≥2 bukti TERVERIFIKASI bernominal sama (indikasi satu transfer dicatat dua kali — tinjau manual)",
        contoh=[v["_id"]["b"] for v in ver])
    noto = db.payment_proofs.count_documents({"booking_id": {"$in": [b for b, d in BK.items() if not d.get("public_token")]}})
    put("R3-01 bukti-pada-booking-tanpa-token", noto,
        "Bukti transfer pada booking tanpa public_token (hanya mungkin lewat celah token kosong) — tinjau sumbernya")


def q_double_payments():
    rows = defaultdict(list)
    for p in db.payments.find({"amount": {"$gt": 0}}, {"_id": 0, "id": 1, "booking_id": 1, "amount": 1, "paid_at": 1}).max_time_ms(MAXMS):
        rows[(p.get("booking_id"), money(p.get("amount")))].append((parse(p.get("paid_at")), p["id"]))
    hits, ex = 0, []
    for _, lst in rows.items():
        lst = sorted([x for x in lst if x[0]])
        for a, b in zip(lst, lst[1:]):
            if (b[0] - a[0]).total_seconds() < 5:
                hits += 1
                ex.append(b[1])
    put("R4-05 pembayaran-ganda-<5dtk", hits, "Pasangan pembayaran booking & nominal sama berselang <5 detik (indikasi klik ganda)",
        contoh=ex, biaya="scan payments")


def q_subcharter_dups():
    for coll, extra in (("expenses", {"category": "sewa_mitra"}), ("partner_settlements", {})):
        r = list(db[coll].aggregate([{"$match": {"subcharter_id": {"$type": "string"}, **extra}},
                                     {"$group": {"_id": "$subcharter_id", "n": {"$sum": 1}, "amt": {"$sum": "$amount"}}},
                                     {"$match": {"n": {"$gt": 1}}}], maxTimeMS=MAXMS))
        put(f"E-10/R4-06 sub-charter-ganda {coll}", len(r), "Sub-charter dgn >1 biaya/pelunasan mitra",
            sum(money(x["amt"]) for x in r), [x["_id"] for x in r])
    dead = [b for b, d in BK.items() if d.get("status") == "cancelled"]
    sc = list(db.subcharters.find({"booking_id": {"$in": dead}, "status": {"$in": ["confirmed", "settled"]}},
                                  {"_id": 0, "id": 1, "cost": 1}).max_time_ms(MAXMS))
    put("R2-05 sub-charter-aktif-booking-batal", len(sc), "COGS sewa mitra atas booking batal",
        sum(money(x.get("cost")) for x in sc), [x["id"] for x in sc])


def q_payroll_overlap():
    by = defaultdict(list)
    for p in db.driver_payouts.find({}, {"_id": 0, "id": 1, "driver_id": 1, "period_start": 1, "period_end": 1, "total": 1}).max_time_ms(MAXMS):
        by[p.get("driver_id")].append(p)
    hits, amt, ex = 0, 0, []
    for lst in by.values():
        lst.sort(key=lambda x: str(x.get("period_start")))
        for a, b in zip(lst, lst[1:]):
            if str(b.get("period_start")) <= str(a.get("period_end")):
                hits += 1
                amt += money(b.get("total"))
                ex.append(b["id"])
    put("E-42/R4-07 payout-tumpang-tindih", hits, "Payout sopir dgn periode beririsan (beban gaji ganda)", amt, ex)


def q_trip_revenue():
    hits, amt, ex = 0, 0, []
    for t in db.trips.find({"status": {"$ne": "cancelled"}}, {"_id": 0, "id": 1, "booking_id": 1, "revenue": 1}).max_time_ms(MAXMS):
        b = BK.get(t.get("booking_id"))
        if b and money(t.get("revenue")) != money(b.get("total_amount")):
            hits += 1
            amt += abs(money(b.get("total_amount")) - money(t.get("revenue")))
            ex.append(t["id"])
    put("E-11/R4-28 pendapatan-trip-basi", hits, "trips.revenue ≠ total booking (laba trip/ROI salah)", amt, ex, "scan trips")


def q_started_trips_cancelled():
    n = db.trips.count_documents({"status": "cancelled", "start_at": {"$nin": [None, ""]}})
    put("R2-07/R4-24 trip-berjalan-dibatalkan", n, "Trip berstatus cancelled yang sudah punya start_at (dibatalkan saat jalan)")


def q_notifications():
    n = db.notification_tasks.count_documents({"target_user_id": {"$nin": [None, ""]}, "target_role": None})
    put("R3-03 notifikasi-bertarget-terbuka", n, "Notifikasi milik satu pengguna yang dulu terlihat semua peran")


def q_events():
    put("B-02 event-dedupe-null", db.events.count_documents({"dedupe_key": {"$type": "null"}}),
        "Event dgn dedupe_key null (diperbaiki otomatis saat startup versi baru)")
    sysrules = db.automation_rules.count_documents({"system": True})
    put("E-20 aturan-otomasi-sistem-terpasang", sysrules, "Jumlah aturan otomasi bawaan terpasang (0 = WA otomatis mati)")


def q_number_year():
    hits, ex = 0, []
    for inv in db.invoices.find({"number": {"$type": "string"}}, {"_id": 0, "id": 1, "number": 1, "issued_at": 1, "created_at": 1}).max_time_ms(MAXMS):
        d = parse(inv.get("issued_at") or inv.get("created_at"))
        m = re.search(r"(20\d{2})", inv.get("number") or "")
        if d and m and int(m.group(1)) != d.astimezone(WIB).year:
            hits += 1
            ex.append(inv["id"])
    put("E-26/R4-21 nomor-invoice-tahun-salah", hits, "Nomor invoice bertahun beda dari tanggal terbit WIB (terbit 1 Jan 00.00–06.59 WIB)",
        contoh=ex, biaya="scan invoices")


def q_date_formats():
    c = Counter()
    for b in BK.values():
        s = str(b.get("start_datetime") or "")
        c["kosong" if not s else "Z" if s.endswith("Z") else "+00:00" if s.endswith("+00:00")
          else "offset_lain" if re.search(r"[+-]\d{2}:\d{2}$", s) else "naif"] += 1
    OUT["E-66 distribusi-format-tanggal bookings.start_datetime"] = {"distribusi": dict(c),
                                                                    "catatan": "naif = tanpa zona waktu (ditafsir UTC)"}


def q_phones():
    n = db.customers.count_documents({"phone": {"$regex": r"^(\+?0062|\+620|0062)"}})
    dup = list(db.customers.aggregate([{"$match": {"phone_normalized": {"$type": "string", "$ne": ""}}},
                                       {"$group": {"_id": "$phone_normalized", "n": {"$sum": 1}}},
                                       {"$match": {"n": {"$gt": 1}}}, {"$count": "dup"}], maxTimeMS=MAXMS))
    put("R4-23 telepon-format-tak-lazim", n, "Pelanggan dgn telepon berawalan 0062/+620 (berpotensi pelanggan ganda)")
    put("R4-23 telepon-normal-kembar", dup[0]["dup"] if dup else 0, "Nomor ternormalisasi dipakai >1 pelanggan")


def q_float_money():
    c = 0
    for coll, field in (("bookings", "total_amount"), ("bookings", "paid_amount"), ("payments", "amount"), ("invoices", "amount")):
        c_coll = db[coll].count_documents({field: {"$type": "double"}, "$expr": {"$ne": [f"${field}", {"$round": [f"${field}", 0]}]}})
        OUT[f"E-59 uang-pecahan {coll}.{field}"] = {"jumlah": c_coll, "catatan": "Nilai rupiah berdesimal (bukan bilangan bulat)"}
        c += c_coll


def q_legacy_groups():
    by = defaultdict(set)
    for b in BK.values():
        if b.get("group_id"):
            by[b["group_id"]].add(b.get("status"))
    mixed = [g for g, st in by.items() if len(st - {"completed"}) > 1]
    put("R5 grup-rombongan-terpecah", len(mixed), "Grup rombongan lama dgn status unit campuran (mis. sebagian confirmed, sebagian cancelled)",
        contoh=mixed)
    put("R5 grup-rombongan-total", len(by), "Jumlah grup rombongan (E20) — akan dimigrasi sbg per_unit_legacy")


def q_hold_cancelled_with_proof():
    pend_bk = set(db.payment_proofs.distinct("booking_id", {"status": "pending"}))
    n = [b for b in pend_bk if (BK.get(b) or {}).get("status") == "cancelled"]
    put("R2-04 batal-dengan-bukti-menunggu", len(n), "Booking batal yang masih punya bukti transfer menunggu verifikasi", contoh=n)


# --------------------------------------------------------------------------- q20 kesiapan indeks unik
# Kode baru membuat indeks unik di bawah ini saat start. Data kembar membuat pembuatan indeks GAGAL (aplikasi
# tetap jalan, log "INDEKS GAGAL", pagar DB tidak terpasang). Kueri ini menghitung kelompok kembar PER indeks
# memakai filter parsial/sparse yang sama. Nilai kunci TIDAK dikeluarkan (bisa berisi telepon/email) — hanya id
# internal dokumen. `auto` = dirapikan otomatis oleh migrasi berversi saat start (tidak perlu tindakan).
UNIQUE_INDEXES = [  # disalin dari indeks unik yang dibuat kode branch claude/nice-faraday-e2ohg0 saat start
    {'c': 'ad_touches', 'name': 'uniq_click', 'key': ['click_id'], 'sparse': True},
    {'c': 'ads_accounts', 'name': 'uniq_account', 'key': ['provider', 'account_id']},
    {'c': 'ads_entities', 'name': 'uniq_entity', 'key': ['provider', 'level', 'entity_id']},
    {'c': 'ads_metrics_daily', 'name': 'uniq_metric_day', 'key': ['provider', 'level', 'entity_id', 'date']},
    {'c': 'audit_logs', 'name': 'seq_unique', 'key': ['seq'], 'partial': {'seq': {'$type': 'number'}}},
    {'c': 'automation_runs', 'name': 'dedupe_key_1', 'key': ['dedupe_key'], 'sparse': True},
    {'c': 'booking_groups', 'name': 'id_1', 'key': ['id']},
    {'c': 'booking_groups', 'name': 'code_1', 'key': ['code']},
    {'c': 'booking_groups', 'name': 'idempotency_key_1', 'key': ['idempotency_key'], 'partial': {'idempotency_key': {'$type': 'string'}}},
    {'c': 'bookings', 'name': 'public_token_1', 'key': ['public_token'], 'sparse': True},
    {'c': 'bookings', 'name': 'public_idempotency_key_1', 'key': ['public_idempotency_key'], 'partial': {'public_idempotency_key': {'$type': 'string'}}},
    {'c': 'bookings', 'name': 'code_1', 'key': ['code'], 'partial': {'code': {'$type': 'string'}}},
    {'c': 'bookings', 'name': 'quotation_id_1', 'key': ['quotation_id'], 'partial': {'quotation_id': {'$type': 'string'}}},
    {'c': 'bookings', 'name': 'group_index_unique', 'key': ['group_id', 'group_index'], 'partial': {'group_id': {'$type': 'string'}}},
    {'c': 'content_previews', 'name': 'token_1', 'key': ['token']},
    {'c': 'content_redirects', 'name': 'from_path_1', 'key': ['from_path']},
    {'c': 'content_stats', 'name': 'kind_1_slug_1', 'key': ['kind', 'slug']},
    {'c': 'content_trash', 'name': 'id_1', 'key': ['id']},
    {'c': 'content_versions', 'name': 'resource_1_item_id_1_version_-1', 'key': ['resource', 'item_id', 'version']},
    {'c': 'conversations', 'name': 'channel_phone_norm_unique', 'key': ['channel', 'contact_phone_normalized'], 'partial': {'contact_phone_normalized': {'$gt': ''}}},
    {'c': 'conversion_events', 'name': 'uniq_provider_event', 'key': ['provider', 'event_key']},
    {'c': 'counters', 'name': 'id_1', 'key': ['id']},
    {'c': 'customer_credits', 'name': 'id_1', 'key': ['id']},
    {'c': 'customer_credits', 'name': 'idempotency_key_1', 'key': ['idempotency_key'], 'partial': {'idempotency_key': {'$type': 'string'}}},
    {'c': 'customers', 'name': 'phone_normalized_1', 'key': ['phone_normalized'], 'partial': {'phone_normalized': {'$gt': ''}}},
    {'c': 'driver_fee_entries', 'name': 'trip_id_1', 'key': ['trip_id'], 'partial': {'trip_id': {'$type': 'string'}}},
    {'c': 'driver_fee_entries', 'name': 'uniq_fee_reversal', 'key': ['reverses'], 'partial': {'reverses': {'$type': 'string'}}},
    {'c': 'driver_fee_entries', 'name': 'uniq_fee_transfer', 'key': ['transfer_of'], 'partial': {'transfer_of': {'$type': 'string'}}},
    {'c': 'driver_payouts', 'name': 'uniq_payout_period', 'key': ['driver_id', 'period_start', 'period_end']},
    {'c': 'drivers', 'name': 'user_id_unique', 'key': ['user_id'], 'partial': {'user_id': {'$gt': ''}}},
    {'c': 'events', 'name': 'dedupe_key_1', 'key': ['dedupe_key'], 'sparse': True},
    {'c': 'expense_archive', 'name': 'id_1', 'key': ['id']},
    {'c': 'expenses', 'name': 'subcharter_id_1', 'key': ['subcharter_id'], 'partial': {'subcharter_id': {'$type': 'string'}, 'category': 'sewa_mitra'}},
    {'c': 'expenses', 'name': 'uniq_expense_payout', 'key': ['payout_id'], 'partial': {'payout_id': {'$type': 'string'}}},
    {'c': 'ga4_identities', 'name': 'identity_key_1', 'key': ['identity_key']},
    {'c': 'geocode_cache', 'name': 'q_unique', 'key': ['q'], 'auto': '2026-12-16-unique-small-keys'},
    {'c': 'group_ops', 'name': 'id_1', 'key': ['id']},
    {'c': 'group_ops', 'name': 'idempotency_key_1', 'key': ['idempotency_key'], 'partial': {'idempotency_key': {'$type': 'string'}}},
    {'c': 'group_payments', 'name': 'id_1', 'key': ['id']},
    {'c': 'group_payments', 'name': 'idempotency_key_1', 'key': ['idempotency_key'], 'partial': {'idempotency_key': {'$type': 'string'}}},
    {'c': 'group_payments', 'name': 'receipt_no_1', 'key': ['receipt_no'], 'partial': {'receipt_no': {'$type': 'string'}}},
    {'c': 'group_payments', 'name': 'uniq_group_reversal', 'key': ['reverses_id'], 'partial': {'reverses_id': {'$type': 'string'}}},
    {'c': 'invoice_allocations', 'name': 'uniq_invoice_alloc_seq', 'key': ['invoice_id', 'seq']},
    {'c': 'invoices', 'name': 'number_1', 'key': ['number'], 'partial': {'number': {'$type': 'string'}}},
    {'c': 'landing_pages', 'name': 'slug_1', 'key': ['slug']},
    {'c': 'landing_stats', 'name': 'page_id_1_variant_id_1_date_1', 'key': ['page_id', 'variant_id', 'date']},
    {'c': 'leads', 'name': 'lp_dedupe_key_1', 'key': ['lp_dedupe_key'], 'sparse': True},
    {'c': 'maintenance_archive', 'name': 'id_1', 'key': ['id']},
    {'c': 'media_assets', 'name': 'legacy_key_1', 'key': ['legacy_key'], 'partial': {'legacy_key': {'$type': 'string'}}},
    {'c': 'media_assets', 'name': 'import_key_active_unique', 'key': ['import_key'], 'partial': {'import_key': {'$type': 'string'}, 'deleted': False}, 'auto': '2026-12-16-media-assets-unique-import-key'},
    {'c': 'media_folders', 'name': 'parent_id_1_name_1', 'key': ['parent_id', 'name'], 'auto': '2026-12-16-media-folders-unique-parent-name'},
    {'c': 'messages', 'name': 'wa_message_id_in_unique', 'key': ['wa_message_id'], 'partial': {'direction': 'in', 'wa_message_id': {'$gt': ''}}},
    {'c': 'notification_tasks', 'name': 'dedupe_key_1', 'key': ['dedupe_key'], 'sparse': True},
    {'c': 'notification_tasks', 'name': 'dedupe_key_unique', 'key': ['dedupe_key'], 'partial': {'dedupe_key': {'$type': 'string'}}},
    {'c': 'numbering_rules', 'name': 'key_unique', 'key': ['key'], 'auto': '2026-12-16-unique-small-keys'},
    {'c': 'partner_settlements', 'name': 'settle_of_1', 'key': ['settle_of'], 'partial': {'settle_of': {'$type': 'string'}}},
    {'c': 'payment_proofs', 'name': 'booking_id_pending_unique', 'key': ['booking_id'], 'partial': {'status': 'pending'}},
    {'c': 'payments', 'name': 'idempotency_key_1', 'key': ['idempotency_key'], 'partial': {'idempotency_key': {'$type': 'string'}}},
    {'c': 'payments', 'name': 'receipt_no_1', 'key': ['receipt_no'], 'partial': {'receipt_no': {'$type': 'string'}}},
    {'c': 'payments', 'name': 'reverses_1', 'key': ['reverses'], 'partial': {'reverses': {'$type': 'string'}}},
    {'c': 'platform_leads', 'name': 'uniq_leadgen', 'key': ['leadgen_id']},
    {'c': 'quotations', 'name': 'number_1', 'key': ['number'], 'partial': {'number': {'$type': 'string'}}},
    {'c': 'review_requests', 'name': 'token_1', 'key': ['token']},
    {'c': 'schedule_shares', 'name': 'token_1', 'key': ['token']},
    {'c': 'sessions', 'name': 'token_hash_1', 'key': ['token_hash'], 'partial': {'token_hash': {'$type': 'string'}}},
    {'c': 'sessions', 'name': 'token_1', 'key': ['token'], 'partial': {'token': {'$type': 'string'}}},
    {'c': 'settings', 'name': 'key_1', 'key': ['key']},
    {'c': 'subcharters', 'name': 'code_unique', 'key': ['code'], 'partial': {'code': {'$type': 'string'}}, 'auto': '2026-12-16-unique-small-keys'},
    {'c': 'transfer_routes', 'name': 'code_1', 'key': ['code'], 'sparse': True},
    {'c': 'trip_shares', 'name': 'token_1', 'key': ['token']},
    {'c': 'trips', 'name': 'booking_id_active_trip_unique', 'key': ['booking_id'], 'partial': {'booking_id': {'$type': 'string'}, 'status': {'$in': ['standby', 'to_pickup', 'on_trip']}}},
    {'c': 'user_onboarding', 'name': 'user_id_unique', 'key': ['user_id'], 'auto': '2026-12-16-unique-small-keys'},
    {'c': 'users', 'name': 'email_1', 'key': ['email']},
]


def q_unique_index_readiness():
    blocked, checked = [], 0
    for ix in UNIQUE_INDEXES:
        checked += 1
        match = dict(ix.get("partial") or {})
        if ix.get("sparse") and not match:
            match = {ix["key"][0]: {"$exists": True}}
        pipe = ([{"$match": match}] if match else []) + [
            {"$group": {"_id": {k.replace(".", "_"): f"${k}" for k in ix["key"]}, "n": {"$sum": 1},
                        "ids": {"$push": {"$ifNull": ["$id", {"$toString": "$_id"}]}}}},
            {"$match": {"n": {"$gt": 1}}}, {"$project": {"_id": 0, "n": 1, "ids": {"$slice": ["$ids", 3]}}}]
        groups = list(db[ix["c"]].aggregate(pipe, maxTimeMS=MAXMS, allowDiskUse=True))
        if not groups:
            continue
        label = f"IDX {ix['c']}({','.join(ix['key'])})"
        note = (f"{len(groups)} nilai kunci dipakai >1 dokumen ({sum(g['n'] for g in groups)} dokumen). "
                + (f"Dirapikan OTOMATIS oleh migrasi {ix['auto']} saat start — tidak perlu tindakan."
                   if ix.get("auto") else
                   f"Indeks {ix['name']} akan GAGAL dibuat ('INDEKS GAGAL' di log) — rapikan data kembar dulu."))
        put(label, len(groups), note, contoh=[i for g in groups[:5] for i in g["ids"]][:5], biaya="scan koleksi")
        if not ix.get("auto"):
            blocked.append(label)
    put("IDX-RINGKAS kesiapan-indeks-unik", len(blocked),
        f"{checked} indeks unik diperiksa; {len(blocked)} akan gagal dibuat tanpa perapian manual"
        + (": " + "; ".join(blocked[:20]) if blocked else " — semua siap"), biaya="scan beberapa koleksi")


for fid, fn in [("q1", q_cancelled_with_money), ("q2", q_open_invoices_cancelled), ("q3", q_paid_vs_ledger),
                ("q4", q_overpaid), ("q5", q_dup_numbers), ("q6", q_proofs), ("q7", q_double_payments),
                ("q8", q_subcharter_dups), ("q9", q_payroll_overlap), ("q10", q_trip_revenue),
                ("q11", q_started_trips_cancelled), ("q12", q_notifications), ("q13", q_events),
                ("q14", q_number_year), ("q15", q_date_formats), ("q16", q_phones), ("q17", q_float_money),
                ("q18", q_legacy_groups), ("q19", q_hold_cancelled_with_proof),
                ("q20", q_unique_index_readiness)]:
    run(fid, fn)
OUT["_meta"]["jumlah_booking"] = len(BK)
json.dump(OUT, sys.stdout, ensure_ascii=False, indent=1, default=str)
print()
