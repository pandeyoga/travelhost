# Uji end-to-end menu multi-unit (grup) sampai keuangan — 2026-12-20

Permintaan pemilik: memastikan alur end-to-end menu baru (booking multi-unit satu transaksi) sampai keuangan aman,
tanpa bug, dan sesuai standar. Dijalankan pada DB demo SEGAR (`scripts/seed_data.py`), dua jalur terpisah:

1. **API + rekonsiliasi angka** (skrip di folder kerja, tidak di repo): tambah armada, sopir, pelanggan → grup 5 unit
   (hold, wajib DP) → invoice DP → bayar ½ DP (semua tetap hold) → sisa DP (5 unit terkonfirmasi serentak, satu event
   WA) → kwitansi + PDF → invoice pelunasan → lunas + titipan → refund titipan → penyesuaian tagihan unit → dispatch,
   trip mulai & selesai (fee sopir) → laporan transaksi vs unit → grup B: batal sebagian (realokasi) + batal tanpa
   realokasi (refund) + jadwal ulang → grup C: pembalik penerimaan salah catat → RBAC (marketing/sopir) → tautan
   publik. Di SETIAP langkah: pemasukan dibandingkan di Laba-Rugi, Profit-Loss, Ringkasan Keuangan, Laporan, tren
   bulanan, dan buku kas yang dihitung langsung dari DB; piutang di tiga layar; pemantau integritas (inti + INV-G +
   indeks unik + validator skema; Rekonsiliasi invoice grup). **Hasil akhir: 202 cek lulus, 0 gagal.**
2. **UI (Playwright, klik seperti pemilik/ops)** di desktop 1440px & ponsel 390px, termasuk kalender, PDF, layar
   keuangan, RBAC, halaman publik. Alur inti berjalan tanpa 5xx/galat halaman; temuan di bawah. Sesudah perbaikan, cek ulang UI terhadap backend NYATA (tanpa mock, perangkat UTC & 390px): **15/15 lulus**.

## Temuan & perbaikan

