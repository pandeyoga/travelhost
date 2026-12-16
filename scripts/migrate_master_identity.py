#!/usr/bin/env python3
"""migrate_master_identity.py — rapikan IDENTITAS data master lama (audit 2026-12-16: L-59, L-54, S-10).

DEFAULT = DRY-RUN: hanya MELAPORKAN. Tidak ada yang ditulis tanpa `--apply`, dan bahkan dengan
`--apply` skrip ini TIDAK PERNAH menggabung (merge) dokumen — penggabungan pelanggan/percakapan
ganda adalah keputusan manusia (riwayat, piutang, dan nomor dokumen ikut berpindah).

Yang diperiksa / (dengan --apply) diperbaiki secara aman:
  1. customers.phone_normalized dihitung ulang dengan aturan baru (NFKC, digit lebar-penuh, `0062…`,
     `+62 0…`). Bila hasilnya bentrok dengan pelanggan lain → TIDAK ditulis, dilaporkan sebagai
     kandidat gabung.
  2. customers/leads.email → huruf kecil; email sama beda kapitalisasi dilaporkan (kandidat gabung).
  3. leads.phone_normalized dihitung ulang.
  4. conversations (WhatsApp): `contact_phone_normalized` diisi. Bila satu nomor punya >1 percakapan,
     kunci HANYA dipasang di percakapan terbaru (indeks unik), sisanya dilaporkan (kandidat gabung).
  5. messages: `wa_message_id` masuk yang ganda (memblokir indeks unik) → laporan.
  6. drivers.user_id ganda (memblokir indeks unik) → laporan; akun peran driver yang belum tertaut →
     kandidat via telepon ter-normalisasi UNIK (ditautkan dengan --apply) dan via NAMA (laporan saja,
     tidak pernah ditautkan otomatis — itulah celah S-10).

Pakai (dari root repo):
  MONGO_URL=... DB_NAME=... python scripts/migrate_master_identity.py            # laporan
  MONGO_URL=... DB_NAME=... python scripts/migrate_master_identity.py --apply    # perbaikan aman
  tambahkan --json untuk keluaran mesin.
Jalankan SEBELUM restart backend versi baru agar indeks unik baru (services/master_data.py) terbentuk.
"""
import argparse
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from pymongo import MongoClient  # noqa: E402
from pymongo.errors import DuplicateKeyError  # noqa: E402

from services.identity import normalize_email, normalize_phone  # noqa: E402


def _groups(pairs):
    g = defaultdict(list)
    for key, item in pairs:
        if key:
            g[key].append(item)
    return {k: v for k, v in g.items() if len(v) > 1}


