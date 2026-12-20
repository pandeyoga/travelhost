// BookingGroupDetail — satu transaksi multi-unit (GRP-xxxx): ringkasan TURUNAN dari unit (server), daftar unit,
// pembayaran grup + alokasinya (titipan, PPh 23, kwitansi per penerimaan), invoice grup, batal sebagian dengan
// PRATINJAU (denda → realokasi → refund), jadwal ulang subset, bukti transfer grup, tautan status publik,
// perpanjang batas hold semua unit serentak, peringatan pembayaran ganda (lunak — tidak memblokir),
// penyesuaian tagihan per unit. Aksi uang berdampak (kembalikan titipan, balik salah catat, verifikasi
// bukti) memakai dialog berdampak di components/app/bookings/GroupActionDialogs (bukan window.prompt).
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { toast } from "sonner";
import {
  AlertTriangle, ArrowLeft, Ban, CalendarClock, Copy, FileText, Hourglass, Link2, Loader2, PlusCircle, Receipt, Send, Users, Wallet,
} from "lucide-react";
import apiClient from "@/services/apiClient";
import { useResource } from "@/hooks/useResource";
import { LoadingState, ErrorState } from "@/components/shared/DataStates";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { BookingStatusPill, PaymentStatePill } from "@/components/app/bookings/BookingListParts";
import {
  ReversePaymentDialog, TitipanRefundDialog, UnitAdjustmentDialog, VerifyProofDialog,
} from "@/components/app/bookings/GroupActionDialogs";
import ConfirmDialog from "@/components/shared/ConfirmDialog";
import { useAuth } from "@/context/AuthContext";
import {
  PAYMENT_METHOD_OPTIONS as METHODS, bookingStatusLabel, bookingStatusTone, groupOpStateLabel, groupOpStateTone,
  invoiceStatusLabel, invoiceStatusTone, paymentMethodLabel, proofStatusLabel, proofStatusTone, withholdingStatusLabel,
} from "@/lib/statusLabels";
import { formatCurrency, formatDateTime } from "@/utils/formatters";

const LINE_TYPE = { dp: "DP", settlement: "pelunasan", realokasi: "realokasi", refund: "refund" };
const KIND_LABEL = { receipt: "Penerimaan", refund: "Pengembalian", reallocation: "Realokasi antar-unit", reversal: "Pembalik salah catat" };
const INV_KIND = [{ v: "dp", l: "DP grup" }, { v: "settlement", l: "Pelunasan" }, { v: "full", l: "Tagihan penuh" }];
const EXTEND_HOURS = [6, 12, 24, 48, 72];
const newKey = () => (crypto?.randomUUID?.() || `grp-${Date.now()}-${Math.random()}`);
const err = (e, fb) => toast.error(e?.response?.data?.detail || fb);
const wib = (v) => (v ? `${v.length === 16 ? `${v}:00` : v}+07:00` : "");

async function openPdf(url) {
  try {
    const res = await apiClient.get(url, { responseType: "blob" });
    window.open(window.URL.createObjectURL(res.data), "_blank", "noopener");
  } catch (e) { err(e, "Gagal membuka PDF"); }
}

function Stat({ label, value, tone, testId }) {
  return (
    <div className="rounded-xl border border-[#E5E5EA] bg-white px-3 py-2.5">
      <div className="text-[11px] font-semibold uppercase tracking-wide text-[#8E8E93]">{label}</div>
      <div className={`mt-0.5 text-[16px] font-bold tabular-nums ${tone || "text-[#1C1C1E]"}`} data-testid={testId}>{value}</div>
    </div>
  );
}

function Section({ title, action, children, testId }) {
  return (
    <div className="rounded-xl border border-[#E5E5EA] bg-white" data-testid={testId}>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E5E5EA] px-3 py-2">
        <span className="text-[13px] font-semibold text-[#1C1C1E]">{title}</span>{action}
      </div>
      {children}
    </div>
  );
}

