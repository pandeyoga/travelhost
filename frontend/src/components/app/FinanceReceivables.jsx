// FinanceReceivables.jsx — tab "Piutang" Keuangan (dipisah dari features/app/Finance.jsx agar
// halaman < 500 baris): daftar AR + usia tagihan + reminder WA (satuan & massal) + catat bayar.
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { BellRing, Loader2, Send, Users, Wallet } from "lucide-react";
import apiClient from "@/services/apiClient";
import { LoadingState, EmptyState, ErrorState } from "@/components/shared/DataStates";
import { PaymentPill } from "@/components/shared/StatusPill";
import PaymentDialog from "@/components/app/PaymentDialog";
import { useAuth } from "@/context/AuthContext";
import { isGroupManaged } from "@/lib/bookingRules";
import { formatCurrency, formatDate } from "@/utils/formatters";

function daysSince(value) {
  if (!value) return null;
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return null;
  return Math.floor((Date.now() - d.getTime()) / 86400000);
}

export default function Receivables({ onChanged }) {
  const { user } = useAuth();
  const isOwner = user?.role === "owner";
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [payBooking, setPayBooking] = useState(null);
  const [remindingAll, setRemindingAll] = useState(false);
  const [remindingId, setRemindingId] = useState("");

  const load = useCallback(() => {
    setLoading(true);
    apiClient.get("/finance/ar")
      .then((r) => { setData(r.data); setError(null); })
      .catch(() => setError("Gagal memuat piutang"))
      .finally(() => setLoading(false));
  }, []);
  useEffect(() => { load(); }, [load]);

  const remindOne = async (bookingId) => {
    setRemindingId(bookingId);
    try {
      const r = await apiClient.post(`/finance/ar/${bookingId}/remind`);
      toast.success(r.data?.sent ? `Reminder WA terkirim ke ${r.data.customer_name || "pelanggan"}` : "Reminder diproses");
    } catch (e) {
      toast.error("Gagal mengirim reminder");
    } finally { setRemindingId(""); }
  };

  const remindAll = async () => {
    setRemindingAll(true);
    try {
      const r = await apiClient.post("/finance/ar/remind-all");
      const sent = r.data?.sent ?? 0;
      toast.success(sent > 0 ? `${sent} reminder WA terkirim` : "Tidak ada piutang jatuh tempo untuk diingatkan");
    } catch (e) {
      toast.error("Gagal mengirim reminder massal");
    } finally { setRemindingAll(false); }
  };

  // L-17: hapus buku piutang macet (owner) — tercatat & bisa dibatalkan dari backend.
  const writeOff = async (r) => {
    const reason = window.prompt(`Hapus buku piutang ${r.code} sebesar ${formatCurrency(r.outstanding)}? Tulis alasannya:`);
    if (!reason || reason.trim().length < 3) return;
    try {
      await apiClient.post(`/finance/ar/${r.booking_id}/write-off`, { reason: reason.trim() });
      toast.success("Piutang dihapuskan");
      load(); onChanged && onChanged();
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Gagal menghapus buku piutang");
    }
  };

  if (loading) return <LoadingState testId="ar-loading" />;
  if (error) return <ErrorState message={error} onRetry={load} />;
  const rows = data?.items || [];
  if (rows.length === 0) return <EmptyState title="Tidak ada piutang" description="Semua tagihan sudah lunas." testId="ar-empty" />;

  return (
    <div className="space-y-3" data-testid="ar-panel">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-[12px] bg-[rgba(255,149,0,0.10)] px-3 py-3 sm:px-4">
        <span className="text-[13px] font-semibold text-[#8C4A00]">
          Total Piutang ({data.count} tagihan)
          {data.awaiting_dp?.count ? <span className="block text-[11.5px] font-normal" data-testid="ar-awaiting-dp">+ {data.awaiting_dp.count} booking menunggu DP ({formatCurrency(data.awaiting_dp.total_outstanding)}) — belum dihitung piutang</span> : null}
          {data.truncated ? <span className="block text-[11.5px] font-normal">Daftar dipotong — total tetap lengkap</span> : null}
        </span>
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-[16px] font-bold tabular-nums text-[#8C4A00]">{formatCurrency(data.total_outstanding)}</span>
          <button className="primary-button" disabled={remindingAll} onClick={remindAll} data-testid="ar-remind-all">
            {remindingAll ? <Loader2 size={14} className="animate-spin" /> : <BellRing size={14} />} Ingatkan Semua (WA)
          </button>
        </div>
      </div>
      <section className="section-card">
        <div className="section-head"><div className="flex items-center gap-2"><Wallet size={16} className="text-[#FF9500]" /><h2>Daftar Piutang</h2></div></div>
        <div className="divide-y divide-[#F2F2F5]" data-testid="ar-list">
          {rows.map((r) => {
            const isFee = r.kind === "cancellation_fee";
            const age = daysSince(r.due_at || r.start_datetime);  // L-17: usia dari jatuh tempo invoice
            // Unit grup GRP-xxxx dibayar di level grup (PaymentDialog per unit → 409). Sisa DENDA unit batal
            // tetap per unit (server mengizinkan), begitu pula rombongan lama (per_unit_legacy).
            const viaGroup = !isFee && Boolean(r.group_id) && isGroupManaged(r);
            return (
              <div key={`${r.kind || "booking"}-${r.booking_id}`} className="flex flex-wrap items-center justify-between gap-3 px-3 py-3 sm:px-4" data-testid={`ar-${r.booking_id}`}>
                <div className="min-w-0">
                  <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px] font-bold text-[#1C1C1E]">
                    <span className="min-w-0 break-words">{r.code} · {r.customer_name}</span>
                    {r.group_code ? <span className="status-pill tone-info" data-testid={`ar-group-${r.booking_id}`}><Users size={10} /> {r.group_code}</span> : null}
                    {isFee ? <span className="status-pill tone-neutral" data-testid={`ar-fee-${r.booking_id}`}>Denda batal</span> : null}
                    {age != null && age > 0 ? <span className="status-pill tone-danger" data-testid={`ar-age-${r.booking_id}`}>{age} hari</span> : null}
                  </p>
                  <p className="text-[11.5px] text-[#6B6B73]">
                    {isFee ? `Denda ${formatCurrency(r.total_amount)}` : `Total ${formatCurrency(r.total_amount)}`} · terbayar {formatCurrency(r.paid_amount)} · jatuh tempo {formatDate(r.due_at || r.start_datetime)}
                  </p>
                </div>
                <div className="flex w-full flex-wrap items-center justify-end gap-2 sm:w-auto sm:flex-shrink-0 sm:gap-3">
                  <div className="mr-auto text-left sm:mr-0 sm:text-right">
                    <p className="text-[10.5px] uppercase text-[#8E8E93]">Sisa</p>
                    <p className="text-[14px] font-bold tabular-nums text-[#A8221A]">{formatCurrency(r.outstanding)}</p>
                  </div>
                  {isFee ? null : <PaymentPill value={r.payment_status} />}
                  <button className="secondary-button" disabled={remindingId === r.booking_id} onClick={() => remindOne(r.booking_id)} data-testid={`ar-remind-${r.booking_id}`}>
                    {remindingId === r.booking_id ? <Loader2 size={13} className="animate-spin" /> : <Send size={13} />} Ingatkan
                  </button>
                  {viaGroup ? (
                    <Link to={`/app/bookings/groups/${r.group_id}`} className="secondary-button" data-testid={`ar-group-open-${r.booking_id}`}
                      title="Pembayaran unit grup dicatat di halaman grup (alokasi DP dulu, konfirmasi serentak)">
                      <Users size={13} /> Buka grup {r.group_code}
                    </Link>
                  ) : (
                    <button className="secondary-button" onClick={() => setPayBooking(isFee
                      ? { id: r.booking_id, code: r.code, customer_name: r.customer_name, status: "cancelled", total_amount: r.total_amount, paid_amount: r.paid_amount, fee_outstanding: r.outstanding }
                      : { id: r.booking_id, code: r.code, customer_name: r.customer_name, status: r.status, total_amount: r.total_amount, paid_amount: r.paid_amount })} data-testid={`ar-pay-${r.booking_id}`}><Wallet size={13} /> Bayar</button>
                  )}
                  {isOwner && !isFee && r.status === "completed" ? (
                    <button className="secondary-button" onClick={() => writeOff(r)} data-testid={`ar-writeoff-${r.booking_id}`}>Hapus buku</button>
                  ) : null}
                </div>
              </div>
            );
          })}
        </div>
      </section>
      <PaymentDialog open={Boolean(payBooking)} onOpenChange={(v) => !v && setPayBooking(null)} booking={payBooking} onSaved={() => { load(); onChanged && onChanged(); }} />
    </div>
  );
}
