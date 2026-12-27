// RulesDialog — owner: aturan pendapatan utama (dipakai semua layar) dan kunci bulan yang sudah dilaporkan.
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Loader2, Lock, LockOpen, SlidersHorizontal } from "lucide-react";
import apiClient from "@/services/apiClient";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from "@/components/ui/dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { lastMonths } from "@/lib/financeLabels";

const BASIS_OPTIONS = [
  ["settled", "Saat lunas", "DP ditahan dulu. Seluruh nilai booking dihitung setelah lunas."],
  ["cash", "Saat uang diterima", "Setiap pembayaran, termasuk DP, dihitung pada bulan uangnya masuk."],
  ["accrual", "Saat perjalanan selesai", "Dihitung pada bulan perjalanan selesai, lunas atau belum. Tanyakan dulu ke konsultan."],
];
const MONTH_OPTIONS = [
  ["departure", "Bulan berangkat", "Lunas November, berangkat Desember: dihitung Desember."],
  ["paid_off", "Bulan lunas", "Lunas November, berangkat Desember: dihitung November."],
];

function Options({ name, options, value, onChange, disabled }) {
  return (
    <div className="space-y-1.5" role="radiogroup">
      {options.map(([k, title, hint]) => (
        <label key={k} className={`flex cursor-pointer items-start gap-2.5 rounded-[10px] border px-3 py-2 ${value === k ? "border-[#007AFF] bg-[#F2F8FF]" : "border-[#E5E5EA]"}`}>
          <input type="radio" name={name} className="mt-1" checked={value === k} disabled={disabled} onChange={() => onChange(k)} data-testid={`rule-${name}-${k}`} />
          <span><span className="block text-[13px] font-semibold text-[#1C1C1E]">{title}</span><span className="block text-[12px] text-[#6B6B73]">{hint}</span></span>
        </label>
      ))}
    </div>
  );
}

export default function RulesDialog({ open, onOpenChange, controls, onSaved }) {
  const [f, setF] = useState(controls);
  const [busy, setBusy] = useState("");
  const months = lastMonths(25).slice(1);
  const [lockTo, setLockTo] = useState(months[0][0]);
  useEffect(() => { if (open) setF(controls); }, [open, controls]);
  const locked = controls?.books_closed_through;
  const label = (k) => (months.find(([m]) => m === k) || [k, k])[1];

  const send = async (kind, path, body, message) => {
    setBusy(kind);
    try {
      const { data } = await apiClient.put(path, body);
      toast.success(message);
      onSaved(data);
      if (kind === "rules") onOpenChange(false);
    } catch (e) { toast.error(e?.response?.data?.detail || "Gagal menyimpan"); }
    finally { setBusy(""); }
  };

  if (!f) return null;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-lg" data-testid="finance-rules-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><SlidersHorizontal size={17} className="text-[#007AFF]" /> Aturan Pendapatan &amp; Kunci Bulan</DialogTitle>
          <DialogDescription>Berlaku untuk Keuangan, Beranda, Laporan, BI Cockpit, dan rasio Payroll. Arus Kas selalu memakai tanggal uang bergerak.</DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          <div>
            <p className="mb-1.5 text-[13px] font-semibold text-[#1C1C1E]">Kapan booking dihitung sebagai pendapatan?</p>
            <Options name="basis" options={BASIS_OPTIONS} value={f.revenue_basis} disabled={Boolean(locked)} onChange={(v) => setF({ ...f, revenue_basis: v })} />
          </div>
          {f.revenue_basis === "settled" ? (
            <>
              <div>
                <p className="mb-1.5 text-[13px] font-semibold text-[#1C1C1E]">Bila lunas sebelum bulan berangkat, masuk bulan mana?</p>
                <Options name="month" options={MONTH_OPTIONS} value={f.revenue_month_rule} disabled={Boolean(locked)} onChange={(v) => setF({ ...f, revenue_month_rule: v })} />
              </div>
              <label className="flex cursor-pointer items-start gap-2.5 text-[13px]">
                <input type="checkbox" className="mt-1" checked={f.cost_follows_booking} disabled={Boolean(locked)}
                  onChange={(e) => setF({ ...f, cost_follows_booking: e.target.checked })} data-testid="rule-cost-follows" />
                <span><span className="block font-semibold text-[#1C1C1E]">Biaya booking ikut bulan pendapatannya</span>
                  <span className="block text-[12px] text-[#6B6B73]">Sewa mitra atau BBM untuk booking yang belum lunas menunggu, supaya labanya tidak pecah di dua bulan.</span></span>
              </label>
            </>
          ) : null}
          <button className="primary-button w-full justify-center" disabled={Boolean(locked) || Boolean(busy)} data-testid="rules-save"
            onClick={() => send("rules", "/finance/controls", { revenue_basis: f.revenue_basis, revenue_month_rule: f.revenue_month_rule, cost_follows_booking: f.cost_follows_booking }, "Aturan pendapatan disimpan")}>
            {busy === "rules" ? <Loader2 size={14} className="animate-spin" /> : null} Simpan aturan
          </button>
          {locked ? <p className="text-[12px] text-[#8C4A00]">Aturan tidak bisa diubah selama ada bulan terkunci, karena angka bulan itu akan ikut berubah.</p> : null}

          <div className="border-t border-[#EFF0F2] pt-4">
            <p className="text-[13px] font-semibold text-[#1C1C1E]">Kunci bulan</p>
            <p className="mb-2 text-[12px] text-[#6B6B73]">Setelah dikunci, pembayaran, biaya, dan tanggalnya di bulan itu dan sebelumnya tidak bisa ditambah atau diubah.</p>
            {locked ? (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] bg-[#F5F6F8] px-3 py-2.5 text-[13px]" data-testid="lock-state">
                <span className="flex items-center gap-2"><Lock size={14} /> Terkunci sampai {label(locked)}</span>
                <button className="secondary-button" disabled={Boolean(busy)} onClick={() => send("unlock", "/finance/period-lock", { closed_through: "" }, "Kunci bulan dibuka")} data-testid="lock-open"><LockOpen size={13} /> Buka kunci</button>
              </div>
            ) : (
              <div className="flex flex-wrap items-center gap-2">
                <Select value={lockTo} onValueChange={setLockTo}>
                  <SelectTrigger className="w-[180px]" data-testid="lock-month"><SelectValue /></SelectTrigger>
                  <SelectContent>{months.map(([k, l]) => <SelectItem key={k} value={k}>{l}</SelectItem>)}</SelectContent>
                </Select>
                <button className="secondary-button" disabled={Boolean(busy)} onClick={() => send("lock", "/finance/period-lock", { closed_through: lockTo }, `Terkunci sampai ${label(lockTo)}`)} data-testid="lock-save"><Lock size={13} /> Kunci sampai akhir bulan itu</button>
              </div>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
