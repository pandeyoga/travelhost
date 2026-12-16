import { useCallback, useEffect, useState } from "react";
import { QRCodeSVG } from "qrcode.react";
import { toast } from "sonner";
import { KeyRound, Loader2 } from "lucide-react";
import apiClient from "@/services/apiClient";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

// S-07: MFA TOTP untuk akun owner — DEFAULT NONAKTIF (KP-21). Panel hanya tampil untuk owner
// (GET /auth/mfa 403 untuk peran lain). Kode cadangan hanya ditampilkan SEKALI setelah dibuat.
export default function AccountMfaPanel() {
  const [st, setSt] = useState(null);
  const [setup, setSetup] = useState(null);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState(null);
  const [busy, setBusy] = useState("");

  const load = useCallback(() => {
    apiClient.get("/auth/mfa").then((r) => setSt(r.data)).catch(() => setSt(null));
  }, []);
  useEffect(() => { load(); }, [load]);

  const call = async (key, fn, okMsg) => {
    setBusy(key);
    try {
      const r = await fn();
      if (okMsg) toast.success(okMsg);
      return r?.data;
    } catch (e) {
      const d = e?.response?.data?.detail;
      toast.error(typeof d === "string" ? d : "Gagal memproses MFA");
      return null;
    } finally { setBusy(""); }
  };

  const start = async () => {
    const data = await call("setup", () => apiClient.post("/auth/mfa/setup", { password }));
    if (data) { setSetup(data); setPassword(""); setCode(""); }
  };
  const enable = async () => {
    const data = await call("enable", () => apiClient.post("/auth/mfa/enable", { code }), "MFA aktif");
    if (data) { setCodes(data.backup_codes || []); setSetup(null); setCode(""); load(); }
  };
  const disable = async () => {
    if (!window.confirm("Nonaktifkan MFA? Login owner kembali hanya memakai kata sandi.")) return;
    const data = await call("disable", () => apiClient.post("/auth/mfa/disable", { password, code }), "MFA dinonaktifkan");
    if (data) { setPassword(""); setCode(""); setCodes(null); load(); }
  };
  const regenerate = async () => {
    const data = await call("regen", () => apiClient.post("/auth/mfa/backup-codes", { code }), "Kode cadangan baru dibuat");
    if (data) { setCodes(data.backup_codes || []); setCode(""); load(); }
  };

  if (!st) return null;
  return (
    <section className="section-card" data-testid="account-mfa">
      <div className="section-head"><div className="flex items-center gap-2"><KeyRound size={16} className="text-[#007AFF]" /><h2>Keamanan akun — verifikasi 2 langkah (MFA)</h2></div></div>
      <div className="section-body space-y-3">
        <p className="text-[12.5px] text-[#3C3C43]" data-testid="account-mfa-status">
          Status: <b>{st.enabled ? "AKTIF" : "nonaktif"}</b>
          {st.enabled ? ` · sisa kode cadangan ${st.backup_codes_remaining}` : " — login owner hanya memakai kata sandi."}
        </p>
        {!st.vault_ready && !st.enabled ? (
          <p className="text-[11.5px] text-[#8A5300]">Kunci vault (SETTINGS_ENCRYPTION_KEY_B64) belum dipasang di server — MFA belum bisa diaktifkan.</p>
        ) : null}

        {codes ? (
          <div className="rounded-[10px] border border-[#F2D7A6] bg-[#FFF8EB] p-3" data-testid="account-mfa-backup-codes">
            <p className="mb-2 text-[12px] font-semibold text-[#8A5300]">Simpan kode cadangan ini sekarang (hanya ditampilkan sekali; tiap kode sekali pakai):</p>
            <div className="grid grid-cols-2 gap-1 font-mono text-[13px] sm:grid-cols-5">{codes.map((c) => <span key={c}>{c}</span>)}</div>
            <button className="secondary-button mt-2 !h-8" onClick={() => setCodes(null)}>Sudah saya simpan</button>
          </div>
        ) : null}

        {!st.enabled && !setup ? (
          <div className="flex flex-wrap items-end gap-2">
            <div className="space-y-1.5">
              <Label className="text-[12px]">Kata sandi Anda</Label>
              <Input type="password" autoComplete="current-password" className="max-w-[220px]" value={password} onChange={(e) => setPassword(e.target.value)} data-testid="account-mfa-password" />
            </div>
            <button className="primary-button" onClick={start} disabled={!password || busy === "setup" || !st.vault_ready} data-testid="account-mfa-start">
              {busy === "setup" ? <Loader2 size={14} className="animate-spin" /> : null} Aktifkan MFA
            </button>
          </div>
        ) : null}

        {setup ? (
          <div className="space-y-2" data-testid="account-mfa-setup">
            <p className="text-[12px] text-[#3C3C43]">1) Pindai QR ini dengan aplikasi autentikator (Google Authenticator, Authy, dsb.) atau ketik kuncinya.</p>
            <div className="flex flex-wrap items-center gap-4">
              <div className="rounded-[10px] bg-white p-2"><QRCodeSVG value={setup.otpauth_uri} size={160} /></div>
              <code className="break-all rounded bg-[#F2F2F5] px-2 py-1 text-[12px]" data-testid="account-mfa-secret">{setup.secret}</code>
            </div>
            <p className="text-[12px] text-[#3C3C43]">2) Masukkan kode 6 digit yang muncul di aplikasi.</p>
            <div className="flex flex-wrap items-center gap-2">
              <Input inputMode="numeric" maxLength={6} className="max-w-[140px]" value={code} onChange={(e) => setCode(e.target.value)} data-testid="account-mfa-code" />
              <button className="primary-button" onClick={enable} disabled={code.trim().length < 6 || busy === "enable"} data-testid="account-mfa-enable">
                {busy === "enable" ? <Loader2 size={14} className="animate-spin" /> : null} Verifikasi & aktifkan
              </button>
              <button className="secondary-button" onClick={() => setSetup(null)}>Batal</button>
            </div>
          </div>
        ) : null}

        {st.enabled ? (
          <div className="flex flex-wrap items-end gap-2">
            <div className="space-y-1.5">
              <Label className="text-[12px]">Kode autentikator</Label>
              <Input className="max-w-[160px]" maxLength={20} value={code} onChange={(e) => setCode(e.target.value)} data-testid="account-mfa-manage-code" />
            </div>
            <button className="secondary-button" onClick={regenerate} disabled={code.trim().length < 6 || busy === "regen"} data-testid="account-mfa-regen">
              Buat ulang kode cadangan
            </button>
            <div className="space-y-1.5">
              <Label className="text-[12px]">Kata sandi (untuk menonaktifkan)</Label>
              <Input type="password" autoComplete="current-password" className="max-w-[200px]" value={password} onChange={(e) => setPassword(e.target.value)} data-testid="account-mfa-disable-password" />
            </div>
            <button className="secondary-button text-[#C62828]" onClick={disable} disabled={!password || code.trim().length < 6 || busy === "disable"} data-testid="account-mfa-disable">
              Nonaktifkan MFA
            </button>
          </div>
        ) : null}
      </div>
    </section>
  );
}
