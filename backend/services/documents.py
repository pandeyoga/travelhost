"""services/documents.py — konteks & PDF invoice (DP / pelunasan / penuh) dan kwitansi.
Angka selalu dari booking + payments (satu sumber), tampilan dari doc_layout, naskah dari doc_script.
"""
from datetime import datetime, timedelta, timezone

from pymongo.errors import DuplicateKeyError

from core_utils import money, new_id, now_iso
from services import doc_layout as dl
from services.geo import BUSINESS_TZ, parse_iso
from services import doc_script as ds
from services import pdf_layout as pl

KIND_CODE = {"dp": "INVOICE_DP", "settlement": "INVOICE_SETTLEMENT", "full": "INVOICE"}
KIND_LABEL = {"dp": "Uang Muka (DP)", "settlement": "Pelunasan", "full": "Tagihan Penuh"}
CANCEL_FEE_LABEL = "Denda Pembatalan"
OPEN_STATUS = ("draft", "sent", "partial")  # tagihan yang masih bisa ditagih/dikirim
ROLE_LABEL = {"owner": "Pemilik", "ops_admin": "Admin Operasional", "marketing_admin": "Admin Marketing", "driver": "Driver"}
KIND_RULE = {"dp": "invoice_dp", "settlement": "invoice_settlement", "full": "invoice"}
METHOD_LABEL = {"transfer": "Transfer bank", "cash": "Tunai", "qris": "QRIS", "ewallet": "E-wallet", "card": "Kartu",
                "other": "Lainnya", "refund": "Pengembalian"}
TYPE_LABEL = {"dp": "Uang muka (DP)", "settlement": "Pelunasan", "full": "Pembayaran penuh", "penalty": "Denda",
              "refund": "Pengembalian", "pph23": "Potongan PPh 23", "reversal": "Pembalik salah catat"}
INVOICE_CONFIG_DEFAULT = {
    "dp_percent_default": 30, "dp_due_days": 3, "settlement_due_days": 7, "settlement_due_before_start_days": 1,
    "bank_accounts": [], "payment_terms": ("DP bersifat mengikat jadwal & armada. Pelunasan paling lambat H-1 keberangkatan. "
                                           "Pembatalan mengikuti kebijakan perusahaan."),
    "footer_note": "Dokumen ini diterbitkan otomatis oleh sistem dan sah tanpa tanda tangan basah.",
}
_BULAN = ["", "Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember"]
_SATUAN = ["", "satu", "dua", "tiga", "empat", "lima", "enam", "tujuh", "delapan", "sembilan", "sepuluh", "sebelas"]


def fdate(value) -> str:
    """Tanggal dokumen dalam WIB. Dulu tanggal UTC: berangkat 10 Nov 06.00 WIB tercetak
    "9 November" di invoice/kwitansi (jatuh tempo H-1 ikut mundur sehari)."""
    if not value:
        return "-"
    try:
        s = str(value)
        if len(s) == 10:  # tanggal murni (YYYY-MM-DD) — tanpa konversi zona
            d = datetime.fromisoformat(s)
        else:
            d = parse_iso(value).astimezone(BUSINESS_TZ)
        return f"{d.day} {_BULAN[d.month]} {d.year}"
    except Exception:  # noqa: BLE001
        return str(value)[:10]


