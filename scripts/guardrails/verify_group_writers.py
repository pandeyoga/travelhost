#!/usr/bin/env python3
"""INV-GROUP-01 — Penulis tunggal data booking MULTI-UNIT (grup GRP-xxxx), audit 2026-12-16 H-20.

Kelas bug yang dicegah: angka & status grup hanya benar bila SEMUA tulis lewat modul grup yang memegang
`active_op` (lease H-08), rencana tersimpan, CAS, dan kunci idempoten (grup-spek §4 "penulis tunggal").
Satu `update_one` langsung dari router/servis lain ke `booking_groups`/`group_payments`/`group_ops` (dulu:
routers/quotations.py menulis `booking_groups.quotation_id`) atau penulisan penanda baris grup di
`bookings`/`payments` dari luar `payments_core.post_group_line` = jalur kedua yang tak dijaga lease/CAS →
`paid_amount` naik dua kali, rencana alokasi ≠ baris, gerbang DP tidak serentak — semuanya lolos HTTP 200.

Aturan (STATIK, AST — tidak butuh DB/backend):
  (1) Tulis/struktur koleksi grup (`booking_groups`, `group_payments`, `group_ops`: insert/update/replace/
      delete/find_one_and_*/bulk_write/drop/create_index, `create_collection`/`collMod`, `$out`/`$merge`)
      HANYA di modul grup: services/booking_groups.py, group_ops.py, group_docs.py, group_public.py,
      group_integrity.py (validator) dan migrasi (services/migrations.py, scripts/migrate_*.py).
  (2) Field tautan grup pada `bookings` (`group_id`, `group_code`, `group_index`, `group_finance_mode`,
      `group_op_id`, `package_share`, `package_weight`) hanya ditulis modul grup/migrasi.
  (3) Penanda baris pembayaran grup — `bookings.group_lines` dan `payments.group_line` /
      `group_payment_id` / `group_op_id` — HANYA ditulis `services/payments_core.post_group_line`
      (baris unik dulu, lalu `$inc` sekali ber-penanda).
Pengecualian aman-by-design didaftarkan eksplisit di ALLOW (berkas::fungsi → alasan). Tes dikecualikan.
Penjaga menguji dirinya sendiri dulu (sumber sintetis wajib MERAH) — anti hijau-palsu bila AST berubah.
"""
import ast
import os
import re
import sys

sys.path.insert(0, os.path.dirname(__file__))
from _common import BACKEND, ROOT, Guard  # noqa: E402

GROUP_COLLECTIONS = {"booking_groups", "group_payments", "group_ops"}
WRITE_METHODS = {"insert_one", "insert_many", "update_one", "update_many", "replace_one", "delete_one",
                 "delete_many", "find_one_and_update", "find_one_and_replace", "find_one_and_delete",
                 "bulk_write", "drop", "rename", "create_index", "create_indexes", "drop_index", "drop_indexes"}
STRUCT_CALLS = {"create_collection", "drop_collection"}
# arg yang berisi DOKUMEN yang ditulis (bukan filter) per metode
DOC_ARG = {"insert_one": 0, "insert_many": 0, "update_one": 1, "update_many": 1, "replace_one": 1,
           "find_one_and_update": 1, "find_one_and_replace": 1}
BOOKING_GROUP_FIELDS = {"group_id", "group_code", "group_index", "group_finance_mode", "group_op_id",
                        "package_share", "package_weight"}
LINE_MARKERS = {"bookings": {"group_lines"}, "payments": {"group_line", "group_payment_id", "group_op_id"}}
LINE_WRITER = "backend/services/payments_core.py::post_group_line"

GROUP_MODULES = {"backend/services/booking_groups.py", "backend/services/group_ops.py",
                 "backend/services/group_docs.py", "backend/services/group_public.py",
                 "backend/services/group_integrity.py", "backend/services/migrations.py"}
MIGRATION_RE = re.compile(r"^scripts/migrate_[\w]+\.py$")
TEST_RE = re.compile(r"(^|/)(tests?/|test_[^/]*\.py$|[^/]*_test\.py$|backend_test[^/]*\.py$|conftest\.py$)")

# Pengecualian aman-by-design: "berkas::fungsi" → alasan (WAJIB beralasan).
ALLOW = {}


