# Audit data RahazaTrans — 2026-12-16

Audit skema data, logika, SSOT, keamanan, jalur tidak bahagia, dan desain fitur multi-unit, dilakukan atas
kode commit `9e4bb3d` (bukti berkas:baris merujuk commit itu). Perbaikan masuk di branch
`claude/nice-faraday-e2ohg0`; status tiap temuan setelah perbaikan ada di laporan akhir (+ adendum).

## Baca mulai dari sini

| Berkas | Isi |
|---|---|
| [2026-12-16-audit-data-lanjutan.md](2026-12-16-audit-data-lanjutan.md) | **Laporan akhir** (putaran 2): ringkasan eksekutif, peta sebab-akibat, kematangan, keamanan, FMEA, fitur multi-unit, peta jalan P0/P1/P2, keputusan pemilik. Register gabungan L-xx / S-xx / H-xx / KP-xx dengan status perbaikan. |
| [2026-12-23-audit-keuangan.md](2026-12-23-audit-keuangan.md) | **Audit modul keuangan** + aturan pendapatan "DP ditahan sampai lunas" (KU-01 s.d. KU-15), berikut status perbaikannya. |
| [2026-12-16-audit-data.md](2026-12-16-audit-data.md) | Laporan putaran 1 (E-xx, akar AM-x, keputusan K-xx). |

## Rincian

| Folder | Isi |
|---|---|
| `rincian/` | Putaran 1: A1 operasional/penjualan, A2 keuangan, B profil empiris, C fitur rencana, ringkasan inventaris. |
| `rincian/putaran2/` | R1 akar & standar, R2 relasi & siklus hidup, R3 keamanan data, R4 jalur tidak bahagia (eksperimen), R5 desain ideal multi-unit. |
| `rincian/verifikasi/` | Verifikasi adversarial (berusaha membantah setiap temuan Kritis/Tinggi): putaran 1, R3+R4, R1+R2+R5. |
| `perbaikan/` | Catatan perbaikan per domain: putaran 1 `keuangan`, `operasional`, `keamanan`, `master`, `grup` (+ `grup-spek` spesifikasi grup), `infra`; putaran 2 `keuangan2`, `grup2`, `keamanan2`; uji end-to-end grup → keuangan `e2e` (2026-12-20). Tiap baris: status, berkas, tes regresi, catatan deploy/perbaikan data. Status akhir per ID: adendum "status AKHIR" di laporan akhir. |
| `produksi/` | Skrip kueri **baca-saja** untuk mengukur dampak nyata di data produksi + cara menjalankan. Belum dijalankan — menunggu pemilik. |

## Catatan

- Skrip eksperimen & keluaran mentah (folder kerja audit, disebut `<folder-kerja-audit>/…` di laporan) tidak
  disertakan di repo; hasilnya sudah dirangkum di laporan rincian.
- Tes regresi perbaikan: `backend/tests/test_audit_fixes_r6.py`, `test_audit_fixes_r6b.py`,
  `test_booking_groups_r6.py`, `test_calendar_multiday_r6.py`, `test_fix_{keuangan,operasional,keamanan,master,grup,infra}.py`
  (putaran 1), `test_fix_{keuangan2,grup2,keamanan2}.py` (putaran 2), `test_fix_merge_r2.py` (celah penggabungan, L-18/L-29 sisa), `test_fix_e2e_r3.py` (uji end-to-end).
- Butir hukum/pajak (UU PDP, PSAK 115, Bea Meterai, PPh 23, PM Perhubungan) ditandai "perlu dikonfirmasi ke
  konsultan".
- Laporan tidak memuat kata sandi, token, atau data pribadi; rahasia hanya disebut lokasinya.
