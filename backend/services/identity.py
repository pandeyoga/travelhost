"""services/identity.py — Identity & Dedupe (Phase 9 / B4).

Normalisasi nomor telepon ke +62 (E.164 ringkas) + deduplikasi kontak.
Dipakai saat: pembuatan customer (manual), konversi lead/penawaran → customer,
pemesanan publik, WhatsApp masuk, dan auto-link lead ke customer yang sudah ada.

Aturan normalisasi telepon (L-59 / R4-23 — dulu `0062…`, `+62 0…` dan digit lebar-penuh
menghasilkan kunci berbeda → pelanggan & percakapan ganda):
  * NFKC + semua digit Unicode (lebar-penuh "０８１２", Arab-Indik, …) → digit ASCII
  * awalan internasional `00`            → dibuang (0062812… = +62812…)
  * `62 0…` (mis. "+62 0812…")          → `62…` (nol trunk setelah kode negara dibuang)
  * 08xxxx                              → +628xxxx
  * 62xxxx / 8xxx                       → +62xxxx
  * selainnya                           → "+" + digit
Email: NFKC + trim + huruf kecil (`normalize_email`).

Kunci dedupe (A1-14/E-28): **telepon ter-normalisasi**. Email TIDAK lagi menjadi kunci bila
telepon diberikan — email pemesan publik tak terverifikasi; dulu pemesan yang salah ketik email
orang lain menempelkan booking (beserta tautan status bertoken) ke pelanggan itu. Email hanya
dipakai bila kontak tidak punya telepon sama sekali.
"""
import re
import unicodedata

from pymongo.errors import DuplicateKeyError

from core_utils import new_id, now_iso


def _ascii_digits(text: str) -> str:
    out = []
    for ch in text:
        if "0" <= ch <= "9":
            out.append(ch)
            continue
        try:
            dec = unicodedata.decimal(ch)
        except (TypeError, ValueError):
            continue
        out.append(str(dec))
    return "".join(out)


def normalize_phone(phone) -> str:
    """Kembalikan nomor ter-normalisasi (+62…) atau "" bila tak valid."""
    if not phone:
        return ""
    text = unicodedata.normalize("NFKC", str(phone))
    digits = _ascii_digits(text)
    if not digits:
        return ""
    if digits.startswith("00"):          # awalan panggilan internasional (0062…)
        digits = digits[2:]
    if digits.startswith("620"):         # "+62 0812…" → nol trunk setelah kode negara
        digits = "62" + digits[3:].lstrip("0")
    if not digits:
        return ""
    if digits.startswith("62"):
        return "+" + digits
    if digits.startswith("0"):
        rest = digits.lstrip("0")
        return "+62" + rest if rest else ""
    if digits.startswith("8"):
        return "+62" + digits
    return "+" + digits


def normalize_email(email) -> str:
    """Email kanonik untuk simpan & cari: NFKC, tanpa spasi tepi, huruf kecil."""
    if not email:
        return ""
    return unicodedata.normalize("NFKC", str(email)).strip().lower()


def _email_query(email: str) -> dict:
    """Cocokkan email tanpa peka huruf besar (data lama masih bercampur kapitalisasi)."""
    return {"$regex": f"^{re.escape(email)}$", "$options": "i"}


async def find_customer_by_identity(db, phone=None, email=None, *, email_as_key=True):
    """Cari customer berdasarkan identitas (normalized → mentah → email).

    `email_as_key=False` → email hanya dipakai bila telepon kosong/tak valid (jalur publik:
    email tak terverifikasi tidak boleh menautkan pesanan ke pelanggan lain).
    """
    norm = normalize_phone(phone)
    if norm:
        c = await db.customers.find_one({"phone_normalized": norm}, {"_id": 0})
        if c:
            return c
    if phone:
        c = await db.customers.find_one({"phone": phone}, {"_id": 0})
        if c:
            return c
    em = normalize_email(email)
    if em and (email_as_key or not norm):
        c = await db.customers.find_one({"email": _email_query(em)}, {"_id": 0})
        if c:
            return c
    return None


async def _unarchive(db, customer: dict) -> dict:
    """Pelanggan yang diarsipkan lalu kembali memesan → aktifkan lagi (L-61: arsip, bukan hapus)."""
    if customer.get("archived"):
        await db.customers.update_one({"id": customer["id"]},
                                      {"$set": {"archived": False, "restored_at": now_iso()}})
        customer = {**customer, "archived": False}
    return customer


async def ensure_customer(db, *, name, phone="", email="", type="individual",
                          city="", address="", notes=""):
    """Dedupe-or-create. Return (customer, created: bool).

    Bila kontak sudah ada → kembalikan yang ada (backfill phone_normalized/email
    bila masih kosong). Bila belum → buat baru dengan phone_normalized terisi.
    Telepon = kunci; email hanya kunci bila telepon tidak ada (A1-14).
    """
    email = normalize_email(email)
    existing = await find_customer_by_identity(db, phone=phone, email=email, email_as_key=False)
    if existing:
        patch = {}
        norm = existing.get("phone_normalized") or normalize_phone(existing.get("phone") or phone)
        if norm and not existing.get("phone_normalized"):
            patch["phone_normalized"] = norm
        if email and not existing.get("email"):
            patch["email"] = email
        if patch:
            try:
                await db.customers.update_one({"id": existing["id"]}, {"$set": patch})
                existing.update(patch)
            except DuplicateKeyError:  # nomor ter-normalisasi milik pelanggan lain (data lama)
                pass
        return await _unarchive(db, existing), False

    doc = {
        "id": new_id("cus"), "name": (name or "Customer").strip(),
        "phone": phone or "", "phone_normalized": normalize_phone(phone),
        "email": email or "", "type": type or "individual", "city": city or "",
        "address": address or "", "total_trips": 0, "lifetime_value": 0.0,
        "notes": notes or "", "created_at": now_iso(),
    }
    try:
        await db.customers.insert_one(doc)
    except DuplicateKeyError:
        # ID-RACE: request paralel lain memenangkan pembuatan utk nomor ter-normalisasi yang sama.
        # Ambil pemenangnya (idempoten dedupe) alih-alih membuat duplikat / melempar 500.
        norm = normalize_phone(phone)
        winner = await db.customers.find_one({"phone_normalized": norm}, {"_id": 0}) if norm else None
        if winner:
            return await _unarchive(db, winner), False
        raise
    return doc, True


async def booking_contact_phone(db, booking: dict) -> str:
    """SATU fungsi "nomor kontak booking" (A1-14/A1-19).

    Prioritas: `contact_phone` (pemesan web) → `phone` → telepon master pelanggan. Dulu permintaan
    ulasan hanya membaca `contact_phone`, sehingga booking ERP/penawaran/rombongan (tanpa field itu)
    tak pernah dikirimi tetapi barisnya tetap berstatus `sent`.
    """
    booking = booking or {}
    for key in ("contact_phone", "phone"):
        val = str(booking.get(key) or "").strip()
        if val and normalize_phone(val):
            return val
    cid = booking.get("customer_id")
    if cid:
        cust = await db.customers.find_one({"id": cid}, {"_id": 0, "phone": 1}) or {}
        val = str(cust.get("phone") or "").strip()
        if val and normalize_phone(val):
            return val
    return ""
