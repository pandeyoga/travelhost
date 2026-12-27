import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Loader2, Wallet } from "lucide-react";
import apiClient from "@/services/apiClient";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { PaymentPill } from "@/components/shared/StatusPill";
import { useAuth } from "@/context/AuthContext";
import { dpShortfall } from "@/lib/bookingRules";
import { todayWib } from "@/lib/financeLabels";
import PaymentDateDialog from "@/components/app/finance/PaymentDateDialog";
import { formatCurrency, formatDateTime } from "@/utils/formatters";

const METHODS = [{ v: "transfer", l: "Transfer" }, { v: "cash", l: "Tunai" }, { v: "qris", l: "QRIS" }];
// pph23 = potongan PPh 23 pelanggan badan (non-kas, wajib nomor bukti potong) — perlu dikonfirmasi ke konsultan.
const TYPES = [{ v: "dp", l: "DP / Uang Muka" }, { v: "settlement", l: "Pelunasan" }, { v: "pph23", l: "Potongan PPh 23" }];
const TYPE_LABEL = { dp: "DP", settlement: "Pelunasan", penalty: "Denda", refund: "Refund", pph23: "PPh 23", reversal: "Pembalik" };

// L-11/R4-05: kunci idempoten per NIAT bayar (booking+nominal+jenis+metode), bukan per buka dialog —
// dialog ditutup/dibuka ulang setelah jaringan putus tetap memakai kunci yang sama (server membalas
// replay, bukan mencatat dua kali). Kunci dibuang setelah server menjawab.
const INTENT_KEYS = new Map();
const newKey = (bid) => (crypto?.randomUUID?.() || `${bid}-${Date.now()}-${Math.random()}`);

