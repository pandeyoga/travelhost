"""routers/invoices.py — invoice DP / pelunasan / penuh dari booking + kwitansi pembayaran.

Koleksi `invoices` (booking_id wajib). Nomor dari services.numbering (aturan terkonfigurasi).
PDF dari services.documents (kop, naskah, baris biaya terkonfigurasi). Akses section 'finance'.
Kwitansi = nomor resmi yang ditempel pada dokumen `payments` (receipt_no) saat diterbitkan.
"""
import base64
import math
from io import BytesIO

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response, StreamingResponse

from core_utils import money, new_id, now_iso, safe_doc
from db import get_db
from dependencies import require_section
from schemas import InvoiceCreate, InvoiceStatusUpdate
from services import documents as docs
from services import numbering as nb
from services import pdf_layout as pl
from services.audit import record
from services.availability import named_lock
from services.exporter import invoice_xlsx
from services.geo import month_range_wib

router = APIRouter(prefix="/api", tags=["invoices"])
FIN = require_section("finance")
VALID_STATUS = {"draft", "sent", "partial", "paid", "void"}
# Transisi status MANUAL yang sah (SSOT; dikirim ke UI sbg `next_status`). 'partial'/'paid' tidak
# bisa dipilih tangan — diturunkan dari pembayaran tercatat (documents.sync_invoice_status), jadi
# rekonsiliasi tetap jujur. Invoice lunas terkunci: dulu paid → draft membuka kunci nominal.
# void → draft = buka ulang tagihan yang keliru dibatalkan (ditolak bila booking batal).
MANUAL_TRANSITIONS = {"draft": ("sent", "void"), "sent": ("draft", "void"), "partial": ("void",),
                      "paid": (), "void": ("draft",)}


def _with_next(inv: dict) -> dict:
    return {**inv, "kind_label": docs.kind_label(inv), "next_status": list(MANUAL_TRANSITIONS.get(inv.get("status"), ()))}


@router.get("/invoices")
async def list_invoices(status: str = Query(default=None), kind: str = Query(default=None), booking_id: str = Query(default=None),
                        limit: int = Query(default=300, le=1000), skip: int = Query(default=0, ge=0),
                        group_id: str = Query(default=None, max_length=40),
                        period: str = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"), user=Depends(FIN)):
    query = {"archived": {"$ne": True}}  # invoice terhapus = arsip (E-13), tak tampil di daftar
    if period:  # KU-07: daftar mengikuti bulan yang dipilih (tanggal dibuat)
        query["created_at"] = month_range_wib(period)
    if group_id:  # H-07: invoice grup (scope=group) milik satu grup multi-unit
        query["group_id"] = group_id
    if status:
        query["status"] = status
    if kind:
        query["kind"] = kind
    if booking_id:
        query["booking_id"] = booking_id
    docs_ = await get_db().invoices.find(query, {"_id": 0}).sort("created_at", -1).skip(skip).to_list(limit)
    return safe_doc([_with_next(d) for d in docs_])


@router.get("/invoices/quote")
async def quote_invoice(booking_id: str, kind: str = "dp", dp_percent: float = None, user=Depends(FIN)):
    """Hitung usulan nominal/jatuh tempo SEBELUM invoice dibuat (untuk formulir)."""
    db = get_db()
    booking = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=404, detail="Booking tidak ditemukan")
    cfg = await docs.invoice_config(db)
    return _compute(booking, cfg, kind, dp_percent, None)


def _dp_percent(booking: dict, cfg: dict, dp_percent) -> float:
    """% DP: input form → % milik booking (0 = sah, bukan "kosong") → default invoice → 30."""
    for cand in (dp_percent, booking.get("dp_percent"), cfg.get("dp_percent_default"), 30):
        if cand is not None and cand != "":
            try:
                pct = float(cand)
            except (TypeError, ValueError):
                continue
            if math.isfinite(pct):
                return max(0.0, min(pct, 100.0))
    return 30.0


