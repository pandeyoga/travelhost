// PaymentDateDialog — owner meluruskan tanggal bayar yang dulu dicatat susulan (tercatat di audit).
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { CalendarClock, Loader2 } from "lucide-react";
import apiClient from "@/services/apiClient";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { todayWib, toWibDate } from "@/lib/financeLabels";
import { formatCurrency } from "@/utils/formatters";

export default function PaymentDateDialog({ payment, onOpenChange, onSaved }) {
  const [date, setDate] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (payment) { setDate(toWibDate(payment.paid_at)); setReason(""); } }, [payment]);
  const same = date === toWibDate(payment?.paid_at);

  const save = async () => {
    setBusy(true);
    try {
      await apiClient.patch(`/finance/payments/${payment.id}/date`, { paid_at: date, reason: reason.trim() });
      toast.success("Tanggal bayar diperbarui");
      onOpenChange(false);
      onSaved && onSaved();
    } catch (e) { toast.error(e?.response?.data?.detail || "Gagal mengubah tanggal bayar"); }
    finally { setBusy(false); }
  };

  return (
    <Dialog open={Boolean(payment)} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" data-testid="payment-date-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><CalendarClock size={17} className="text-[#007AFF]" /> Ubah Tanggal Bayar</DialogTitle>
          <DialogDescription>{formatCurrency(payment?.amount)}. Nominalnya tetap; hanya bulan laporannya yang bisa berpindah.</DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label>Tanggal transfer sesuai mutasi bank</Label>
            <Input type="date" max={todayWib()} value={date} onChange={(e) => setDate(e.target.value)} data-testid="paydate-date" />
          </div>
          <div className="space-y-1.5">
            <Label>Alasan</Label>
            <Input value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} placeholder="Mis. baru dicatat dua hari kemudian" data-testid="paydate-reason" />
          </div>
        </div>
        <DialogFooter className="mt-2">
          <button className="secondary-button" onClick={() => onOpenChange(false)}>Batal</button>
          <button className="primary-button" disabled={busy || !date || same || reason.trim().length < 3} onClick={save} data-testid="paydate-save">
            {busy ? <Loader2 size={14} className="animate-spin" /> : null} Simpan tanggal
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
