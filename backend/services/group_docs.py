"""services/group_docs.py — dokumen keuangan TINGKAT GRUP (multi-unit GRP-xxxx).

- H-06 Kwitansi per PENERIMAAN grup (`group_payments` kind=receipt), bukan per baris alokasi: satu transfer
  pelanggan = satu kwitansi bernomor (aturan `receipt` di services/numbering) berisi tabel alokasi per unit.
  Penanda bea meterai bila nominal > ambang (bawaan Rp5.000.000, UU 10/2020 Ps 3(2)g — "lebih dari"),
  penanggung bawaan PERUSAHAAN. Perlu dikonfirmasi ke konsultan (KP-04). Nomor diambil SETELAH klaim CAS
  (nomor tidak bolong bila dua klik bersamaan).
- H-07 Invoice grup (`invoices` scope=group, `booking_ids` + `lines` BEKU saat terbit, `booking_id`=None)
  eksklusif terhadap invoice non-denda per unit (INV-G8) di bawah kunci `invoice:group:{gid}`. Basis
  pembayaran = Σ terbayar unit di `booking_ids` (documents.paid_basis) — pembaca per booking tidak melihatnya,
  jadi tidak ada hitung ganda di piutang/rekonsiliasi/kirim WA.
"""
import base64
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from core_utils import money, new_id, now_iso, safe_doc
from services import doc_layout as dl
from services import documents as docs
from services import numbering as nb
from services import pdf_layout as pl
from services.audit import record
from services.availability import named_lock
from services import booking_groups as grp
from services.booking_groups import GroupError, rp

STAMP_DUTY_THRESHOLD_DEFAULT = 5_000_000  # perlu dikonfirmasi ke konsultan (KP-04)
TYPE_LABEL = {"dp": "DP", "settlement": "Pelunasan"}


async def _stamp_policy(db) -> dict:
    cfg = await docs.invoice_config(db)
    return {"threshold": money(cfg.get("stamp_duty_threshold") or STAMP_DUTY_THRESHOLD_DEFAULT),
            "borne_by": cfg.get("stamp_duty_borne_by") or "company",  # default sementara — KP-04
            "mode": cfg.get("stamp_duty_mode") or "physical"}


# ---------------------------------------------------------------- kwitansi grup (H-06)

async def issue_receipt(db, gid: str, gpid: str, user) -> dict:
    g = await grp.group_or_404(db, gid)
    grp.require_finance_group(g)
    gp = await grp._receipt_or_404(db, gid, gpid)
    if gp.get("receipt_no"):
        return gp
    if gp.get("reversed_by_id"):  # L-18: penerimaan salah catat yang sudah dibalik
        raise GroupError("Penerimaan ini sudah dibalik (salah catat) — kwitansi tidak diterbitkan")
    if gp.get("state") != "applied":
        raise GroupError("Penerimaan belum selesai diterapkan — muat ulang", status_code=409)
    owner, now = uuid.uuid4().hex, datetime.now(timezone.utc)
    claimed = await db.group_payments.find_one_and_update(
        {"id": gpid, "receipt_no": None,
         "$or": [{"receipt_claim": None}, {"receipt_claim.at": {"$lt": (now - timedelta(seconds=60)).isoformat()}}]},
        {"$set": {"receipt_claim": {"owner": owner, "at": now.isoformat()}}}, projection={"_id": 1})
    if not claimed:
        cur = await db.group_payments.find_one({"id": gpid}, {"_id": 0})
        if cur and cur.get("receipt_no"):
            return cur
        raise GroupError("Kwitansi ini sedang diterbitkan — coba lagi sebentar", status_code=409)
    number = await nb.generate(db, "receipt", {"booking_code": g.get("code"), "customer_name": g.get("customer_name")})
    pol = await _stamp_policy(db)
    required = money(gp.get("amount")) > pol["threshold"]
    upd = {"receipt_no": number, "receipt_issued_at": now_iso(), "receipt_issued_by": (user or {}).get("id"),
           "receipt_issued_by_name": (user or {}).get("name"), "stamp_duty_required": required,
           "stamp_duty_threshold": pol["threshold"], "stamp_duty_borne_by": pol["borne_by"] if required else None,
           "stamp_duty_mode": pol["mode"] if required else "none",
           "stamp_duty_note": "Penanda sistem — perlu dikonfirmasi ke konsultan" if required else ""}
    await db.group_payments.update_one({"id": gpid, "receipt_claim.owner": owner, "receipt_no": None},
                                       {"$set": upd, "$unset": {"receipt_claim": ""}})
    await record(db, actor=user, action="create", entity_type="receipt", entity_id=gpid,
                 summary=f"Terbitkan kwitansi grup {number} ({rp(gp.get('amount'))}) {g.get('code')}"
                         + (" — wajib meterai" if required else ""))
    return await db.group_payments.find_one({"id": gpid}, {"_id": 0})