function GroupPaymentDialog({ open, onOpenChange, group, onSaved }) {
  const s = group?.summary || {};
  const [f, setF] = useState({});
  const [preview, setPreview] = useState(null);
  const [saving, setSaving] = useState(false);
  const set = (patch) => setF((cur) => ({ ...cur, ...patch }));

  useEffect(() => {
    if (!open) return;
    setF({ amount: s.dp_outstanding > 0 ? String(s.dp_outstanding) : "", method: "transfer", note: "", bank_ref: "",
      paid_at: "", titipan: false, wh_amount: "", wh_no: "", key: newKey() });
    setPreview(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => {
    if (!open || !(Number(f.amount) > 0) || !group?.id) { setPreview(null); return undefined; }
    const t = setTimeout(() => {
      apiClient.post(`/booking-groups/${group.id}/payments/preview`,
        { amount: Number(f.amount), paid_at: f.paid_at ? wib(f.paid_at) : null })
        .then(({ data }) => setPreview(data)).catch(() => setPreview(null));
    }, 300);
    return () => clearTimeout(t);
  }, [open, f.amount, f.paid_at, group?.id]);

  const over = preview && preview.unplaced > 0;
  const dups = preview?.possible_duplicates || [];
  const submit = async () => {
    setSaving(true);
    try {
      const body = { amount: Number(f.amount), method: f.method, note: f.note, bank_ref: f.bank_ref,
        idempotency_key: f.key, accept_unapplied: Boolean(over && f.titipan), paid_at: f.paid_at ? wib(f.paid_at) : null };
      if (Number(f.wh_amount) > 0) body.withholding = { amount: Number(f.wh_amount), bukti_potong_no: f.wh_no, status: "pending" };
      const { data } = await apiClient.post(`/booking-groups/${group.id}/payments`, body);
      toast.success(data.confirmed_units ? `Pembayaran tercatat · ${data.confirmed_units} unit dikonfirmasi`
        : data.unapplied_amount > 0 ? `Tercatat · titipan ${formatCurrency(data.unapplied_amount)}` : "Pembayaran grup tercatat");
      if (data.possible_duplicate) toast.warning("Kemungkinan pembayaran ganda — cocokkan dengan mutasi bank (tidak diblokir)");
      onOpenChange(false); onSaved();
    } catch (e) { err(e, "Gagal mencatat pembayaran grup"); } finally { setSaving(false); }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-lg" data-testid="group-pay-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><Wallet size={18} /> Catat Pembayaran Grup</DialogTitle>
          <DialogDescription>Satu transfer dibagi otomatis: DP tiap unit dulu, lalu unit yang berangkat paling awal.</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2 text-[12px]">
            <div className="rounded-lg bg-[#F7F8FA] px-3 py-2">Sisa tagihan<br /><b className="tabular-nums">{formatCurrency(s.outstanding)}</b></div>
            <div className="rounded-lg bg-[#F7F8FA] px-3 py-2">Sisa DP grup<br /><b className="tabular-nums text-[#0A5BD3]">{formatCurrency(s.dp_outstanding)}</b></div>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <Input type="number" min={1} value={f.amount || ""} onChange={(e) => set({ amount: e.target.value })} placeholder="Nominal diterima (Rp)" data-testid="gp-amount" />
            <Select value={f.method || "transfer"} onValueChange={(v) => set({ method: v })}>
              <SelectTrigger data-testid="gp-method"><SelectValue /></SelectTrigger>
              <SelectContent>{METHODS.map((m) => <SelectItem key={m.v} value={m.v}>{m.l}</SelectItem>)}</SelectContent>
            </Select>
            <Input type="datetime-local" value={f.paid_at || ""} onChange={(e) => set({ paid_at: e.target.value })} title="Tanggal transfer (WIB)" data-testid="gp-paid-at" />
            <Input value={f.bank_ref || ""} onChange={(e) => set({ bank_ref: e.target.value })} placeholder="No. referensi bank" data-testid="gp-bank-ref" />
          </div>
          <Input value={f.note || ""} onChange={(e) => set({ note: e.target.value })} placeholder="Catatan" data-testid="gp-note" />
          <details className="rounded-lg border border-[#E5E5EA] px-3 py-2 text-[12px]">
            <summary className="cursor-pointer font-semibold text-[#3a3f4a]">Potongan PPh 23 oleh pelanggan (opsional)</summary>
            <div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2">
              <Input type="number" min={0} value={f.wh_amount || ""} onChange={(e) => set({ wh_amount: e.target.value })} placeholder="Nominal dipotong" data-testid="gp-wh-amount" />
              <Input value={f.wh_no || ""} onChange={(e) => set({ wh_no: e.target.value })} placeholder="No. bukti potong" data-testid="gp-wh-no" />
            </div>
            <p className="mt-1 text-[11px] text-[#8E8E93]">Dicatat sebagai data (tidak dialokasikan ke unit). Perlakuan pajak perlu dikonfirmasi ke konsultan.</p>
          </details>
          {preview ? (
            <div className="rounded-lg border border-[#E5E5EA]" data-testid="gp-preview">
              <div className="border-b border-[#E5E5EA] px-3 py-1.5 text-[11px] font-semibold text-[#6B6B73]">Rencana alokasi</div>
              {preview.lines.map((l) => (
                <div key={l.line_no} className="flex items-center justify-between px-3 py-1 text-[12px]">
                  <span>{l.code} · {l.vehicle_name} <span className="text-[#8E8E93]">({LINE_TYPE[l.type] || l.type})</span></span>
                  <span className="tabular-nums">{formatCurrency(l.amount)}</span>
                </div>
              ))}
              {over ? (
                <label className="flex items-start gap-2 border-t border-[#F0F0F3] px-3 py-2 text-[12px] text-[#8C4A00]">
                  <input type="checkbox" checked={Boolean(f.titipan)} onChange={(e) => set({ titipan: e.target.checked })} className="mt-0.5 h-4 w-4 accent-[#007AFF]" data-testid="gp-accept-titipan" />
                  <span>Kelebihan <b>{formatCurrency(preview.unplaced)}</b> melebihi tagihan unit aktif (lebih bayar / transfer terlambat).
                    Catat sebagai <b>titipan</b> — nanti dialokasikan atau dikembalikan.</span>
                </label>
              ) : null}
            </div>
          ) : null}
          {dups.length ? (
            <div className="flex gap-2 rounded-lg border border-[#FFE1B3] bg-[#FFF7EA] px-3 py-2 text-[12px] text-[#8C4A00]" data-testid="gp-duplicate-warning">
              <AlertTriangle size={14} className="mt-0.5 flex-shrink-0" />
              <span>
                Kemungkinan <b>pembayaran ganda</b>: sudah ada {dups.length} penerimaan {formatCurrency(Number(f.amount))} pada tanggal
                transfer yang sama / baru saja dicatat
                ({dups.map((d) => `${formatDateTime(d.paid_at)}${d.receipt_no ? ` · ${d.receipt_no}` : ""}`).join("; ")}).
                Cocokkan dengan mutasi bank. Tetap bisa disimpan bila memang transfer terpisah.
              </span>
            </div>
          ) : null}
        </div>
        <DialogFooter className="mt-2">
          <button className="secondary-button" onClick={() => onOpenChange(false)}>Batal</button>
          <button className="primary-button" disabled={saving || !(Number(f.amount) > 0) || (over && !f.titipan)} onClick={submit} data-testid="gp-submit">
            {saving ? <Loader2 size={14} className="animate-spin" /> : null} Simpan Pembayaran
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function CancelUnitsDialog({ open, onOpenChange, group, onSaved }) {
  const units = (group?.bookings || []).filter((b) => ["hold", "confirmed"].includes(b.status));
  const [sel, setSel] = useState({});
  const [fees, setFees] = useState({});
  const [opt, setOpt] = useState({ reallocate: true, refund_method: "transfer", reason: "", key: "" });
  const [plan, setPlan] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!open) return;
    setSel({}); setFees({}); setPlan(null); setOpt({ reallocate: true, refund_method: "transfer", reason: "", key: newKey() });
  }, [open]);
  const ids = Object.keys(sel).filter((k) => sel[k]);
  const body = () => ({ booking_ids: ids, fees: ids.map((id) => ({ booking_id: id, fee: Number(fees[id]) || 0 })),
    reallocate: opt.reallocate, refund_method: opt.refund_method, reason: opt.reason, idempotency_key: opt.key });
  const doPreview = async () => {
    setBusy(true);
    try { setPlan((await apiClient.post(`/booking-groups/${group.id}/cancel-units/preview`, body())).data); }
    catch (e) { setPlan(null); err(e, "Pratinjau gagal"); } finally { setBusy(false); }
  };
  const execute = async () => {
    setBusy(true);
    try {
      await apiClient.post(`/booking-groups/${group.id}/cancel-units`, body());
      toast.success(`${ids.length} unit dibatalkan`); onOpenChange(false); onSaved();
    } catch (e) { err(e, "Gagal membatalkan unit"); } finally { setBusy(false); }
  };
  const code = (id) => (group?.bookings || []).find((b) => b.id === id)?.code || id;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-xl" data-testid="group-cancel-units-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><Ban size={18} /> Batalkan Unit</DialogTitle>
          <DialogDescription>
            Uang unit yang dibatalkan menutup dendanya dulu, sisanya dipindah ke unit lain (DP dulu), dan yang tidak
            tertampung dikembalikan. Kas grup tidak berubah oleh pemindahan. Periksa pratinjau sebelum menyimpan.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-2">
          {units.map((b) => (
            <div key={b.id} className="flex flex-wrap items-center gap-2 rounded-lg border border-[#E5E5EA] px-3 py-2 text-[12.5px]">
              <label className="flex flex-1 cursor-pointer items-center gap-2">
                <input type="checkbox" checked={Boolean(sel[b.id])} onChange={(e) => { setSel((c) => ({ ...c, [b.id]: e.target.checked })); setPlan(null); }}
                  className="h-4 w-4 accent-[#D93025]" data-testid={`gcu-pick-${b.code}`} />
                <span><b>{b.code}</b> · {b.vehicle_name} <span className="text-[#8E8E93]">· terbayar {formatCurrency(b.paid_amount || 0)}</span></span>
              </label>
              {sel[b.id] ? (
                <Input type="number" min={0} value={fees[b.id] || ""} onChange={(e) => { setFees((c) => ({ ...c, [b.id]: e.target.value })); setPlan(null); }}
                  placeholder="Denda (Rp)" className="!h-8 w-36 text-[12px]" data-testid={`gcu-fee-${b.code}`} />
              ) : null}
            </div>
          ))}
          {!units.length ? <p className="text-[12px] text-[#8E8E93]">Tidak ada unit hold/terkonfirmasi yang bisa dibatalkan.</p> : null}
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <label className="flex items-center gap-2 text-[12.5px]">
              <input type="checkbox" checked={opt.reallocate} onChange={(e) => { setOpt((o) => ({ ...o, reallocate: e.target.checked })); setPlan(null); }}
                className="h-4 w-4 accent-[#007AFF]" data-testid="gcu-reallocate" /> Pindahkan uang ke unit lain dulu
            </label>
            <Select value={opt.refund_method} onValueChange={(v) => setOpt((o) => ({ ...o, refund_method: v }))}>
              <SelectTrigger className="!h-8 text-[12px]"><SelectValue /></SelectTrigger>
              <SelectContent>{METHODS.map((m) => <SelectItem key={m.v} value={m.v}>Refund via {m.l}</SelectItem>)}</SelectContent>
            </Select>
          </div>
          <Input value={opt.reason} onChange={(e) => setOpt((o) => ({ ...o, reason: e.target.value }))} placeholder="Alasan pembatalan" data-testid="gcu-reason" />
          {plan ? (
            <div className="rounded-lg border border-[#E5E5EA] text-[12px]" data-testid="gcu-plan">
              {plan.units.map((u) => (
                <div key={u.booking_id} className="flex flex-wrap justify-between gap-2 border-b border-[#F0F0F3] px-3 py-1.5">
                  <b>{u.code}</b>
                  <span>terbayar {formatCurrency(u.paid)} → denda {formatCurrency(u.retained)} · dipindah {formatCurrency(u.moved_out)} · refund {formatCurrency(u.refund)}</span>
                </div>
              ))}
              {plan.moves.map((m, i) => (
                <div key={i} className="px-3 py-1 text-[#6B6B73]">{code(m.from)} → {m.to_code}: {formatCurrency(m.amount)} ({LINE_TYPE[m.covers] || m.covers})</div>
              ))}
              <div className="flex flex-wrap justify-between gap-2 bg-[#F7F8FA] px-3 py-1.5 font-semibold">
                <span>Realokasi {formatCurrency(plan.realloc_total)}</span><span>Refund {formatCurrency(plan.refund_total)}</span>
                <span>Total grup setelahnya {formatCurrency(plan.after?.total_amount)}</span>
              </div>
            </div>
          ) : null}
        </div>
        <DialogFooter className="mt-2">
          <button className="secondary-button" disabled={!ids.length || busy} onClick={doPreview} data-testid="gcu-preview">Pratinjau</button>
          <button className="primary-button !bg-[#D93025]" disabled={!plan || busy} onClick={execute} data-testid="gcu-submit">
            {busy ? <Loader2 size={14} className="animate-spin" /> : null} Batalkan {ids.length || ""} Unit
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function RescheduleDialog({ open, onOpenChange, group, onSaved }) {
  const units = (group?.bookings || []).filter((b) => ["hold", "confirmed"].includes(b.status));
  const [sel, setSel] = useState({});
  const [f, setF] = useState({ start: "", end: "", reprice: false, reason: "", key: "" });
  const [plan, setPlan] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (open) { setSel({}); setPlan(null); setF({ start: "", end: "", reprice: false, reason: "", key: newKey() }); } }, [open]);
  const ids = Object.keys(sel).filter((k) => sel[k]);
  const body = () => ({ units: ids.map((id) => ({ booking_id: id, start_datetime: wib(f.start), end_datetime: wib(f.end) })),
    reprice: f.reprice, reason: f.reason, idempotency_key: f.key });
  const ready = ids.length && f.start && f.end;
  const run = async (preview) => {
    setBusy(true);
    try {
      const { data } = await apiClient.post(`/booking-groups/${group.id}/reschedule${preview ? "/preview" : ""}`, body());
      if (preview) setPlan(data); else { toast.success(`${ids.length} unit dijadwal ulang`); onOpenChange(false); onSaved(); }
    } catch (e) { err(e, "Jadwal ulang gagal"); } finally { setBusy(false); }
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-lg" data-testid="group-reschedule-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><CalendarClock size={18} /> Jadwal Ulang Unit</DialogTitle>
          <DialogDescription>Semua unit terpilih dipindah bersama (semua-atau-tidak); bentrok armada/sopir dicek server. Jam = WIB.</DialogDescription>
        </DialogHeader>
        <div className="space-y-2">
          {units.map((b) => (
            <label key={b.id} className="flex cursor-pointer items-center gap-2 rounded-lg border border-[#E5E5EA] px-3 py-2 text-[12.5px]">
              <input type="checkbox" checked={Boolean(sel[b.id])} onChange={(e) => { setSel((c) => ({ ...c, [b.id]: e.target.checked })); setPlan(null); }}
                className="h-4 w-4 accent-[#007AFF]" data-testid={`grs-pick-${b.code}`} />
              <b>{b.code}</b> · {b.vehicle_name} <span className="text-[#8E8E93]">· {formatDateTime(b.start_datetime)}</span>
            </label>
          ))}
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <Input type="datetime-local" value={f.start} onChange={(e) => { setF((c) => ({ ...c, start: e.target.value })); setPlan(null); }} data-testid="grs-start" />
            <Input type="datetime-local" value={f.end} onChange={(e) => { setF((c) => ({ ...c, end: e.target.value })); setPlan(null); }} data-testid="grs-end" />
          </div>
          <label className="flex items-center gap-2 text-[12.5px]">
            <input type="checkbox" checked={f.reprice} onChange={(e) => { setF((c) => ({ ...c, reprice: e.target.checked })); setPlan(null); }}
              className="h-4 w-4 accent-[#007AFF]" data-testid="grs-reprice" />
            Hitung ulang harga {group?.pricing_mode === "package" ? "(paket dibagi ulang berbobot tarif)" : "(tarif periode baru)"}
          </label>
          <Input value={f.reason} onChange={(e) => setF((c) => ({ ...c, reason: e.target.value }))} placeholder="Alasan (dikirim di WA)" />
          {plan ? (
            <div className="rounded-lg border border-[#E5E5EA] px-3 py-2 text-[12px]" data-testid="grs-plan">
              Total grup {formatCurrency(plan.before?.total_amount)} → <b>{formatCurrency(plan.after?.total_amount)}</b> · {plan.units.length} unit berubah
            </div>
          ) : null}
        </div>
        <DialogFooter className="mt-2">
          <button className="secondary-button" disabled={!ready || busy} onClick={() => run(true)} data-testid="grs-preview">Pratinjau</button>
          <button className="primary-button" disabled={!plan || busy} onClick={() => run(false)} data-testid="grs-submit">
            {busy ? <Loader2 size={14} className="animate-spin" /> : null} Simpan Jadwal
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function ExtendHoldDialog({ open, onOpenChange, group, onSaved }) {
  const [f, setF] = useState({ hours: "24", until: "", reason: "", key: "" });
  const [saving, setSaving] = useState(false);
  useEffect(() => { if (open) setF({ hours: "24", until: "", reason: "", key: newKey() }); }, [open]);
  const holds = (group?.bookings || []).filter((b) => b.status === "hold").length;
  const submit = async () => {
    setSaving(true);
    try {
      const body = { reason: f.reason, idempotency_key: f.key,
        ...(f.hours === "custom" ? { hold_expires_at: wib(f.until) } : { hours: Number(f.hours) }) };
      const { data } = await apiClient.post(`/booking-groups/${group.id}/extend-hold`, body);
      toast.success(`Batas hold ${holds} unit diperpanjang sampai ${formatDateTime(data.hold_expires_at)}`);
      onOpenChange(false); onSaved();
    } catch (e) { err(e, "Gagal memperpanjang hold"); } finally { setSaving(false); }
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" data-testid="group-extend-hold-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><Hourglass size={18} /> Perpanjang Batas Hold</DialogTitle>
          <DialogDescription>
            Semua {holds} unit hold diperpanjang bersama (satu batas untuk satu transaksi). Batas sekarang {formatDateTime(group?.hold_expires_at)}.
            Pelanggan menerima satu WhatsApp. Maks. 7 hari dan sebelum unit pertama berangkat.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-2">
          <Select value={f.hours} onValueChange={(v) => setF((c) => ({ ...c, hours: v }))}>
            <SelectTrigger data-testid="geh-hours"><SelectValue /></SelectTrigger>
            <SelectContent>
              {EXTEND_HOURS.map((h) => <SelectItem key={h} value={String(h)}>+{h} jam</SelectItem>)}
              <SelectItem value="custom">Pilih tanggal &amp; jam (WIB)</SelectItem>
            </SelectContent>
          </Select>
          {f.hours === "custom" ? (
            <Input type="datetime-local" value={f.until} onChange={(e) => setF((c) => ({ ...c, until: e.target.value }))} data-testid="geh-until" />
          ) : null}
          <Input value={f.reason} onChange={(e) => setF((c) => ({ ...c, reason: e.target.value }))} placeholder="Alasan (mis. pelanggan minta waktu transfer)" data-testid="geh-reason" />
        </div>
        <DialogFooter className="mt-2">
          <button className="secondary-button" onClick={() => onOpenChange(false)}>Kembali</button>
          <button className="primary-button" disabled={saving || (f.hours === "custom" && !f.until)} onClick={submit} data-testid="geh-submit">
            {saving ? <Loader2 size={14} className="animate-spin" /> : null} Perpanjang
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
      toast.success(`${group.code} dibatalkan`); onOpenChange(false); onSaved();
    } catch (e) { err(e, "Gagal membatalkan grup"); } finally { setSaving(false); }
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" data-testid="group-cancel-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><Ban size={18} /> Batalkan Seluruh Grup</DialogTitle>
          <DialogDescription>Hanya untuk grup yang belum menerima uang. Grup yang sudah dibayar: gunakan Batalkan unit (pratinjau denda/refund).</DialogDescription>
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

// Satu penerimaan/pengembalian grup. Aksi berdampak membuka dialog di halaman (onRefund/onReverse).
function PaymentRow({ g, p, reload, isOwner, userId, onRefund, onReverse }) {
  const titip = Number(p.unapplied_amount || 0);
  const act = async (fn, ok) => { try { await fn(); toast.success(ok); reload(); } catch (e) { err(e, "Gagal"); } };
  // S-11: pencatat penerimaan tidak boleh mengembalikan titipannya sendiri (kecuali owner) — server 403.
  const ownReceipt = !isOwner && Boolean(userId) && p.recorded_by === userId;
  return (
    <details className="px-3 py-2" data-testid={`group-payment-${p.id}`}>
      <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-2 text-[12.5px]">
        <span>{formatDateTime(p.paid_at)} · {KIND_LABEL[p.kind] || p.kind} · {paymentMethodLabel(p.method)}{p.note ? ` · ${p.note}` : ""}
          {p.state !== "applied" ? <span className={`ml-1 status-pill tone-${groupOpStateTone(p.state)}`}>{groupOpStateLabel(p.state)}</span> : null}
          {p.kind === "refund" && p.refund_status === "pending" ? <span className="ml-1 status-pill tone-warning">menunggu transfer</span> : null}
          {p.receipt_no ? <span className="ml-1 text-[#6B6B73]">· {p.receipt_no}</span> : null}
          {p.reversed_by_id ? <span className="ml-1 status-pill tone-danger" title={p.reversal_reason || ""}>dibalik</span> : null}
          {p.stamp_duty_required ? <span className="ml-1 status-pill tone-warning" title="Perlu dikonfirmasi ke konsultan">wajib meterai</span> : null}
          {titip > 0 ? <span className="ml-1 status-pill tone-info">titipan {formatCurrency(titip)}</span> : null}
          {p.possible_duplicate ? (
            <span className="ml-1 status-pill tone-warning" title={p.possible_duplicate.reason} data-testid={`gp-dup-${p.id}`}>kemungkinan ganda</span>
          ) : null}
          {p.withholding ? <span className="ml-1 status-pill tone-neutral">PPh 23 {formatCurrency(p.withholding.amount)} ({withholdingStatusLabel(p.withholding.status)})</span> : null}
        </span>
        <b className="tabular-nums">{formatCurrency(p.amount)}</b>
      </summary>
      <div className="mt-1 space-y-0.5 pl-3">
        {(p.plan || []).map((l) => (
          <div key={l.line_no} className="flex justify-between text-[12px] text-[#6B6B73]">
            <span>{l.code || l.booking_id} · {LINE_TYPE[l.type] || l.note || "baris"}</span><span className="tabular-nums">{formatCurrency(l.amount)}</span>
          </div>
        ))}
      </div>
      {p.kind === "receipt" && p.state === "applied" && !p.reversed_by_id ? (
        <div className="mt-2 flex flex-wrap gap-2 pl-3">
          <button className="secondary-button !h-7 !text-[12px]" onClick={() => openPdf(`/booking-groups/${g.id}/payments/${p.id}/receipt/pdf`)}
            data-testid={`gp-receipt-${p.id}`}><Receipt size={12} /> Kwitansi</button>
          <button className="secondary-button !h-7 !text-[12px]" onClick={() => act(() => apiClient.post(`/booking-groups/${g.id}/payments/${p.id}/receipt/send-wa`), "Kwitansi terkirim")}>
            <Send size={12} /> Kirim WA</button>
          {titip > 0 ? (
            <>
              <button className="secondary-button !h-7 !text-[12px]" data-testid={`gp-apply-${p.id}`}
                onClick={() => act(() => apiClient.post(`/booking-groups/${g.id}/unapplied/apply`, { group_payment_id: p.id, idempotency_key: newKey() }), "Titipan dialokasikan")}>
                Alokasikan titipan</button>
              <button className="secondary-button !h-7 !text-[12px]" onClick={() => onRefund(p)} data-testid={`gp-refund-${p.id}`}
                disabled={ownReceipt}
                title={ownReceipt ? "Anda yang mencatat penerimaan ini — pengembalian titipan harus diputuskan pengguna lain atau owner (pemisahan tugas)" : "Catat keputusan pengembalian; transfer dicatat di Keuangan › Refund"}>
                Kembalikan titipan</button>
              {ownReceipt ? <span className="self-center text-[11px] text-[#8E8E93]" data-testid={`gp-refund-hint-${p.id}`}>Pengembalian diputuskan pengguna lain/owner</span> : null}
            </>
          ) : null}
          {p.withholding && p.withholding.status !== "received" ? (
            <button className="secondary-button !h-7 !text-[12px]" onClick={() => {
              const no = window.prompt("No. bukti potong PPh 23:", p.withholding.bukti_potong_no || "");
              if (no === null) return;
              act(() => apiClient.put(`/booking-groups/${g.id}/payments/${p.id}/withholding`,
                { amount: p.withholding.amount, bukti_potong_no: no, status: "received" }), "Bukti potong dicatat");
            }}>Bukti potong diterima</button>
          ) : null}
          {isOwner ? (
            <button className="secondary-button !h-7 !text-[12px]" onClick={() => onReverse(p)} data-testid={`gp-reverse-${p.id}`}
              title="Owner: balik penerimaan yang salah catat">Balik (salah catat)</button>
          ) : null}
        </div>
      ) : null}
    </details>
  );
}

export default function BookingGroupDetail() {
  const { groupId } = useParams();
  const { user } = useAuth();
  const isOwner = user?.role === "owner";
  const { data: g, loading, error, reload } = useResource(`/booking-groups/${groupId}`);
  const [dlg, setDlg] = useState("");
  const [target, setTarget] = useState(null);  // unit / penerimaan / bukti untuk dialog aksi
  const [invKind, setInvKind] = useState("full");
  const [rotating, setRotating] = useState(false);

  if (loading && !g) return <LoadingState testId="group-loading" />;
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!g) return null;
  const s = g.summary || {};
  const legacy = g.finance_mode === "per_unit_legacy";
  const anyMoney = (g.bookings || []).some((b) => Number(b.paid_amount) > 0) || s.unapplied_amount > 0;
  const live = ["hold", "confirmed", "ongoing"].includes(s.status);
  const canPay = !legacy && s.status !== "completed";
  const close = (o) => { if (!o) { setDlg(""); setTarget(null); } };
  const openDlg = (name, item) => { setTarget(item || null); setDlg(name); };
  const act = async (fn, ok, fb) => { try { await fn(); toast.success(ok); reload(); } catch (e) { err(e, fb); } };
  const copyLink = async (rotate) => {
    try {
      const { data } = rotate ? await apiClient.post(`/booking-groups/${g.id}/public-link/rotate`)
        : await apiClient.get(`/booking-groups/${g.id}/public-link`);
      const url = data.url || `${window.location.origin}${data.path}`;
      await navigator.clipboard.writeText(url).catch(() => window.prompt("Salin tautan:", url));
      toast.success(rotate ? "Tautan lama dicabut — tautan baru disalin" : "Tautan status grup disalin");
    } catch (e) { err(e, "Gagal mengambil tautan"); }
  };
  const rotateLink = async () => {
    setRotating(true);
    try { await copyLink(true); } finally { setRotating(false); setDlg(""); }
  };
  const reject = (p) => {
    const r = window.prompt("Alasan penolakan (dikirim ke pelanggan):");
    if (!r) return;
    act(() => apiClient.post(`/booking-groups/${g.id}/proofs/${p.id}/reject`, { reason: r }), "Bukti ditolak", "Gagal menolak");
  };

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
            {g.pricing_mode === "package" ? <span className="status-pill tone-info">Paket {formatCurrency(g.package_total)}</span> : null}
          </h1>
          <p className="text-[13px] text-[#6B6B73]">
            {g.customer_name} · {s.active_units} unit aktif dari {s.unit_count} · {formatDateTime(s.start_datetime)} – {formatDateTime(s.end_datetime)}
          </p>
          {g.note ? <p className="mt-0.5 text-[12px] text-[#8E8E93]">{g.note}</p> : null}
        </div>
        {!legacy ? (
          <div className="flex flex-wrap gap-2">
            {live ? <button className="secondary-button" onClick={() => copyLink(false)} data-testid="group-public-link"><Link2 size={14} /> Tautan status</button> : null}
            {s.status === "hold" ? <button className="secondary-button" onClick={() => setDlg("extend-hold")} data-testid="group-extend-hold-open"><Hourglass size={14} /> Perpanjang hold</button> : null}
            {live ? <button className="secondary-button" onClick={() => setDlg("reschedule")} data-testid="group-reschedule-open"><CalendarClock size={14} /> Jadwal ulang</button> : null}
            {live ? <button className="secondary-button !text-[#A8221A]" onClick={() => setDlg("cancel-units")} data-testid="group-cancel-units-open"><Ban size={14} /> Batalkan unit</button> : null}
            {!anyMoney && ["hold", "confirmed"].includes(s.status) ? <button className="secondary-button !text-[#A8221A]" onClick={() => setDlg("cancel")} data-testid="group-cancel-open"><Ban size={14} /> Batalkan grup</button> : null}
            {canPay ? <button className="primary-button" onClick={() => setDlg("pay")} data-testid="group-pay-open"><Wallet size={14} /> Catat pembayaran</button> : null}
          </div>
        ) : null}
      </div>

      {legacy ? (
        <div className="rounded-lg border border-[#FFE1B3] bg-[#FFF7EA] px-3 py-2 text-[12.5px] text-[#8C4A00]" data-testid="group-legacy-note">
          Rombongan lama (sebelum fitur multi-unit) — pembayaran, invoice, dan pembatalan tetap per unit dari daftar Booking &amp; Trip.
        </div>
      ) : null}

      <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
        <Stat label="Total" value={formatCurrency(s.total_amount)} testId="group-total" />
        <Stat label="Terbayar" value={formatCurrency(s.paid_amount)} tone="text-[#1B7F3B]" testId="group-paid" />
        <Stat label="Sisa tagihan" value={formatCurrency(s.outstanding)} testId="group-outstanding" />
        <Stat label={s.dp_required ? "Sisa DP grup" : "DP grup"}
          value={s.dp_required ? formatCurrency(s.dp_outstanding) : (g.require_dp && g.confirmed_at ? "Terpenuhi" : "—")}
          tone={s.dp_outstanding > 0 ? "text-[#0A5BD3]" : (g.require_dp && g.confirmed_at ? "text-[#1B7F3B]" : undefined)} testId="group-dp" />
        <Stat label="Titipan" value={formatCurrency(s.unapplied_amount)} tone={s.unapplied_amount > 0 ? "text-[#8C4A00]" : undefined} testId="group-titipan" />
      </div>
      {s.status === "hold" ? (
        <div className="rounded-lg border border-[#B9D5FF] bg-[#EAF2FF] px-3 py-2 text-[12.5px] text-[#0A5BD3]" data-testid="group-hold-note">
          Unit dikunci sampai {formatDateTime(g.hold_expires_at)}
          {(g.hold_extensions || []).length ? ` (diperpanjang ${g.hold_extensions.length}×)` : ""}. Semua unit dikonfirmasi serentak setelah DP grup ({formatCurrency(s.dp_required)}) lunas.
        </div>
      ) : null}
      {s.withholding_total > 0 ? (
        <p className="text-[12px] text-[#6B6B73]">Potongan PPh 23 tercatat {formatCurrency(s.withholding_total)} (bukti potong tertunda {formatCurrency(s.withholding_pending)}) — data, perlu dikonfirmasi ke konsultan.</p>
      ) : null}

      <Section title={`Unit (${(g.bookings || []).length})`}>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[760px] text-[12.5px]" data-testid="group-units">
            <thead className="text-left text-[11px] uppercase text-[#8E8E93]">
              <tr><th className="px-3 py-2">#</th><th className="px-3 py-2">Kode</th><th className="px-3 py-2">Armada &amp; sopir</th>
                <th className="px-3 py-2">Jadwal</th><th className="px-3 py-2 text-right">Total / terbayar</th><th className="px-3 py-2">Status</th>
                {!legacy ? <th className="px-3 py-2 text-right">Aksi</th> : null}</tr>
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
                    {b.package_share != null ? <span className="block text-[11px] text-[#0A5BD3]">porsi paket {formatCurrency(b.package_share)}</span> : null}
                    <span className="block text-[11px] text-[#1B7F3B]">terbayar {formatCurrency(b.paid_amount || 0)}</span></td>
                  <td className="px-3 py-2"><div className="flex flex-col items-start gap-1"><BookingStatusPill status={b.status} /><PaymentStatePill booking={b} /></div></td>
                  {!legacy ? (
                    <td className="px-3 py-2 text-right">
                      {/* Hold: DP grup dihitung dari total unit (server 409) · batal/menunggu ACC: tidak bisa disesuaikan. */}
                      {!["hold", "cancelled", "pending"].includes(b.status) ? (
                        <button className="secondary-button !h-7 whitespace-nowrap !px-2 !text-[12px]" onClick={() => openDlg("adjust", b)}
                          data-testid={`group-unit-adjust-${b.code}`} title="Biaya tambahan (jam tambahan, BBM, …) — potongan khusus owner">
                          <PlusCircle size={12} /> Penyesuaian tagihan</button>
                      ) : <span className="text-[11px] text-[#B0B1B8]" title={b.status === "hold" ? "Sesuaikan setelah DP grup terkonfirmasi" : ""}>—</span>}
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="border-t border-[#F0F0F3] px-3 py-2 text-[11px] text-[#8E8E93]">
          Penugasan sopir tetap per unit (Dispatch). Pembayaran, invoice, batal, dan jadwal ulang dilakukan di halaman ini.
        </p>
      </Section>

      {(g.proofs || []).length ? (
        <Section title="Bukti transfer pelanggan" testId="group-proofs">
          <div className="divide-y divide-[#F0F0F3]">
            {g.proofs.map((p) => (
              <div key={p.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-[12.5px]">
                <span>{formatDateTime(p.created_at)} · {formatCurrency(p.amount_claimed)} · {p.sender_name || "-"} {p.bank ? `(${p.bank})` : ""}
                  <span className={`ml-1 status-pill tone-${proofStatusTone(p.status)}`}>{proofStatusLabel(p.status)}</span>
                  {p.media_url ? <a href={p.media_url} target="_blank" rel="noreferrer" className="ml-2 text-[#007AFF] hover:underline">lihat foto</a> : null}</span>
                {p.status === "pending" ? (
                  <span className="flex gap-2">
                    <button className="primary-button !h-7 !text-[12px]" onClick={() => openDlg("verify", p)} data-testid={`gproof-verify-${p.id}`}>Verifikasi</button>
                    <button className="secondary-button !h-7 !text-[12px]" onClick={() => reject(p)}>Tolak</button>
                  </span>
                ) : null}
              </div>
            ))}
          </div>
        </Section>
      ) : null}

      <Section title="Pembayaran grup" testId="group-payments-section">
        {(g.payments || []).length ? (
          <div className="divide-y divide-[#F0F0F3]" data-testid="group-payments">
            {g.payments.map((p) => (
              <PaymentRow key={p.id} g={g} p={p} reload={reload} isOwner={isOwner} userId={user?.id}
                onRefund={(x) => openDlg("refund", x)} onReverse={(x) => openDlg("reverse", x)} />
            ))}
          </div>
        ) : <p className="px-3 py-4 text-[12px] text-[#8E8E93]">Belum ada pembayaran.</p>}
      </Section>

      {!legacy ? (
        <Section title="Invoice grup" testId="group-invoices" action={
          <span className="flex items-center gap-2">
            <Select value={invKind} onValueChange={setInvKind}>
              <SelectTrigger className="!h-8 w-36 text-[12px]" data-testid="group-invoice-kind"><SelectValue /></SelectTrigger>
              <SelectContent>{INV_KIND.map((k) => <SelectItem key={k.v} value={k.v}>{k.l}</SelectItem>)}</SelectContent>
            </Select>
            <button className="secondary-button !h-8 !text-[12px]" data-testid="group-invoice-create"
              onClick={() => act(() => apiClient.post(`/booking-groups/${g.id}/invoices`, { kind: invKind }), "Invoice grup diterbitkan", "Gagal menerbitkan invoice")}>
              <FileText size={12} /> Terbitkan</button>
          </span>}>
          {(g.invoices || []).length ? (
            <div className="divide-y divide-[#F0F0F3]">
              {g.invoices.map((inv) => (
                <div key={inv.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-[12.5px]">
                  <span><b>{inv.number}</b> · {inv.kind_label} · {inv.booking_ids?.length} unit · jatuh tempo {formatDateTime(inv.due_at)}
                    <span className={`ml-1 status-pill tone-${invoiceStatusTone(inv.status)}`}>{invoiceStatusLabel(inv.status)}</span></span>
                  <span className="flex items-center gap-2">
                    <b className="tabular-nums">{formatCurrency(inv.amount)}</b>
                    <button className="secondary-button !h-7 !text-[12px]" onClick={() => openPdf(`/invoices/${inv.id}/pdf`)}><FileText size={12} /> PDF</button>
                    {inv.status !== "void" ? (
                      <button className="secondary-button !h-7 !text-[12px]" onClick={() => act(() => apiClient.post(`/invoices/${inv.id}/send-wa`), "Invoice terkirim", "Gagal mengirim")}>
                        <Send size={12} /> WA</button>
                    ) : null}
                  </span>
                </div>
              ))}
            </div>
          ) : <p className="px-3 py-4 text-[12px] text-[#8E8E93]">Belum ada invoice grup. Satu invoice memuat semua unit aktif (invoice per unit untuk grup ini dinonaktifkan).</p>}
        </Section>
      ) : null}

      {(g.ops || []).length ? (
        <Section title="Riwayat operasi grup" testId="group-ops">
          <div className="divide-y divide-[#F0F0F3]">
            {g.ops.map((o) => (
              <div key={o.id} className="flex flex-wrap justify-between gap-2 px-3 py-2 text-[12px]">
                <span>{formatDateTime(o.created_at)} · {o.kind === "cancel_units" ? "Batal unit" : "Jadwal ulang"} · {(o.plan?.units || []).map((u) => u.code).join(", ")}
                  {o.actor_name ? <span className="text-[#8E8E93]"> · {o.actor_name}</span> : null}</span>
                <span className={`status-pill tone-${groupOpStateTone(o.state)}`}>{groupOpStateLabel(o.state)}</span>
              </div>
            ))}
          </div>
        </Section>
      ) : null}

      <p className="flex items-center gap-1 text-[11px] text-[#8E8E93]"><Copy size={11} /> Tautan status pelanggan bisa dicabut kapan saja:
        <button className="text-[#007AFF] hover:underline" onClick={() => setDlg("rotate-link")} data-testid="group-public-link-rotate">buat tautan baru</button></p>

      <GroupPaymentDialog open={dlg === "pay"} onOpenChange={close} group={g} onSaved={reload} />
      <CancelUnitsDialog open={dlg === "cancel-units"} onOpenChange={close} group={g} onSaved={reload} />
      <RescheduleDialog open={dlg === "reschedule"} onOpenChange={close} group={g} onSaved={reload} />
      <CancelGroupDialog open={dlg === "cancel"} onOpenChange={close} group={g} onSaved={reload} />
      <ExtendHoldDialog open={dlg === "extend-hold"} onOpenChange={close} group={g} onSaved={reload} />
      <UnitAdjustmentDialog open={dlg === "adjust" && Boolean(target)} onOpenChange={close} group={g} unit={target} isOwner={isOwner} onSaved={reload} />
      <TitipanRefundDialog open={dlg === "refund" && Boolean(target)} onOpenChange={close} group={g} payment={target} onSaved={reload} />
      <ReversePaymentDialog open={dlg === "reverse" && Boolean(target)} onOpenChange={close} group={g} payment={target} onSaved={reload} />
      <VerifyProofDialog open={dlg === "verify" && Boolean(target)} onOpenChange={close} group={g} proof={target} onSaved={reload} />
      <ConfirmDialog open={dlg === "rotate-link"} onOpenChange={close} testId="group-rotate-link-confirm"
        title="Buat tautan status baru?" confirmLabel="Buat tautan baru" busy={rotating} onConfirm={rotateLink}
        description="Tautan lama pelanggan tidak berlaku lagi. Tautan baru disalin — kirim ulang ke pelanggan agar mereka tetap bisa melihat status & mengunggah bukti transfer." />
    </div>
  );
}
