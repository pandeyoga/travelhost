// FinanceRefunds.jsx — tab "Refund" Keuangan (L-19): refund pelanggan yang sudah DIPUTUSKAN saat batal
// tetapi belum DITRANSFER. Kas keluar refund baru dihitung saat ditandai ditransfer (bukti wajib).
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { ExternalLink, Loader2, Undo2 } from "lucide-react";
import apiClient from "@/services/apiClient";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { LoadingState, EmptyState, ErrorState } from "@/components/shared/DataStates";
import { formatCurrency, formatDateTime } from "@/utils/formatters";
import { backendHref } from "@/lib/mediaKind";

const EMPTY = { bank_name: "", account_number: "", account_name: "", note: "" };

export default function FinanceRefunds({ onChanged }) {
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [target, setTarget] = useState(null);
  const [proof, setProof] = useState(null);
  const [form, setForm] = useState(EMPTY);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    setLoading(true);
    apiClient.get("/finance/refunds")
      .then((r) => { setRows(Array.isArray(r.data) ? r.data : []); setError(null); })
      .catch(() => setError("Gagal memuat refund"))
      .finally(() => setLoading(false));
  }, []);
  useEffect(() => { load(); }, [load]);

  const pay = async () => {
    if (!proof) { toast.error("Bukti transfer refund wajib diunggah"); return; }
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append("proof", proof);
      Object.entries(form).forEach(([k, v]) => fd.append(k, v || ""));
      await apiClient.post(`/finance/refunds/${target.id}/pay`, fd, { headers: { "Content-Type": "multipart/form-data" } });
      toast.success("Refund ditandai sudah ditransfer");
      setTarget(null); setProof(null); setForm(EMPTY);
      load(); onChanged && onChanged();
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Gagal menandai refund");
    } finally { setBusy(false); }
  };

  if (loading) return <LoadingState testId="refunds-loading" />;
  if (error) return <ErrorState message={error} onRetry={load} />;
  if (rows.length === 0) return <EmptyState title="Belum ada refund" description="Refund muncul di sini saat booking berbayar dibatalkan." testId="refunds-empty" />;

  const pending = rows.filter((r) => r.refund_status === "pending");
  return (
    <div className="space-y-3" data-testid="refunds-panel">
      <div className="rounded-[12px] bg-[rgba(255,149,0,0.10)] px-4 py-3 text-[13px] font-semibold text-[#8C4A00]">
        {pending.length} refund belum ditransfer · {formatCurrency(pending.reduce((a, r) => a + Math.abs(Number(r.amount || 0)), 0))}
      </div>
      <section className="section-card">
        <div className="section-head"><div className="flex items-center gap-2"><Undo2 size={16} className="text-[#FF9500]" /><h2>Refund Pelanggan</h2></div></div>
        <div className="divide-y divide-[#F2F2F5]" data-testid="refunds-list">
          {rows.map((r) => (
            <div key={r.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3" data-testid={`refund-${r.id}`}>
              <div className="min-w-0">
                <p className="text-[13px] font-bold text-[#1C1C1E]">{r.booking_code || r.booking_id} · {r.customer_name || "-"}</p>
                <p className="text-[11.5px] text-[#6B6B73]">Diputuskan {formatDateTime(r.paid_at)}{r.refund_paid_at ? ` · ditransfer ${formatDateTime(r.refund_paid_at)}` : ""}</p>
              </div>
              <div className="flex flex-shrink-0 items-center gap-3">
                <span className="text-[14px] font-bold tabular-nums text-[#A8221A]">{formatCurrency(Math.abs(Number(r.amount || 0)))}</span>
                {r.refund_status === "pending" ? (
                  <button className="secondary-button" onClick={() => setTarget(r)} data-testid={`refund-pay-${r.id}`}>Tandai ditransfer</button>
                ) : (
                  <span className="flex items-center gap-2">
                    <span className="status-pill tone-success">Ditransfer</span>
                    {r.refund_proof_url ? (
                      <a className="flex items-center gap-1 text-[11.5px] font-semibold text-[#007AFF]" href={backendHref(r.refund_proof_url)} target="_blank" rel="noreferrer"><ExternalLink size={11} /> Bukti</a>
                    ) : null}
                  </span>
                )}
              </div>
            </div>
          ))}
        </div>
      </section>

      <Dialog open={Boolean(target)} onOpenChange={(v) => { if (!v) { setTarget(null); setProof(null); setForm(EMPTY); } }}>
        <DialogContent className="sm:max-w-md" data-testid="refund-pay-dialog">
          <DialogHeader>
            <DialogTitle>Transfer Refund</DialogTitle>
            <DialogDescription>{target ? `${target.booking_code} · ${formatCurrency(Math.abs(Number(target.amount || 0)))}` : ""}</DialogDescription>
          </DialogHeader>
          <div className="space-y-2">
            <input type="file" accept="image/jpeg,image/png,image/webp" onChange={(e) => setProof(e.target.files?.[0] || null)} data-testid="refund-proof-input"
              className="block w-full text-[12.5px] file:mr-3 file:rounded-md file:border-0 file:bg-[#EAF2FF] file:px-3 file:py-1.5 file:text-[12px] file:font-semibold file:text-[#0058CC]" />
            <Input value={form.bank_name} onChange={(e) => setForm((f) => ({ ...f, bank_name: e.target.value }))} placeholder="Bank tujuan" />
            <Input value={form.account_number} onChange={(e) => setForm((f) => ({ ...f, account_number: e.target.value }))} placeholder="Nomor rekening tujuan" />
            <Input value={form.account_name} onChange={(e) => setForm((f) => ({ ...f, account_name: e.target.value }))} placeholder="Atas nama" />
            <Input value={form.note} onChange={(e) => setForm((f) => ({ ...f, note: e.target.value }))} placeholder="Catatan / no. referensi (opsional)" />
          </div>
          <DialogFooter className="mt-2">
            <button className="secondary-button" onClick={() => setTarget(null)}>Batal</button>
            <button className="primary-button" disabled={busy || !proof} onClick={pay} data-testid="refund-pay-confirm">
              {busy ? <Loader2 size={14} className="animate-spin" /> : null} Tandai ditransfer
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