async def receipt_pdf(db, g: dict, gp: dict, issuer: dict = None) -> bytes:
    layout = await dl.get_layout(db, "KWITANSI")
    who = await docs.issuer_of(db, gp.get("receipt_issued_by"), None if gp.get("receipt_issued_by") else issuer)
    issuer_name = who.get("name") or gp.get("receipt_issued_by_name") or ""
    amount, n_units = money(gp.get("amount")), len({ln["booking_id"] for ln in gp.get("plan") or []})
    rows = [[ln.get("code") or "-", ln.get("vehicle_name") or "-", TYPE_LABEL.get(ln.get("type"), ln.get("type") or "-"),
             pl.rp(ln.get("amount"))] for ln in gp.get("plan") or []]
    if money(gp.get("unapplied_amount")):
        rows.append(["Titipan", "-", "belum dialokasikan", pl.rp(gp.get("unapplied_amount"))])
    if money(gp.get("titipan_refunded")):
        rows.append(["Titipan", "-", "dikembalikan", pl.rp(gp.get("titipan_refunded"))])
    wh = gp.get("withholding") or {}
    content = (f"Telah diterima dari <b>{g.get('customer_name') or '-'}</b> uang sejumlah <b>{pl.rp(amount)}</b> "
               f"untuk pembayaran pesanan multi-unit <b>{g.get('code')}</b> ({n_units} unit), dengan rincian alokasi "
               "per unit pada tabel di bawah.")
    if money(wh.get("amount")):
        content += (f"\n\nPotongan PPh 23 oleh pelanggan: <b>{pl.rp(wh.get('amount'))}</b> (bukti potong "
                    f"{wh.get('bukti_potong_no') or 'menyusul'}). Dicatat sebagai data — perlu dikonfirmasi ke konsultan pajak.")
    if gp.get("stamp_duty_required"):
        bearer = "perusahaan" if gp.get("stamp_duty_borne_by") != "customer" else "pelanggan"
        content += (f"\n\n<b>Bea meterai:</b> nominal lebih dari {pl.rp(gp.get('stamp_duty_threshold'))} — kwitansi ini "
                    f"wajib bermeterai (UU 10/2020); penanggung: {bearer}. Penanda sistem, perlu dikonfirmasi ke konsultan.")
    meta = [("Diterima dari", g.get("customer_name") or "-"), ("Pesanan", g.get("code")),
            ("Metode", docs.METHOD_LABEL.get(gp.get("method"), gp.get("method") or "-")),
            ("Tanggal transfer", docs.fdate(gp.get("paid_at"))),
            ("No. referensi", gp.get("bank_ref") or "-"), ("Tanggal kwitansi", docs.fdate(gp.get("receipt_issued_at")))]
    money_rows = [{"code": "AMOUNT", "label": "Jumlah diterima", "amount": amount, "manual": False}]
    if money(wh.get("amount")):
        money_rows.append({"code": "PPH23", "label": "Potongan PPh 23 (data)", "amount": money(wh.get("amount")),
                           "manual": False})
    layout.setdefault("options", {})["doc_date"] = docs.fdate(gp.get("receipt_issued_at"))
    cfg = await docs.invoice_config(db)
    return pl.render_letter(
        layout, await dl.images(db, layout), title=layout.get("title") or "KWITANSI", doc_number=gp.get("receipt_no"),
        content=content, meta=meta if dl.section_visible(layout, "identitas") else None, money_rows=money_rows,
        item_table=(["Unit", "Armada", "Jenis", "Jumlah"], rows, ["TOTAL DITERIMA", "", "", pl.rp(amount)]),
        note=cfg.get("footer_note") or "", terbilang=docs.terbilang(amount),
        signatures_override=dl.signatures_for(layout, issuer_name=issuer_name, issuer_position=who.get("role")))