def _compute(booking: dict, cfg: dict, kind: str, dp_percent, dp_amount) -> dict:
    total = money(booking.get("total_amount") or 0)
    paid = money(booking.get("paid_amount") or 0)
    pct = _dp_percent(booking, cfg, dp_percent)
    if dp_amount:
        dp_amt = money(dp_amount)
    elif dp_percent is None and booking.get("dp_amount") is not None:
        dp_amt = money(booking.get("dp_amount"))  # DP yang dijanjikan ke pelanggan (SSOT booking)
    else:
        dp_amt = money(total * pct / 100.0)
    dp_amt = min(max(dp_amt, 0), total)  # DP tak boleh melebihi total booking
    if kind == "dp":
        amount = max(dp_amt - paid, 0)
    elif kind == "settlement":
        amount = max(total - paid, 0)
    else:
        amount = max(total - paid, 0)
        dp_amt = money(booking.get("dp_amount") or dp_amt)
    return {"kind": kind, "subtotal": total, "paid_before": paid, "dp_percent": round(pct, 2), "dp_amount": dp_amt,
            "amount": amount, "outstanding_after": max(total - paid - amount, 0),
            "due_at": docs.default_due(kind, cfg, booking), "items": docs.booking_items(booking),
            "bank_accounts": cfg.get("bank_accounts") or [], "terms": cfg.get("payment_terms") or ""}


@router.post("/invoices")
async def create_invoice(body: InvoiceCreate, user=Depends(FIN)):
    db = get_db()
    # Mutex per booking + cek tagihan terbuka: dulu 12 invoice DP paralel diterima semua, dan DP +
    # penuh bisa terbuka bersamaan (Rp 4,3 jt ditagih untuk booking Rp 3,3 jt).
    async with named_lock(db, f"invoice:{body.booking_id}", "Invoice booking ini sedang diterbitkan, coba lagi sebentar"):
        return await _create_invoice(db, body, user)


async def _open_unpaid(db, booking: dict) -> list:
    paid = booking.get("paid_amount") or 0
    rows = await db.invoices.find({"booking_id": booking["id"], "status": {"$in": list(docs.OPEN_STATUS)},
                                   "type": {"$ne": "cancellation_fee"}}, {"_id": 0}).to_list(50)
    return [i for i in rows if docs.invoice_paid_portion(i, paid) < money(i.get("amount") or 0)]


async def _create_invoice(db, body: InvoiceCreate, user):
    booking = await db.bookings.find_one({"id": body.booking_id}, {"_id": 0})
    if not booking:
        raise HTTPException(status_code=400, detail="Booking tidak ditemukan")
    if booking.get("status") == "cancelled":
        raise HTTPException(status_code=400, detail="Booking dibatalkan — invoice ditolak")
    from services.booking_groups import is_group_finance
    if is_group_finance(booking):  # H-07/INV-G8: tagihan anak grup = invoice GRUP (bukan per unit)
        raise HTTPException(status_code=409, detail=(
            f"Booking ini bagian dari grup {booking.get('group_code')} — terbitkan invoice grup di halaman grup"))
    pending = await _open_unpaid(db, booking)
    if pending:
        nums = ", ".join(i.get("number") or i["id"] for i in pending)
        raise HTTPException(status_code=409, detail=(
            f"Masih ada invoice terbuka yang belum dibayar ({nums}). Tunggu pembayarannya atau batalkan (void) "
            "invoice itu dulu sebelum menerbitkan invoice baru."))
    kind = body.kind if body.kind in docs.KIND_CODE else "full"
    cfg = await docs.invoice_config(db)
    calc = _compute(booking, cfg, kind, body.dp_percent, body.dp_amount)
    if body.amount is not None and kind != "dp":
        remaining = max(calc["subtotal"] - calc["paid_before"], 0)
        if money(body.amount) > remaining:
            raise HTTPException(status_code=400, detail=(
                f"Nominal Rp {money(body.amount):,} melebihi sisa tagihan Rp {remaining:,}").replace(",", "."))
        calc["amount"] = money(body.amount)
        calc["outstanding_after"] = max(calc["subtotal"] - calc["paid_before"] - calc["amount"], 0)
    if calc["amount"] <= 0:
        raise HTTPException(status_code=400, detail="Tidak ada sisa tagihan untuk jenis invoice ini (sudah terbayar).")
    if body.bank_account_ids:
        calc["bank_accounts"] = [a for a in cfg.get("bank_accounts") or [] if a.get("id") in body.bank_account_ids]
    cust = await db.customers.find_one({"id": booking.get("customer_id")}, {"_id": 0, "phone": 1}) or {}
    vehicle = await db.vehicles.find_one({"id": booking.get("vehicle_id")}, {"_id": 0, "plate": 1, "plate_number": 1}) or {}
    number = await nb.generate(db, docs.KIND_RULE[kind], {
        "booking_code": booking.get("code"), "customer_name": booking.get("customer_name"),
        "vehicle_code": vehicle.get("plate") or vehicle.get("plate_number")})
    from services.finance_controls import get_controls, stamp_duty_required
    stamp = stamp_duty_required(calc["amount"], (await get_controls(db))["stamp_duty_threshold"])
    doc = {
        "id": new_id("inv"), "number": number, "kind": kind, "kind_label": docs.KIND_LABEL[kind],
        "booking_id": body.booking_id, "booking_code": booking.get("code"),
        "customer_id": booking.get("customer_id"), "customer_name": booking.get("customer_name"),
        "customer_phone": booking.get("customer_phone") or cust.get("phone"),
        **calc, "due_at": body.due_at or calc["due_at"], "status": "draft",
        "issued_at": now_iso(), "notes": body.notes or "", "terms": body.terms if body.terms is not None else calc["terms"],
        # L-23: penanda meterai (nominal > ambang, UU 10/2020 — perlu dikonfirmasi ke konsultan)
        "stamp_duty_required": stamp,
        "created_by": user.get("id"), "created_by_name": user.get("name"), "created_at": now_iso(),
    }
    await db.invoices.insert_one(dict(doc))
    await record(db, actor=user, action="create", entity_type="invoice", entity_id=doc["id"], after=doc,
                 summary=f"Terbitkan invoice {kind} {number} (Rp {doc['amount']:,})".replace(",", "."))
    return safe_doc(_with_next(doc))


