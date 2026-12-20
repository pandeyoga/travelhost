"""services/group_integrity.py — integritas data booking MULTI-UNIT (grup GRP-xxxx), audit H-20.

Dua lapis yang dulu hanya ada di spesifikasi (docs/audit/perbaikan/grup-spek.md §6/§9):

1. VALIDATOR KOLEKSI `$jsonSchema` untuk `booking_groups`, `group_payments`, `group_ops` — dipasang saat
   startup (`ensure_validators`, dipanggil `booking_groups.ensure_indexes`) lewat `create`/`collMod`.
   Bawaan AMAN: `validationLevel=moderate` (dokumen lama yang belum sah tidak mengunci pembaruan
   berikutnya) + `validationAction=warn` (pelanggaran hanya DICATAT di log mongod, tulis tetap jalan).
   Menaikkan ke `error` setelah data bersih — lihat docs/audit/perbaikan/grup2.md:
     a) pastikan `compute()` → `schema` = 0 beberapa hari (pemantau terjadwal / skrip pemeriksa);
     b) set env `GROUP_VALIDATION_ACTION=error` (opsional `GROUP_VALIDATION_LEVEL=strict`) lalu restart —
        `ensure_validators` menjalankan `collMod` dengan nilai baru (idempoten; kembalikan ke `warn` =
        ubah env lagi). Nilai tak dikenal → bawaan aman (`warn`/`moderate`).

2. PEMERIKSAAN INVARIAN INV-G1..G16 yang bisa dihitung dari data (`compute`, BACA-SAJA: hanya
   find/aggregate/count tanpa $out/$merge) — dipakai `scripts/verify_data_integrity.py` (gate/DB mana pun)
   dan `services/integrity_monitor.py` (pemantau terjadwal produksi → notifikasi ops). Tidak pernah
   memperbaiki data: koreksi uang = keputusan manusia (jejak audit).
"""
import logging
import os
import re
from datetime import datetime, timedelta, timezone

from core_utils import money
from services.geo import BUSINESS_TZ, parse_iso

logger = logging.getLogger("travel_fleet.group_integrity")

GROUP_COLLECTIONS = ("booking_groups", "group_payments", "group_ops")
OPEN_INVOICE = ("draft", "sent", "partial")  # sinkron services.documents.OPEN_STATUS
STALE_MINUTES = 30  # > penyapu (STUCK 10 mnt + interval scheduler) → benar-benar macet
DERIVED_FIELDS = ("total_amount", "paid_amount", "outstanding", "payment_status", "status", "dp_paid")
_TZ = re.compile(r"(Z|[+-]\d{2}:?\d{2})$")
_DATE = r"^\d{4}-\d{2}-\d{2}$"
_INT = ["int", "long"]
_STR_OR_NULL = ["string", "null"]

LABELS = {
    "G1": "anak ≠ unit_count / pelanggan beda / anak tanpa induk",
    "G2": "(group_id, group_index) kembar",
    "G3": "Σ baris + titipan ≠ nominal / baris tanpa payments atau tanpa $inc",
    "G4": "realokasi tidak berpasangan (Σ≠0) / ber-kas / berkwitansi",
    "G5": "dokumen grup menyimpan angka turunan",
    "G6": "batas hold anak ≠ batas hold grup",
    "G7": "gerbang DP grup tidak serentak",
    "G8": "invoice grup & invoice unit terbuka bersamaan",
    "G9": "terbayar anak batal > denda",
    "G10": "operasi/pembayaran grup macet atau perlu ditinjau",
    "G11": "pembayaran anak grup di luar jalur grup",
    "G12": "kas grup ≠ Σ baris kas + titipan",
    "G13": "sopir/armada dobel antar-unit grup",
    "G14": "token publik grup tersimpan / versi tak sah",
    "G15": "waktu tanpa zona / business_date ≠ tanggal WIB",
    "G16": "Σ porsi paket ≠ harga paket",
    "schema": "dokumen grup tak lolos validator $jsonSchema",
}

# ---------------------------------------------------------------- validator koleksi ($jsonSchema)

