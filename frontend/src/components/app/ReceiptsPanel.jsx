import { useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { CalendarClock, Download, Eye, Loader2, ReceiptText, Send, Users } from "lucide-react";
import apiClient from "@/services/apiClient";
import { LoadingState, EmptyState, ErrorState } from "@/components/shared/DataStates";
import PaymentDateDialog from "@/components/app/finance/PaymentDateDialog";
import useMonthList from "@/components/app/finance/useMonthList";
import { ListFooter, ScopeToggle } from "@/components/app/finance/ListControls";
import { useAuth } from "@/context/AuthContext";
import { paymentMethodLabel } from "@/lib/statusLabels";
import { formatCurrency, formatDate } from "@/utils/formatters";

const TYPE = { dp: "DP", settlement: "Pelunasan", full: "Penuh" };

export async function openPdf(url) {
  try {
    const res = await apiClient.get(url, { responseType: "blob" });
    window.open(window.URL.createObjectURL(res.data), "_blank", "noopener");
  } catch (e) { toast.error("Gagal membuka PDF"); }
}

export async function downloadPdf(url, filename) {
  try {
    const res = await apiClient.get(url, { responseType: "blob" });
    const a = document.createElement("a");
    a.href = window.URL.createObjectURL(res.data); a.download = filename; document.body.appendChild(a); a.click(); a.remove();
  } catch (e) { toast.error("Gagal mengunduh PDF"); }
}

// Satu transfer grup GRP-xxxx = SATU kwitansi di level penerimaan grup (bukan per unit; baris per unit
// tidak dikembalikan server). Baris grup (`scope: "group"`, id = id penerimaan grup) memakai endpoint grup.
const isGroupRow = (p) => p.scope === "group";
const base = (p) => (isGroupRow(p) ? `/booking-groups/${p.group_id}/payments/${p.id}` : `/payments/${p.id}`);
// Kwitansi yang dibatalkan karena penerimaannya dibalik (salah catat) — tidak diterbitkan/dikirim lagi.
const isVoided = (p) => Boolean(p.receipt_voided_at || p.reversed);

export default function ReceiptsPanel({ period, monthLabel, onChanged }) {
  const { user } = useAuth();
  const list = useMonthList("/receipts", period, "Gagal memuat pembayaran");
  const { rows, loading, error, load } = list;
  const [busy, setBusy] = useState("");
  const [dateTarget, setDateTarget] = useState(null);

  const issue = async (p) => {
    setBusy(p.id);
    try { const r = await apiClient.post(`${base(p)}/receipt`); toast.success(`Kwitansi ${r.data.receipt_no} diterbitkan`); load(); }
    catch (e) { toast.error(e?.response?.data?.detail || "Gagal menerbitkan kwitansi"); }
    finally { setBusy(""); }
  };
  const sendWa = async (p) => {
    setBusy(`wa-${p.id}`);
    try { const r = await apiClient.post(`${base(p)}/receipt/send-wa`); toast.success(`Kwitansi ${r.data.number} terkirim via WhatsApp`); load(); }
    catch (e) { toast.error(e?.response?.data?.detail || "Gagal mengirim kwitansi"); }
    finally { setBusy(""); }
  };

  if (loading) return <LoadingState testId="receipts-loading" />;
  if (error) return <ErrorState message={error} onRetry={load} />;
  const scope = <ScopeToggle list={list} label={monthLabel} testId="receipts" />;
  if (rows.length === 0) return (
    <div className="space-y-3">{scope}<EmptyState title="Belum ada pembayaran" description={list.scope === "month" ? `Tidak ada uang diterima pada ${monthLabel}.` : "Kwitansi diterbitkan dari pembayaran yang tercatat (tab Piutang › Bayar)."} testId="receipts-empty" /></div>
  );

  return (
    <div className="space-y-3">
    {scope}
    <section className="section-card" data-testid="receipts-panel">
      <div className="section-head"><div className="flex items-center gap-2"><ReceiptText size={16} className="text-[#34C759]" /><h2>Kwitansi Pembayaran</h2></div></div>
      <div className="divide-y divide-[#F2F2F5]" data-testid="receipts-list">
        {rows.map((p) => {
          const group = isGroupRow(p);
          const voided = isVoided(p);
          return (
            <div key={`${group ? "g" : "p"}-${p.id}`} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3" data-testid={`receipt-${p.id}`}>
              <div className="min-w-0">
                <p className="flex flex-wrap items-center gap-2 text-[13px] font-bold text-[#1C1C1E]">
                  {p.receipt_no ? <span className={`font-mono ${voided ? "text-[#8E8E93] line-through" : ""}`} data-testid={`receipt-no-${p.id}`}>{p.receipt_no}</span>
                    : <span className="text-[#8E8E93]">Belum ada kwitansi</span>}
                  {group ? (
                    <Link to={`/app/bookings/groups/${p.group_id}`} className="status-pill tone-info hover:opacity-80" data-testid={`receipt-group-${p.id}`}
                      title="Penerimaan grup — satu kwitansi untuk semua unit">
                      <Users size={10} /> Grup {p.group_code}
                    </Link>
                  ) : <span className={`status-pill ${p.type === "dp" ? "tone-warning" : "tone-success"}`}>{TYPE[p.type] || p.type}</span>}
                  {voided ? <span className="status-pill tone-danger" data-testid={`receipt-voided-${p.id}`}>Dibatalkan (pembalik)</span> : null}
                </p>
                <p className="truncate text-[11.5px] text-[#6B6B73]">{p.customer_name} · {p.booking_code} · {paymentMethodLabel(p.method)} · {formatDate(p.paid_at)}</p>
              </div>
              <div className="flex flex-shrink-0 items-center gap-2">
                <span className={`text-[14px] font-bold tabular-nums ${voided ? "text-[#8E8E93] line-through" : "text-[#126E2C]"}`}>{formatCurrency(p.amount)}</span>
                {user?.role === "owner" && !voided && !p.credit_id ? (
                  <button className="icon-button !h-8 !w-8" title="Ubah tanggal bayar" onClick={() => setDateTarget(p)} data-testid={`receipt-date-${p.id}`}><CalendarClock size={14} /></button>
                ) : null}
                {voided ? (
                  p.receipt_no ? (
                    <button className="icon-button !h-8 !w-8" title="Lihat PDF (arsip)" onClick={() => openPdf(`${base(p)}/receipt/pdf`)} data-testid={`receipt-view-${p.id}`}><Eye size={14} /></button>
                  ) : null
                ) : !p.receipt_no ? (
                  <button className="primary-button !h-8" disabled={busy === p.id} onClick={() => issue(p)} data-testid={`receipt-issue-${p.id}`}>{busy === p.id ? <Loader2 size={13} className="animate-spin" /> : <ReceiptText size={13} />} Terbitkan</button>
                ) : (
                  <>
                    <button className="icon-button !h-8 !w-8" title="Lihat PDF" onClick={() => openPdf(`${base(p)}/receipt/pdf`)} data-testid={`receipt-view-${p.id}`}><Eye size={14} /></button>
                    <button className="icon-button !h-8 !w-8" title="Unduh PDF" onClick={() => downloadPdf(`${base(p)}/receipt/pdf?download=true`, `${p.receipt_no.replaceAll("/", "-")}.pdf`)} data-testid={`receipt-pdf-${p.id}`}><Download size={14} /></button>
                    <button className="icon-button !h-8 !w-8 !text-[#127A36]" title="Kirim via WhatsApp" disabled={busy === `wa-${p.id}`} onClick={() => sendWa(p)} data-testid={`receipt-wa-${p.id}`}>{busy === `wa-${p.id}` ? <Loader2 size={14} className="animate-spin" /> : <Send size={14} />}</button>
                  </>
                )}
              </div>
            </div>
          );
        })}
      </div>
      <ListFooter list={list} testId="receipts" />
      <PaymentDateDialog payment={dateTarget} onOpenChange={(v) => !v && setDateTarget(null)} onSaved={() => { load(); onChanged && onChanged(); }} />
    </section>
    </div>
  );
}