async def _get(db, invoice_id):
    inv = await db.invoices.find_one({"id": invoice_id}, {"_id": 0})
    if not inv:
        raise HTTPException(status_code=404, detail="Invoice tidak ditemukan")
    return inv


@router.get("/invoices/{invoice_id}/pdf")
async def invoice_pdf_inline(invoice_id: str, user=Depends(FIN)):
    db = get_db()
    inv = await _get(db, invoice_id)
    pdf = await docs.invoice_pdf(db, inv, issuer=user)
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{inv["number"].replace("/", "-")}.pdf"'})


@router.get("/invoices/{invoice_id}/export")
async def export_invoice(invoice_id: str, format: str = Query(default="pdf"), user=Depends(FIN)):
    db = get_db()
    inv = await _get(db, invoice_id)
    fname = inv.get("number", "invoice").replace("/", "-")
    if format == "excel":
        booking = await db.bookings.find_one({"id": inv.get("booking_id")}, {"_id": 0}) or {}
        data = invoice_xlsx(inv, org=await docs.org_name(db), items=docs.invoice_items(inv, booking), kind_label=docs.kind_label(inv))
        media, fname = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", f"{fname}.xlsx"
    else:
        data, media, fname = await docs.invoice_pdf(db, inv, issuer=user), "application/pdf", f"{fname}.pdf"
    return StreamingResponse(BytesIO(data), media_type=media, headers={"Content-Disposition": f'attachment; filename="{fname}"'})


async def _resolve_customer_phone(db, inv):
    if inv.get("customer_phone"):
        return inv["customer_phone"]
    booking = await db.bookings.find_one({"id": inv.get("booking_id")}, {"_id": 0}) or {}
    phone = booking.get("customer_phone") or ""
    cust_id = inv.get("customer_id") or booking.get("customer_id")
    if not phone and cust_id:
        cust = await db.customers.find_one({"id": cust_id}, {"_id": 0, "phone": 1})
        phone = (cust or {}).get("phone") or ""
    return phone