_ACTIVE_OP = {"bsonType": ["object", "null"], "required": ["id", "kind", "lease_until"],
              "properties": {"id": {"bsonType": "string"}, "kind": {"bsonType": "string"},
                             "owner": {"bsonType": "string"}, "lease_until": {"bsonType": "string"},
                             "started_at": {"bsonType": "string"}}}

SCHEMAS = {
    "booking_groups": {
        "bsonType": "object",
        "required": ["id", "code", "state", "finance_mode", "unit_count", "created_at"],
        "properties": {
            "id": {"bsonType": "string", "minLength": 1},
            "code": {"bsonType": "string", "pattern": r"^GRP-\d{4,}$"},
            "state": {"enum": ["creating", "active", "failed"]},
            "finance_mode": {"enum": ["group", "per_unit_legacy"]},
            "kind": {"enum": ["multi_unit", "multi_leg"]},
            "customer_id": {"bsonType": _STR_OR_NULL},
            "unit_count": {"bsonType": _INT, "minimum": 1, "maximum": 500},
            "pricing_mode": {"enum": ["per_unit", "package"]},
            "package_total": {"bsonType": _INT + ["null"], "minimum": 0},
            "require_dp": {"bsonType": "bool"},
            "dp_percent": {"bsonType": ["int", "long", "double", "decimal", "null"], "minimum": 0, "maximum": 100},
            "hold_expires_at": {"bsonType": _STR_OR_NULL},
            "note": {"bsonType": "string", "maxLength": 1000},
            "idempotency_key": {"bsonType": _STR_OR_NULL, "maxLength": 80},
            "active_op": _ACTIVE_OP,
            "public_token_version": {"bsonType": _INT, "minimum": 1},
            "confirmed_at": {"bsonType": _STR_OR_NULL},
            "created_event_at": {"bsonType": _STR_OR_NULL},
            "confirmed_event_at": {"bsonType": _STR_OR_NULL},
            "hold_extensions": {"bsonType": "array"},
            # INV-G5: angka grup DITURUNKAN (derive_group) — tidak pernah disimpan. INV-G14: token tak disimpan.
            **{f: {"not": {}} for f in DERIVED_FIELDS + ("public_token",)},
        },
        # INV-G1: grup baru (finance_mode=group) berisi 2–30 unit; rombongan lama (E20) apa adanya.
        "anyOf": [{"properties": {"finance_mode": {"enum": ["group"]},
                                  "unit_count": {"minimum": 2, "maximum": 30}}},
                  {"properties": {"finance_mode": {"enum": ["per_unit_legacy"]}}}],
    },
    "group_payments": {
        "bsonType": "object",
        "required": ["id", "group_id", "kind", "amount", "state", "created_at"],
        "properties": {
            "id": {"bsonType": "string", "minLength": 1},
            "group_id": {"bsonType": "string", "minLength": 1},
            "kind": {"enum": ["receipt", "refund", "reallocation", "reversal"]},  # reversal = pembalik salah catat (L-18)
            "amount": {"bsonType": _INT},
            "state": {"enum": ["planned", "applied", "needs_review"]},
            "method": {"bsonType": "string"},
            "plan": {"bsonType": "array", "items": {
                "bsonType": "object", "required": ["line_no", "booking_id", "amount"],
                "properties": {"line_no": {"bsonType": _INT, "minimum": 1}, "booking_id": {"bsonType": "string"},
                               "amount": {"bsonType": _INT}}}},
            "unapplied_amount": {"bsonType": _INT, "minimum": 0},
            "titipan_refunded": {"bsonType": _INT, "minimum": 0},
            "titipan_refunds": {"bsonType": "array"},
            "applications": {"bsonType": "array"},
            "withholding": {"bsonType": ["object", "null"], "required": ["type", "amount", "status"],
                            "properties": {"type": {"enum": ["pph23"]}, "amount": {"bsonType": _INT, "minimum": 0},
                                           "status": {"enum": ["pending", "received"]}}},
            "paid_at": {"bsonType": "string"},
            "business_date": {"bsonType": "string", "pattern": _DATE},
            "receipt_no": {"bsonType": _STR_OR_NULL},
            "idempotency_key": {"bsonType": _STR_OR_NULL, "maxLength": 80},
            "event_at": {"bsonType": _STR_OR_NULL},
            "possible_duplicate": {"bsonType": ["object", "null"]},
            "titipan_reversed": {"bsonType": _INT, "minimum": 0},
            "reverses_id": {"bsonType": "string", "minLength": 1},
            "refund_status": {"enum": ["pending", "paid"]},  # pengembalian titipan: keputusan → ditransfer (L-19)
        },
        # Tanda nominal per jenis: penerimaan > 0, pengembalian < 0, realokasi = 0 (INV-G3/G4).
        "anyOf": [{"properties": {"kind": {"enum": ["receipt"]}, "amount": {"minimum": 1}}},
                  {"properties": {"kind": {"enum": ["refund"]}, "amount": {"maximum": -1}}},
                  {"properties": {"kind": {"enum": ["reallocation"]}, "amount": {"enum": [0]},
                                  "receipt_no": {"bsonType": "null"}}},
                  # pembalik: nominal negatif, wajib menunjuk penerimaan asal, tanpa kwitansi sendiri
                  {"required": ["reverses_id"],
                   "properties": {"kind": {"enum": ["reversal"]}, "amount": {"maximum": -1},
                                  "receipt_no": {"bsonType": "null"}}}],
    },
    "group_ops": {
        "bsonType": "object",
        "required": ["id", "group_id", "kind", "state", "plan", "created_at"],
        "properties": {
            "id": {"bsonType": "string", "minLength": 1},
            "group_id": {"bsonType": "string", "minLength": 1},
            "kind": {"enum": ["cancel_units", "reschedule"]},
            "state": {"enum": ["planned", "applying", "applied", "failed", "needs_review"]},
            "plan": {"bsonType": "object"},
            "params": {"bsonType": "object"},
            "idempotency_key": {"bsonType": _STR_OR_NULL, "maxLength": 80},
            "finished_at": {"bsonType": _STR_OR_NULL},
            "event_at": {"bsonType": _STR_OR_NULL},
        },
    },
}