def _rel(path) -> str:
    return str(path.relative_to(ROOT)).replace(os.sep, "/")


def _consts(tree) -> dict:
    """Konstanta string tingkat modul (mis. `RUNS = "integrity_runs"`) → nama koleksi dinamis sederhana."""
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    out[t.id] = node.value.value
    return out


def _coll_of(node, consts) -> str:
    """Nama koleksi dari penerima `X.coll` / `X["coll"]` / `X[CONST]` / `X.get_collection("coll")`."""
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):
        sl = node.slice
        if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
            return sl.value
        if isinstance(sl, ast.Name):
            return consts.get(sl.id, "")
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get_collection" \
            and node.args and isinstance(node.args[0], ast.Constant):
        return str(node.args[0].value)
    return ""


def _dict_keys(node) -> set:
    keys = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Dict):
            keys |= {k.value for k in sub.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    return keys


def _str_values(node) -> set:
    return {s.value for s in ast.walk(node) if isinstance(s, ast.Constant) and isinstance(s.value, str)}


def _doc_arg(call, method):
    idx = DOC_ARG.get(method)
    if idx is None:
        return None
    if len(call.args) > idx:
        return call.args[idx]
    for kw in call.keywords:
        if kw.arg in ("document", "update", "replacement", "documents"):
            return kw.value
    return None


def _doc_keys(doc, scope) -> set:
    """Kunci dokumen yang ditulis; `insert_one(dict(doc))` / `insert_one(doc)` → kunci literal yang
    di-assign ke `doc` di fungsi yang sama (pola umum: susun dokumen dulu, tulis kemudian)."""
    if isinstance(doc, ast.Call) and isinstance(doc.func, ast.Name) and doc.func.id == "dict" and doc.args:
        doc = doc.args[0]
    if isinstance(doc, ast.Name) and scope is not None:
        keys = set()
        for node in ast.walk(scope):
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == doc.id for t in node.targets):
                keys |= _dict_keys(node.value)
        return keys
    return _dict_keys(doc)


def scan_source(rel: str, src: str) -> list:
    """Return [(lineno, pesan)] pelanggaran INV-GROUP-01 dalam satu berkas."""
    tree = ast.parse(src)
    consts = _consts(tree)
    group_ok = rel in GROUP_MODULES or bool(MIGRATION_RE.match(rel))
    out = []

    def visit(node, func, scope):
        for child in ast.iter_child_nodes(node):
            is_fn = isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            if isinstance(child, ast.Call):
                check(child, func, scope)
            visit(child, child.name if is_fn else func, child if is_fn else scope)

    def allowed(func) -> bool:
        return f"{rel}::{func}" in ALLOW

    def check(call, func, scope):
        f = call.func
        if not isinstance(f, ast.Attribute):
            return
        where = f"{rel}::{func or '<modul>'}"
        method = f.attr
        if method in STRUCT_CALLS and call.args and isinstance(call.args[0], ast.Constant) \
                and call.args[0].value in GROUP_COLLECTIONS and not group_ok and not allowed(func):
            out.append((call.lineno, f"{where}: `{method}('{call.args[0].value}')` di luar modul grup"))
            return
        if method == "command" and len(call.args) >= 2 and isinstance(call.args[1], ast.Constant) \
                and call.args[1].value in GROUP_COLLECTIONS and not group_ok and not allowed(func):
            out.append((call.lineno, f"{where}: perintah DB pada `{call.args[1].value}` di luar modul grup"))
            return
        if method == "aggregate" and call.args:
            for d in ast.walk(call.args[0]):
                if not isinstance(d, ast.Dict):
                    continue
                for k, v in zip(d.keys, d.values):
                    if isinstance(k, ast.Constant) and k.value in ("$out", "$merge") \
                            and _str_values(v) & GROUP_COLLECTIONS and not group_ok and not allowed(func):
                        out.append((call.lineno, f"{where}: aggregate {k.value} ke koleksi grup di luar modul grup"))
            return
        if method not in WRITE_METHODS:
            return
        coll = _coll_of(f.value, consts)
        if coll in GROUP_COLLECTIONS:
            if not group_ok and not allowed(func):
                out.append((call.lineno, f"{where}: `{coll}.{method}` — koleksi grup hanya ditulis modul grup "
                                         "(services/booking_groups|group_ops|group_docs|group_public)"))
            return
        doc = _doc_arg(call, method)
        if doc is None:
            return
        keys = _doc_keys(doc, scope)
        markers = keys & LINE_MARKERS.get(coll, set())
        if markers and where != LINE_WRITER and not allowed(func):
            out.append((call.lineno, f"{where}: menulis penanda baris grup {sorted(markers)} ke `{coll}` — "
                                     "hanya payments_core.post_group_line (baris unik dulu, lalu $inc sekali)"))
        if coll == "bookings" and keys & BOOKING_GROUP_FIELDS and not group_ok and not allowed(func):
            out.append((call.lineno, f"{where}: menulis tautan grup {sorted(keys & BOOKING_GROUP_FIELDS)} ke "
                                     "`bookings` di luar modul grup"))

    visit(tree, None, tree)
    return out


