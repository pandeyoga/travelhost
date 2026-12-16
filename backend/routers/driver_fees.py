"""routers/driver_fees.py — fee driver PER KEBERANGKATAN + pencairan (withdrawal).

Alur:
  1) Rate fee /hari ditetapkan saat ASSIGN dispatch (boleh beda tiap keberangkatan)
     → tersimpan di trip (driver_fee_rate/days/total).
  2) Saat trip SELESAI, fee dikreditkan otomatis ke saldo driver
     (services.trips.finalize_trip_completion → koleksi driver_fee_entries, idempotent per trip).
  3) Driver mengajukan PENCAIRAN (≤ saldo tersedia; saldo langsung DIRESERVASI).
  4) Finance MEMBAYAR — WAJIB unggah bukti transfer → saldo berkurang permanen. Biaya fee
     sudah diakui SAAT TRIP SELESAI (services.driver_fee_ledger, akrual per trip); pembayaran
     hanya MELUNASI expense itu (FIFO) — tidak membuat expense baru (anti dobel). TOLAK
     mengembalikan saldo.

Saldo tersedia = total fee earned − dicairkan (paid) − sedang diajukan (requested).
Section: permukaan driver 'driver-workspace' (owner/ops_admin boleh atas nama driver),
permukaan finance 'finance'.
"""
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile

import re

from core_utils import money, new_id, now_iso, safe_doc
from db import get_db
from dependencies import require_role, require_section
from schemas import DriverFeeAdjustment, DriverFeeReverse
from schemas_ops import DriverBankAccount, WithdrawCreate, WithdrawReject
from services import media_lib as ml
from services import media_store as ms
from services.audit import record
from services.availability import named_lock
from services.finance_controls import assert_segregation

router = APIRouter(prefix="/api", tags=["driver-fees"])
WORKSPACE = require_section("driver-workspace")
FIN = require_section("finance")
OWNER = require_role("owner")


def _acct_key(number) -> str:
    return re.sub(r"\D", "", str(number or ""))


def _master_account(drv: dict):
    acc = (drv or {}).get("bank_account") or {}
    if acc.get("account_number") and acc.get("bank_name") and acc.get("account_name"):
        return {k: acc[k] for k in ("bank_name", "account_number", "account_name")}
    return None


async def _target_driver(db, user, driver_id=None):
    """Driver efektif: owner/ops_admin boleh menunjuk driver lain via driver_id."""
    if driver_id and user.get("role") in ("owner", "ops_admin"):
        return await db.drivers.find_one({"id": driver_id}, {"_id": 0})
    from services.rbac_scope import resolve_driver
    return await resolve_driver(db, user)


async def _fee_numbers(db, driver_id):
    # L-21/E-44: dijumlah di pipeline (dulu to_list 5000/2000 → saldo terpotong diam-diam).
    e_rows = await db.driver_fee_entries.aggregate([
        {"$match": {"driver_id": driver_id}},
        {"$group": {"_id": None, "t": {"$sum": {"$ifNull": ["$amount", 0]}}}}]).to_list(1)
    w_rows = await db.driver_withdrawals.aggregate([
        {"$match": {"driver_id": driver_id, "status": {"$in": ["paid", "requested"]}}},
        {"$group": {"_id": "$status", "t": {"$sum": {"$ifNull": ["$amount", 0]}}}}]).to_list(None)
    by = {r["_id"]: money(r["t"]) for r in w_rows}
    earned = money(e_rows[0]["t"]) if e_rows else 0
    paid, requested = by.get("paid", 0), by.get("requested", 0)
    return {"earned_total": earned, "paid_total": paid, "requested_total": requested,
            "available": money(earned - paid - requested)}