async def send_receipt_wa(db, gid: str, gpid: str, user) -> dict:
    from services.whatsapp import send_wa
    g = await grp.group_or_404(db, gid)
    phone = await grp._customer_phone(db, g)
    if not phone:  # cek SEBELUM menerbitkan nomor
        raise GroupError("Nomor WhatsApp pelanggan tidak ditemukan")
    gp = await issue_receipt(db, gid, gpid, user)
    pdf = await receipt_pdf(db, g, gp, user)
    caption = (f"Halo {g.get('customer_name') or 'Pelanggan'}, terima kasih. Berikut kwitansi {gp['receipt_no']} atas "
               f"pembayaran {pl.rp(gp.get('amount'))} untuk pesanan {g.get('code')}. 🙏")
    res = await send_wa(db, phone, text=caption, customer_id=g.get("customer_id"), contact_name=g.get("customer_name"),
                        source="group_receipt", author_id=(user or {}).get("id"),
                        media_data="data:application/pdf;base64," + base64.b64encode(pdf).decode(),
                        media_filename=f"{gp['receipt_no'].replace('/', '-')}.pdf")
    if res.get("status") not in ("sent", "delivered", "read"):
        raise GroupError(res.get("error") or ("Kontak telah opt-out WhatsApp" if res.get("status") == "skipped"
                                              else "Gagal mengirim via WhatsApp"))
    await record(db, actor=user, action="send", entity_type="receipt", entity_id=gpid,
                 summary=f"Kirim kwitansi grup {gp['receipt_no']} via WhatsApp")
    return {"ok": True, "number": gp["receipt_no"], **res}


# ---------------------------------------------------------------- invoice grup (H-07)

async def group_booking_view(db, inv: dict) -> dict:
    """"Booking" sintetis untuk mesin PDF invoice (documents.invoice_pdf): kode GRP, N unit, rentang jadwal."""
    lines = inv.get("lines") or []
    starts = [ln.get("start_datetime") for ln in lines if ln.get("start_datetime")]
    ends = [ln.get("end_datetime") for ln in lines if ln.get("end_datetime")]
    return {"code": inv.get("group_code") or inv.get("booking_code"), "customer_name": inv.get("customer_name"),
            "vehicle_name": f"{len(lines)} unit", "driver_name": "-",
            "origin": (lines[0].get("origin") if lines else "") or "-",
            "destination": (lines[0].get("destination") if lines else "") or "-",
            "start_datetime": min(starts) if starts else None, "end_datetime": max(ends) if ends else None}


async def _open_group_unpaid(db, gid: str) -> list:
    rows = await db.invoices.find({"group_id": gid, "scope": "group", "status": {"$in": list(docs.OPEN_STATUS)}},
                                  {"_id": 0}).to_list(20)
    out = []
    for inv in rows:
        if docs.invoice_paid_portion(inv, await docs.paid_basis(db, inv)) < money(inv.get("amount")):
            out.append(inv)
    return out