def _terbilang(n: int) -> str:
    if n < 12:
        return _SATUAN[n]
    if n < 20:
        return _SATUAN[n - 10] + " belas"
    if n < 100:
        return _SATUAN[n // 10] + " puluh" + (f" {_terbilang(n % 10)}" if n % 10 else "")
    if n < 200:
        return "seratus" + (f" {_terbilang(n - 100)}" if n > 100 else "")
    if n < 1000:
        return _SATUAN[n // 100] + " ratus" + (f" {_terbilang(n % 100)}" if n % 100 else "")
    if n < 2000:
        return "seribu" + (f" {_terbilang(n - 1000)}" if n > 1000 else "")
    for div, nama in ((10 ** 12, "triliun"), (10 ** 9, "miliar"), (10 ** 6, "juta"), (1000, "ribu")):
        if n >= div:
            return _terbilang(n // div) + f" {nama}" + (f" {_terbilang(n % div)}" if n % div else "")
    return str(n)


def terbilang(v) -> str:
    n = money(v)
    if n <= 0:
        return "nol rupiah"
    return (_terbilang(n) + " rupiah").capitalize()


async def invoice_config(db) -> dict:
    doc = await db.settings.find_one({"key": "invoice_config"}, {"_id": 0}) or {}
    return {**INVOICE_CONFIG_DEFAULT, **(doc.get("value") or {})}


async def org_name(db) -> str:
    doc = await db.settings.find_one({"key": "company_info"}, {"_id": 0}) or {}
    return (doc.get("value") or {}).get("name") or "Perusahaan"


def bank_lines(accounts: list) -> list:
    return [f"{a.get('bank', '')} {a.get('account_no', '')} a.n. {a.get('account_name', '')}".strip() for a in accounts or []]


def default_due(kind: str, cfg: dict, booking: dict) -> str:
    now = datetime.now(timezone.utc)
    if kind == "dp":
        return (now + timedelta(days=int(cfg.get("dp_due_days") or 3))).isoformat()
    try:
        start = datetime.fromisoformat(str(booking.get("start_datetime")).replace("Z", "+00:00"))
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        cand = start - timedelta(days=int(cfg.get("settlement_due_before_start_days") or 1))
        if cand > now:
            return cand.isoformat()
    except Exception:  # noqa: BLE001
        pass
    return (now + timedelta(days=int(cfg.get("settlement_due_days") or 7))).isoformat()


def _route(booking: dict) -> str:
    """" · Asal → Tujuan" — tanpa asal cukup " · Tujuan" (dulu "· - → Yogyakarta")."""
    o, d = booking.get("origin") or "", booking.get("destination") or ""
    return f" · {o} → {d or '-'}" if o else (f" · {d}" if d else "")


def booking_items(booking: dict) -> list:
    """Baris rincian invoice. Bila booking punya `price_breakdown` (dihitung mesin harga:
    sewa unit, surcharge, jasa driver, tol, add-on, promo) baris itulah yang dipakai — invoice
    SAMA dengan rincian di halaman status pelanggan (dulu hanya satu baris "Sewa …").
    Selisih pembulatan dicatat sebagai baris penyesuaian."""
    breakdown = [b for b in booking.get("price_breakdown") or [] if isinstance(b, dict) and money(b.get("amount"))]
    if breakdown:
        route = _route(booking)
        items = [{"label": (str(b.get("label") or "Biaya") + (route if i == 0 else ""))[:160], "qty": 1,
                  "unit_price": money(b.get("amount")), "amount": money(b.get("amount"))}
                 for i, b in enumerate(breakdown)]
        diff = money(booking.get("total_amount") or 0) - sum(i["amount"] for i in items)
        if diff:
            items.append({"label": "Pembulatan", "qty": 1, "unit_price": diff, "amount": diff})
        return items
    items = []
    base = money(booking.get("base_price") or 0)
    label = f"Sewa {booking.get('vehicle_name') or 'armada'}" + _route(booking)
    items.append({"label": label, "qty": 1, "unit_price": base, "amount": base})
    for a in booking.get("add_ons") or []:
        if isinstance(a, dict):
            amt = money(a.get("amount") or a.get("price") or 0)
            items.append({"label": a.get("label") or a.get("name") or "Tambahan", "qty": int(a.get("qty") or 1),
                          "unit_price": amt, "amount": amt * int(a.get("qty") or 1)})
    total = money(booking.get("total_amount") or 0)
    diff = total - sum(i["amount"] for i in items)
    if diff:
        items.append({"label": "Penyesuaian / diskon" if diff < 0 else "Biaya lainnya", "qty": 1, "unit_price": diff, "amount": diff})
    return items


def kind_label(inv: dict) -> str:
    """Jenis tagihan utk PDF & caption WA. Invoice denda (type=cancellation_fee, tanpa `kind`)
    dulu tercetak "Tagihan" dan caption WA "invoice  INV-…" (label kosong)."""
    if inv.get("type") == "cancellation_fee":
        return CANCEL_FEE_LABEL
    return KIND_LABEL.get(inv.get("kind"), "Tagihan")


def invoice_items(inv: dict, booking: dict) -> list:
    """Rincian baris invoice. Denda = satu baris denda — dulu PDF denda memuat rincian sewa
    penuh (jumlahnya ≠ baris TOTAL = nominal denda)."""
    if inv.get("items"):
        return inv["items"]
    if inv.get("type") == "cancellation_fee":
        amt = money(inv.get("amount") or 0)
        return [{"label": f"{CANCEL_FEE_LABEL} booking {booking.get('code') or inv.get('booking_code') or ''}".strip(),
                 "qty": 1, "unit_price": amt, "amount": amt}]
    return booking_items(booking)


async def issuer_of(db, user_id, fallback: dict = None) -> dict:
    """Penanda tangan = PENERBIT dokumen (pembuat invoice / penerbit kwitansi), bukan pengunduh.
    Dulu invoice yang sama bertanda tangan owner bila diunduh owner, ops bila diunduh ops,
    dengan jabatan berupa kode role mentah ("ops_admin")."""
    u = (await db.users.find_one({"id": user_id}, {"_id": 0, "name": 1, "role": 1}) if user_id else None) or fallback or {}
    return {"name": u.get("name") or "", "role": ROLE_LABEL.get(u.get("role"), u.get("role") or "")}


async def _driver_name(db, booking):
    if booking.get("driver_name"):
        return booking["driver_name"]
    return "-"


async def invoice_context(db, inv: dict, booking: dict, cfg: dict, issuer: str) -> dict:
    total = money(inv.get("subtotal") or booking.get("total_amount") or 0)
    return {
        "doc_number": inv.get("number"), "date": fdate(inv.get("issued_at")), "due_date": fdate(inv.get("due_at")),
        "org_name": await org_name(db), "customer_name": inv.get("customer_name") or booking.get("customer_name"),
        "customer_phone": inv.get("customer_phone") or "-", "booking_code": booking.get("code"),
        "vehicle_name": booking.get("vehicle_name") or "-", "driver_name": await _driver_name(db, booking),
        "origin": booking.get("origin") or "-", "destination": booking.get("destination") or "-",
        "start_date": fdate(booking.get("start_datetime")), "end_date": fdate(booking.get("end_datetime")),
        "total": pl.rp(total), "dp_percent": f"{float(inv.get('dp_percent') or 0):g}%", "dp_amount": pl.rp(inv.get("dp_amount") or 0),
        "paid": pl.rp(inv.get("paid_before") or 0), "billed": pl.rp(inv.get("amount") or 0),
        "outstanding": pl.rp(inv.get("outstanding_after") or 0),
        "bank_accounts": ("\n".join(bank_lines(inv.get("bank_accounts") or cfg.get("bank_accounts")))
                          or "Silakan hubungi kami untuk informasi rekening pembayaran."),
        "terms": inv.get("terms") or cfg.get("payment_terms") or "", "notes": inv.get("notes") or "-",
        "kind_label": kind_label(inv), "issuer_name": issuer or "-",
    }


def _finish_content(content: str, inv: dict, ctx: dict, script: str) -> str:
    """Invoice LUNAS tak lagi berbunyi "Mohon melakukan pembayaran paling lambat …" (kalimat
    naskah bawaan dibuang + penanda LUNAS di atas); catatan invoice tercetak walau naskah tak
    memuat {{notes}} (dulu catatan dari formulir tak pernah muncul di PDF)."""
    if inv.get("status") == "paid":
        content = content.replace(f"Mohon melakukan pembayaran paling lambat <b>{ctx['due_date']}</b>. ", "")
        content = "<b>Status: LUNAS</b> — tagihan ini telah dibayar penuh. Terima kasih.\n\n" + content
    if inv.get("notes") and "{{notes}}" not in (script or "") and inv.get("type") != "cancellation_fee":
        content += f"\n\nCatatan: {inv['notes']}"
    return content


async def stamp_duty_note(db, layout: dict, amount) -> str:
    """L-23: dokumen bernominal di atas ambang (default Rp5 jt, UU 10/2020 — perlu dikonfirmasi ke
    konsultan) → kotak meterai di tanda tangan pertama + catatan kaki. Kosong bila tak wajib."""
    from services.finance_controls import get_controls, stamp_duty_required
    threshold = (await get_controls(db))["stamp_duty_threshold"]
    if not stamp_duty_required(amount, threshold):
        return ""
    layout.setdefault("options", {})["show_materai"] = True
    if not (layout["options"].get("materai_note") or "").strip() or layout["options"]["materai_note"] == "Bermeterai cukup":
        layout["options"]["materai_note"] = "Tempat meterai"
    return f"Dokumen bernominal di atas {pl.rp(threshold)} — wajib dibubuhi meterai."


def _join_note(*parts) -> str:
    return "<br/>".join(p for p in parts if p)


async def invoice_pdf(db, inv: dict, issuer: dict = None) -> bytes:
    booking = await db.bookings.find_one({"id": inv.get("booking_id")}, {"_id": 0}) or {}
    if inv.get("scope") == "group":  # H-07: invoice grup — kode GRP, N unit, baris per unit beku (inv.items)
        from services.group_docs import group_booking_view
        booking = await group_booking_view(db, inv)
    cfg = await invoice_config(db)
    code = KIND_CODE.get(inv.get("kind"), "INVOICE")
    layout = await dl.get_layout(db, code)
    issuer = await issuer_of(db, inv.get("created_by"), None if inv.get("created_by") else issuer)
    issuer_name = issuer.get("name") or inv.get("created_by_name") or ""
    ctx = await invoice_context(db, inv, booking, cfg, issuer_name)
    script = ds.CANCEL_FEE_SCRIPT if inv.get("type") == "cancellation_fee" else (await ds.get_script(db, code))["content"]
    content = _finish_content(ds.substitute(script, ctx), inv, ctx, script)
    amounts = {"TOTAL_BOOKING": money(inv.get("subtotal") or 0), "DP_AMOUNT": money(inv.get("dp_amount") or 0),
               "PAID_BEFORE": money(inv.get("paid_before") or 0), "BILLED": money(inv.get("amount") or 0),
               "OUTSTANDING": money(inv.get("outstanding_after") or 0)}
    items = invoice_items(inv, booking)
    rows = [[i["label"], str(i.get("qty") or 1), pl.rp(i.get("unit_price")), pl.rp(i.get("amount"))] for i in items]
    total_row = ["TOTAL", "", "", pl.rp(inv.get("subtotal") or 0)]
    meta = [("Kepada", ctx["customer_name"]), ("Telepon", ctx["customer_phone"]), ("Booking", ctx["booking_code"]),
            ("Armada", ctx["vehicle_name"]), ("Rute", f"{ctx['origin']} → {ctx['destination']}"),
            ("Jadwal", f"{ctx['start_date']} s.d. {ctx['end_date']}"), ("Jenis tagihan", ctx["kind_label"]),
            ("Tanggal terbit", ctx["date"]), ("Jatuh tempo", ctx["due_date"]), ("Status", STATUS_LABEL.get(inv.get("status"), inv.get("status")))]
    layout.setdefault("options", {})["doc_date"] = ctx["date"]
    banks = bank_lines(inv.get("bank_accounts") or cfg.get("bank_accounts")) if dl.section_visible(layout, "bank") and "{{bank_accounts}}" not in script else None
    stamp = await stamp_duty_note(db, layout, inv.get("amount") or 0)
    return pl.render_letter(
        layout, await dl.images(db, layout), title=layout["title"], doc_number=inv.get("number"), content=content,
        meta=meta if dl.section_visible(layout, "identitas") else None,
        money_rows=dl.money_rows_for(layout, amounts), item_table=(["Deskripsi", "Qty", "Harga", "Jumlah"], rows, total_row),
        bank_lines=banks, note=_join_note(cfg.get("footer_note") or "", stamp), terbilang=terbilang(inv.get("amount") or 0),
        signatures_override=dl.signatures_for(layout, issuer_name=issuer_name, issuer_position=issuer.get("role")))


STATUS_LABEL = {"draft": "Draft", "sent": "Terkirim", "partial": "Dibayar sebagian", "paid": "Lunas", "void": "Dibatalkan"}


async def paid_upto(db, pay: dict) -> int:
    """Σ pembayaran booking SAMPAI DENGAN pembayaran ini (urut paid_at). Kwitansi DP yang dicetak
    ulang setelah pelunasan dulu menampilkan total terbayar & sisa TERKINI, bukan saat itu."""
    rows = await db.payments.find({"booking_id": pay.get("booking_id"), "apply_state": {"$ne": "pending"}},
                                  {"_id": 0, "id": 1, "amount": 1, "paid_at": 1}).to_list(1000)
    rows.sort(key=lambda r: str(r.get("paid_at") or ""))  # sort stabil → urutan input utk paid_at sama
    total = 0
    for r in rows:
        total += money(r.get("amount") or 0)
        if r.get("id") == pay.get("id"):
            return total
    return total


async def receipt_context(db, pay: dict, booking: dict, issuer: str) -> dict:
    total = money(booking.get("total_amount") or 0)
    paid = await paid_upto(db, pay)
    return {
        "doc_number": pay.get("receipt_no"), "date": fdate(pay.get("receipt_issued_at") or pay.get("paid_at")),
        "org_name": await org_name(db), "customer_name": booking.get("customer_name") or "-",
        "customer_phone": pay.get("customer_phone") or "-", "booking_code": booking.get("code") or "-",
        "vehicle_name": booking.get("vehicle_name") or "-", "start_date": fdate(booking.get("start_datetime")),
        "amount": pl.rp(pay.get("amount") or 0), "amount_words": terbilang(pay.get("amount") or 0),
        "method": METHOD_LABEL.get(pay.get("method"), pay.get("method") or "-"),
        "payment_type": TYPE_LABEL.get(pay.get("type"), pay.get("type") or "Pembayaran"), "note": pay.get("note") or "-",
        "total": pl.rp(total), "paid": pl.rp(paid), "outstanding": pl.rp(max(total - paid, 0)), "issuer_name": issuer or "-",
    }


async def receipt_pdf(db, pay: dict, issuer: dict = None) -> bytes:
    booking = await db.bookings.find_one({"id": pay.get("booking_id")}, {"_id": 0}) or {}
    cust = await db.customers.find_one({"id": booking.get("customer_id")}, {"_id": 0, "phone": 1}) or {}
    pay = {**pay, "customer_phone": cust.get("phone")}
    layout = await dl.get_layout(db, "KWITANSI")
    issuer = await issuer_of(db, pay.get("receipt_issued_by"), None if pay.get("receipt_issued_by") else issuer)
    issuer_name = issuer.get("name") or pay.get("receipt_issued_by_name") or ""
    ctx = await receipt_context(db, pay, booking, issuer_name)
    script = (await ds.get_script(db, "KWITANSI"))["content"]
    content = ds.substitute(script, ctx)
    total, paid = money(booking.get("total_amount") or 0), await paid_upto(db, pay)
    amounts = {"AMOUNT": money(pay.get("amount") or 0), "TOTAL_BOOKING": total, "PAID_TOTAL": paid, "OUTSTANDING": max(total - paid, 0)}
    # Naskah bawaan sudah memuat "Telah diterima dari" & "Terbilang" → jangan dicetak dua kali.
    meta = ([] if "{{customer_name}}" in script else [("Diterima dari", ctx["customer_name"])]) + [
        ("Booking", ctx["booking_code"]), ("Armada", ctx["vehicle_name"]),
        ("Jenis pembayaran", ctx["payment_type"]), ("Tanggal", ctx["date"])]
    layout.setdefault("options", {})["doc_date"] = ctx["date"]
    cfg = await invoice_config(db)
    stamp = await stamp_duty_note(db, layout, pay.get("amount") or 0)
    return pl.render_letter(
        layout, await dl.images(db, layout), title=layout["title"], doc_number=pay.get("receipt_no"), content=content,
        meta=meta if dl.section_visible(layout, "identitas") else None, money_rows=dl.money_rows_for(layout, amounts),
        note=_join_note(cfg.get("footer_note") or "", stamp), terbilang="" if "{{amount_words}}" in script else ctx["amount_words"],
        signatures_override=dl.signatures_for(layout, issuer_name=issuer_name, issuer_position=issuer.get("role")))


async def preview_pdf(db, code: str, layout: dict, script: str, issuer: dict = None) -> bytes:
    """Pratinjau dengan data CONTOH memakai mesin cetak yang sama."""
    s = dl.sample_context(code)
    content = ds.substitute(script if script is not None else (await ds.get_script(db, code))["content"], s["ctx"])
    layout.setdefault("options", {})["doc_date"] = s["ctx"]["date"]
    meta = s["meta"] if code != "KWITANSI" else [("Diterima dari", s["ctx"]["customer_name"]), ("Booking", s["ctx"]["booking_code"]),
                                                 ("Jenis pembayaran", s["ctx"]["payment_type"]), ("Tanggal", s["ctx"]["date"])]
    return pl.render_letter(
        layout, await dl.images(db, layout), title=layout.get("title") or dl.TITLES.get(code, code) + " (CONTOH)",
        doc_number=s["ctx"]["doc_number"], content=content, meta=meta if dl.section_visible(layout, "identitas") else None,
        money_rows=dl.money_rows_for(layout, s["amounts"]),
        item_table=(["Deskripsi", "Qty", "Harga", "Jumlah"], s["items"], ["TOTAL", "", "", s["ctx"]["total"]]) if code != "KWITANSI" else None,
        bank_lines=s["ctx"]["bank_accounts"].split("\n") if code != "KWITANSI" and dl.section_visible(layout, "bank") and "{{bank_accounts}}" not in (script or "") else None,
        note="PRATINJAU dengan data contoh — bukan dokumen sah.", terbilang=s["ctx"]["amount_words"],
        signatures_override=dl.signatures_for(
            layout, issuer_name=(issuer or {}).get("name"),
            issuer_position=ROLE_LABEL.get((issuer or {}).get("role"), (issuer or {}).get("role"))))


def invoice_paid_portion(inv: dict, booking_paid) -> int:
    """SSOT alokasi: bagian pembayaran booking yang menutup invoice INI.

    Invoice menagih rentang [paid_before, paid_before + amount] dari total booking (DP lalu
    pelunasan). Dipakai sinkron status & rekonsiliasi — dulu rekonsiliasi membandingkan TIAP
    invoice dgn Σ pembayaran booking, sehingga invoice DP tampil "lebih bayar" setelah lunas.
    """
    before, amount = money(inv.get("paid_before") or 0), money(inv.get("amount") or 0)
    return max(0, min(money(booking_paid) - before, amount))


# Basis CAKUPAN invoice = uang yang PERNAH diterima untuk tagihan itu: Σ baris payments yang berlaku KECUALI
# refund pembatalan. Refund batal bukan "membatalkan pembayaran" — kewajiban turun karena pembatalan lalu
# kelebihannya dikembalikan; tagihan yang sudah lunas tetap lunas (dulu: Rekonsiliasi menampilkan invoice lunas
# booking/unit batal "kurang bayar" sebesar refund — uji E2E 2026-12-20). Pembalik salah catat (`reversal`)
# TETAP mengurangi basis: uangnya memang tidak pernah ada.
BASIS_MATCH = {"apply_state": {"$ne": "pending"}, "type": {"$ne": "refund"}}


async def _basis_for(db, booking_ids: list) -> int:
    """Σ `paid_amount` booking (sumber terbayar SSOT, sama dgn sebelumnya) + refund pembatalan dikembalikan."""
    if not booking_ids:
        return 0
    rows = await db.bookings.find({"id": {"$in": list(booking_ids)}}, {"_id": 0, "paid_amount": 1}).to_list(60)
    refunds = await db.payments.aggregate([
        {"$match": {"booking_id": {"$in": list(booking_ids)}, "type": "refund", "apply_state": {"$ne": "pending"}}},
        {"$group": {"_id": None, "t": {"$sum": {"$ifNull": ["$amount", 0]}}}}]).to_list(1)
    return sum(money(r.get("paid_amount")) for r in rows) - (money(refunds[0]["t"]) if refunds else 0)


async def paid_basis(db, inv: dict) -> int:
    """Basis pembayaran sebuah invoice (lihat BASIS_MATCH): booking-nya; invoice GRUP (scope=group, H-07) = Σ unit
    di `booking_ids` (komposisi beku saat terbit). Realokasi antar-unit tak mengubah basis grup.

    KU-01: invoice DENDA pembatalan ditutup oleh uang yang benar-benar DITAHAN (terbayar − refund), bukan oleh
    uang yang sudah diputuskan dikembalikan. Tanpa ini sisa denda yang belum dibayar dianggap lunas."""
    if inv.get("scope") == "group":
        return await _basis_for(db, inv.get("booking_ids") or [])
    if not inv.get("booking_id"):
        return 0
    if inv.get("type") == "cancellation_fee":
        b = await db.bookings.find_one({"id": inv["booking_id"]}, {"_id": 0, "paid_amount": 1}) or {}
        return money(b.get("paid_amount"))
    return await _basis_for(db, [inv["booking_id"]])


async def basis_map(db) -> dict:
    """Peta booking → {"gross", "net"} untuk pemindai massal (rekonsiliasi/sinkron status): `gross` = BASIS_MATCH
    (tanpa refund pembatalan) untuk invoice biasa; `net` = Σ semua baris (uang tertahan) untuk invoice denda."""
    is_refund = {"$eq": ["$type", "refund"]}
    amt = {"$ifNull": ["$amount", 0]}
    rows = await db.payments.aggregate([
        {"$match": {"apply_state": {"$ne": "pending"}}},
        {"$group": {"_id": "$booking_id", "net": {"$sum": amt},
                    "gross": {"$sum": {"$cond": [is_refund, 0, amt]}}}}]).to_list(None)
    return {r["_id"]: {"gross": float(r["gross"]), "net": float(r["net"])} for r in rows}


def basis_from_map(inv: dict, basis: dict) -> float:
    """Versi tanpa DB dari paid_basis untuk pemindai massal; `basis` dari `basis_map`."""
    if inv.get("scope") == "group":
        return sum(float((basis.get(b) or {}).get("gross") or 0) for b in inv.get("booking_ids") or [])
    row = basis.get(inv.get("booking_id")) or {}
    return float(row.get("net" if inv.get("type") == "cancellation_fee" else "gross") or 0)


def invoice_status_for(inv: dict, covered, *, keep_paid: bool = True) -> str:
    """L-32/R2-16: SATU aturan status invoice dari porsi bayar yang dialokasikan kepadanya (dulu sinkron
    per-pembayaran & sinkron massal punya aturan berbeda). Invoice LUNAS tidak diturunkan otomatis
    (E-09: refund pembatalan menghidupkan tagihan DP) kecuali `keep_paid=False` — dipakai pembalikan
    pembayaran yang salah catat (L-18), karena uangnya memang tidak pernah ada.

    L-32 (sisa): `sent` = BENAR-BENAR terkirim (`sent_at`), terbit = `draft` + `issued_at`. Invoice yang turun
    dari partial/paid kembali ke `sent` hanya bila pernah dikirim; invoice terbit yang belum pernah dikirim
    kembali ke `draft`. Data lama tanpa `issued_at` (asal-usul tak diketahui) tetap `sent` (kompatibel)."""
    amount, cur = money(inv.get("amount") or 0), inv.get("status")
    covered = money(covered)
    if amount > 0 and covered >= amount:
        return "paid"
    if keep_paid and cur == "paid":
        return "paid"
    if covered > 0:
        return "partial"
    if cur in ("draft", "sent"):
        return cur
    return "sent" if inv.get("sent_at") or not inv.get("issued_at") else "draft"


async def record_allocation(db, inv: dict, covered=None, *, payment_id: str = None, source: str = "sync") -> int:
    """L-32 (sisa): buku alokasi APPEND-ONLY `invoice_allocations` {invoice_id, payment_id, amount, seq} —
    sumber `allocated_amount`. Setiap perubahan porsi bayar invoice ditulis sebagai ENTRI BARU (+alokasi,
    −pembalik), tidak pernah meng-update entri lama. `covered` kosong = dihitung ulang dari basis terbayar
    SAAT INI (dibaca tepat sebelum menulis → sinkron yang terlambat tidak menulis angka basi).
    `(invoice_id, seq)` unik: dua sinkron bersamaan → satu menang, yang lain menghitung ulang (delta 0).
    Return Σ alokasi invoice ini sesudahnya."""
    fixed = covered is not None
    for _ in range(6):
        rows = await db.invoice_allocations.aggregate([
            {"$match": {"invoice_id": inv["id"]}},
            {"$group": {"_id": None, "t": {"$sum": "$amount"}, "n": {"$max": "$seq"}}}]).to_list(1)
        cur, seq = (money(rows[0]["t"]), int(rows[0]["n"] or 0)) if rows else (0, 0)
        target = money(covered) if fixed else invoice_paid_portion(inv, await paid_basis(db, inv))
        delta = target - cur
        if delta == 0:
            return cur
        entry = {"id": new_id("ial"), "invoice_id": inv["id"], "invoice_number": inv.get("number"),
                 "booking_id": inv.get("booking_id"), "group_id": inv.get("group_id"), "payment_id": payment_id,
                 "amount": delta, "kind": "allocation" if delta > 0 else "reversal", "seq": seq + 1,
                 "balance_after": target, "source": source, "created_at": now_iso()}
        try:
            await db.invoice_allocations.insert_one(entry)
            return target
        except DuplicateKeyError:
            continue
    return cur


async def sync_invoice_status(db, booking_id: str, *, keep_paid: bool = True, payment_id: str = None):
    """Setelah pembayaran: invoice booking → status dari `invoice_status_for` + alokasi eksplisit
    (`allocated_amount` = Σ `invoice_allocations` invoice ini, L-32)."""
    if not await db.bookings.find_one({"id": booking_id}, {"_id": 1}):
        return
    async for inv in db.invoices.find({"booking_id": booking_id, "status": {"$nin": ["void"]}}, {"_id": 0}):
        covered = await record_allocation(db, inv, payment_id=payment_id, source="payment" if payment_id else "sync")
        new = invoice_status_for(inv, covered, keep_paid=keep_paid)
        patch = {}
        if new != inv.get("status"):
            patch.update({"status": new, "paid_at": (inv.get("paid_at") or now_iso()) if new == "paid" else None})
        if inv.get("allocated_amount") != covered:
            patch["allocated_amount"] = covered
        if patch:
            await db.invoices.update_one({"id": inv["id"], "status": inv.get("status")}, {"$set": patch})