async def _send_pdf_wa(db, phone, pdf, caption, filename, customer_id, customer_name, source, user):
    data_url = "data:application/pdf;base64," + base64.b64encode(pdf).decode()
    from services.whatsapp import send_wa
    res = await send_wa(db, phone, text=caption, customer_id=customer_id, contact_name=customer_name, source=source,
                        author_id=user.get("id"), media_data=data_url, media_filename=filename)
    if res.get("status") == "skipped":
        raise HTTPException(status_code=400, detail="Kontak telah opt-out WhatsApp")
    if res.get("status") not in ("sent", "delivered", "read"):
        raise HTTPException(status_code=400, detail=res.get("error") or "Gagal mengirim via WhatsApp")
    return res


async def _invoice_caption(db, inv) -> str:
    """Caption WA invoice. Dulu selalu "sebesar Rp <nominal> … Jatuh tempo …" — invoice yang
    sudah lunas/dibayar sebagian ikut ditagih penuh; invoice denda tanpa label jenis; dan SEMUA
    koma diganti titik ("Halo Budi. berikut …"). Nominal kini diformat sendiri-sendiri (pl.rp)."""
    amount = money(inv.get("amount") or 0)
    covered = docs.invoice_paid_portion(inv, await docs.paid_basis(db, inv))  # H-07: invoice grup = Σ unit
    head = (f"Halo {inv.get('customer_name') or 'Pelanggan'}, berikut invoice {docs.kind_label(inv).lower()} "
            f"{inv.get('number')} sebesar {pl.rp(amount)} untuk booking {inv.get('booking_code')}. ")
    if inv.get("status") == "paid" or (amount > 0 and covered >= amount):
        return head + "Status: LUNAS. Terima kasih! 🙏"
    paid = f"Sudah dibayar {pl.rp(covered)}, sisa {pl.rp(amount - covered)}. " if covered > 0 else ""
    return head + paid + f"Jatuh tempo {docs.fdate(inv.get('due_at'))}. Terima kasih! 🙏"


async def _send_invoice_wa(db, inv, user):
    if inv.get("status") == "void":  # dulu invoice batal tetap terkirim sebagai tagihan
        raise HTTPException(status_code=400, detail="Invoice sudah dibatalkan — tidak bisa dikirim")
    phone = await _resolve_customer_phone(db, inv)
    if not phone:
        raise HTTPException(status_code=400, detail="Nomor WhatsApp pelanggan tidak ditemukan")
    # PDF yang diterima pelanggan berstatus "Terkirim" (dulu dirender sebelum draft→sent: "Draft").
    pdf = await docs.invoice_pdf(db, {**inv, "status": "sent"} if inv.get("status") == "draft" else inv, issuer=user)
    caption = await _invoice_caption(db, inv)
    res = await _send_pdf_wa(db, phone, pdf, caption, f"{inv.get('number', 'invoice').replace('/', '-')}.pdf",
                             inv.get("customer_id"), inv.get("customer_name"), "invoice", user)
    # L-32: `sent_at` = saat BENAR-BENAR terkirim (dulu hanya diisi saat draft→sent); `issued_at` = terbit.
    ts = now_iso()
    sent_patch = {"last_sent_at": ts, "sent_via": "whatsapp"}
    if not inv.get("sent_at"):
        sent_patch["sent_at"] = ts
    await db.invoices.update_one({"id": inv["id"]}, {"$set": sent_patch})
    if inv.get("status") == "draft":
        await db.invoices.update_one({"id": inv["id"], "status": "draft"}, {"$set": {"status": "sent"}})
    await record(db, actor=user, action="send", entity_type="invoice", entity_id=inv["id"],
                 summary=f"Kirim invoice {inv.get('number')} via WhatsApp ke {phone}")
    return {"ok": True, "number": inv.get("number"), **res}


@router.post("/invoices/{invoice_id}/send-wa")
async def send_invoice_wa(invoice_id: str, user=Depends(FIN)):
    db = get_db()
    return await _send_invoice_wa(db, await _get(db, invoice_id), user)


