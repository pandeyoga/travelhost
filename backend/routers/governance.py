"""routers/governance.py — tata kelola data & wewenang (audit 2026-12-16: S-14, S-16).

* Privasi (owner saja; UU PDP — perlu dikonfirmasi ke konsultan):
  - `GET  /api/privacy/customers/{id}/export`     ekspor data pribadi seorang pelanggan (JSON)
  - `POST /api/privacy/customers/{id}/anonymize`  anonimkan identitas pelanggan (body `{"confirm":"ANONIMKAN"}`)
  - `GET/PUT /api/privacy/retention`              pengaturan retensi (job DEFAULT NONAKTIF)
  - `POST /api/privacy/retention/run`             jalankan sekarang / pratinjau (`dry_run`)
* Wewenang promo:
  - `GET /api/governance/promo-policy` (section cms) · `PUT` (owner) — batas % diskon non-owner.
"""
from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import JSONResponse

from core_utils import now_iso
from db import get_db
from dependencies import require_role, require_section
from services import privacy as pv
from services import promos as promo_svc
from services.audit import record

router = APIRouter(prefix="/api", tags=["governance"])
OWNER = require_role("owner")
CMS = require_section("cms")


@router.get("/privacy/customers/{customer_id}/export")
async def export_customer_data(customer_id: str, user=Depends(OWNER)):
    db = get_db()
    try:
        data = await pv.export_customer(db, customer_id)
    except pv.PrivacyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    await record(db, actor=user, action="export", entity_type="customer_pii", entity_id=customer_id,
                 summary=f"Ekspor data pribadi pelanggan {customer_id} (hak akses subjek)")
    return JSONResponse(content=data, headers={
        "Content-Disposition": f'attachment; filename="data-pribadi-{customer_id}.json"',
        "Cache-Control": "no-store"})


@router.post("/privacy/customers/{customer_id}/anonymize")
async def anonymize_customer(customer_id: str, body: dict = Body(default={}), user=Depends(OWNER)):
    if str((body or {}).get("confirm") or "").strip().upper() != "ANONIMKAN":
        raise HTTPException(status_code=400, detail='Ketik "ANONIMKAN" untuk konfirmasi — tindakan ini tidak bisa dibatalkan')
    db = get_db()
    try:
        res = await pv.anonymize_customer(db, customer_id, user)
    except pv.PrivacyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    await record(db, actor=user, action="anonymize", entity_type="customer", entity_id=customer_id,
                 after={"counts": res["counts"]},
                 summary=f"Anonimisasi data pribadi pelanggan {customer_id} (hak hapus subjek)")
    return res


@router.get("/privacy/retention")
async def get_retention(user=Depends(OWNER)):
    db = get_db()
    cfg = await pv.get_retention(db)
    cfg["preview"] = await pv.run_retention(db, dry_run=True)
    return cfg


@router.put("/privacy/retention")
async def put_retention(body: dict = Body(default={}), user=Depends(OWNER)):
    db = get_db()
    before = await pv.get_retention(db)
    try:
        out = await pv.save_retention(db, body or {}, user.get("email") or user.get("id"))
    except pv.PrivacyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    await record(db, actor=user, action="update", entity_type="settings", entity_id=pv.RETENTION_KEY,
                 before={k: before[k] for k in pv.DEFAULT_RETENTION},
                 after={k: out[k] for k in pv.DEFAULT_RETENTION},
                 summary=f"Ubah retensi data pribadi (aktif={out['enabled']})")
    return out


@router.post("/privacy/retention/run")
async def run_retention(body: dict = Body(default={}), user=Depends(OWNER)):
    db = get_db()
    dry = bool((body or {}).get("dry_run", True))
    res = await pv.run_retention(db, dry_run=dry, force=True)
    if not dry and res.get("enabled") is False:
        raise HTTPException(status_code=400, detail="Retensi masih nonaktif — aktifkan dulu di pengaturan")
    if not dry:
        await record(db, actor=user, action="purge", entity_type="settings", entity_id=pv.RETENTION_KEY,
                     after=res, summary="Jalankan retensi data pribadi (manual)")
    return res


@router.get("/governance/promo-policy")
async def get_promo_policy(user=Depends(CMS)):
    out = await promo_svc.get_policy(get_db())
    out["applies_to"] = "non-owner (marketing/ops); owner tanpa batas"
    out["can_edit"] = user.get("role") == "owner"
    return out


@router.put("/governance/promo-policy")
async def put_promo_policy(body: dict = Body(default={}), user=Depends(OWNER)):
    try:
        cap = float((body or {}).get("max_percent_non_owner"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="max_percent_non_owner wajib angka 0–100") from None
    if not 0 <= cap <= 100:
        raise HTTPException(status_code=400, detail="max_percent_non_owner wajib angka 0–100")
    db = get_db()
    before = await promo_svc.get_policy(db)
    await db.settings.update_one({"key": promo_svc.POLICY_KEY}, {"$set": {
        "key": promo_svc.POLICY_KEY,
        "value": {"max_percent_non_owner": cap, "updated_at": now_iso(),
                  "updated_by": user.get("email") or user.get("id")}}}, upsert=True)
    await record(db, actor=user, action="update", entity_type="settings", entity_id=promo_svc.POLICY_KEY,
                 before={"max_percent_non_owner": before["max_percent_non_owner"]},
                 after={"max_percent_non_owner": cap}, summary=f"Batas diskon promo non-owner → {cap:g}%")
    return await promo_svc.get_policy(db)