async def issue_group_invoice(db, gid: str, body, user) -> dict:
    async with named_lock(db, f"invoice:group:{gid}", "Invoice grup ini sedang diterbitkan, coba lagi sebentar"):
        g = await grp.group_or_404(db, gid)
        grp.require_finance_group(g)
        kids = await grp._children(db, gid)
        active = [k for k in kids if k.get("status") != "cancelled"]
        if not active:
            raise GroupError("Semua unit grup sudah dibatalkan — tidak ada yang ditagih")
        unit_open = await db.invoices.find_one({"booking_id": {"$in": [k["id"] for k in kids]},
                                                "status": {"$in": list(docs.OPEN_STATUS)},
                                                "type": {"$ne": "cancellation_fee"}}, {"_id": 0})
        if unit_open:  # INV-G8: invoice grup & invoice non-denda per unit tidak boleh terbuka bersamaan
            raise GroupError(f"Unit {unit_open.get('booking_code')} masih punya invoice per unit terbuka "
                             f"({unit_open.get('number')}) — batalkan (void) dulu sebelum menerbitkan invoice grup",
                             status_code=409)
        pending = await _open_group_unpaid(db, gid)
        if pending:
            raise GroupError("Masih ada invoice grup terbuka yang belum dibayar ("
                             + ", ".join(i.get("number") or i["id"] for i in pending)
                             + "). Tunggu pembayarannya atau batalkan (void) dulu.", status_code=409)
        kind = body.kind if getattr(body, "kind", None) in docs.KIND_CODE else "full"
        cfg = await docs.invoice_config(db)
        total = sum(money(k.get("total_amount")) for k in active)
        basis = sum(money(k.get("paid_amount")) for k in active)
        holds = [k for k in active if k.get("status") == "hold"]
        dp_total = sum(grp._dp_of(k) for k in holds)
        if kind == "dp":
            if not holds:
                raise GroupError("Tidak ada unit yang menunggu DP — terbitkan invoice pelunasan/penuh")
            amount = max(dp_total - basis, 0)
        else:
            amount = max(total - basis, 0)
        if amount <= 0:
            raise GroupError("Tidak ada sisa tagihan untuk jenis invoice ini (sudah terbayar).")
        first = grp._order(active)[0]
        due = grp.aware_iso(body.due_at, "Jatuh tempo") if getattr(body, "due_at", None) else \
            docs.default_due(kind, cfg, {"start_datetime": first.get("start_datetime")})
        lines, items = [], []
        for k in active:
            lines.append({"booking_id": k["id"], "code": k.get("code"), "vehicle_name": k.get("vehicle_name"),
                          "origin": k.get("origin"), "destination": k.get("destination"),
                          "start_datetime": k.get("start_datetime"), "end_datetime": k.get("end_datetime"),
                          "subtotal": money(k.get("total_amount")), "paid": money(k.get("paid_amount")),
                          "package_share": k.get("package_share")})
            items.append({"label": (f"Unit #{k.get('group_index')} {k.get('code')} · {k.get('vehicle_name') or '-'} · "
                                    f"{docs.fdate(k.get('start_datetime'))} s.d. {docs.fdate(k.get('end_datetime'))}")[:160],
                          "qty": 1, "unit_price": money(k.get("total_amount")), "amount": money(k.get("total_amount"))})
        number = await nb.generate(db, docs.KIND_RULE[kind], {"booking_code": g.get("code"),
                                                              "customer_name": g.get("customer_name")})
        doc = {
            "id": new_id("inv"), "number": number, "kind": kind, "kind_label": docs.KIND_LABEL[kind],
            "scope": "group", "group_id": gid, "group_code": g.get("code"),
            "booking_ids": [k["id"] for k in active], "lines": lines, "items": items,
            "booking_id": None, "booking_code": g.get("code"),
            "customer_id": g.get("customer_id"), "customer_name": g.get("customer_name"),
            "customer_phone": await grp._customer_phone(db, g),
            "subtotal": total, "paid_before": basis, "dp_percent": g.get("dp_percent") or 0, "dp_amount": dp_total,
            "amount": amount, "outstanding_after": max(total - basis - amount, 0), "due_at": due, "status": "draft",
            "bank_accounts": cfg.get("bank_accounts") or [], "terms": cfg.get("payment_terms") or "",
            "issued_at": now_iso(), "notes": (getattr(body, "notes", "") or "")[:1000],
            "pricing_mode": g.get("pricing_mode") or "per_unit", "package_total": g.get("package_total"),
            "created_by": (user or {}).get("id"), "created_by_name": (user or {}).get("name"), "created_at": now_iso(),
        }
        await db.invoices.insert_one(dict(doc))
        await record(db, actor=user or {}, action="create", entity_type="invoice", entity_id=doc["id"], after=doc,
                     summary=f"Terbitkan invoice grup {kind} {number} {g.get('code')} ({rp(amount)}, {len(active)} unit)")
    return safe_doc(doc)