| # | Temuan | Status | Berkas | Tes |
|---|---|---|---|---|
| E1 | Refund titipan grup tanpa pemisahan tugas (pencatat lebih bayar bisa mengembalikannya sendiri) | DIPERBAIKI | `services/booking_groups.refund_unapplied` | `test_fix_e2e_r3.py::test_group_titipan_refund_requires_separation_of_duties` |
| E2 | Refund batal unit grup langsung dianggap terkirim: tak masuk antrean Refund, tanpa bukti/SoD, kas keluar sebelum transfer | DIPERBAIKI | `services/group_ops._post_lines` | `…::test_group_cancel_refund_goes_through_refund_queue` |
| E3 | Pembalik DP salah catat meninggalkan booking terkonfirmasi tanpa DP, tanpa peringatan | DIPERBAIKI (notifikasi `dp_short_after_reversal` ke ops/owner; status tidak diturunkan — lihat keputusan) | `services/payments_core.alert_dp_short_after_reversal`, `routers/finance.reverse_payment`, `booking_groups._finish_group_reversal` | `…::test_reversing_dp_alerts_ops_…` |
| E4 | Rekonsiliasi: invoice LUNAS tampil "kurang bayar" sebesar refund setelah booking/unit dibatalkan | DIPERBAIKI (basis cakupan invoice tidak menghitung refund pembatalan) | `services/documents.paid_basis/basis_map`, `finance_automation.reconciliation/sync_invoice_statuses` | `…::test_paid_invoice_stays_settled_in_reconciliation_after_cancellation_refund` |
| E5 | Pembalik penerimaan menghidupkan lagi invoice grup BASI (unit batal & tanggal lama di PDF, siap dikirim WA) | DIPERBAIKI (invoice basi di-void & terbit ulang utk sisa unit aktif) | `services/group_docs.void_group_invoices(only_stale=)`, `booking_groups._finish_group_reversal` | (sama dgn E4) |
| E6 | Daftar Kwitansi: baris per unit grup (tombol Terbitkan selalu 409), kwitansi grup tak tampil | DIPERBAIKI (backend + FE) | `routers/invoices.list_receipts`, FE `ReceiptsPanel.jsx` | `…::test_receipts_register_lists_group_receipts_not_unit_lines` |
| E7 | Pengembalian titipan = kas keluar seketika lewat `window.prompt` (tanpa bukti, tak di antrean Refund) | DIPERBAIKI (keputusan `pending` → antrean Refund → transfer + bukti) | `booking_groups.refund_unapplied/mark_titipan_refund_paid`, `routers/finance.list_refunds/pay_refund`, `finance_automation.cashflow`, FE `BookingGroupDetail.jsx` | `…::test_titipan_refund_goes_through_refund_queue_…` |
| E8 | Piutang: tombol Bayar pada unit grup membuka form per unit (409); jatuh tempo = tanggal berangkat, bukan invoice grup | DIPERBAIKI (baris membawa `group_id/group_code`, jatuh tempo invoice grup; FE "Buka grup") | `services/finance.accounts_receivable`, FE `FinanceReceivables.jsx` | `…::test_receivables_rows_of_group_units_carry_group_and_group_invoice_due` |
| E9 | Kwitansi grup melabeli seluruh pembayaran unit hold sebagai "DP" (mis. DP Rp 5,19 jt padahal DP 1,56 jt) | DIPERBAIKI (baris DP & pelunasan dipisah) | `booking_groups.plan_allocation` | `test_booking_groups_r6.py::test_allocation_dp_first_then_earliest_departure` |
| E10 | Kalender keberangkatan memakai zona waktu PERANGKAT (perangkat non-WIB: hari & jam bergeser) | DIPERBAIKI (FE: hari & jam selalu WIB; unit batal tidak dihitung terpakai) | `components/app/calendar/calendarCore.js` | — |
| E11 | Tidak ada jalur UI penyesuaian tagihan untuk unit grup yang sudah lunas | DIPERBAIKI (FE: aksi "Penyesuaian tagihan" per unit di detail grup) | `features/app/BookingGroupDetail.jsx` | — |
| E13 | Validator `$jsonSchema` `group_payments` (grup2) tidak mengenal `kind=reversal` (keuangan2) — bila dinaikkan ke `error`, setiap pembalik ditolak DB | DIPERBAIKI | `services/group_integrity.SCHEMAS` | `test_fix_e2e_r3.py::test_extra_charge_after_paid_group_invoice_…` |
| E14 | Biaya tambahan sesudah invoice grup LUNAS dibayar tanpa invoice → Rekonsiliasi menandai invoice lama "lebih bayar" | DIPERBAIKI (penyesuaian menerbitkan invoice grup draft utk sisa tagihan bila tak ada invoice terbuka) | `routers/finance._adjust_group_child` | (sama) |
| E12 | Aksi per unit (Jadwal ulang/Batal) pada unit grup berakhir 409 setelah form diisi; "Balik" tampil ke ops; rotasi tautan publik tanpa konfirmasi; `window.prompt` utk aksi uang; status mentah berbahasa Inggris; KPI meluber di 390px; instruksi "Transfer DP" di halaman publik sesudah konfirmasi | DIPERBAIKI (FE: "Kelola di grup", dialog berdampak + konfirmasi, label Indonesia, tata letak ponsel) | `GroupActionDialogs.jsx` (baru), `BookingGroupDetail.jsx`, `BookingListParts.jsx`, `DepartureDetailPanel.jsx`, `FinanceReceivables.jsx`, `ReceiptsPanel.jsx`, `Finance.jsx`, `GroupStatus.jsx`, `lib/statusLabels.js`, `lib/wibTime.js` | Playwright |

Tes & penjaga yang ikut diperbaiki (data grup membuat sampelnya keliru — penolakan 409 grup itu benar):
`test_fix_keuangan.py::test_fleet_roi_…` (selisih, bukan angka mutlak), `test_edit_delete_completions.py` (sampel booking
tunggal), `scripts/guardrails/verify_reference_integrity.py` (probe pembayaran memakai booking tunggal — tanpa ini penjaga
akan MERAH palsu di produksi begitu ada grup).