@router.post("/bookings/{booking_id}/send-invoice-wa")
async def send_booking_invoice_wa(booking_id: str, user=Depends(FIN)):
    db = get_db()
    bk = await db.bookings.find_one({"id": booking_id}, {"_id": 0, "status": 1}) or {}
    # Booking batal: hanya tagihan yang masih terbuka (denda belum lunas) — dulu invoice DP
    # lama yang sudah lunas pun bisa terkirim ulang ke pelanggan yang sudah membatalkan.
    q = {"booking_id": booking_id, "status": {"$in": list(docs.OPEN_STATUS)} if bk.get("status") == "cancelled" else {"$ne": "void"}}
    inv = await db.invoices.find_one(q, {"_id": 0}, sort=[("created_at", -1)])
    if not inv and bk.get("status") != "cancelled":  # H-07: anak grup → invoice grup yang memuat unit ini
        inv = await db.invoices.find_one({"scope": "group", "booking_ids": booking_id, "status": {"$ne": "void"}},
                                         {"_id": 0}, sort=[("created_at", -1)])
    if not inv:
        raise HTTPException(status_code=404, detail=(
            "Booking batal ini tidak punya tagihan terbuka" if bk.get("status") == "cancelled"
            else "Belum ada invoice untuk booking ini — buat dulu di Keuangan → Invoice"))
    return await _send_invoice_wa(db, inv, user)


@router.patch("/invoices/{invoice_id}")
async def update_invoice(invoice_id: str, body: InvoiceStatusUpdate, user=Depends(FIN)):
    db = get_db()
    inv = await _get(db, invoice_id)
    updates = {}
    current = inv.get("status")
    if body.status is not None and body.status != current:
        if body.status not in VALID_STATUS:
            raise HTTPException(status_code=400, detail="Status invoice tidak sah")
        if body.status not in MANUAL_TRANSITIONS.get(current, ()):
            why = ("lunas/sebagian mengikuti pembayaran yang dicatat" if body.status in ("paid", "partial")
                   else f"tidak bisa diubah dari '{current}' ke '{body.status}'")
            raise HTTPException(status_code=400, detail=f"Status invoice {why}")
        if current == "void" and inv.get("scope") == "group":  # komposisi grup bisa sudah berubah (INV-G8)
            raise HTTPException(status_code=400, detail="Invoice grup yang dibatalkan tidak dibuka ulang — terbitkan invoice grup baru")
        if current == "void":
            bk = await db.bookings.find_one({"id": inv.get("booking_id")}, {"_id": 0, "status": 1}) or {}
            if bk.get("status") == "cancelled":
                raise HTTPException(status_code=400, detail="Booking sudah dibatalkan — invoice tidak bisa dibuka ulang")
            if inv.get("archived"):
                raise HTTPException(status_code=400, detail="Invoice terarsip tidak bisa dibuka ulang")
            if body.amount is not None and money(body.amount) != money(inv.get("amount")):
                raise HTTPException(status_code=400, detail="Nominal invoice lunas/batal tidak bisa diubah")
            # L-31/E-41: buka ulang ditolak bila rentang tagihannya tumpang-tindih dengan invoice hidup lain
            # (dulu: DP dibayar sebagian → void → invoice baru → buka ulang yang lama = 2 invoice lunas
            # atas uang yang sama).
            async with named_lock(db, f"invoice:{inv.get('booking_id')}", "Invoice booking ini sedang diproses, coba lagi sebentar"):
                await _assert_no_overlap(db, inv)
                return await _apply_update(db, inv, {"status": body.status}, body, user)
        updates["status"] = body.status
        # L-32: "Tandai terkirim" manual = dikirim di luar sistem (email/cetak) → `sent_at` tercatat;
        # kembali ke draft = belum pernah terkirim.
        if body.status == "sent":
            updates.update({"sent_at": inv.get("sent_at") or now_iso(), "sent_via": "manual",
                            "sent_by": user.get("id")})
        elif body.status == "draft" and current == "sent":
            updates.update({"sent_at": None, "sent_via": None})
    if body.amount is not None and money(body.amount) != money(inv.get("amount")):
        if current in ("paid", "void") or updates.get("status") == "void":
            raise HTTPException(status_code=400, detail="Nominal invoice lunas/batal tidak bisa diubah")
        if money(body.amount) <= 0:
            raise HTTPException(status_code=400, detail="Nominal invoice harus lebih dari 0")
        remaining = max(money(inv.get("subtotal") or 0) - money(inv.get("paid_before") or 0), 0)
        if money(body.amount) > remaining:
            raise HTTPException(status_code=400, detail=(
                f"Nominal Rp {money(body.amount):,} melebihi sisa tagihan Rp {remaining:,}").replace(",", "."))
        updates["amount"] = money(body.amount)
        updates["outstanding_after"] = max(money(inv.get("subtotal") or 0) - money(inv.get("paid_before") or 0) - updates["amount"], 0)
    return await _apply_update(db, inv, updates, body, user)


