"""routers/payroll.py — Driver Payroll / HR Lite (E11 Phase C).

Kompensasi driver (embedded `drivers.comp`) + payout per periode (koleksi `driver_payouts`, dpo_)
dengan alur draft → approved → paid + integrasi Finance (expenses kategori gaji_driver).
Akses section 'finance' (owner/ops_admin). Logika akrual di services/payroll.py.
"""
from datetime import date
from io import BytesIO

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from pymongo.errors import DuplicateKeyError

from core_utils import money, now_iso, safe_doc
from db import get_db
from dependencies import require_section
from schemas import DriverCompUpdate, PayoutGenerate, PayoutUpdate, PayoutBulkGenerate
from services import payroll as pr
from services.finance_controls import assert_segregation
from services.payroll_export import slip_pdf, slip_xlsx
from services.audit import record

router = APIRouter(prefix="/api", tags=["payroll"])
FIN = require_section("finance")


# ----------------------------------------------------------------- Kompensasi per driver
@router.get("/drivers/{driver_id}/compensation")
async def get_compensation(driver_id: str, user=Depends(FIN)):
    db = get_db()
    drv = await db.drivers.find_one({"id": driver_id}, {"_id": 0})
    if not drv:
        raise HTTPException(status_code=404, detail="Driver tidak ditemukan")
    return {"driver_id": driver_id, "driver_name": drv.get("name"), "comp": pr.get_comp(drv)}


@router.patch("/drivers/{driver_id}/compensation")
async def update_compensation(driver_id: str, body: DriverCompUpdate, user=Depends(FIN)):
    db = get_db()
    drv = await db.drivers.find_one({"id": driver_id}, {"_id": 0})
    if not drv:
        raise HTTPException(status_code=404, detail="Driver tidak ditemukan")
    current = pr.get_comp(drv)
    updates = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    if updates.get("revenue_base") and updates["revenue_base"] not in ("trip", "booking"):
        raise HTTPException(status_code=400, detail="revenue_base harus 'trip' atau 'booking'")
    current.update(updates)
    await db.drivers.update_one({"id": driver_id}, {"$set": {"comp": current}})
    await record(db, actor=user, action="update", entity_type="driver_comp", entity_id=driver_id,
                 after=current, summary=f"Ubah kompensasi driver {drv.get('name')}")
    return {"driver_id": driver_id, "driver_name": drv.get("name"), "comp": current}


# ----------------------------------------------------------------- Payouts
@router.get("/payroll/summary")
async def payroll_summary(user=Depends(FIN)):
    return await pr.summary(get_db())


