// BookingGroupDetail — satu transaksi multi-unit (GRP-xxxx): ringkasan TURUNAN dari unit (server),
// daftar unit, riwayat pembayaran grup + alokasinya, catat pembayaran grup (DP dulu), batal grup.
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { toast } from "sonner";
import { ArrowLeft, Ban, Loader2, Users, Wallet } from "lucide-react";
import apiClient from "@/services/apiClient";
import { useResource } from "@/hooks/useResource";
import { LoadingState, ErrorState } from "@/components/shared/DataStates";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { BookingStatusPill, PaymentStatePill } from "@/components/app/bookings/BookingListParts";
import { bookingStatusLabel, bookingStatusTone } from "@/lib/statusLabels";
import { formatCurrency, formatDateTime } from "@/utils/formatters";

const METHODS = [{ v: "transfer", l: "Transfer" }, { v: "cash", l: "Tunai" }, { v: "qris", l: "QRIS" }];
const newKey = () => (crypto?.randomUUID?.() || `gpy-${Date.now()}-${Math.random()}`);

function Stat({ label, value, tone, testId }) {
  return (
    <div className="rounded-xl border border-[#E5E5EA] bg-white px-3 py-2.5">
      <div className="text-[11px] font-semibold uppercase tracking-wide text-[#8E8E93]">{label}</div>
      <div className={`mt-0.5 text-[16px] font-bold tabular-nums ${tone || "text-[#1C1C1E]"}`} data-testid={testId}>{value}</div>
    </div>
  );
}