async def _assert_no_overlap(db, inv: dict) -> None:
    lo = money(inv.get("paid_before") or 0)
    hi = lo + money(inv.get("amount") or 0)
    others = await db.invoices.find({"booking_id": inv.get("booking_id"), "id": {"$ne": inv["id"]},
                                     "status": {"$ne": "void"}, "type": {"$ne": "cancellation_fee"}},
                                    {"_id": 0, "number": 1, "paid_before": 1, "amount": 1}).to_list(None)
    for o in others:
        olo = money(o.get("paid_before") or 0)
        ohi = olo + money(o.get("amount") or 0)
        if lo < ohi and olo < hi:
            raise HTTPException(status_code=409, detail=(
                f"Rentang tagihan invoice ini sudah ditagih invoice {o.get('number')} — buat invoice baru "
                "untuk sisa tagihan, jangan membuka ulang invoice lama"))


async def _apply_update(db, inv: dict, updates: dict, body, user):
    invoice_id, current = inv["id"], inv.get("status")
    for f in ("due_at", "notes", "terms"):
        v = getattr(body, f)
        if v is not None:
            updates[f] = v
    if not updates:
        return safe_doc(inv)
    # CAS pada status: pembayaran yang masuk bersamaan (→ paid) tidak tertimpa edit manual.
    res = await db.invoices.update_one({"id": invoice_id, "status": current}, {"$set": updates})
    if not res.matched_count:
        raise HTTPException(status_code=409, detail="Status invoice baru saja berubah — muat ulang")
    after = await db.invoices.find_one({"id": invoice_id}, {"_id": 0})
    summary = (f"Ubah status invoice {inv.get('number')} → {updates['status']}" if updates.get("status")
               else f"Ubah invoice {inv.get('number')}")
    await record(db, actor=user, action="update", entity_type="invoice", entity_id=invoice_id,
                 before=inv, after=after, summary=summary)
    return safe_doc(_with_next(after))


@router.delete("/invoices/{invoice_id}")
async def delete_invoice(invoice_id: str, user=Depends(FIN)):
    db = get_db()
    inv = await _get(db, invoice_id)
    if inv.get("status") not in ("draft", "void"):
        raise HTTPException(status_code=400, detail="Hanya invoice draft/batal yang bisa dihapus — ubah status ke Batal dulu")
    # E-13 (retensi dokumen, UU KUP — konfirmasi konsultan): invoice bernomor TIDAK dihapus permanen —
    # dulu hapus = nomor bolong tanpa jejak. Kini diarsipkan (void + archived), hilang dari daftar,
    # tetap ada untuk audit/pemeriksaan & nomornya tidak dipakai ulang.
    await db.invoices.update_one({"id": invoice_id, "status": inv.get("status")}, {"$set": {
        "status": "void", "archived": True, "archived_at": now_iso(), "archived_by": user.get("id"),
        "void_reason": inv.get("void_reason") or "Dihapus dari daftar"}})
    await record(db, actor=user, action="delete", entity_type="invoice", entity_id=invoice_id, before=inv,
                 summary=f"Arsipkan (hapus dari daftar) invoice {inv.get('number')}")
    return {"ok": True}


@router.get("/invoices/{invoice_id}")
async def get_invoice(invoice_id: str, user=Depends(FIN)):
    return safe_doc(await _get(get_db(), invoice_id))


