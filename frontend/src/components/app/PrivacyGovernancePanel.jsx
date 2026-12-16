import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Loader2, Save, ShieldCheck } from "lucide-react";
import apiClient from "@/services/apiClient";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";

// S-14 retensi data pribadi (job DEFAULT NONAKTIF, KP-12) + S-16 batas diskon promo non-owner (KP-18).
const DAYS = [["gps_days", "Jejak GPS (hari)"], ["events_days", "Isi event otomasi (hari)"], ["notifications_days", "Notifikasi terbaca (hari)"]];

export default function PrivacyGovernancePanel() {
  const [ret, setRet] = useState(null);
  const [cap, setCap] = useState("");
  const [busy, setBusy] = useState("");

  const load = useCallback(() => {
    apiClient.get("/privacy/retention").then((r) => setRet(r.data)).catch(() => setRet(null));
    apiClient.get("/governance/promo-policy").then((r) => setCap(String(r.data?.max_percent_non_owner ?? ""))).catch(() => {});
  }, []);
  useEffect(() => { load(); }, [load]);

  const saveRetention = async () => {
    setBusy("ret");
    try {
      const body = { enabled: Boolean(ret.enabled) };
      DAYS.forEach(([k]) => { body[k] = Number(ret[k]); });
      const r = await apiClient.put("/privacy/retention", body);
      setRet((x) => ({ ...x, ...r.data }));
      toast.success("Pengaturan retensi disimpan");
    } catch (e) { toast.error(e?.response?.data?.detail || "Gagal menyimpan retensi"); }
    finally { setBusy(""); }
  };

  const saveCap = async () => {
    setBusy("cap");
    try {
      await apiClient.put("/governance/promo-policy", { max_percent_non_owner: Number(cap) });
      toast.success("Batas diskon promo disimpan");
    } catch (e) { toast.error(e?.response?.data?.detail || "Gagal menyimpan batas promo"); }
    finally { setBusy(""); }
  };

  if (!ret) return null;
  const preview = ret.preview || {};
  return (
    <section className="section-card" data-testid="privacy-governance">
      <div className="section-head"><div className="flex items-center gap-2"><ShieldCheck size={16} className="text-[#007AFF]" /><h2>Privasi & wewenang</h2></div></div>
      <div className="section-body space-y-4">
        <div className="space-y-2">
          <div className="flex items-center justify-between rounded-[10px] border border-[#F2F2F5] px-3 py-2">
            <span className="text-[12.5px]">Hapus otomatis data pribadi lama (harian)</span>
            <Switch checked={Boolean(ret.enabled)} onCheckedChange={(v) => setRet((x) => ({ ...x, enabled: v }))} data-testid="privacy-retention-enabled" />
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            {DAYS.map(([k, label]) => (
              <div key={k} className="space-y-1.5">
                <Label className="text-[12px]">{label}</Label>
                <Input type="number" min={30} value={ret[k] ?? ""} onChange={(e) => setRet((x) => ({ ...x, [k]: e.target.value }))} data-testid={`privacy-${k}`} />
              </div>
            ))}
          </div>
          <p className="text-[11.5px] text-[#8A5300]">{ret.note} Akan terhapus bila dijalankan sekarang: GPS {preview.gps ?? 0}, event {preview.events ?? 0}, notifikasi {preview.notifications ?? 0}.</p>
          <button className="primary-button" onClick={saveRetention} disabled={busy === "ret"} data-testid="privacy-retention-save">
            {busy === "ret" ? <Loader2 size={14} className="animate-spin" /> : <Save size={14} />} Simpan retensi
          </button>
        </div>
        <div className="space-y-2">
          <Label className="text-[12px]">Batas diskon promo (%) untuk admin non-owner</Label>
          <div className="flex items-center gap-2">
            <Input type="number" min={0} max={100} className="max-w-[120px]" value={cap} onChange={(e) => setCap(e.target.value)} data-testid="promo-cap" />
            <button className="secondary-button" onClick={saveCap} disabled={busy === "cap"} data-testid="promo-cap-save">
              {busy === "cap" ? <Loader2 size={14} className="animate-spin" /> : <Save size={14} />} Simpan
            </button>
          </div>
          <p className="text-[11.5px] text-[#6B6B73]">Promo persen di atas batas ini hanya bisa dibuat/diubah pemilik.</p>
        </div>
      </div>
    </section>
  );
}