@router.get("/driver/fees")
async def my_fees(driver_id: str = Query(default=None), user=Depends(WORKSPACE)):
    db = get_db()
    drv = await _target_driver(db, user, driver_id)
    if not drv:
        return {"is_driver": False, "earned_total": 0, "paid_total": 0, "requested_total": 0,
                "available": 0, "entries": [], "withdrawals": []}
    nums = await _fee_numbers(db, drv["id"])
    entries = await db.driver_fee_entries.find({"driver_id": drv["id"]}, {"_id": 0}).sort("created_at", -1).to_list(50)
    wds = await db.driver_withdrawals.find({"driver_id": drv["id"]}, {"_id": 0}).sort("created_at", -1).to_list(50)
    await _sign_proofs(db, wds)
    return {"is_driver": True, "driver_id": drv["id"], "driver_name": drv.get("name"),
            "bank_account": _master_account(drv),  # S-11: rekening tujuan pencairan (master)
            **nums, "entries": safe_doc(entries), "withdrawals": safe_doc(wds)}


@router.put("/drivers/{driver_id}/bank-account")
async def set_driver_bank_account(driver_id: str, body: DriverBankAccount, user=Depends(OWNER)):
    """S-11/K-02: rekening tujuan pencairan fee hanya diubah OWNER (dulu rekening diketik bebas di tiap
    pengajuan → ops bisa mengalihkan saldo sopir ke rekening lain). Tercatat di audit."""
    db = get_db()
    drv = await db.drivers.find_one({"id": driver_id}, {"_id": 0})
    if not drv:
        raise HTTPException(status_code=404, detail="Driver tidak ditemukan")
    acc = {"bank_name": body.bank_name.strip(), "account_number": body.account_number.strip(),
           "account_name": body.account_name.strip(), "updated_at": now_iso(), "updated_by": user.get("id")}
    await db.drivers.update_one({"id": driver_id}, {"$set": {"bank_account": acc}})
    await record(db, actor=user, action="update", entity_type="driver_bank_account", entity_id=driver_id,
                 before=drv.get("bank_account"), after=acc,
                 summary=f"Ubah rekening pencairan sopir {drv.get('name')}: {acc['bank_name']} …{_acct_key(acc['account_number'])[-4:]}")
    return {"driver_id": driver_id, "bank_account": _master_account({"bank_account": acc})}


@router.post("/driver/fees/withdraw")
async def request_withdraw(body: WithdrawCreate, user=Depends(WORKSPACE)):
    db = get_db()
    drv = await _target_driver(db, user, body.driver_id)
    if not drv:
        raise HTTPException(status_code=403, detail="Akun Anda belum tertaut ke data driver")
    amount = money(body.amount)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Nominal pencairan harus lebih dari 0")
    # Cek saldo + reservasi HARUS serial per sopir: dulu dua pengajuan paralel sama-sama melihat
    # saldo penuh lalu sama-sama tersimpan → total pengajuan melebihi saldo.
    async with named_lock(db, f"driver-fee:{drv['id']}", "Saldo fee sedang diproses, coba lagi sebentar"):
        return await _reserve_withdrawal(db, drv, body, amount, user)


def _resolve_account(drv: dict, body, user) -> tuple:
    """S-11: rekening tujuan = master sopir. Isian berbeda dari master ditolak (kecuali owner → `override`,
    tercatat). Master kosong → isian dipakai dengan jejak `request` (pembayar wajib memeriksa)."""
    typed = {"bank_name": (body.bank_name or "").strip(), "account_number": (body.account_number or "").strip(),
             "account_name": (body.account_name or "").strip()}
    master = _master_account(drv)
    if master:
        if not typed["account_number"] or _acct_key(typed["account_number"]) == _acct_key(master["account_number"]):
            return master, "master"
        if user.get("role") != "owner":
            raise HTTPException(status_code=400, detail=(
                "Rekening berbeda dari rekening master sopir — minta owner memperbarui rekening sopir"))
        if not all(typed.values()):
            raise HTTPException(status_code=400, detail="Lengkapi bank, nomor & nama rekening")
        return typed, "override"
    if not all(typed.values()) or len(typed["account_number"]) < 3:
        raise HTTPException(status_code=400, detail="Rekening sopir belum ada di data master — isi bank, nomor & nama rekening")
    return typed, "request"