# ------------------------------------------------------------------ kwitansi (receipt)
@router.get("/receipts")
async def list_receipts(booking_id: str = Query(default=None), only_issued: bool = Query(default=False),
                        period: str = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
                        limit: int = Query(default=300, le=1000), user=Depends(FIN)):
    """Daftar pembayaran + status kwitansinya (receipt_no terisi = sudah terbit)."""
    db = get_db()
    # refund/pembalik/realokasi grup & potongan PPh 23 (non-kas) bukan penerimaan → tak berkwitansi.
    # Baris per unit dari penerimaan GRUP tidak berkwitansi sendiri (H-06: satu transfer = satu kwitansi grup)
    # → diganti baris penerimaan grup di bawah (dulu tampil per unit dgn tombol Terbitkan yang selalu 409).
    q = {"amount": {"$gt": 0}, "cash_effect": {"$nin": [False, "none", "out"]}, "apply_state": {"$ne": "pending"},
         "group_payment_id": {"$in": [None, ""]}}
    if period:  # KU-07: menurut tanggal transfer
        q["paid_at"] = month_range_wib(period)
    if booking_id:
        q["booking_id"] = booking_id
    if only_issued:
        q["receipt_no"] = {"$exists": True, "$ne": None}
    rows = await db.payments.find(q, {"_id": 0}).sort("paid_at", -1).to_list(limit)
    codes = {b["id"]: b for b in await db.bookings.find({"id": {"$in": list({r["booking_id"] for r in rows})}},
                                                         {"_id": 0, "id": 1, "code": 1, "customer_name": 1, "vehicle_name": 1}).to_list(limit)}
    for r in rows:
        b = codes.get(r.get("booking_id")) or {}
        r.update({"booking_code": b.get("code"), "customer_name": b.get("customer_name"), "vehicle_name": b.get("vehicle_name"),
                  "scope": "booking", "reversed": bool(r.get("reversed_by"))})
    gq = {"kind": "receipt", "state": "applied", "amount": {"$gt": 0}, **({"paid_at": q["paid_at"]} if period else {})}
    if booking_id:
        bk = await db.bookings.find_one({"id": booking_id}, {"_id": 0, "group_id": 1}) or {}
        gq["group_id"] = bk.get("group_id") or "__none__"
    if only_issued:
        gq["receipt_no"] = {"$exists": True, "$ne": None}
    gps = await db.group_payments.find(gq, {"_id": 0, "plan": 0}).sort("paid_at", -1).to_list(limit)
    groups = {g["id"]: g for g in await db.booking_groups.find(
        {"id": {"$in": list({p.get("group_id") for p in gps})}},
        {"_id": 0, "id": 1, "code": 1, "customer_name": 1, "unit_count": 1}).to_list(limit)}
    for p in gps:
        g = groups.get(p.get("group_id")) or {}
        rows.append({"id": p["id"], "scope": "group", "group_id": p.get("group_id"), "group_code": g.get("code") or p.get("group_code"),
                     "booking_id": None, "booking_code": g.get("code") or p.get("group_code"),
                     "customer_name": g.get("customer_name"), "vehicle_name": f"{g.get('unit_count') or '?'} unit (grup)",
                     "amount": p.get("amount"), "type": "group_receipt", "method": p.get("method"), "paid_at": p.get("paid_at"),
                     "recorded_by": p.get("recorded_by"), "receipt_no": p.get("receipt_no"),
                     "receipt_voided_at": p.get("receipt_voided_at"), "reversed": bool(p.get("reversed_by_id"))})
    rows.sort(key=lambda r: str(r.get("paid_at") or ""), reverse=True)
    return safe_doc(rows[:limit])