@router.get("/payroll/payouts")
async def list_payouts(driver_id: str = Query(default=None), status: str = Query(default=None),
                       user=Depends(FIN)):
    q = {}
    if driver_id:
        q["driver_id"] = driver_id
    if status:
        q["status"] = status
    docs = await get_db().driver_payouts.find(q, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return safe_doc(docs)


def _valid_period(start: str, end: str) -> None:
    """R4-22: periode = tanggal kalender sah YYYY-MM-DD (dulu '2027-02-30' diterima sbg string)."""
    try:
        s, e = date.fromisoformat(str(start or "")[:10]), date.fromisoformat(str(end or "")[:10])
    except ValueError:
        raise HTTPException(status_code=400, detail="Periode tidak valid — format tanggal YYYY-MM-DD") from None
    if e < s or len(str(start)) != 10 or len(str(end)) != 10:
        raise HTTPException(status_code=400, detail="Periode tidak valid (mulai ≤ selesai)")


@router.post("/payroll/payouts/generate")
async def generate_payout(body: PayoutGenerate, user=Depends(FIN)):
    db = get_db()
    if body.period_type not in pr.PERIOD_TYPES:
        raise HTTPException(status_code=400, detail="Tipe periode tidak valid (monthly/weekly/per_trip)")
    _valid_period(body.period_start, body.period_end)
    drv = await db.drivers.find_one({"id": body.driver_id}, {"_id": 0})
    if not drv:
        raise HTTPException(status_code=404, detail="Driver tidak ditemukan")
    from services.availability import named_lock
    # R4-07: cek tumpang-tindih + insert serial per sopir (dulu klik ganda = 5 payout periode sama).
    async with named_lock(db, f"payroll:{body.driver_id}", "Payout sopir sedang dibuat, coba lagi sebentar"):
        # RC-06: cegah payout dgn periode TUMPANG-TINDIH (bukan hanya kecocokan persis) untuk
        # driver yang sama → trip yg sama tak dihitung di 2 payout (anti beban ganda P&L).
        dup = await db.driver_payouts.find_one({
            "driver_id": body.driver_id,
            "period_start": {"$lte": body.period_end},
            "period_end": {"$gte": body.period_start},
        })
        if dup:
            raise HTTPException(
                status_code=400,
                detail=f"Payout periode tumpang-tindih sudah ada ({dup.get('period_start')}—{dup.get('period_end')})")
        payout = await pr.build_accrual(db, drv, body.period_type, body.period_start, body.period_end)
        # S-11: pembuat dicatat → penyetuju/pembayar ≠ pembuat (kecuali owner; ketat lewat pengaturan)
        payout.update({"created_by": user.get("id"), "created_by_name": user.get("name")})
        try:
            await db.driver_payouts.insert_one(dict(payout))
        except DuplicateKeyError:  # L-16: unik (sopir, periode) — lapis DB di bawah kunci
            raise HTTPException(status_code=400, detail="Payout periode ini sudah ada") from None
    await record(db, actor=user, action="create", entity_type="driver_payout", entity_id=payout["id"],
                 after=payout, summary=f"Generate payout {drv.get('name')} {body.period_start}—{body.period_end}")
    return safe_doc(payout)


@router.post("/payroll/payouts/generate-bulk")
async def generate_bulk(body: PayoutBulkGenerate, user=Depends(FIN)):
    db = get_db()
    if body.period_type not in pr.PERIOD_TYPES:
        raise HTTPException(status_code=400, detail="Tipe periode tidak valid (monthly/weekly/per_trip)")
    _valid_period(body.period_start, body.period_end)
    result = await pr.bulk_generate(db, body.period_type, body.period_start, body.period_end, body.driver_ids, user=user)
    await record(db, actor=user, action="create", entity_type="driver_payout", entity_id="bulk",
                 after={"period": f"{body.period_start}—{body.period_end}", **{k: result[k] for k in ("created_count", "skipped_count")}},
                 summary=f"Generate payout massal {body.period_start}—{body.period_end}: {result['created_count']} dibuat, {result['skipped_count']} dilewati")
    return result


@router.get("/payroll/payouts/{payout_id}")
async def get_payout(payout_id: str, user=Depends(FIN)):
    doc = await get_db().driver_payouts.find_one({"id": payout_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Payout tidak ditemukan")
    return safe_doc(doc)


@router.patch("/payroll/payouts/{payout_id}")
async def update_payout(payout_id: str, body: PayoutUpdate, user=Depends(FIN)):
    db = get_db()
    doc = await db.driver_payouts.find_one({"id": payout_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Payout tidak ditemukan")
    if doc.get("status") != "draft":
        raise HTTPException(status_code=400, detail="Hanya payout berstatus draft yang bisa diubah")
    before = dict(doc)
    updates = body.model_dump(exclude_unset=True)
    if "bonuses" in updates and updates["bonuses"] is not None:
        doc["bonuses"] = [{"label": b.get("label", ""), "amount": money(b.get("amount"))} for b in updates["bonuses"]]
    if "deductions" in updates and updates["deductions"] is not None:
        doc["deductions"] = [{"label": d.get("label", ""), "amount": money(d.get("amount"))} for d in updates["deductions"]]
    if "notes" in updates and updates["notes"] is not None:
        doc["notes"] = updates["notes"]
    pr.compute_totals(doc)
    doc["updated_at"] = now_iso()
    # L-16/E-42: CAS draft — dulu approve di sela baca & tulis membuat total payout ≠ expense gaji.
    res = await db.driver_payouts.update_one({"id": payout_id, "status": "draft"}, {"$set": {
        "bonuses": doc["bonuses"], "deductions": doc["deductions"], "notes": doc["notes"],
        "gross": doc["gross"], "bonus_total": doc["bonus_total"],
        "deduction_total": doc["deduction_total"], "total": doc["total"], "updated_at": doc["updated_at"],
    }})
    if not res.matched_count:
        raise HTTPException(status_code=409, detail="Payout sudah disetujui/diubah — muat ulang")
    await record(db, actor=user, action="update", entity_type="driver_payout", entity_id=payout_id,  # S-13
                 before={k: before.get(k) for k in ("bonuses", "deductions", "notes", "total")},
                 after={k: doc.get(k) for k in ("bonuses", "deductions", "notes", "total")},
                 summary=f"Ubah payout {doc.get('driver_name')}: total {before.get('total')} → {doc.get('total')}")
    return safe_doc(doc)


@router.post("/payroll/payouts/{payout_id}/approve")
async def approve_payout(payout_id: str, user=Depends(FIN)):
    db = get_db()
    doc = await db.driver_payouts.find_one({"id": payout_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Payout tidak ditemukan")
    if doc.get("status") != "draft":
        if doc.get("status") in ("approved", "paid") and not doc.get("expense_id") and _stale(doc.get("approved_at")):
            await _ensure_payout_expense(db, doc)  # L-72/R4-13: lengkapi approve yang terputus (bukan yang sedang jalan)
        raise HTTPException(status_code=400, detail="Hanya payout draft yang bisa disetujui")
    await assert_segregation(db, user, doc.get("created_by"), "persetujuan payroll")
    patch = {
        "status": "approved", "approver_id": user.get("id"), "approver_name": user.get("name"),
        "approved_at": now_iso(), "updated_at": now_iso(),
    }
    # CAS draft → approved DULU: hanya pemenang yang membuat expense. Dulu dua klik/approve
    # paralel sama-sama lolos cek 'draft' → expense payroll tercatat ganda di P&L.
    if not await db.driver_payouts.find_one_and_update({"id": payout_id, "status": "draft"}, {"$set": patch}):
        raise HTTPException(status_code=409, detail="Payout sudah diproses — muat ulang")
    # Integrasi Finance: buat expense akrual (masuk P&L) — sekali saja (idempoten per payout).
    patch["expense_id"] = await _ensure_payout_expense(db, doc)
    # L-27: trip yang dihitung payout ini ditautkan eksplisit (trip tak bisa masuk dua payout).
    if doc.get("trip_ids"):
        await db.trips.update_many({"id": {"$in": doc["trip_ids"]}, "payout_id": None}, {"$set": {"payout_id": payout_id}})
    await record(db, actor=user, action="approve", entity_type="driver_payout", entity_id=payout_id,
                 before=doc, after={**doc, **patch}, summary=f"Setujui payout {doc.get('driver_name')} ({doc.get('total')})")
    doc.update(patch)
    return safe_doc(doc)


@router.post("/payroll/payouts/{payout_id}/pay")
async def pay_payout(payout_id: str, user=Depends(FIN)):
    db = get_db()
    doc = await db.driver_payouts.find_one({"id": payout_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Payout tidak ditemukan")
    if doc.get("status") != "approved":
        raise HTTPException(status_code=400, detail="Payout harus disetujui sebelum dibayar")
    await assert_segregation(db, user, doc.get("created_by"), "pembayaran payroll")
    if not doc.get("expense_id"):  # L-72/R4-13: approve terputus sebelum biaya tercatat
        doc["expense_id"] = await _ensure_payout_expense(db, doc)
    paid_at = now_iso()
    patch = {"status": "paid", "paid_at": paid_at, "updated_at": paid_at}
    if not await db.driver_payouts.find_one_and_update({"id": payout_id, "status": "approved"}, {"$set": patch}):
        raise HTTPException(status_code=409, detail="Payout sudah diproses — muat ulang")
    # Realisasi kas: tandai expense terkait sebagai lunas.
    if doc.get("expense_id"):
        await db.expenses.update_one({"id": doc["expense_id"]}, {"$set": {"paid": True, "paid_at": paid_at}})
    await record(db, actor=user, action="pay", entity_type="driver_payout", entity_id=payout_id,
                 before=doc, after={**doc, **patch}, summary=f"Bayar payout {doc.get('driver_name')} ({doc.get('total')})")
    doc.update(patch)
    return safe_doc(doc)


def _stale(ts, seconds: int = 30) -> bool:
    """Persetujuan lebih tua dari `seconds` (atau tanpa stempel) = terputus, bukan sedang diproses."""
    from datetime import datetime, timedelta, timezone
    from services.geo import parse_iso
    t = parse_iso(ts) if ts else None
    return t is None or t < datetime.now(timezone.utc) - timedelta(seconds=seconds)


async def _ensure_payout_expense(db, doc: dict):
    """Expense akrual payroll (idempoten per payout) + tautkan ke payout. Return expense_id | None."""
    exp_id = doc.get("expense_id") or await pr.create_payout_expense(db, doc)
    if exp_id and exp_id != doc.get("expense_id"):
        await db.driver_payouts.update_one({"id": doc["id"]}, {"$set": {"expense_id": exp_id}})
    return exp_id


@router.delete("/payroll/payouts/{payout_id}")
async def delete_payout(payout_id: str, user=Depends(FIN)):
    db = get_db()
    doc = await db.driver_payouts.find_one({"id": payout_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Payout tidak ditemukan")
    if doc.get("status") != "draft":
        raise HTTPException(status_code=400, detail="Hanya payout draft yang bisa dihapus")
    await db.driver_payouts.delete_one({"id": payout_id})
    await record(db, actor=user, action="delete", entity_type="driver_payout", entity_id=payout_id,
                 before=doc, summary=f"Hapus payout draft {doc.get('driver_name')}")
    return {"deleted": True, "id": payout_id}


@router.get("/payroll/payouts/{payout_id}/slip")
async def payout_slip(payout_id: str, format: str = Query(default="pdf"), user=Depends(FIN)):
    db = get_db()
    doc = await db.driver_payouts.find_one({"id": payout_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Payout tidak ditemukan")
    company = (await db.settings.find_one({"key": "company_info"}, {"_id": 0}) or {}).get("value") or {}
    safe = safe_doc(doc)
    label = f"{safe.get('driver_name', 'driver')}-{safe.get('period_start', '')}".replace(" ", "_")
    if format == "excel":
        blob = slip_xlsx(safe, company)
        return StreamingResponse(
            BytesIO(blob),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="slip-{label}.xlsx"'})
    blob = slip_pdf(safe, company)
    return StreamingResponse(
        BytesIO(blob), media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="slip-{label}.pdf"'})