async def _reserve_withdrawal(db, drv, body, amount, user):
    nums = await _fee_numbers(db, drv["id"])
    if amount > nums["available"]:
        raise HTTPException(status_code=400,
                            detail=f"Saldo tersedia hanya Rp {int(nums['available']):,}".replace(",", "."))
    acct, source = _resolve_account(drv, body, user)
    doc = {
        "id": new_id("wdr"), "driver_id": drv["id"], "driver_name": drv.get("name"),
        "amount": amount, **acct, "account_source": source,
        "note": (body.note or "").strip(), "status": "requested",
        "requested_by": user.get("id"), "requested_by_name": user.get("name"), "proof_url": None, "expense_id": None,
        "created_at": now_iso(), "updated_at": now_iso(),
    }
    await db.driver_withdrawals.insert_one(dict(doc))
    note = {"master": "", "override": " — REKENING DITIMPA owner (beda dari master)",
            "request": " — rekening dari pengajuan (master kosong)"}[doc["account_source"]]
    await record(db, actor=user, action="create", entity_type="driver_withdrawal", entity_id=doc["id"],
                 after=doc, summary=f"Pengajuan pencairan fee {drv.get('name')} Rp {int(amount):,}{note}".replace(",", "."))
    return safe_doc(doc)


# ----------------------------------------------------------------- koreksi fee (L-27)
@router.post("/driver/fees/adjustments")
async def adjust_driver_fee(body: DriverFeeAdjustment, user=Depends(OWNER)):
    """L-27: penyesuaian fee sopir (+ tambahan / − potongan) ber-alasan — entri baru, bukan edit DB."""
    from services.driver_fee_ledger import adjust
    return safe_doc(await adjust(get_db(), body, user))


@router.post("/driver/fees/entries/{entry_id}/reverse")
async def reverse_driver_fee(entry_id: str, body: DriverFeeReverse, user=Depends(OWNER)):
    """L-27: pembalik entri fee (negatif berpasangan, unik per entri). Fee yang sudah dicairkan → 409 kecuali
    `allow_settled` (saldo sopir minus, dipotong dari fee berikutnya)."""
    from services.driver_fee_ledger import reverse_entry
    return safe_doc(await reverse_entry(get_db(), entry_id, body, user))


# ----------------------------------------------------------------- sisi FINANCE
@router.get("/payroll/fee-balances")
async def fee_balances(user=Depends(FIN)):
    db = get_db()
    ids = set(await db.driver_fee_entries.distinct("driver_id"))
    ids.update(await db.driver_withdrawals.distinct("driver_id"))
    out = []
    for did in ids:
        drv = await db.drivers.find_one({"id": did}, {"_id": 0, "name": 1})
        nums = await _fee_numbers(db, did)
        out.append({"driver_id": did, "driver_name": (drv or {}).get("name") or "(sopir terhapus)", **nums})
    out.sort(key=lambda r: -r["available"])
    return safe_doc(out)


@router.get("/payroll/withdrawals")
async def list_withdrawals(status: str = Query(default=None), user=Depends(FIN)):
    q = {"status": status} if status else {}
    db = get_db()
    docs = await db.driver_withdrawals.find(q, {"_id": 0}).sort("created_at", -1).to_list(500)
    await _sign_proofs(db, docs)
    return safe_doc(docs)


async def _sign_proofs(db, rows) -> None:
    """S-04: bukti transfer pencairan (rekening sopir) hanya lewat URL bertanda tangan."""
    from services.media_lib import signed_url
    for r in rows:
        if r.get("proof_url"):
            r["proof_url"] = await signed_url(db, r["proof_url"])