async def _issue_receipt(db, pay: dict, user) -> dict:
    if pay.get("receipt_no"):
        return pay
    if pay.get("group_payment_id"):  # H-06: satu transfer grup = satu kwitansi di level penerimaan grup
        raise HTTPException(status_code=409, detail="Pembayaran ini bagian dari penerimaan grup — terbitkan kwitansi grup di halaman grup")
    if money(pay.get("amount")) <= 0 or pay.get("type") in ("refund", "reversal"):
        # Dulu refund tercetak "Telah diterima dari … Rp -150.000, terbilang: nol rupiah".
        raise HTTPException(status_code=400, detail="Refund/pengembalian bukan penerimaan — tidak diterbitkan kwitansi")
    if pay.get("cash_effect") in (False, "none"):
        raise HTTPException(status_code=400, detail="Potongan PPh 23 bukan penerimaan uang — dokumennya bukti potong, bukan kwitansi")
    if pay.get("reversed_by"):
        raise HTTPException(status_code=400, detail="Pembayaran ini sudah dibalik (salah catat) — kwitansi tidak diterbitkan")
    if pay.get("apply_state") == "pending":  # L-72: belum berlaku (sedang/terputus dicatat)
        raise HTTPException(status_code=409, detail="Pembayaran ini belum selesai dicatat — muat ulang sebentar lagi")
    booking = await db.bookings.find_one({"id": pay.get("booking_id")}, {"_id": 0}) or {}
    number = await nb.generate(db, "receipt", {"booking_code": booking.get("code"), "customer_name": booking.get("customer_name")})
    from services.finance_controls import get_controls, stamp_duty_required
    upd = {"receipt_no": number, "receipt_issued_at": now_iso(), "receipt_issued_by": user.get("id"), "receipt_issued_by_name": user.get("name"),
           "receipt_stamp_duty_required": stamp_duty_required(pay.get("amount"), (await get_controls(db))["stamp_duty_threshold"])}
    # CAS: dua klik/permintaan bersamaan tak menerbitkan dua nomor untuk satu pembayaran.
    res = await db.payments.update_one({"id": pay["id"], "receipt_no": {"$in": [None, ""]}}, {"$set": upd})
    if not res.modified_count:
        return await db.payments.find_one({"id": pay["id"]}, {"_id": 0}) or pay
    await record(db, actor=user, action="create", entity_type="receipt", entity_id=pay["id"],
                 summary=f"Terbitkan kwitansi {number} (Rp {money(pay.get('amount')):,}) booking {booking.get('code')}".replace(",", "."))
    return {**pay, **upd}


@router.post("/payments/{payment_id}/receipt")
async def issue_receipt(payment_id: str, user=Depends(FIN)):
    db = get_db()
    pay = await db.payments.find_one({"id": payment_id}, {"_id": 0})
    if not pay:
        raise HTTPException(status_code=404, detail="Pembayaran tidak ditemukan")
    return safe_doc(await _issue_receipt(db, pay, user))


@router.get("/payments/{payment_id}/receipt/pdf")
async def receipt_pdf(payment_id: str, download: bool = Query(default=False), user=Depends(FIN)):
    db = get_db()
    pay = await db.payments.find_one({"id": payment_id}, {"_id": 0})
    if not pay:
        raise HTTPException(status_code=404, detail="Pembayaran tidak ditemukan")
    pay = await _issue_receipt(db, pay, user)
    pdf = await docs.receipt_pdf(db, pay, issuer=user)
    disp = "attachment" if download else "inline"
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'{disp}; filename="{pay["receipt_no"].replace("/", "-")}.pdf"'})


@router.post("/payments/{payment_id}/receipt/send-wa")
async def receipt_send_wa(payment_id: str, user=Depends(FIN)):
    db = get_db()
    pay = await db.payments.find_one({"id": payment_id}, {"_id": 0})
    if not pay:
        raise HTTPException(status_code=404, detail="Pembayaran tidak ditemukan")
    booking = await db.bookings.find_one({"id": pay.get("booking_id")}, {"_id": 0}) or {}
    cust = await db.customers.find_one({"id": booking.get("customer_id")}, {"_id": 0, "phone": 1}) or {}
    phone = booking.get("customer_phone") or cust.get("phone")
    if not phone:  # cek SEBELUM menerbitkan nomor (dulu nomor kwitansi terpakai walau gagal kirim)
        raise HTTPException(status_code=400, detail="Nomor WhatsApp pelanggan tidak ditemukan")
    pay = await _issue_receipt(db, pay, user)
    pdf = await docs.receipt_pdf(db, pay, issuer=user)
    caption = (f"Halo {booking.get('customer_name') or 'Pelanggan'}, terima kasih. Berikut kwitansi {pay['receipt_no']} "
               f"atas pembayaran {pl.rp(money(pay.get('amount')))} untuk booking {booking.get('code')}. 🙏")
    res = await _send_pdf_wa(db, phone, pdf, caption, f"{pay['receipt_no'].replace('/', '-')}.pdf",
                             booking.get("customer_id"), booking.get("customer_name"), "receipt", user)
    await record(db, actor=user, action="send", entity_type="receipt", entity_id=pay["id"],
                 summary=f"Kirim kwitansi {pay['receipt_no']} via WhatsApp ke {phone}")
    return {"ok": True, "number": pay["receipt_no"], **res}