function GroupPaymentDialog({ open, onOpenChange, group, onSaved }) {
  const s = group?.summary || {};
  const [amount, setAmount] = useState("");
  const [method, setMethod] = useState("transfer");
  const [note, setNote] = useState("");
  const [preview, setPreview] = useState(null);
  const [saving, setSaving] = useState(false);
  const [key, setKey] = useState("");

  useEffect(() => {
    if (!open) return;
    setAmount(s.dp_outstanding > 0 ? String(s.dp_outstanding) : ""); setMethod("transfer"); setNote("");
    setPreview(null); setKey(newKey());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => {
    if (!open || !(Number(amount) > 0) || !group?.id) { setPreview(null); return undefined; }
    const t = setTimeout(() => {
      apiClient.post(`/booking-groups/${group.id}/payments/preview`, { amount: Number(amount) })
        .then(({ data }) => setPreview(data)).catch(() => setPreview(null));
    }, 300);
    return () => clearTimeout(t);
  }, [open, amount, group?.id]);

  const submit = async () => {
    setSaving(true);
    try {
      const { data } = await apiClient.post(`/booking-groups/${group.id}/payments`,
        { amount: Number(amount), method, note, idempotency_key: key });
      toast.success(data.confirmed_units ? `Pembayaran tercatat · ${data.confirmed_units} unit dikonfirmasi` : "Pembayaran grup tercatat");
      onOpenChange(false);
      onSaved();
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Gagal mencatat pembayaran grup");
    } finally { setSaving(false); }
  };
  const over = preview && preview.unplaced > 0;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg" data-testid="group-pay-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><Wallet size={18} /> Catat Pembayaran Grup</DialogTitle>
          <DialogDescription>
            Satu transfer pelanggan dibagi otomatis: DP tiap unit dulu, lalu unit yang berangkat paling awal.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2 text-[12px]">
            <div className="rounded-lg bg-[#F7F8FA] px-3 py-2">Sisa tagihan<br /><b className="tabular-nums">{formatCurrency(s.outstanding)}</b></div>
            <div className="rounded-lg bg-[#F7F8FA] px-3 py-2">Sisa DP grup<br /><b className="tabular-nums text-[#0A5BD3]">{formatCurrency(s.dp_outstanding)}</b></div>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-[11px] font-semibold text-[#6B6B73]">Nominal (Rp)</label>
              <Input type="number" min={1} value={amount} onChange={(e) => setAmount(e.target.value)} data-testid="gp-amount" />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-semibold text-[#6B6B73]">Metode</label>
              <Select value={method} onValueChange={setMethod}>
                <SelectTrigger data-testid="gp-method"><SelectValue /></SelectTrigger>
                <SelectContent>{METHODS.map((m) => <SelectItem key={m.v} value={m.v}>{m.l}</SelectItem>)}</SelectContent>
              </Select>
            </div>
          </div>
          <Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Catatan (mis. rekening asal / no. referensi)" data-testid="gp-note" />
          {preview ? (
            <div className="rounded-lg border border-[#E5E5EA]" data-testid="gp-preview">
              <div className="border-b border-[#E5E5EA] px-3 py-1.5 text-[11px] font-semibold text-[#6B6B73]">Rencana alokasi</div>
              {preview.lines.map((l) => (
                <div key={l.line_no} className="flex items-center justify-between px-3 py-1 text-[12px]">
                  <span>{l.code} · {l.vehicle_name} <span className="text-[#8E8E93]">({l.type === "dp" ? "DP" : "pelunasan"})</span></span>
                  <span className="tabular-nums">{formatCurrency(l.amount)}</span>
                </div>
              ))}
              {over ? <div className="px-3 py-1.5 text-[12px] font-semibold text-[#A8221A]">Melebihi sisa tagihan grup sebesar {formatCurrency(preview.unplaced)}</div> : null}
            </div>
          ) : null}
        </div>
        <DialogFooter className="mt-2">
          <button className="secondary-button" onClick={() => onOpenChange(false)}>Batal</button>
          <button className="primary-button" disabled={saving || !(Number(amount) > 0) || over} onClick={submit} data-testid="gp-submit">
            {saving ? <Loader2 size={14} className="animate-spin" /> : null} Simpan Pembayaran
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function CancelGroupDialog({ open, onOpenChange, group, onSaved }) {
  const [reason, setReason] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => { if (open) setReason(""); }, [open]);
  const submit = async () => {
    setSaving(true);
    try {
      await apiClient.post(`/booking-groups/${group.id}/cancel`, { reason });
      toast.success(`${group.code} dibatalkan`);
      onOpenChange(false); onSaved();
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Gagal membatalkan grup");
    } finally { setSaving(false); }
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" data-testid="group-cancel-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><Ban size={18} /> Batalkan Seluruh Grup</DialogTitle>
          <DialogDescription>
            Semua unit yang belum berjalan dibatalkan dan armada dilepas. Hanya untuk grup yang belum menerima
            pembayaran — grup yang sudah dibayar dibatalkan per unit agar denda/refund tercatat.
          </DialogDescription>
        </DialogHeader>
        <Input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Alasan pembatalan" data-testid="gc-reason" />
        <DialogFooter className="mt-2">
          <button className="secondary-button" onClick={() => onOpenChange(false)}>Kembali</button>
          <button className="primary-button !bg-[#D93025]" disabled={saving} onClick={submit} data-testid="gc-submit">
            {saving ? <Loader2 size={14} className="animate-spin" /> : null} Batalkan Grup
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export default function BookingGroupDetail() {
  const { groupId } = useParams();
  const { data: g, loading, error, reload } = useResource(`/booking-groups/${groupId}`);
  const [payOpen, setPayOpen] = useState(false);
  const [cancelOpen, setCancelOpen] = useState(false);

  if (loading && !g) return <LoadingState testId="group-loading" />;
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!g) return null;
  const s = g.summary || {};
  const anyPaid = (g.bookings || []).some((b) => Number(b.paid_amount) > 0);
  const canPay = s.outstanding > 0 && s.status !== "cancelled";
  const canCancel = !anyPaid && ["hold", "confirmed"].includes(s.status);

  return (
    <div className="space-y-4" data-testid="group-detail-page">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <Link to="/app/bookings" className="inline-flex items-center gap-1 text-[12px] font-semibold text-[#007AFF] hover:underline">
            <ArrowLeft size={12} /> Booking &amp; Trip
          </Link>
          <h1 className="mt-1 flex flex-wrap items-center gap-2 text-[20px] font-bold text-[#1C1C1E]">
            <Users size={18} /> <span data-testid="group-code">{g.code}</span>
            <span className={`status-pill tone-${bookingStatusTone(s.status)}`} data-testid="group-status">{bookingStatusLabel(s.status, { short: true })}</span>
          </h1>
          <p className="text-[13px] text-[#6B6B73]">
            {g.customer_name} · {s.active_units} unit aktif dari {s.unit_count} · {formatDateTime(s.start_datetime)} – {formatDateTime(s.end_datetime)}
          </p>
          {g.note ? <p className="mt-0.5 text-[12px] text-[#8E8E93]">{g.note}</p> : null}
        </div>
        <div className="flex flex-wrap gap-2">
          {canCancel ? <button className="secondary-button !text-[#A8221A]" onClick={() => setCancelOpen(true)} data-testid="group-cancel-open"><Ban size={14} /> Batalkan grup</button> : null}
          {canPay ? <button className="primary-button" onClick={() => setPayOpen(true)} data-testid="group-pay-open"><Wallet size={14} /> Catat pembayaran</button> : null}
        </div>
      </div>

      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        <Stat label="Total" value={formatCurrency(s.total_amount)} testId="group-total" />
        <Stat label="Terbayar" value={formatCurrency(s.paid_amount)} tone="text-[#1B7F3B]" testId="group-paid" />
        <Stat label="Sisa tagihan" value={formatCurrency(s.outstanding)} testId="group-outstanding" />
        <Stat label={s.dp_required ? "Sisa DP grup" : "DP grup"}
          value={s.dp_required ? formatCurrency(s.dp_outstanding) : (g.require_dp && g.confirmed_at ? "Terpenuhi" : "—")}
          tone={s.dp_outstanding > 0 ? "text-[#0A5BD3]" : (g.require_dp && g.confirmed_at ? "text-[#1B7F3B]" : undefined)} testId="group-dp" />
      </div>
      {s.status === "hold" ? (
        <div className="rounded-lg border border-[#B9D5FF] bg-[#EAF2FF] px-3 py-2 text-[12.5px] text-[#0A5BD3]" data-testid="group-hold-note">
          Unit dikunci sampai {formatDateTime(g.hold_expires_at)}. Semua unit dikonfirmasi serentak setelah DP grup
          ({formatCurrency(s.dp_required)}) lunas.
        </div>
      ) : null}

      <div className="rounded-xl border border-[#E5E5EA] bg-white">
        <div className="border-b border-[#E5E5EA] px-3 py-2 text-[13px] font-semibold text-[#1C1C1E]">Unit ({(g.bookings || []).length})</div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] text-[12.5px]" data-testid="group-units">
            <thead className="text-left text-[11px] uppercase text-[#8E8E93]">
              <tr><th className="px-3 py-2">#</th><th className="px-3 py-2">Kode</th><th className="px-3 py-2">Armada &amp; sopir</th>
                <th className="px-3 py-2">Jadwal</th><th className="px-3 py-2 text-right">Total / terbayar</th><th className="px-3 py-2">Status</th></tr>
            </thead>
            <tbody className="divide-y divide-[#F0F0F3]">
              {(g.bookings || []).map((b) => (
                <tr key={b.id} data-testid={`group-unit-${b.code}`}>
                  <td className="px-3 py-2 text-[#8E8E93]">{b.group_index}</td>
                  <td className="px-3 py-2 font-semibold">{b.code}</td>
                  <td className="px-3 py-2">
                    <span className="block">{b.vehicle_name}</span>
                    <span className={`block text-[11px] ${b.driver_name ? "text-[#8E8E93]" : "text-[#A8221A]"}`}>{b.driver_name || "Belum ada sopir"}</span>
                  </td>
                  <td className="px-3 py-2">{formatDateTime(b.start_datetime)}<span className="block text-[11px] text-[#8E8E93]">s/d {formatDateTime(b.end_datetime)}</span></td>
                  <td className="px-3 py-2 text-right tabular-nums">{formatCurrency(b.total_amount)}
                    <span className="block text-[11px] text-[#1B7F3B]">terbayar {formatCurrency(b.paid_amount || 0)}</span></td>
                  <td className="px-3 py-2"><div className="flex flex-col items-start gap-1"><BookingStatusPill status={b.status} /><PaymentStatePill booking={b} /></div></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="border-t border-[#F0F0F3] px-3 py-2 text-[11px] text-[#8E8E93]">
          Penugasan sopir, jadwal ulang, invoice, dan pembatalan dengan denda/refund tetap per unit dari daftar Booking &amp; Trip.
        </p>
      </div>

      <div className="rounded-xl border border-[#E5E5EA] bg-white">
        <div className="border-b border-[#E5E5EA] px-3 py-2 text-[13px] font-semibold text-[#1C1C1E]">Pembayaran grup</div>
        {(g.payments || []).length ? (
          <div className="divide-y divide-[#F0F0F3]" data-testid="group-payments">
            {g.payments.map((p) => (
              <details key={p.id} className="px-3 py-2">
                <summary className="flex cursor-pointer items-center justify-between gap-2 text-[12.5px]">
                  <span>{formatDateTime(p.paid_at)} · {p.method}{p.note ? ` · ${p.note}` : ""}
                    {p.state !== "applied" ? <span className="ml-1 status-pill tone-warning">{p.state === "needs_review" ? "perlu ditinjau" : p.state}</span> : null}</span>
                  <b className="tabular-nums">{formatCurrency(p.amount)}</b>
                </summary>
                <div className="mt-1 space-y-0.5 pl-3">
                  {(p.plan || []).map((l) => (
                    <div key={l.line_no} className="flex justify-between text-[12px] text-[#6B6B73]">
                      <span>{l.code} · {l.type === "dp" ? "DP" : "pelunasan"}</span><span className="tabular-nums">{formatCurrency(l.amount)}</span>
                    </div>
                  ))}
                </div>
              </details>
            ))}
          </div>
        ) : <p className="px-3 py-4 text-[12px] text-[#8E8E93]">Belum ada pembayaran.</p>}
      </div>

      <GroupPaymentDialog open={payOpen} onOpenChange={setPayOpen} group={g} onSaved={reload} />
      <CancelGroupDialog open={cancelOpen} onOpenChange={setCancelOpen} group={g} onSaved={reload} />
    </div>
  );
}