@router.post("/payroll/withdrawals/{withdrawal_id}/pay")
async def pay_withdrawal(withdrawal_id: str, proof: UploadFile = File(...),
                         note: str = Form(default=""), user=Depends(FIN)):
    db = get_db()
    doc = await db.driver_withdrawals.find_one({"id": withdrawal_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Pengajuan pencairan tidak ditemukan")
    if doc.get("status") != "requested":
        if doc.get("status") == "paid":  # L-72/R4-16: lengkapi pelunasan akrual yang terputus (idempoten)
            from services.driver_fee_ledger import settle
            await settle(db, doc.get("driver_id"), withdrawal_id)
        raise HTTPException(status_code=400, detail="Hanya pengajuan berstatus 'requested' yang bisa dibayar")
    # S-11/K-02: pembayar ≠ pengaju (kecuali owner; ketat lewat pengaturan `sod_strict`).
    await assert_segregation(db, user, doc.get("requested_by"), "pembayaran pencairan")
    blob = await proof.read()
    if not blob:
        raise HTTPException(status_code=400, detail="Bukti transfer wajib diunggah")
    # INV-MEDIA-03: penulisan berkas SATU PINTU via media_store (validasi MIME/ukuran/path).
    try:
        meta = ms.upload_bytes(blob, (proof.content_type or "").lower(),
                               filename=proof.filename or "bukti-transfer", folder="withdrawals")
    except ms.MediaError as exc:
        raise HTTPException(status_code=400, detail=f"Bukti transfer ditolak: {exc}") from None
    asset = await ml.register_asset(db, meta, user, folder_id="", alt="Bukti transfer pencairan fee",
                                    source="withdrawal")
    proof_url = ml.public_doc(asset).get("url")
    paid_at = now_iso()
    # ATOMIK anti double-pay: klaim status requested→paid dgn compare-and-set DULU,
    # baru catat expense — dua kasir paralel tak mungkin sama-sama membayar.
    patch = {"status": "paid", "paid_at": paid_at, "paid_by": user.get("id"),
             "paid_by_name": user.get("name"), "proof_url": proof_url,
             "admin_note": (note or "").strip(), "updated_at": paid_at}
    claim = await db.driver_withdrawals.update_one(
        {"id": withdrawal_id, "status": "requested"}, {"$set": patch})
    if not claim.modified_count:
        raise HTTPException(status_code=400, detail="Pengajuan sudah diproses (dibayar/ditolak) oleh pengguna lain")
    # Integrasi keuangan: biaya fee sudah diakrualkan per trip → di sini cukup DILUNASI (FIFO).
    # Kas keluar dibaca dari pencairan ini oleh arus kas (finance_automation.cashflow).
    from services.driver_fee_ledger import settle
    await settle(db, doc.get("driver_id"), withdrawal_id)
    await record(db, actor=user, action="pay", entity_type="driver_withdrawal", entity_id=withdrawal_id,
                 before=doc, after={**doc, **patch},
                 summary=f"Bayar pencairan fee {doc.get('driver_name')} Rp {int(doc['amount']):,}".replace(",", "."))
    doc.update(patch)
    await _sign_proofs(db, [doc])
    return safe_doc(doc)


@router.post("/payroll/withdrawals/{withdrawal_id}/reject")
async def reject_withdrawal(withdrawal_id: str, body: WithdrawReject, user=Depends(FIN)):
    db = get_db()
    doc = await db.driver_withdrawals.find_one({"id": withdrawal_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Pengajuan pencairan tidak ditemukan")
    if doc.get("status") != "requested":
        raise HTTPException(status_code=400, detail="Hanya pengajuan berstatus 'requested' yang bisa ditolak")
    patch = {"status": "rejected", "reject_reason": body.reason.strip(),
             "rejected_by": user.get("id"), "updated_at": now_iso()}
    # CAS requested → rejected (pasangan dgn klaim di pay): tolak & bayar paralel tak bisa
    # dua-duanya menang (dulu: dibayar + expense tercatat, lalu status ditimpa 'rejected').
    claim = await db.driver_withdrawals.update_one({"id": withdrawal_id, "status": "requested"}, {"$set": patch})
    if not claim.modified_count:
        raise HTTPException(status_code=400, detail="Pengajuan sudah diproses (dibayar/ditolak) oleh pengguna lain")
    await record(db, actor=user, action="reject", entity_type="driver_withdrawal", entity_id=withdrawal_id,
                 before=doc, after={**doc, **patch},
                 summary=f"Tolak pencairan fee {doc.get('driver_name')}: {body.reason.strip()[:80]}")
    doc.update(patch)
    return safe_doc(doc)