def run(db, apply=False):
    rep = {"apply": apply}

    # 1–2. customers -------------------------------------------------------------------------
    custs = list(db.customers.find({}, {"_id": 0, "id": 1, "name": 1, "phone": 1, "phone_normalized": 1,
                                        "email": 1, "archived": 1}))
    phone_changes, phone_conflicts = [], []
    new_norm = {c["id"]: normalize_phone(c.get("phone")) for c in custs}
    owner = defaultdict(list)
    for c in custs:
        if new_norm[c["id"]]:
            owner[new_norm[c["id"]]].append(c["id"])
    for c in custs:
        n = new_norm[c["id"]]
        if n and n != (c.get("phone_normalized") or ""):
            if len(owner[n]) > 1:
                phone_conflicts.append({"id": c["id"], "name": c.get("name"), "phone": c.get("phone"),
                                        "normalized": n, "shared_with": [x for x in owner[n] if x != c["id"]]})
                continue
            phone_changes.append({"id": c["id"], "from": c.get("phone_normalized"), "to": n})
            if apply:
                try:
                    db.customers.update_one({"id": c["id"]}, {"$set": {"phone_normalized": n}})
                except DuplicateKeyError:
                    phone_conflicts.append({"id": c["id"], "normalized": n, "shared_with": ["(indeks)"]})
    rep["customers_phone_normalized_changes"] = phone_changes
    rep["customers_merge_candidates_phone"] = [
        {"normalized": k, "customers": [{"id": c["id"], "name": c.get("name"), "phone": c.get("phone"),
                                         "archived": bool(c.get("archived"))} for c in v]}
        for k, v in _groups((new_norm[c["id"]], c) for c in custs).items()]
    email_changes = [{"id": c["id"], "from": c.get("email"), "to": normalize_email(c.get("email"))}
                     for c in custs if c.get("email") and c.get("email") != normalize_email(c.get("email"))]
    if apply:
        for ch in email_changes:
            db.customers.update_one({"id": ch["id"]}, {"$set": {"email": ch["to"]}})
    rep["customers_email_lowercased"] = email_changes
    rep["customers_merge_candidates_email"] = [
        {"email": k, "customers": [{"id": c["id"], "name": c.get("name")} for c in v]}
        for k, v in _groups((normalize_email(c.get("email")), c) for c in custs).items()]

    # 3. leads ---------------------------------------------------------------------------------
    lead_changes = []
    for ld in db.leads.find({}, {"_id": 0, "id": 1, "phone": 1, "phone_normalized": 1, "email": 1}):
        patch = {}
        n = normalize_phone(ld.get("phone"))
        if n != (ld.get("phone_normalized") or ""):
            patch["phone_normalized"] = n
        if ld.get("email") and ld["email"] != normalize_email(ld["email"]):
            patch["email"] = normalize_email(ld["email"])
        if patch:
            lead_changes.append({"id": ld["id"], **patch})
            if apply:
                db.leads.update_one({"id": ld["id"]}, {"$set": patch})
    rep["leads_identity_changes"] = lead_changes

    # 4. conversations ------------------------------------------------------------------------
    convs = list(db.conversations.find({"channel": "whatsapp"},
                                       {"_id": 0, "id": 1, "contact_phone": 1, "contact_phone_normalized": 1,
                                        "contact_name": 1, "last_message_at": 1, "customer_id": 1,
                                        "lead_id": 1}))
    by_norm = defaultdict(list)
    for cv in convs:
        n = normalize_phone(cv.get("contact_phone"))
        if n:
            by_norm[n].append(cv)
    keyed, merge_conv = [], []
    for n, lst in by_norm.items():
        lst.sort(key=lambda x: x.get("last_message_at") or "", reverse=True)
        holder = next((x for x in lst if x.get("contact_phone_normalized") == n), lst[0])
        if holder.get("contact_phone_normalized") != n:
            keyed.append({"id": holder["id"], "normalized": n})
            if apply:
                try:
                    db.conversations.update_one({"id": holder["id"]}, {"$set": {"contact_phone_normalized": n}})
                except DuplicateKeyError:
                    pass
        if len(lst) > 1:
            merge_conv.append({"normalized": n, "keep": holder["id"],
                               "others": [{"id": x["id"], "contact_phone": x.get("contact_phone"),
                                           "last_message_at": x.get("last_message_at")}
                                          for x in lst if x["id"] != holder["id"]]})
    rep["conversations_key_backfill"] = keyed
    rep["conversations_merge_candidates"] = merge_conv

    # 5. messages -----------------------------------------------------------------------------
    dup_msgs = list(db.messages.aggregate([
        {"$match": {"direction": "in", "wa_message_id": {"$gt": ""}}},
        {"$group": {"_id": "$wa_message_id", "n": {"$sum": 1}, "ids": {"$push": "$id"}}},
        {"$match": {"n": {"$gt": 1}}}]))
    rep["messages_duplicate_inbound_wa_message_id"] = [{"wa_message_id": d["_id"], "message_ids": d["ids"]}
                                                       for d in dup_msgs]

    # 6. drivers ↔ akun -----------------------------------------------------------------------
    drivers = list(db.drivers.find({}, {"_id": 0, "id": 1, "name": 1, "phone": 1, "user_id": 1, "archived": 1}))
    rep["drivers_duplicate_user_id"] = [
        {"user_id": k, "drivers": [d["id"] for d in v]}
        for k, v in _groups((d.get("user_id"), d) for d in drivers).items()]
    linked = {d.get("user_id") for d in drivers if d.get("user_id")}
    users = list(db.users.find({"role": "driver"}, {"_id": 0, "id": 1, "name": 1, "phone": 1, "status": 1}))
    user_norm_count = defaultdict(int)
    for u in users:
        if normalize_phone(u.get("phone")):
            user_norm_count[normalize_phone(u.get("phone"))] += 1
    free = [d for d in drivers if not d.get("user_id") and not d.get("archived")]
    link_phone, link_name, unmatched = [], [], []
    for u in users:
        if u["id"] in linked:
            continue
        n = normalize_phone(u.get("phone"))
        cands = [d for d in free if n and normalize_phone(d.get("phone")) == n]
        if len(cands) == 1 and user_norm_count[n] == 1:
            link_phone.append({"user_id": u["id"], "user": u.get("name"), "driver_id": cands[0]["id"],
                               "driver": cands[0].get("name")})
            if apply:
                try:
                    res = db.drivers.update_one({"id": cands[0]["id"], "user_id": {"$in": [None, ""]}},
                                                {"$set": {"user_id": u["id"], "user_linked_via": "migration_phone"}})
                    if res.modified_count:
                        free = [d for d in free if d["id"] != cands[0]["id"]]
                except DuplicateKeyError:
                    pass
            continue
        by_name = [d["id"] for d in free if (d.get("name") or "").strip().lower() == (u.get("name") or "").strip().lower()]
        if by_name:
            link_name.append({"user_id": u["id"], "user": u.get("name"), "driver_ids_same_name": by_name,
                              "note": "TAUTKAN MANUAL di form Driver (nama bukan bukti identitas)"})
        else:
            unmatched.append({"user_id": u["id"], "user": u.get("name"), "status": u.get("status")})
    rep["driver_accounts_link_by_unique_phone"] = link_phone
    rep["driver_accounts_name_only_candidates"] = link_name
    rep["driver_accounts_unlinked"] = unmatched
    return rep


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="tulis perbaikan AMAN (tanpa merge)")
    ap.add_argument("--json", action="store_true", help="keluaran JSON")
    args = ap.parse_args()
    url = os.environ.get("MONGO_URL")
    name = os.environ.get("DB_NAME")
    if not url or not name:
        sys.exit("Set MONGO_URL dan DB_NAME")
    rep = run(MongoClient(url)[name], apply=args.apply)
    if args.json:
        print(json.dumps(rep, indent=2, ensure_ascii=False, default=str))
        return
    print(f"== Identitas data master ({'APPLY' if args.apply else 'DRY-RUN — tidak ada yang ditulis'}) ==")
    for key, val in rep.items():
        if key == "apply":
            continue
        n = len(val) if isinstance(val, list) else val
        print(f"- {key}: {n}")
        for row in (val if isinstance(val, list) else [])[:20]:
            print(f"    {json.dumps(row, ensure_ascii=False, default=str)}")
        if isinstance(val, list) and len(val) > 20:
            print(f"    … {len(val) - 20} lagi (pakai --json)")


if __name__ == "__main__":
    main()
