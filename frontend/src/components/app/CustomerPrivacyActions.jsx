import { useState } from "react";
import { toast } from "sonner";
import { Download, Loader2, UserX } from "lucide-react";
import apiClient from "@/services/apiClient";

// S-14 (UU PDP — perlu dikonfirmasi ke konsultan): alat hak subjek data, hanya untuk owner.
export default function CustomerPrivacyActions({ customerId, onAnonymized }) {
  const [busy, setBusy] = useState("");

  const exportData = async () => {
    setBusy("export");
    try {
      const r = await apiClient.get(`/privacy/customers/${customerId}/export`, { responseType: "blob" });
      const url = URL.createObjectURL(r.data);
      const a = document.createElement("a");
      a.href = url; a.download = `data-pribadi-${customerId}.json`;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast.success("Data pribadi pelanggan diekspor");
    } catch (e) { toast.error(e?.response?.data?.detail || "Gagal mengekspor data"); }
    finally { setBusy(""); }
  };

  const anonymize = async () => {
    const typed = window.prompt('Anonimkan identitas pelanggan ini? Nama, kontak, alamat & isi chat dihapus permanen (angka keuangan tetap). Ketik ANONIMKAN untuk lanjut.');
    if (typed === null) return;
    setBusy("anon");
    try {
      await apiClient.post(`/privacy/customers/${customerId}/anonymize`, { confirm: typed });
      toast.success("Data pelanggan dianonimkan");
      onAnonymized?.();
    } catch (e) { toast.error(e?.response?.data?.detail || "Gagal menganonimkan"); }
    finally { setBusy(""); }
  };

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-[12px] border border-[#EFF0F2] bg-[#FAFAFB] px-3 py-2" data-testid="cd360-privacy">
      <span className="text-[12px] font-semibold text-[#6B6B73]">Privasi (UU PDP)</span>
      <button className="secondary-button !h-8" onClick={exportData} disabled={Boolean(busy)} data-testid="cd360-privacy-export">
        {busy === "export" ? <Loader2 size={13} className="animate-spin" /> : <Download size={13} />} Ekspor data
      </button>
      <button className="secondary-button !h-8 !text-[#FF3B30]" onClick={anonymize} disabled={Boolean(busy)} data-testid="cd360-privacy-anonymize">
        {busy === "anon" ? <Loader2 size={13} className="animate-spin" /> : <UserX size={13} />} Anonimkan
      </button>
    </div>
  );
}