export default function PaymentDialog({ open, onOpenChange, booking, onSaved }) {
  const { user } = useAuth();
  const isOwner = user?.role === "owner";
  const [amount, setAmount] = useState("");
  const [type, setType] = useState("settlement");
  const [method, setMethod] = useState("transfer");
  const [withholdingRef, setWithholdingRef] = useState("");
  const [payments, setPayments] = useState([]);
  const [saving, setSaving] = useState(false);
  const [paidOn, setPaidOn] = useState(todayWib);
  const [acceptOver, setAcceptOver] = useState(false);
  const [dateTarget, setDateTarget] = useState(null);
  const [adj, setAdj] = useState({ open: false, label: "", amount: "", reason: "" });

  // L-06: booking batal → hanya sisa denda pembatalan (dari baris piutang `fee_outstanding`).
  const penaltyMode = booking?.status === "cancelled";
  const total = Number(booking?.total_amount || 0);
  const paid = Number(booking?.paid_amount || 0);
  const remaining = penaltyMode ? Math.max(Number(booking?.fee_outstanding || 0), 0) : Math.max(total - paid, 0);
  // DP belum tertutup (hold = DP wajib agar pesanan terkonfirmasi) → jenis default "dp" dan
  // kekurangannya terlihat. Dulu default selalu "Pelunasan" walau booking masih menunggu DP.
  const dpAmount = Number(booking?.dp_amount || 0);
  const dpShort = Math.min(dpShortfall(booking), remaining);
  const dpOpen = remaining > 0 && dpAmount > 0 && (booking?.status === "hold" || dpShort > 0);
  // Lebih bayar: kelebihannya menjadi titipan pelanggan, tetapi hanya bila dikonfirmasi (cegah salah ketik).
  const over = !penaltyMode && type !== "pph23" ? Math.max((Number(amount) || 0) - remaining, 0) : 0;

  const loadPayments = () => {
    if (!booking?.id) return;
    apiClient.get(`/payments?booking_id=${booking.id}`)
      .then((r) => setPayments(Array.isArray(r.data) ? r.data : []))
      .catch(() => setPayments([]));
  };

  useEffect(() => {
    if (!open || !booking?.id) return;
    setAmount(""); setType(penaltyMode ? "penalty" : dpOpen ? "dp" : "settlement"); setMethod("transfer");
    setPaidOn(todayWib()); setAcceptOver(false);
    setWithholdingRef(""); setAdj({ open: false, label: "", amount: "", reason: "" });
    loadPayments();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, booking]);

  const submit = async () => {
    const amt = Number(amount);
    if (!amt || amt <= 0) { toast.error("Nominal pembayaran tidak valid"); return; }
    if (type === "pph23" && !withholdingRef.trim()) { toast.error("Isi nomor bukti potong PPh 23"); return; }
    const intent = [booking.id, amt, type, method, withholdingRef.trim(), paidOn].join("|");
    const key = INTENT_KEYS.get(intent) || newKey(booking.id);
    INTENT_KEYS.set(intent, key);
    setSaving(true);
    try {
      await apiClient.post("/payments", {
        booking_id: booking.id, amount: amt, type, method, idempotency_key: key,
        withholding_ref: type === "pph23" ? withholdingRef.trim() : undefined,
        paid_at: paidOn, accept_overpay: over > 0 && acceptOver ? true : undefined,
      });
      INTENT_KEYS.delete(intent);
      toast.success(over > 0 ? `Pembayaran tercatat. ${formatCurrency(over)} menjadi titipan pelanggan` : "Pembayaran tercatat");
      onOpenChange(false);
      onSaved && onSaved();
    } catch (e) {
      // Jaringan putus / 5xx / 409 "sedang diproses" → kunci DISIMPAN (kirim ulang = replay aman).
      const st = e?.response?.status;
      if (st && st < 500 && st !== 409) INTENT_KEYS.delete(intent);
      toast.error(e?.response?.data?.detail || "Gagal mencatat pembayaran — coba kirim ulang");
    } finally {
      setSaving(false);
    }
  };

  // L-18: koreksi pembayaran salah catat (owner) — posting pembalik, bukan hapus.
  const reverse = async (p) => {
    const reason = window.prompt(`Alasan membalik pembayaran ${formatCurrency(p.amount)} (salah booking/nominal):`);
    if (!reason || reason.trim().length < 3) return;
    try {
      await apiClient.post(`/finance/payments/${p.id}/reverse`, { reason: reason.trim() });
      toast.success("Pembayaran dibalik");
      loadPayments();
      onSaved && onSaved();
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Gagal membalik pembayaran");
    }
  };

  // L-18: penyesuaian tagihan (biaya tambahan; potongan = owner).
  const saveAdjustment = async () => {
    const amt = Number(adj.amount);
    if (!adj.label.trim() || !amt) { toast.error("Isi keterangan & nominal penyesuaian"); return; }
    try {
      await apiClient.post(`/finance/bookings/${booking.id}/adjustments`, { label: adj.label.trim(), amount: amt, reason: adj.reason });
      toast.success("Tagihan disesuaikan");
      onOpenChange(false);
      onSaved && onSaved();
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Gagal menyesuaikan tagihan");
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-md" data-testid="payment-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><Wallet size={17} className="text-[#007AFF]" /> Catat Pembayaran</DialogTitle>
          <DialogDescription>{booking?.code} · {booking?.customer_name}</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="grid grid-cols-3 gap-2">
            <div className="rounded-[10px] bg-[#F7F8FA] p-2.5 text-center">
              <p className="text-[10.5px] font-semibold uppercase text-[#6B6B73]">Total</p>
              <p className="text-[13.5px] font-bold tabular-nums text-[#1C1C1E]" data-testid="pay-total">{formatCurrency(total)}</p>
            </div>
            <div className="rounded-[10px] bg-[#F7F8FA] p-2.5 text-center">
              <p className="text-[10.5px] font-semibold uppercase text-[#6B6B73]">Terbayar</p>
              <p className="text-[13.5px] font-bold tabular-nums text-[#126E2C]" data-testid="pay-paid">{formatCurrency(paid)}</p>
            </div>
            <div className="rounded-[10px] bg-[#F7F8FA] p-2.5 text-center">
              <p className="text-[10.5px] font-semibold uppercase text-[#6B6B73]">Sisa</p>
              <p className="text-[13.5px] font-bold tabular-nums text-[#A8221A]" data-testid="pay-remaining">{formatCurrency(remaining)}</p>
            </div>
          </div>

          {dpOpen ? (
            <div className="rounded-[10px] border border-[#FFDDAD] bg-[#FFF4E5] px-3 py-2 text-[12.5px] text-[#8C4A00]" data-testid="pay-dp-info">
              <span className="font-semibold">{booking?.status === "hold" ? "DP wajib" : "DP"} {formatCurrency(dpAmount)}</span>
              {dpShort > 0 ? <>, kurang <span className="font-semibold tabular-nums">{formatCurrency(dpShort)}</span></> : null}
              {booking?.status === "hold" ? <span className="block text-[11.5px]">Booking terkonfirmasi otomatis setelah DP terpenuhi.</span> : null}
            </div>
          ) : null}

          {payments.length > 0 ? (
            <div className="rounded-[10px] border border-[#EFF0F2]" data-testid="pay-history">
              {payments.map((p) => (
                <div key={p.id} className="flex items-center justify-between gap-2 border-b border-[#F2F2F5] px-3 py-2 text-[12.5px] last:border-0">
                  <span className="text-[#6B6B73]">
                    {formatDateTime(p.paid_at)} · {TYPE_LABEL[p.type] || p.type} · {p.method}
                    {p.reversed_by ? <span className="ml-1 font-semibold text-[#A8221A]">(dibalik)</span> : null}
                    {p.type === "refund" && p.refund_status === "pending" ? <span className="ml-1 font-semibold text-[#8C4A00]">(belum ditransfer)</span> : null}
                  </span>
                  <span className="flex items-center gap-2">
                    <span className="font-semibold tabular-nums text-[#1C1C1E]">{formatCurrency(p.amount)}</span>
                    {isOwner && Number(p.amount) > 0 && !p.reversed_by && !["refund", "reversal"].includes(p.type) && !p.group_payment_id && !p.credit_id ? (
                      <button type="button" className="text-[11.5px] font-semibold text-[#007AFF]" onClick={() => setDateTarget(p)} data-testid={`pay-date-${p.id}`}>Tanggal</button>
                    ) : null}
                    {isOwner && Number(p.amount) > 0 && !p.reversed_by && !["refund", "reversal"].includes(p.type) && !p.group_payment_id ? (
                      <button type="button" className="text-[11.5px] font-semibold text-[#A8221A]" onClick={() => reverse(p)} data-testid={`pay-reverse-${p.id}`}>Balik</button>
                    ) : null}
                  </span>
                </div>
              ))}
            </div>
          ) : null}

          {remaining <= 0 ? (
            <div className="flex items-center justify-center gap-2 rounded-[10px] bg-[rgba(52,199,89,0.12)] py-3 text-[13px] font-semibold text-[#126E2C]">
              <PaymentPill value="lunas" /> Tagihan sudah lunas
            </div>
          ) : (
            <>
              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1.5">
                  <Label>Jenis</Label>
                  {penaltyMode ? (
                    <p className="rounded-[10px] bg-[#F7F8FA] px-3 py-2 text-[13px] font-semibold text-[#1C1C1E]" data-testid="pay-type-penalty">Sisa denda pembatalan</p>
                  ) : (
                    <Select value={type} onValueChange={setType}>
                      <SelectTrigger data-testid="pay-type"><SelectValue /></SelectTrigger>
                      <SelectContent>{TYPES.map((t) => <SelectItem key={t.v} value={t.v}>{t.l}</SelectItem>)}</SelectContent>
                    </Select>
                  )}
                </div>
                <div className="space-y-1.5">
                  <Label>Metode</Label>
                  <Select value={method} onValueChange={setMethod}>
                    <SelectTrigger data-testid="pay-method"><SelectValue /></SelectTrigger>
                    <SelectContent>{METHODS.map((m) => <SelectItem key={m.v} value={m.v}>{m.l}</SelectItem>)}</SelectContent>
                  </Select>
                </div>
              </div>
              <div className="space-y-1.5">
                <Label>{method === "cash" ? "Tanggal diterima" : "Tanggal transfer"}</Label>
                <Input type="date" max={todayWib()} value={paidOn} onChange={(e) => setPaidOn(e.target.value)} data-testid="pay-date" />
              </div>
              <div className="space-y-1.5">
                <Label>Nominal (Rp)</Label>
                <Input type="number" value={amount} onChange={(e) => setAmount(e.target.value)} placeholder={String(type === "dp" && dpShort > 0 ? dpShort : remaining)} data-testid="pay-amount" />
                {type === "pph23" ? (
                  <Input value={withholdingRef} onChange={(e) => setWithholdingRef(e.target.value)} placeholder="Nomor bukti potong PPh 23" data-testid="pay-withholding-ref" />
                ) : null}
                {over > 0 ? (
                  <label className="flex cursor-pointer items-start gap-2 rounded-[10px] bg-[#FFF4E5] px-3 py-2 text-[12.5px] text-[#8C4A00]">
                    <input type="checkbox" className="mt-0.5" checked={acceptOver} onChange={(e) => setAcceptOver(e.target.checked)} data-testid="pay-accept-overpay" />
                    <span>Lebih {formatCurrency(over)} dari sisa tagihan. Centang untuk mencatat kelebihannya sebagai titipan pelanggan.</span>
                  </label>
                ) : null}
                <div className="flex flex-wrap gap-x-4 gap-y-1">
                  {dpShort > 0 ? (
                    <button type="button" className="text-[12px] font-semibold text-[#8C4A00]" onClick={() => { setType("dp"); setAmount(String(dpShort)); }} data-testid="pay-fill-dp">
                      Isi kekurangan DP ({formatCurrency(dpShort)})
                    </button>
                  ) : null}
                  <button type="button" className="text-[12px] font-semibold text-[#007AFF]" onClick={() => setAmount(String(remaining))} data-testid="pay-fill-remaining">
                    Isi sisa tagihan ({formatCurrency(remaining)})
                  </button>
                </div>
              </div>
            </>
          )}

          {/* L-18: anak grup juga bisa disesuaikan (kecuali masih hold — DP grup dihitung dari total unit). */}
          {!penaltyMode && booking?.id && !(booking?.group_code && booking?.status === "hold") ? (
            <div className="rounded-[10px] border border-[#EFF0F2] px-3 py-2" data-testid="pay-adjust">
              <button type="button" className="text-[12px] font-semibold text-[#007AFF]" onClick={() => setAdj((a) => ({ ...a, open: !a.open }))} data-testid="pay-adjust-toggle">
                {adj.open ? "Tutup penyesuaian tagihan" : "Penyesuaian tagihan (biaya tambahan / potongan)"}
              </button>
              {adj.open ? (
                <div className="mt-2 space-y-2">
                  {booking?.group_code ? (
                    <p className="text-[12px] text-[#6B7280]" data-testid="pay-adjust-group-note">
                      Unit grup {booking.group_code}: total grup ikut berubah; invoice grup yang masih terbuka diterbitkan ulang dengan nomor baru.
                    </p>
                  ) : null}
                  <Input value={adj.label} onChange={(e) => setAdj((a) => ({ ...a, label: e.target.value }))} placeholder="Keterangan, mis. Jam tambahan 3 jam" data-testid="pay-adjust-label" />
                  <Input type="number" value={adj.amount} onChange={(e) => setAdj((a) => ({ ...a, amount: e.target.value }))} placeholder={isOwner ? "Nominal (negatif = potongan)" : "Nominal biaya tambahan"} data-testid="pay-adjust-amount" />
                  <Input value={adj.reason} onChange={(e) => setAdj((a) => ({ ...a, reason: e.target.value }))} placeholder="Alasan (opsional)" data-testid="pay-adjust-reason" />
                  <button type="button" className="secondary-button" onClick={saveAdjustment} data-testid="pay-adjust-save">Simpan penyesuaian</button>
                </div>
              ) : null}
            </div>
          ) : null}
        </div>
        <DialogFooter className="mt-2">
          <button className="secondary-button" onClick={() => onOpenChange(false)} data-testid="pay-cancel">Tutup</button>
          {remaining > 0 ? (
            <button className="primary-button" disabled={saving || !paidOn || (over > 0 && !acceptOver)} onClick={submit} data-testid="pay-submit">
              {saving ? <Loader2 size={14} className="animate-spin" /> : null} Catat Pembayaran
            </button>
          ) : null}
        </DialogFooter>
        <PaymentDateDialog payment={dateTarget} onOpenChange={(v) => !v && setDateTarget(null)} onSaved={() => { loadPayments(); onSaved && onSaved(); }} />
      </DialogContent>
    </Dialog>
  );
}