async def sync_group_invoices(db, gid: str, *, keep_paid: bool = True) -> int:
    """Setelah penerimaan/realokasi/refund grup: invoice grup → partial/paid dari basis Σ terbayar unit
    (`booking_ids`). Satu panggilan per operasi grup; tidak pernah menurunkan `paid` (E-09) — kecuali
    pembalik penerimaan salah catat (`keep_paid=False`, L-18). Alokasi dicatat append-only (L-32)."""
    n = 0
    skip = ["void", "paid"] if keep_paid else ["void"]
    async for inv in db.invoices.find({"group_id": gid, "scope": "group", "status": {"$nin": skip}}, {"_id": 0}):
        covered = await docs.record_allocation(db, inv, source="group_sync")
        amount = money(inv.get("amount"))
        if keep_paid:
            new = "paid" if amount > 0 and covered >= amount else ("partial" if covered > 0 else None)
        else:
            new = docs.invoice_status_for(inv, covered, keep_paid=False)
        patch = {"allocated_amount": covered} if money(inv.get("allocated_amount")) != covered else {}
        if new and new != inv.get("status"):
            patch.update({"status": new, "paid_at": (inv.get("paid_at") or now_iso()) if new == "paid" else None})
        if patch:
            res = await db.invoices.update_one({"id": inv["id"], "status": inv.get("status")}, {"$set": patch})
            n += res.modified_count if "status" in patch else 0
    return n


def _stale(inv: dict, active: list) -> bool:
    """Invoice grup BASI: komposisi unit aktif, total unit, atau jadwalnya tidak sama lagi dgn baris invoice
    (unit dibatalkan, harga/penyesuaian, jadwal ulang) — PDF-nya akan menagih tagihan yang keliru."""
    if sorted(inv.get("booking_ids") or []) != sorted(k["id"] for k in active):
        return True
    lines = {ln.get("booking_id"): ln for ln in inv.get("lines") or []}
    for k in active:
        ln = lines.get(k["id"]) or {}
        if (money(ln.get("subtotal")) != money(k.get("total_amount"))
                or ln.get("start_datetime") != k.get("start_datetime") or ln.get("end_datetime") != k.get("end_datetime")):
            return True
    return False


async def void_group_invoices(db, g: dict, reason: str, *, reissue: bool = True, user=None,
                              only_stale: bool = False) -> list:
    """Komposisi/total grup berubah → invoice grup TERBUKA di-void (nomor lama tetap tersimpan) lalu
    diterbitkan ulang dengan nomor baru (R5 §3.4). Invoice grup lunas tidak disentuh.
    `only_stale=True` (pembalik penerimaan): hanya invoice yang BASI (`_stale`) — invoice yang masih cocok
    dibiarkan terbuka (cukup statusnya turun lewat sinkron)."""
    voided = []
    active = None
    if only_stale:
        active = [k for k in await grp._children(db, g["id"]) if k.get("status") != "cancelled"]
    async for inv in db.invoices.find({"group_id": g["id"], "scope": "group",
                                       "status": {"$in": list(docs.OPEN_STATUS)}}, {"_id": 0}):
        if only_stale and not _stale(inv, active):
            continue
        res = await db.invoices.update_one({"id": inv["id"], "status": inv.get("status")}, {"$set": {
            "status": "void", "voided_at": now_iso(), "void_reason": reason[:240]}})
        if res.modified_count:
            voided.append(inv)
    if reissue:
        for kind in dict.fromkeys(i.get("kind") or "full" for i in voided):
            try:
                await issue_group_invoice(db, g["id"], SimpleNamespace(kind=kind, due_at=None,
                                                                       notes=f"Terbit ulang: {reason}"),
                                          user or {"id": "system", "name": "Sistem"})
            except GroupError:
                pass  # tak ada sisa tagihan / semua unit batal → cukup di-void
    return [i.get("number") for i in voided]
