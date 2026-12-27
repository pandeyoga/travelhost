// CustomerCredits — titipan pelanggan dari lebih bayar (KU-10): pakai untuk booking lain atau kembalikan.
// Endpoint-nya sudah lama ada tetapi tidak punya layar.
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Loader2, PiggyBank } from "lucide-react";
import apiClient from "@/services/apiClient";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { LoadingState, ErrorState } from "@/components/shared/DataStates";
import { formatCurrency, formatDate } from "@/utils/formatters";

const newKey = () => (crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`);
const owes = (b) => ["hold", "confirmed", "ongoing", "completed"].includes(b.status) && !b.group_code
  && Number(b.total_amount || 0) > Number(b.paid_amount || 0);

export default function CustomerCredits({ onChanged }) {
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);
  const [act, setAct] = useState(null); // {kind: apply|refund, credit, key}
  const load = useCallback(() => {
    apiClient.get("/finance/customer-credits").then((r) => { setRows(Array.isArray(r.data) ? r.data : []); setError(null); })
      .catch(() => setError("Gagal memuat titipan pelanggan"));
  }, []);
  useEffect(() => { load(); }, [load]);

  if (error) return <ErrorState message={error} onRetry={load} />;
  if (!rows) return <LoadingState rows={2} testId="credits-loading" />;
  const open = rows.reduce((a, r) => a + Number(r.remaining || 0), 0);
  return (
    <section className="section-card" data-testid="credits-panel">
      <div className="section-head">
        <div className="flex items-center gap-2"><PiggyBank size={16} className="text-[#5856D6]" /><h2>Titipan Pelanggan (lebih bayar)</h2></div>
        <span className="text-[12.5px] font-semibold tabular-nums text-[#1C1C1E]">Belum dipakai {formatCurrency(open)}</span>
      </div>
      {rows.length === 0 ? (
        <p className="px-4 py-6 text-center text-[13px] text-[#6B6B73]" data-testid="credits-empty">
          Tidak ada titipan. Kelebihan bayar dicatat dari dialog Catat Pembayaran.
        </p>
      ) : (
        <div className="divide-y divide-[#F2F2F5]" data-testid="credits-list">
          {rows.map((c) => (
            <div key={c.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3" data-testid={`credit-${c.id}`}>
              <div className="min-w-0">
                <p className="text-[13px] font-bold text-[#1C1C1E]">{c.customer_name || "-"} · dari {c.source_booking_code || "-"}</p>
                <p className="text-[11.5px] text-[#6B6B73]">
                  Diterima {formatDate(c.paid_at)} · {formatCurrency(c.amount)}
                  {(c.entries || []).filter((e) => e.state === "applied").map((e) => (
                    <span key={e.id}> · {e.kind === "apply" ? `dipakai ${e.booking_code || ""}` : "dikembalikan"} {formatCurrency(Math.abs(e.amount))}</span>
                  ))}
                </p>
              </div>
              <div className="flex items-center gap-2">
                <span className="text-[14px] font-bold tabular-nums">{formatCurrency(c.remaining)}</span>
                {Number(c.remaining) > 0 ? (
                  <>
                    <button className="primary-button !h-8" onClick={() => setAct({ kind: "apply", credit: c, key: newKey() })} data-testid={`credit-apply-${c.id}`}>Pakai</button>
                    <button className="secondary-button !h-8" onClick={() => setAct({ kind: "refund", credit: c, key: newKey() })} data-testid={`credit-refund-${c.id}`}>Kembalikan</button>
                  </>
                ) : <span className="status-pill tone-neutral">Habis</span>}
              </div>
            </div>
          ))}
        </div>
      )}
      <CreditDialog act={act} onClose={() => setAct(null)} onDone={() => { setAct(null); load(); onChanged && onChanged(); }} />
    </section>
  );
}

function CreditDialog({ act, onClose, onDone }) {
  const [amount, setAmount] = useState("");
  const [bookingId, setBookingId] = useState("");
  const [method, setMethod] = useState("transfer");
  const [bookings, setBookings] = useState(null);
  const [busy, setBusy] = useState(false);
  const c = act?.credit;
  const apply = act?.kind === "apply";

  useEffect(() => {
    if (!act) return;
    setAmount(String(act.credit.remaining)); setBookingId(""); setMethod("transfer"); setBookings(null);
    if (act.kind === "apply") {
      apiClient.get("/bookings", { params: { customer_id: act.credit.customer_id } })
        .then((r) => setBookings((r.data || []).filter(owes))).catch(() => setBookings([]));
    }
  }, [act]);

  const pick = (id) => {
    setBookingId(id);
    const b = bookings.find((x) => x.id === id);
    setAmount(String(Math.min(Number(c.remaining), Number(b.total_amount) - Number(b.paid_amount || 0))));
  };
  const submit = async () => {
    setBusy(true);
    try {
      await apiClient.post(`/finance/customer-credits/${c.id}/${act.kind}`, apply
        ? { booking_id: bookingId, amount: Number(amount), idempotency_key: act.key }
        : { amount: Number(amount), method, idempotency_key: act.key });
      toast.success(apply ? "Titipan dipakai" : "Pengembalian titipan dicatat");
      onDone();
    } catch (e) { toast.error(e?.response?.data?.detail || "Gagal memproses titipan"); }
    finally { setBusy(false); }
  };

  return (
    <Dialog open={Boolean(act)} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="sm:max-w-md" data-testid="credit-dialog">
        <DialogHeader>
          <DialogTitle>{apply ? "Pakai Titipan" : "Kembalikan Titipan"}</DialogTitle>
          <DialogDescription>{c?.customer_name} · sisa {formatCurrency(c?.remaining)}</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          {apply ? (
            <div className="space-y-1.5">
              <Label>Booking tujuan</Label>
              {bookings && bookings.length === 0 ? (
                <p className="text-[12.5px] text-[#8C4A00]" data-testid="credit-no-booking">Pelanggan ini tidak punya booking lain yang belum lunas.</p>
              ) : (
                <Select value={bookingId} onValueChange={pick}>
                  <SelectTrigger data-testid="credit-booking"><SelectValue placeholder={bookings ? "Pilih booking" : "Memuat…"} /></SelectTrigger>
                  <SelectContent>{(bookings || []).map((b) => (
                    <SelectItem key={b.id} value={b.id}>{b.code} · sisa {formatCurrency(Number(b.total_amount) - Number(b.paid_amount || 0))}</SelectItem>
                  ))}</SelectContent>
                </Select>
              )}
            </div>
          ) : (
            <div className="space-y-1.5">
              <Label>Dikembalikan lewat</Label>
              <Select value={method} onValueChange={setMethod}>
                <SelectTrigger data-testid="credit-method"><SelectValue /></SelectTrigger>
                <SelectContent><SelectItem value="transfer">Transfer</SelectItem><SelectItem value="cash">Tunai</SelectItem></SelectContent>
              </Select>
            </div>
          )}
          <div className="space-y-1.5">
            <Label>Nominal (Rp)</Label>
            <Input type="number" min="1" value={amount} onChange={(e) => setAmount(e.target.value)} data-testid="credit-amount" />
          </div>
          {apply ? null : <p className="text-[12px] text-[#6B6B73]">Dicatat sebagai uang keluar hari ini. Transfer dulu uangnya, baru simpan.</p>}
        </div>
        <DialogFooter className="mt-2">
          <button className="secondary-button" onClick={onClose}>Batal</button>
          <button className="primary-button" disabled={busy || !(Number(amount) > 0) || (apply && !bookingId)} onClick={submit} data-testid="credit-submit">
            {busy ? <Loader2 size={14} className="animate-spin" /> : null} {apply ? "Pakai titipan" : "Catat pengembalian"}
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