def validation_mode() -> tuple:
    """(level, action) dari env — bawaan aman `moderate`/`warn` (default sementara, lihat grup2.md)."""
    level = (os.environ.get("GROUP_VALIDATION_LEVEL") or "moderate").strip().lower()
    action = (os.environ.get("GROUP_VALIDATION_ACTION") or "warn").strip().lower()
    return (level if level in ("moderate", "strict") else "moderate",
            action if action in ("warn", "error") else "warn")


async def ensure_validators(db) -> dict:
    """Pasang/perbarui validator ketiga koleksi grup (idempoten). Gagal satu koleksi tidak menggagalkan boot."""
    from pymongo.errors import CollectionInvalid, OperationFailure
    level, action = validation_mode()
    out = {}
    for name, schema in SCHEMAS.items():
        opts = {"validator": {"$jsonSchema": schema}, "validationLevel": level, "validationAction": action}
        try:
            if name in await db.list_collection_names(filter={"name": name}):
                await db.command("collMod", name, **opts)
            else:
                try:
                    await db.create_collection(name, **opts)
                except CollectionInvalid:  # dibuat paralel (worker lain) → perbarui saja
                    await db.command("collMod", name, **opts)
            out[name] = f"{level}/{action}"
        except OperationFailure as exc:  # mis. hak akses DB terbatas — catat, jangan hentikan startup
            logger.warning("validator %s tidak terpasang: %s", name, exc)
            out[name] = f"gagal: {exc}"
    return out


# ---------------------------------------------------------------- pemeriksa INV-G (baca-saja)

def _dt(v):
    return parse_iso(v) if v else None


def _wib(v) -> str:
    d = parse_iso(v)
    return d.astimezone(BUSINESS_TZ).date().isoformat() if d else ""


def _dp_of(b: dict) -> int:  # sinkron services.booking_groups._dp_of
    dp = money(b.get("dp_amount"))
    if dp <= 0 and b.get("dp_percent") is not None:
        dp = money(money(b.get("total_amount")) * float(b.get("dp_percent") or 0) / 100.0)
    return dp


def _chunks(seq, n=1000):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