def _files():
    roots = [BACKEND, ROOT / "scripts", ROOT / "deploy"]
    for root in roots:
        if not root.exists():
            continue
        for p in sorted(root.rglob("*.py")):
            rel = _rel(p)
            if "/guardrails/" in rel or "node_modules" in rel or TEST_RE.search(rel):
                continue
            yield p, rel


SELFTEST = {
    # sumber sintetis → jumlah pelanggaran MINIMAL yang wajib ditangkap
    "backend/routers/_sintetis.py": ('async def f(db):\n'
                                     '    await db.booking_groups.update_one({"id": 1}, {"$set": {"x": 1}})\n'
                                     '    await db["group_payments"].insert_one({"id": 2})\n'
                                     '    await db.bookings.update_one({"id": 3}, {"$push": {"group_lines": "k"}})\n'
                                     '    row = {"id": 4, "group_payment_id": "g"}\n'
                                     '    await db.payments.insert_one(dict(row))\n'
                                     '    await db.bookings.update_many({"x": 1}, {"$set": {"group_code": "GRP"}})\n'
                                     '    await db.x.aggregate([{"$merge": {"into": "group_ops"}}])\n', 6),
    "backend/services/booking_groups.py": ('async def f(db):\n'
                                           '    await db.booking_groups.update_one({"id": 1}, {"$set": {"x": 1}})\n', 0),
}


def main() -> int:
    g = Guard("INV-GROUP-01", "Penulis tunggal data multi-unit (koleksi grup & penanda baris grup)")
    for rel, (src, want) in SELFTEST.items():  # (0) penjaga harus menggigit — anti hijau-palsu
        g.bump()
        got = len(scan_source(rel, src))
        if (want and got < want) or (not want and got):
            g.add(f"SELF-TEST: sumber sintetis {rel} menghasilkan {got} pelanggaran (harus "
                  f"{'≥ ' + str(want) if want else '0'}) — detektor AST rusak, perbaiki penjaga dulu.")
    writers = 0
    for path, rel in _files():
        try:
            src = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if not any(c in src for c in GROUP_COLLECTIONS) and "group_" not in src:
            continue
        try:
            found = scan_source(rel, src)
        except SyntaxError as exc:
            g.add(f"{rel}: tak bisa di-parse ({exc}) — penjaga tak bisa memastikan penulis grup")
            continue
        g.bump()
        for lineno, msg in found:
            g.add(f"{msg} (baris {lineno})")
        if rel in GROUP_MODULES:
            writers += src.count("booking_groups.") + src.count("group_payments.") + src.count("group_ops.")
    # (registry) anchor anti-regresi: penulis tunggal penanda baris grup harus tetap ada & tetap menulisnya.
    g.bump()
    pc = (BACKEND / "services" / "payments_core.py").read_text(encoding="utf-8")
    if "async def post_group_line(" not in pc or '"group_lines"' not in pc:
        g.add("REGISTRY: services/payments_core.post_group_line hilang / tak lagi menulis `group_lines` — "
              "perbarui LINE_WRITER & pastikan $inc ber-penanda tetap satu pintu.")
    g.bump()
    if not writers:
        g.add("REGISTRY: modul grup tak terdeteksi menulis koleksi grup — pemindaian salah sasaran (hijau-palsu).")
    return g.finish()


if __name__ == "__main__":
    sys.exit(main())
