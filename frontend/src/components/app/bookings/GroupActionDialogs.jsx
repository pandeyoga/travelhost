// GroupActionDialogs.jsx — dialog aksi uang per unit/penerimaan di halaman grup GRP-xxxx (dipisah dari
// features/app/BookingGroupDetail.jsx agar halaman tidak terus membengkak). Semua aksi yang dulu memakai
// `window.prompt` (langsung jalan tanpa melihat dampak) kini dialog: dampak ditampilkan dulu, lalu
// dikonfirmasi eksplisit. Endpoint & body tetap sama; server tetap otoritatif (pesan `detail` ditampilkan).
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { AlertTriangle, BadgeCheck, Loader2, PlusCircle, Undo2 } from "lucide-react";
import apiClient from "@/services/apiClient";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { PAYMENT_METHOD_OPTIONS, paymentMethodLabel } from "@/lib/statusLabels";
import { todayWib, toWibDate } from "@/lib/financeLabels";
import { formatCurrency, formatDateTime } from "@/utils/formatters";

const newKey = () => (crypto?.randomUUID?.() || `grp-${Date.now()}-${Math.random()}`);
const errMsg = (e, fb) => e?.response?.data?.detail || fb;

function MethodSelect({ value, onChange, testId }) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger data-testid={testId}><SelectValue /></SelectTrigger>
      <SelectContent>{PAYMENT_METHOD_OPTIONS.map((m) => <SelectItem key={m.v} value={m.v}>{m.l}</SelectItem>)}</SelectContent>
    </Select>
  );
}

function Figure({ label, value, tone }) {
  return (
    <div className="rounded-lg bg-[#F7F8FA] px-3 py-2 text-[12px]">
      <span className="text-[#6B6B73]">{label}</span>
      <b className={`block tabular-nums ${tone || "text-[#1C1C1E]"}`}>{value}</b>
    </div>
  );
}