## Bukan bug (diverifikasi)

- Matriks ketersediaan menyembunyikan armada yang punya jadwal perawatan beririsan — benar.
- Armada berstatus `maintenance` / punya trip lain tidak ditimpa `on_trip`/`available` oleh trip grup — benar (SSOT `trips.release_vehicle`).
- `public_token_version` (penghitung versi) di respons ERP bukan token.
- `/finance/profit-loss` (per trip, tanpa perawatan) berbeda dgn `/finance/pl-full` — layar memakai `pl-full`/`summary` (konsisten); `profit-loss` hanya API.
- Nomor kwitansi mengikuti urutan TERBIT (standar penomoran dokumen), bukan urutan transfer.
- Grup yang semua unitnya batal tetap bisa mencatat transfer terlambat sebagai titipan untuk dikembalikan (H-04).

## Perlu keputusan pemilik

- **Pembalik DP**: booking yang terkonfirmasi lewat DP yang kemudian dibalik tetap `confirmed` (WA konfirmasi sudah
  terkirim, armada tetap dipesan) + notifikasi ke ops. Alternatif: otomatis kembali `hold` dengan batas DP baru.
- **Basis "Kas" Laba-Rugi**: beban akrual yang belum dibayar (fee sopir akrual, sewa mitra) ikut dihitung di basis kas
  → Laba (kas) ≠ arus kas bersih. Perlu keputusan definisi (K-03, konsultan PSAK).
- **Nominal booking untuk sopir**: sopir melihat total & terbayar booking MILIKNYA di daftar Booking (sebelum fitur grup).
  Tetap (mis. sopir menagih sisa di lokasi) atau disembunyikan?
- Kredit pelanggan dari lebih bayar (booking tunggal) masih API-saja dan pengembaliannya kas keluar seketika (dengan SoD).

## Pra-deploy: hasil kueri produksi (baca-saja, 2026-12-21)

`docs/audit/produksi/kueri-dampak.py` versi `2026-12-16b` dijalankan pemilik di VPS (66 booking):
- **IDX-RINGKAS = 0** — ke-73 indeks unik baru siap dibuat tanpa perapian manual. Tidak ada selisih terbayar vs Σ
  pembayaran, lebih bayar, nomor kembar, uang pecahan, telepon kembar, atau tanggal tanpa zona.
- **6 invoice non-denda masih terbuka pada booking batal (Rp 16.750.000)** — sesudah update pemindai lewat tempo tidak
  lagi menagihnya, tetapi pemantau integritas akan menandainya (`open_invoice_cancelled`). Perapian: batalkan (void)
  keenam invoice dari Keuangan › Invoice (beraudit). Tidak ada booking batal yang menahan uang.
- **1 sub-charter aktif pada booking batal (Rp 2.500.000)** — tinjau manual di menu Mitra: batalkan bila unit mitra
  tidak jadi dipakai, atau pertahankan bila ada biaya pembatalan mitra.
- **418 notifikasi bertarget** yang dulu terlihat semua peran — sudah tertutup di kode (tidak perlu perapian data).
- **Otomasi: hanya 4 rule terpasang (E-20)** — update memasang sisanya AKTIF saat start. Ditemukan: rule promo
  "Winback pelanggan berisiko" (dipicu pemindai RFM ±8 detik sesudah boot) mengirim ke SEMUA pelanggan at-risk
  tanpa cek persetujuan pemasaran. **DIPERBAIKI**: event pemasaran (`customer.at_risk`) hanya mengirim WA ke pelanggan
  ber-`marketing_consent` (`services/automation.MARKETING_EVENTS`; tes `test_fix_consent_r4.py`). WA layanan
  (konfirmasi, DP, tagihan, pengingat H-1) tetap jalan — pelanggan akan mulai menerimanya sesudah update.