async def _find_in(db, coll: str, field: str, values, extra: dict = None, projection: dict = None) -> list:
    out = []
    for chunk in _chunks(values):
        out += await db[coll].find({field: {"$in": chunk}, **(extra or {})},
                                   projection or {"_id": 0}).to_list(None)
    return out


async def compute(db, sample: int = 10) -> dict:
    """Hitung INV-G1..G16 + kepatuhan skema. Return {counts, samples, groups_checked, ok}.
    `sample=None` → semua temuan (skrip pemeriksa); pemantau menyimpan sampel saja."""
    now = datetime.now(timezone.utc)
    stale = (now - timedelta(minutes=STALE_MINUTES)).isoformat()
    found = {k: [] for k in LABELS}
    groups = await db.booking_groups.find({}, {"_id": 0, "request_hash": 0}).to_list(None)
    by_id = {g["id"]: g for g in groups}
    kids = await db.bookings.find({"group_id": {"$type": "string", "$gt": ""}}, {
        "_id": 0, "id": 1, "code": 1, "group_id": 1, "group_index": 1, "group_code": 1, "group_finance_mode": 1,
        "status": 1, "customer_id": 1, "hold_expires_at": 1, "paid_amount": 1, "total_amount": 1, "dp_amount": 1,
        "dp_percent": 1, "base_price": 1, "package_share": 1, "driver_id": 1, "vehicle_id": 1,
        "start_datetime": 1, "end_datetime": 1, "cancellation_fee": 1, "group_lines": 1}).to_list(None)
    kids_by = {}
    for k in kids:
        kids_by.setdefault(k["group_id"], []).append(k)
    gps = await db.group_payments.find({}, {"_id": 0}).to_list(None)
    gps_by, gp_ids = {}, {p["id"] for p in gps}
    for p in gps:
        gps_by.setdefault(p.get("group_id"), []).append(p)
    rows = await db.payments.find({"group_payment_id": {"$type": "string", "$gt": ""}}, {
        "_id": 0, "id": 1, "booking_id": 1, "amount": 1, "idempotency_key": 1, "cash_effect": 1,
        "group_payment_id": 1, "receipt_no": 1, "group_line": 1}).to_list(None)
    row_by_key = {r.get("idempotency_key"): r for r in rows if r.get("idempotency_key")}
    kid_by_id = {k["id"]: k for k in kids}
    fin = {gid for gid, g in by_id.items() if g.get("finance_mode") == "group" and g.get("state") == "active"}

    def busy(g):  # operasi grup sedang berjalan (lease hidup) → keadaan antara, bukan pelanggaran
        op = g.get("active_op") or {}
        return bool(op) and str(op.get("lease_until") or "") > now.isoformat()

    # G1 — anak = unit_count, 2..30 (mode grup), satu pelanggan, kode anak = kode grup, tanpa yatim.
    for g in groups:
        ks = kids_by.get(g["id"], [])
        if g.get("state") == "failed":
            if ks:
                found["G1"].append(f"{g.get('code')}: {len(ks)} anak pada grup gagal")
            continue
        if g.get("state") != "active":
            continue
        if len(ks) != money(g.get("unit_count")):
            found["G1"].append(f"{g.get('code')}: anak {len(ks)} ≠ unit_count {g.get('unit_count')}")
        if g["id"] in fin:
            if not 2 <= money(g.get("unit_count")) <= 30:
                found["G1"].append(f"{g.get('code')}: unit_count {g.get('unit_count')} di luar 2–30")
            bad = [k.get("code") for k in ks if k.get("customer_id") != g.get("customer_id")]
            if bad and not g.get("mixed_customers"):
                found["G1"].append(f"{g.get('code')}: pelanggan beda {bad[:3]}")
        wrong = [k.get("code") for k in ks if k.get("group_code") and k.get("group_code") != g.get("code")]
        if wrong:
            found["G1"].append(f"{g.get('code')}: group_code anak salah {wrong[:3]}")
    for gid in sorted(set(kids_by) - set(by_id)):
        found["G1"].append(f"anak tanpa induk group_id={gid}: {[k.get('code') for k in kids_by[gid]][:3]}")

    # G2 — (group_id, group_index) unik.
    seen = {}
    for k in kids:
        seen.setdefault((k["group_id"], k.get("group_index")), []).append(k.get("code"))
    for (gid, idx), codes in seen.items():
        if len(codes) > 1:
            found["G2"].append(f"{(by_id.get(gid) or {}).get('code') or gid}#{idx}: {codes}")

    # G3/G4 — rencana alokasi ⇔ baris payments; Σ baris + titipan + titipan dikembalikan = nominal.
    for p in gps:
        if p.get("state") != "applied":
            continue
        ref = f"{p.get('group_code') or p.get('group_id')}/{p['id']}"
        plan = p.get("plan") or []
        psum = sum(money(ln.get("amount")) for ln in plan)
        amount, kind = money(p.get("amount")), p.get("kind")
        if kind == "receipt":
            # titipan_reversed (L-18): titipan yang ikut dibalik oleh pembalik salah catat.
            if (psum + money(p.get("unapplied_amount")) + money(p.get("titipan_refunded"))
                    + money(p.get("titipan_reversed")) != amount):
                found["G3"].append(f"{ref}: Σ baris {psum} + titipan {money(p.get('unapplied_amount'))} + "
                                   f"dikembalikan {money(p.get('titipan_refunded'))} + dibalik "
                                   f"{money(p.get('titipan_reversed'))} ≠ {amount}")
        elif kind == "reversal":  # L-18: nominal (negatif) = Σ baris negatif − titipan yang dibalik
            if psum - money(p.get("titipan_reversed")) != amount:
                found["G3"].append(f"{ref}: pembalik Σ baris {psum} − titipan {money(p.get('titipan_reversed'))} "
                                   f"≠ {amount}")
        elif kind == "refund" and p.get("source") == "titipan":
            src = next((x for x in gps if x["id"] == p.get("source_id")), None)
            if not src or p["id"] not in (src.get("titipan_refunds") or []):
                found["G3"].append(f"{ref}: refund titipan tak tercatat di penerimaan sumber {p.get('source_id')}")
        elif kind == "refund" and psum != amount:
            found["G3"].append(f"{ref}: Σ baris refund {psum} ≠ {amount}")
        elif kind == "reallocation":
            if amount != 0 or psum != 0:
                found["G4"].append(f"{ref}: realokasi tidak berpasangan (nominal {amount}, Σ baris {psum})")
            if p.get("receipt_no"):
                found["G4"].append(f"{ref}: realokasi berkwitansi {p.get('receipt_no')}")
        for ln in plan:
            key = f"gp:{p['id']}:{ln.get('line_no')}"
            row = row_by_key.get(key)
            if not row:
                found["G3"].append(f"{ref}: baris {ln.get('line_no')} tanpa payments ({key})")
                continue
            if row.get("booking_id") != ln.get("booking_id") or money(row.get("amount")) != money(ln.get("amount")):
                found["G3"].append(f"{ref}: baris {ln.get('line_no')} beda dengan payments {row.get('id')}")
            kid = kid_by_id.get(row.get("booking_id")) or {}
            if row.get("group_line") and key not in (kid.get("group_lines") or []):
                found["G3"].append(f"{ref}: baris {ln.get('line_no')} belum di-$inc ke {kid.get('code')}")
            if kind == "reallocation" and row.get("cash_effect") != "none":
                found["G4"].append(f"{ref}: baris realokasi {row.get('id')} ber-kas ({row.get('cash_effect')})")
    for r in rows:
        if r.get("group_payment_id") not in gp_ids:
            found["G3"].append(f"payments {r.get('id')}: group_payment_id {r.get('group_payment_id')} tak ada")

    # G5 / G14 — tak ada angka turunan & token tersimpan di dokumen grup.
    for g in groups:
        bad = [f for f in DERIVED_FIELDS if f in g]
        if bad:
            found["G5"].append(f"{g.get('code')}: {bad}")
        if "public_token" in g:
            found["G14"].append(f"{g.get('code')}: public_token tersimpan")
        if g.get("state") == "active" and money(g.get("public_token_version")) < 1:
            found["G14"].append(f"{g.get('code')}: public_token_version {g.get('public_token_version')!r}")

    open_inv = await db.invoices.find({"status": {"$in": list(OPEN_INVOICE)}, "archived": {"$ne": True},
                                       "type": {"$ne": "cancellation_fee"},
                                       "$or": [{"scope": "group"}, {"booking_id": {"$in": list(kid_by_id)}}]},
                                      {"_id": 0, "id": 1, "number": 1, "scope": 1, "group_id": 1,
                                       "booking_id": 1}).to_list(None) if kids or groups else []
    other = await _find_in(db, "payments", "booking_id", [k["id"] for k in kids if k["group_id"] in fin],
                           {"group_payment_id": {"$in": [None, ""]}},
                           {"_id": 0, "id": 1, "booking_id": 1, "amount": 1})
    for gid in sorted(fin):
        g, ks = by_id[gid], kids_by.get(gid, [])
        code = g.get("code")
        holds = [k for k in ks if k.get("status") == "hold"]
        # G6 — satu batas hold untuk semua anak hold.
        gh = _dt(g.get("hold_expires_at"))
        for k in holds:
            if gh is None or _dt(k.get("hold_expires_at")) != gh:
                found["G6"].append(f"{code}/{k.get('code')}: {k.get('hold_expires_at')} ≠ {g.get('hold_expires_at')}")
        # G7 — gerbang DP serentak.
        if holds and not busy(g):
            if all(money(k.get("paid_amount")) >= _dp_of(k) for k in holds):
                found["G7"].append(f"{code}: DP semua unit hold terpenuhi tetapi {len(holds)} unit masih hold")
            mixed = [k.get("code") for k in ks if k.get("status") in ("confirmed", "ongoing", "completed")]
            if mixed:
                found["G7"].append(f"{code}: campuran hold ({len(holds)}) & terkonfirmasi {mixed[:3]}")
        # G8 — invoice grup terbuka ⇔ tak ada invoice unit non-denda terbuka; maksimal satu invoice grup terbuka.
        gi = [i for i in open_inv if i.get("scope") == "group" and i.get("group_id") == gid]
        ui = [i for i in open_inv if i.get("scope") != "group" and i.get("booking_id") in {k["id"] for k in ks}]
        if len(gi) > 1:
            found["G8"].append(f"{code}: {len(gi)} invoice grup terbuka {[i.get('number') for i in gi]}")
        if gi and ui:
            found["G8"].append(f"{code}: invoice grup {gi[0].get('number')} & invoice unit {ui[0].get('number')} terbuka")
        # G9 — anak batal: uang tertahan ≤ denda.
        for k in ks:
            if k.get("status") == "cancelled" and money(k.get("paid_amount")) > money(k.get("cancellation_fee")):
                found["G9"].append(f"{code}/{k.get('code')}: terbayar {money(k.get('paid_amount'))} > denda "
                                   f"{money(k.get('cancellation_fee'))}")
        # G11 — anak aktif tak punya pembayaran di luar jalur grup (denda anak batal boleh).
        st = {k["id"]: k.get("status") for k in ks}
        for r in other:
            if r.get("booking_id") in st and st[r["booking_id"]] != "cancelled":
                found["G11"].append(f"{code}: payments {r.get('id')} ({money(r.get('amount'))}) tanpa group_payment_id")
        # G12 — kas grup = Σ baris ber-kas + titipan (hanya bila semua penerimaan sudah diterapkan).
        mine = gps_by.get(gid, [])
        if mine and all(p.get("state") == "applied" for p in mine):
            cash = sum(money(p.get("amount")) for p in mine if p.get("kind") in ("receipt", "refund", "reversal"))
            ids = {p["id"] for p in mine}
            lines = sum(money(r.get("amount")) for r in rows
                        if r.get("group_payment_id") in ids and r.get("cash_effect") != "none")
            titip = sum(money(p.get("unapplied_amount")) for p in mine if p.get("kind") == "receipt")
            if cash != lines + titip:
                found["G12"].append(f"{code}: kas {cash} ≠ baris {lines} + titipan {titip}")
        # G13 — sopir/armada tidak dobel antar-unit grup.
        live = [k for k in ks if k.get("status") not in ("cancelled", "completed")]
        for i, a in enumerate(live):
            for b in live[i + 1:]:
                sa, ea, sb, eb = (_dt(a.get("start_datetime")), _dt(a.get("end_datetime")),
                                  _dt(b.get("start_datetime")), _dt(b.get("end_datetime")))
                if not (sa and ea and sb and eb) or not (sa < eb and sb < ea):
                    continue
                if a.get("driver_id") and a.get("driver_id") == b.get("driver_id"):
                    found["G13"].append(f"{code}: sopir sama {a.get('code')}×{b.get('code')}")
                if a.get("vehicle_id") and a.get("vehicle_id") == b.get("vehicle_id"):
                    found["G13"].append(f"{code}: armada sama {a.get('code')}×{b.get('code')}")
        # G15 — waktu ber-zona (anak & batas hold).
        for k in ks:
            for f in ("start_datetime", "end_datetime"):
                if k.get(f) and not _TZ.search(str(k[f])):
                    found["G15"].append(f"{code}/{k.get('code')}.{f}={k[f]}")
        if g.get("hold_expires_at") and not _TZ.search(str(g["hold_expires_at"])):
            found["G15"].append(f"{code}.hold_expires_at={g['hold_expires_at']}")
        # G16 — paket: Σ porsi = harga paket; base unit aktif = porsinya.
        if g.get("pricing_mode") == "package":
            tot = sum(money(k.get("package_share")) for k in ks)
            if tot != money(g.get("package_total")):
                found["G16"].append(f"{code}: Σ porsi {tot} ≠ paket {money(g.get('package_total'))}")
            for k in ks:
                if k.get("status") != "cancelled" and money(k.get("base_price")) != money(k.get("package_share")):
                    found["G16"].append(f"{code}/{k.get('code')}: base {money(k.get('base_price'))} ≠ porsi "
                                        f"{money(k.get('package_share'))}")

    # G15 — tanggal kas penerimaan ber-zona & business_date = tanggal WIB.
    for p in gps:
        if p.get("paid_at") and not _TZ.search(str(p["paid_at"])):
            found["G15"].append(f"{p['id']}.paid_at={p['paid_at']}")
        elif p.get("paid_at") and p.get("business_date") and p["business_date"] != _wib(p["paid_at"]):
            found["G15"].append(f"{p['id']}: business_date {p['business_date']} ≠ {_wib(p['paid_at'])}")

    # G10 — macet (lewat batas penyapu) atau perlu ditinjau manusia.
    for g in groups:
        if g.get("state") == "creating" and str(g.get("created_at") or "") < stale:
            found["G10"].append(f"{g.get('code')}: grup macet di 'creating'")
    for p in gps:
        if p.get("state") == "needs_review":
            found["G10"].append(f"{p.get('group_code')}/{p['id']}: pembayaran perlu ditinjau ({p.get('error') or '-'})")
        elif p.get("state") == "planned" and str(p.get("created_at") or "") < stale:
            found["G10"].append(f"{p.get('group_code')}/{p['id']}: pembayaran macet 'planned'")
    async for op in db.group_ops.find({"state": {"$in": ["planned", "applying", "needs_review"]}},
                                      {"_id": 0, "id": 1, "group_code": 1, "state": 1, "created_at": 1, "error": 1}):
        if op.get("state") == "needs_review" or str(op.get("created_at") or "") < stale:
            found["G10"].append(f"{op.get('group_code')}/{op['id']}: operasi {op['state']} ({op.get('error') or '-'})")

    # Kepatuhan skema — dokumen yang AKAN ditolak bila validator dinaikkan ke `error`.
    for name, schema in SCHEMAS.items():
        async for d in db[name].find({"$nor": [{"$jsonSchema": schema}]}, {"_id": 0, "id": 1}):
            found["schema"].append(f"{name}:{d.get('id')}")

    counts = {k: len(v) for k, v in found.items()}
    return {"counts": counts, "samples": {k: v[:sample] for k, v in found.items()},
            "groups_checked": len(groups), "ok": not any(counts.values())}
