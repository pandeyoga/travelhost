"""Regresi: WA PROMO otomasi (winback pelanggan berisiko) wajib menghormati persetujuan pemasaran (UU PDP, S-14).

Ditemukan saat membaca hasil kueri produksi sebelum deploy (2026-12-21): produksi hanya punya 4 dari 25 rule
otomasi (E-20); versi baru memasang sisanya AKTIF saat start, termasuk "Winback pelanggan berisiko" yang dipicu
pemindai RFM ±8 detik sesudah boot — dan mengirim promo ke SEMUA pelanggan at-risk tanpa cek `marketing_consent`,
padahal broadcast/kampanye sudah wajib consent (services/audiences.py). WA layanan tidak boleh ikut terblokir.
"""
import uuid

from test_audit_fixes_r6b import _db, _run


def _winback_action():
    from services.automation import default_rules
    rule = next(r for r in default_rules() if r["event_type"] == "customer.at_risk")
    return rule, next(a for a in rule["actions"] if a["type"] == "send_wa")


def test_winback_promo_wa_requires_marketing_consent():
    from services import automation
    db, tag = _db(), uuid.uuid4().hex[:8]
    rule, action = _winback_action()
    db.customers.insert_many([
        {"id": f"cus_nc_{tag}", "name": "Tanpa Izin", "phone": "081200000001"},
        {"id": f"cus_ok_{tag}", "name": "Dengan Izin", "phone": "081200000002", "marketing_consent": True}])
    try:
        ev = {"type": "customer.at_risk", "id": f"evt_{tag}"}

        async def go(adb):
            no = await automation._execute_action(adb, action, {"customer_id": f"cus_nc_{tag}", "customer_name": "Tanpa Izin",
                                                                "phone": "081200000001"}, rule, ev)
            yes = await automation._execute_action(adb, action, {"customer_id": f"cus_ok_{tag}", "customer_name": "Dengan Izin",
                                                                 "phone": "081200000002"}, rule, ev)
            svc = await automation._execute_action(adb, {"type": "send_wa", "params": {"text": "Booking {code} dikonfirmasi"}},
                                                   {"customer_id": f"cus_nc_{tag}", "phone": "081200000001", "code": "BK-X"},
                                                   {"name": "Konfirmasi", "id": "aur_x"}, {"type": "booking.confirmed"})
            return no, yes, svc
        no, yes, svc = _run(go)
        assert no["status"] == "skipped" and "persetujuan pemasaran" in no["detail"], no
        assert yes["status"] != "skipped", yes
        assert svc["status"] != "skipped" or "persetujuan" not in (svc.get("detail") or ""), svc  # WA layanan tak terblokir
    finally:
        db.customers.delete_many({"id": {"$in": [f"cus_nc_{tag}", f"cus_ok_{tag}"]}})
        db.messages.delete_many({"to": {"$in": ["081200000001", "081200000002", "6281200000001", "6281200000002"]}})