// --- Penyesuaian tagihan satu unit (jam tambahan, BBM, …; potongan = owner) ---------------------
// POST /finance/bookings/{id}/adjustments — anak grup: total grup ikut berubah & invoice grup terbuka
// diterbitkan ulang (respons `group_invoices_voided`). Unit hold ditolak server (409, DP grup dihitung dari
// total unit) — tombolnya memang tidak ditawarkan untuk hold/batal.
export function UnitAdjustmentDialog({ open, onOpenChange, group, unit, isOwner, onSaved }) {
  const [f, setF] = useState({ label: "", amount: "", reason: "" });
  const [saving, setSaving] = useState(false);
  useEffect(() => { if (open) setF({ label: "", amount: "", reason: "" }); }, [open]);
  const total = Number(unit?.total_amount || 0);
  const paid = Number(unit?.paid_amount || 0);
  const amt = Number(f.amount);
  const problem = !f.label.trim() || f.label.trim().length < 2 ? "Isi keterangan penyesuaian"
    : !amt ? "Isi nominal (tidak boleh 0)"
      : amt < 0 && !isOwner ? "Potongan tagihan (nominal negatif) hanya bisa dicatat owner"
        : total + amt < paid ? `Total baru tidak boleh di bawah yang sudah dibayar (${formatCurrency(paid)})` : "";
  const submit = async () => {
    if (problem || saving) return;
    setSaving(true);
    try {
      const { data } = await apiClient.post(`/finance/bookings/${unit.id}/adjustments`,
        { label: f.label.trim(), amount: amt, reason: f.reason.trim() });
      const voided = Array.isArray(data?.group_invoices_voided) ? data.group_invoices_voided.filter(Boolean) : [];
      toast.success(`Tagihan ${unit.code} disesuaikan ${amt > 0 ? "+" : ""}${formatCurrency(amt)}`
        + (voided.length ? ` · invoice grup ${voided.join(", ")} diterbitkan ulang` : "")
        + (data?.group_invoice_issued ? ` · invoice ${data.group_invoice_issued} diterbitkan untuk biaya tambahan` : ""));
      onOpenChange(false); onSaved();
    } catch (e) { toast.error(errMsg(e, "Gagal menyesuaikan tagihan")); } finally { setSaving(false); }
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" data-testid="group-adjust-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><PlusCircle size={18} /> Penyesuaian Tagihan · {unit?.code}</DialogTitle>
          <DialogDescription>
            Biaya tambahan unit ini (jam tambahan, BBM, tol/parkir, kerusakan). Total grup {group?.code} ikut berubah;
            invoice grup yang masih terbuka dibatalkan &amp; diterbitkan ulang dengan total baru (invoice lunas tidak disentuh).
            {isOwner ? " Nominal negatif = potongan tagihan (khusus owner)." : ""}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="grid grid-cols-3 gap-2">
            <Figure label="Total unit" value={formatCurrency(total)} />
            <Figure label="Terbayar" value={formatCurrency(paid)} tone="text-[#1B7F3B]" />
            <Figure label="Total baru" value={amt ? formatCurrency(total + amt) : "—"} tone={amt < 0 ? "text-[#A8221A]" : "text-[#0A5BD3]"} />
          </div>
          <div className="space-y-1.5">
            <Label>Keterangan</Label>
            <Input value={f.label} onChange={(e) => setF((c) => ({ ...c, label: e.target.value }))} maxLength={120}
              placeholder="mis. Jam tambahan 3 jam / BBM tambahan" data-testid="gadj-label" />
          </div>
          <div className="space-y-1.5">
            <Label>Nominal (Rp)</Label>
            <Input type="number" min={isOwner ? undefined : 1} value={f.amount} onChange={(e) => setF((c) => ({ ...c, amount: e.target.value }))}
              placeholder={isOwner ? "Positif = tambahan, negatif = potongan" : "Biaya tambahan"} data-testid="gadj-amount" />
          </div>
          <div className="space-y-1.5">
            <Label>Alasan (opsional)</Label>
            <Input value={f.reason} onChange={(e) => setF((c) => ({ ...c, reason: e.target.value }))} maxLength={300}
              placeholder="Catatan untuk audit" data-testid="gadj-reason" />
          </div>
          {problem && (f.label || f.amount) ? <p className="text-[12px] text-[#A8221A]" data-testid="gadj-problem">{problem}</p> : null}
        </div>
        <DialogFooter className="mt-2">
          <button className="secondary-button" onClick={() => onOpenChange(false)}>Batal</button>
          <button className="primary-button" disabled={Boolean(problem) || saving} onClick={submit} data-testid="gadj-submit">
            {saving ? <Loader2 size={14} className="animate-spin" /> : null} Simpan penyesuaian
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// --- Kembalikan titipan (lebih bayar) penerimaan grup --------------------------------------------
// Mencatat KEPUTUSAN refund (status menunggu transfer) → muncul di Keuangan › Refund; transfer & bukti
// dicatat di sana oleh pengguna lain/owner. S-11: pencatat penerimaan tak boleh mengembalikan titipannya
// sendiri (kecuali owner) — tombol pembuka sudah dinonaktifkan; server tetap menolak 403.
export function TitipanRefundDialog({ open, onOpenChange, group, payment, onSaved }) {
  const avail = Number(payment?.unapplied_amount || 0);
  const [f, setF] = useState({ amount: "", method: "transfer", note: "", key: "" });
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (open) setF({ amount: String(avail || ""), method: "transfer", note: "", key: newKey() });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  const amt = Number(f.amount);
  const problem = !(amt > 0) ? "Isi nominal pengembalian" : amt > avail ? `Maksimal ${formatCurrency(avail)} (titipan tersedia)` : "";
  const submit = async () => {
    if (problem || saving) return;
    setSaving(true);
    try {
      await apiClient.post(`/booking-groups/${group.id}/unapplied/refund`, {
        group_payment_id: payment.id, amount: amt, method: f.method, note: f.note.trim(), idempotency_key: f.key,
      });
      toast.success(`Pengembalian titipan ${formatCurrency(amt)} dicatat — menunggu transfer di Keuangan › Refund`);
      onOpenChange(false); onSaved();
    } catch (e) { toast.error(errMsg(e, "Gagal mencatat pengembalian titipan")); } finally { setSaving(false); }
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" data-testid="group-refund-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><Undo2 size={18} /> Kembalikan Titipan</DialogTitle>
          <DialogDescription>
            Penerimaan {formatDateTime(payment?.paid_at)} · {formatCurrency(payment?.amount)}
            {payment?.receipt_no ? ` · ${payment.receipt_no}` : ""}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2">
            <Figure label="Titipan tersedia" value={formatCurrency(avail)} tone="text-[#8C4A00]" />
            <Figure label="Sisa titipan setelahnya" value={formatCurrency(Math.max(avail - (amt > 0 ? amt : 0), 0))} />
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label>Nominal (Rp)</Label>
              <Input type="number" min={1} max={avail} value={f.amount} onChange={(e) => setF((c) => ({ ...c, amount: e.target.value }))} data-testid="grf-amount" />
            </div>
            <div className="space-y-1.5">
              <Label>Metode</Label>
              <MethodSelect value={f.method} onChange={(v) => setF((c) => ({ ...c, method: v }))} testId="grf-method" />
            </div>
          </div>
          <Input value={f.note} onChange={(e) => setF((c) => ({ ...c, note: e.target.value }))} maxLength={400}
            placeholder="Catatan (mis. rekening tujuan pelanggan)" data-testid="grf-note" />
          <div className="rounded-lg border border-[#B9D5FF] bg-[#EAF2FF] px-3 py-2 text-[12px] text-[#0A5BD3]" data-testid="grf-queue-note">
            Pengembalian masuk antrean Refund — transfer &amp; bukti dicatat di Keuangan › Refund oleh pengguna lain/owner.
            Titipan langsung berkurang; kas keluar tercatat saat refund ditandai ditransfer.
          </div>
          {problem && f.amount ? <p className="text-[12px] text-[#A8221A]">{problem}</p> : null}
        </div>
        <DialogFooter className="mt-2">
          <button className="secondary-button" onClick={() => onOpenChange(false)}>Batal</button>
          <button className="primary-button" disabled={Boolean(problem) || saving} onClick={submit} data-testid="grf-submit">
            {saving ? <Loader2 size={14} className="animate-spin" /> : null} Catat pengembalian
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// --- Balik penerimaan salah catat (owner) ----------------------------------------------------------
export function ReversePaymentDialog({ open, onOpenChange, group, payment, onSaved }) {
  const [reason, setReason] = useState("");
  const [ack, setAck] = useState(false);
  const [saving, setSaving] = useState(false);
  useEffect(() => { if (open) { setReason(""); setAck(false); } }, [open]);
  // Dampak per unit = baris alokasi penerimaan ini (dibalik berpasangan, negatif persis).
  const perUnit = useMemo(() => {
    const m = new Map();
    (payment?.plan || []).forEach((l) => {
      const k = l.code || l.booking_id;
      m.set(k, (m.get(k) || 0) + Number(l.amount || 0));
    });
    return [...m.entries()].filter(([, v]) => v > 0);
  }, [payment]);
  const titip = Number(payment?.unapplied_amount || 0);
  // Cermin penolakan server (services/booking_groups.reverse_group_payment): uang penerimaan ini sudah
  // bergerak → pembalik otomatis ditolak 409. Ditampilkan sebelum owner mengisi alasan.
  const blockers = useMemo(() => {
    const out = [];
    const byCode = new Map((group?.bookings || []).map((b) => [b.code, b]));
    perUnit.forEach(([code, v]) => {
      const k = byCode.get(code);
      if (!k) return;
      if (k.status === "cancelled") out.push(`Unit ${code} sudah dibatalkan — uangnya sudah diproses denda/realokasi/refund.`);
      else if (Number(k.paid_amount || 0) < v) out.push(`Terbayar unit ${code} kurang dari alokasi penerimaan ini — uangnya sudah dipindah/dikembalikan.`);
    });
    if (Number(payment?.titipan_refunded || 0) > 0) out.push("Sebagian titipan penerimaan ini sudah dikembalikan.");
    return out;
  }, [group, payment, perUnit]);
  const ok = reason.trim().length >= 3 && ack && !blockers.length;
  const submit = async () => {
    if (!ok || saving) return;
    setSaving(true);
    try {
      await apiClient.post(`/booking-groups/${group.id}/payments/${payment.id}/reverse`, { reason: reason.trim() });
      toast.success(`Penerimaan ${formatCurrency(payment.amount)} dibalik`);
      onOpenChange(false); onSaved();
    } catch (e) { toast.error(errMsg(e, "Gagal membalik penerimaan")); } finally { setSaving(false); }
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" data-testid="group-reverse-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><AlertTriangle size={18} className="text-[#D93025]" /> Balik Penerimaan (salah catat)</DialogTitle>
          <DialogDescription>
            Untuk penerimaan yang salah dicatat (uangnya tidak pernah masuk / salah grup). Baris lama tidak dihapus —
            dibuat baris pembalik negatif yang berpasangan.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="rounded-lg border border-[#FFD1CC] bg-[#FFF3F1] px-3 py-2 text-[12.5px] text-[#7A1F17]" data-testid="grv-impact">
            <p>Penerimaan <b className="tabular-nums">{formatCurrency(payment?.amount)}</b> ({formatDateTime(payment?.paid_at)} · {paymentMethodLabel(payment?.method)}) akan dibalik:</p>
            <ul className="mt-1 list-disc space-y-0.5 pl-5">
              {perUnit.map(([code, v]) => <li key={code}>terbayar {code} berkurang <b className="tabular-nums">{formatCurrency(v)}</b></li>)}
              {titip > 0 ? <li>titipan <b className="tabular-nums">{formatCurrency(titip)}</b> dibatalkan</li> : null}
              {payment?.receipt_no ? <li>kwitansi <b>{payment.receipt_no}</b> ditandai batal (nomornya tetap tersimpan)</li> : null}
              <li>status invoice grup &amp; DP unit dihitung ulang</li>
            </ul>
          </div>
          {blockers.length ? (
            <div className="rounded-lg border border-[#FFE1B3] bg-[#FFF7EA] px-3 py-2 text-[12px] text-[#8C4A00]" data-testid="grv-blocked">
              <b>Pembalik otomatis tidak bisa dipakai:</b>
              <ul className="mt-1 list-disc pl-5">{blockers.map((b) => <li key={b}>{b}</li>)}</ul>
              <span className="mt-1 block">Koreksi manual oleh owner (mis. penyesuaian tagihan / refund) setelah dicocokkan dengan mutasi.</span>
            </div>
          ) : null}
          <div className="space-y-1.5">
            <Label>Alasan (wajib)</Label>
            <Input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300}
              placeholder="mis. salah input grup / transfer tidak ada di mutasi" data-testid="grv-reason" />
          </div>
          <label className="flex items-start gap-2 text-[12.5px] text-[#3a3f4a]">
            <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} className="mt-0.5 h-4 w-4 accent-[#D93025]" data-testid="grv-ack" />
            Saya sudah mencocokkan dengan mutasi bank dan memahami pembalik ini tidak bisa dibatalkan.
          </label>
        </div>
        <DialogFooter className="mt-2">
          <button className="secondary-button" onClick={() => onOpenChange(false)}>Kembali</button>
          <button className="primary-button !bg-[#D93025]" disabled={!ok || saving} onClick={submit} data-testid="grv-submit">
            {saving ? <Loader2 size={14} className="animate-spin" /> : null} Balik penerimaan
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// --- Verifikasi bukti transfer pelanggan -----------------------------------------------------------
// Pratinjau alokasi memakai endpoint yang sama dengan Catat pembayaran grup (tanpa menulis apa pun).
export function VerifyProofDialog({ open, onOpenChange, group, proof, onSaved }) {
  const [f, setF] = useState({ amount: "", method: "transfer", note: "", date: "" });
  const [preview, setPreview] = useState(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (open) { setF({ amount: String(proof?.amount_claimed || ""), method: "transfer", note: "", date: toWibDate(proof?.created_at) }); setPreview(null); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  const amt = Number(f.amount);
  useEffect(() => {
    if (!open || !(amt > 0) || !group?.id) { setPreview(null); return undefined; }
    const t = setTimeout(() => {
      apiClient.post(`/booking-groups/${group.id}/payments/preview`, { amount: amt, paid_at: null })
        .then(({ data }) => setPreview(data)).catch(() => setPreview(null));
    }, 300);
    return () => clearTimeout(t);
  }, [open, amt, group?.id]);
  const submit = async () => {
    if (!(amt > 0) || saving) return;
    setSaving(true);
    try {
      await apiClient.post(`/booking-groups/${group.id}/proofs/${proof.id}/verify`,
        { amount: amt, method: f.method, paid_at: f.date || undefined, ...(f.note.trim() ? { note: f.note.trim() } : {}) });
      toast.success(`Bukti diverifikasi · ${formatCurrency(amt)} dicatat`);
      onOpenChange(false); onSaved();
    } catch (e) { toast.error(errMsg(e, "Verifikasi gagal")); } finally { setSaving(false); }
  };
  const claimed = Number(proof?.amount_claimed || 0);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-md" data-testid="group-verify-proof-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><BadgeCheck size={18} /> Verifikasi Bukti Transfer</DialogTitle>
          <DialogDescription>
            {formatDateTime(proof?.created_at)} · {proof?.sender_name || "-"}{proof?.bank ? ` (${proof.bank})` : ""} · diklaim {formatCurrency(claimed)}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <p className="text-[12px] text-[#6B6B73]">
            Isi nominal yang <b>benar-benar masuk</b> di mutasi bank. Uang dialokasikan otomatis (DP tiap unit dulu, lalu unit
            yang berangkat paling awal); kelebihan di atas tagihan unit aktif dicatat sebagai titipan.
          </p>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label>Nominal sesuai mutasi (Rp)</Label>
              <Input type="number" min={1} value={f.amount} onChange={(e) => setF((c) => ({ ...c, amount: e.target.value }))} data-testid="gvp-amount" />
            </div>
            <div className="space-y-1.5">
              <Label>Metode</Label>
              <MethodSelect value={f.method} onChange={(v) => setF((c) => ({ ...c, method: v }))} testId="gvp-method" />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label>Tanggal transfer</Label>
            <Input type="date" max={todayWib()} value={f.date} onChange={(e) => setF((c) => ({ ...c, date: e.target.value }))} data-testid="gvp-date" />
          </div>
          <Input value={f.note} onChange={(e) => setF((c) => ({ ...c, note: e.target.value }))} maxLength={400} placeholder="Catatan (opsional)" data-testid="gvp-note" />
          {amt > 0 && claimed > 0 && amt !== claimed ? (
            <p className="text-[12px] text-[#8C4A00]">Berbeda {formatCurrency(Math.abs(amt - claimed))} dari nominal yang diklaim pelanggan.</p>
          ) : null}
          {preview ? (
            <div className="rounded-lg border border-[#E5E5EA] text-[12px]" data-testid="gvp-preview">
              <div className="border-b border-[#E5E5EA] px-3 py-1.5 text-[11px] font-semibold text-[#6B6B73]">Rencana alokasi</div>
              {(preview.lines || []).map((l) => (
                <div key={l.line_no} className="flex items-center justify-between gap-2 px-3 py-1">
                  <span className="min-w-0 truncate">{l.code} · {l.vehicle_name}</span>
                  <span className="tabular-nums">{formatCurrency(l.amount)}</span>
                </div>
              ))}
              {preview.unplaced > 0 ? (
                <div className="border-t border-[#F0F0F3] px-3 py-1.5 text-[#8C4A00]">Titipan (lebih bayar): <b className="tabular-nums">{formatCurrency(preview.unplaced)}</b></div>
              ) : null}
            </div>
          ) : null}
        </div>
        <DialogFooter className="mt-2">
          <button className="secondary-button" onClick={() => onOpenChange(false)}>Batal</button>
          <button className="primary-button" disabled={!(amt > 0) || saving} onClick={submit} data-testid="gvp-submit">
            {saving ? <Loader2 size={14} className="animate-spin" /> : null} Verifikasi &amp; catat
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
