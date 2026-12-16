# Verifikasi adversarial: temuan Kritis & Tinggi putaran 1 (RahazaTrans)

| | |
|---|---|
| Tanggal | 2026-12-16 |
| Input | `putaran1/2026-12-16-audit-data.md`: **E-01 s.d. E-23** (4 Kritis + 19 Tinggi) dan temuan fitur rencana Kritis/Tinggi **C-01, C-03, C-04, C-05, C-06, C-07, C-08** (30 temuan) |
| Kode yang divonis | snapshot `src` @ **9e4bb3d** (semua rujukan `berkas:baris` tanpa keterangan = @ 9e4bb3d) |
| Kolom status | snapshot baca-saja `src_fix` @ **4a23ca7** (dicek dengan `diff -r` dan skrip yang sama dijalankan dengan `SRC=fix`) |
| DB | `audit_verifikasi_v1` di `mongodb://127.0.0.1:27017`, di-drop setelah setiap skrip; sudah dipastikan tidak tersisa |
| Skrip & keluaran mentah | `verifikasi/v1/` (`v01_peran.py`, `v02_keuangan.py`, `v03_operasional.py`, `v04_instal.py`, `vcommon.py`), keluaran `verifikasi/v1/out/*.json` dan `*.out` |
| Peran verifikator | adversarial: tujuannya **membantah**, bukan mengonfirmasi |

---

## 1. Ringkasan

**Jumlah per vonis (30 temuan):**

| Vonis | Jumlah | ID |
|---|---|---|
| DIKONFIRMASI | **21** | E-01, E-02, E-03, E-04, E-05, E-06, E-07, E-08, E-09, E-10, E-11, E-16, E-17, E-18, E-20, C-01, C-03, C-04, C-05, C-06, C-07 |
| DIPERSEMPIT | **9** | E-12, E-13, E-14, E-15, E-19, E-21, E-22, E-23, C-08 |
| DIBANTAH | **0** | — (yang terbantah hanya sebagian sub-klaim, lihat di bawah) |
| TIDAK BISA DIVERIFIKASI | **0** | (bagian hukum E-15 dan C-08 tidak bisa diverifikasi di sini dan tetap "perlu dikonfirmasi ke konsultan") |

**Yang naik dari "dugaan" menjadi terbukti.** Balapan **E-10** (sub-charter dikonfirmasi atau dilunasi
paralel menghasilkan COGS 2× dan pelunasan mitra 2×) dan nomor ganda **E-12** (dua atau tiga dokumen counter
dengan `id` sama, dan 5 dari 8 nomor kwitansi kembar) kini direproduksi in-process. Topologinya setara
`uvicorn --workers 1`, jadi satu worker **tidak** meniadakan risikonya. Dampak PDF pada **E-04** juga terbukti:
gambar logo atau tanda tangan hilang dari renderer dokumen setelah marketing memakai "ganti berkas".

**Sub-klaim yang terbantah atau dikoreksi** (temuannya sendiri tetap berlaku):
- E-19: "hook konversi iklan tidak jalan" **salah**. `wa.inbound` memang bukan event konversi
  (`backend/services/conversion_hooks.py:25-29`). Lead baru dan penugasan agen untuk kontak baru tetap jalan
  (`backend/services/whatsapp.py:576-578`).
- E-13: "jejak hanya snapshot audit terpotong" **berlebihan**. `audit_logs` menyimpan dokumen `before`
  lengkap (pemotongan hanya untuk string > 2.000 karakter, `backend/services/audit.py:26`). Tidak ada
  endpoint yang menghapus audit log.
- E-22: koreksi penggabung "perlu armada berbeda" **terlalu sempit**. Armada yang **sama** dengan tanggal
  berbeda juga menghasilkan 2 booking. Klik ganda dengan isian yang sama tetap ditolak.
- E-10: "pelunasan mitra tak dibaca arus kas" perlu diluruskan. Biaya mitra **masuk** arus kas lewat expense
  `sewa_mitra` pada tanggal konfirmasi; yang tidak terbaca adalah kas pelunasan nyata, termasuk lebih-bayar.
- E-14: sebagian besar efeknya sudah bisa dilakukan peran yang sama lewat PATCH (dengan jejak `before`),
  dan tombol UI tersembunyi untuk status selesai atau batal.

**Usulan perubahan severity** (menurut rubrik brief):

| ID | Sekarang | Usulan | Alasan singkat |
|---|---|---|---|
| C-01 | Kritis | **Tinggi** | Risiko desain fitur yang belum dibangun. Akibatnya terlihat: notifikasi "Hold kedaluwarsa" ke manajer, unit tetap `hold`, selisih tampil di rekonsiliasi invoice DP. Jadi syarat Kritis "tanpa terdeteksi" tidak terpenuhi. |
| E-14 | Tinggi | **Sedang** | Hanya lewat API (UI menyembunyikan tombol, `Maintenance.jsx:123`). Peran yang sama sudah boleh mengubah biaya/status lewat PATCH yang tercatat `before`/`after`. Sisa masalahnya: `/complete` tanpa `before` dan `completed_at` bisa dipindah. |
| E-15 | Tinggi | **Sedang** (sementara, menunggu K-03/konsultan) | Basis kas dipilih sadar (docstring `finance.py:79-81`). Bukan korupsi data. Naik lagi bila laporan ini dipakai untuk pajak atau pihak luar. |
| E-19 | Tinggi | **Sedang** | Tidak ada uang, akses, atau laporan keuangan yang rusak. Yang hilang adalah notifikasi/penugasan dari aturan "Routing WA masuk" dan log event; di instalasi baru aturan itu bahkan tidak terpasang (E-20). |
| E-20 | Tinggi | **Sedang** (rubrik data) | Tidak ada uang yang hilang atau ganda; yang hilang adalah WA otomatis. Prioritas P0 boleh dipertahankan karena perbaikannya kecil dan dampaknya ke pelanggan nyata. |
| E-22 | Tinggi | **Sedang** | Butuh dua permintaan konversi bersamaan dari dua admin atau dua tab dalam jendela milidetik. Klik ganda ditolak. Duplikat terlihat di daftar booking. |
| C-08 | Tinggi | **Sedang** (menunggu konsultan) | Soal meterai bukan khas grup (sudah berlaku untuk kwitansi tunggal > Rp5 jt, sakelar manual `doc_layout.py:74`). Bagian khas grup ("N kwitansi untuk 1 transfer") adalah inkonsistensi dokumen terhadap mutasi bank. |

Severity lainnya (E-01 s.d. E-04 Kritis; E-05 s.d. E-13, E-16 s.d. E-18, E-21, E-23 dan C-03 s.d. C-07 Tinggi)
**sesuai rubrik**.

**Status di 4a23ca7 (23 temuan E):** **DIPERBAIKI 11** (E-01, E-03, E-05, E-06, E-09, E-14, E-18, E-19,
E-20, E-21, E-23) · **SEBAGIAN 10** (E-02, E-04, E-07, E-08, E-10, E-11, E-12, E-13, E-17, E-22) · **BELUM 2**
(E-15, E-16). Ketujuh temuan C: **BELUM** karena fitur grup belum dibangun di 4a23ca7. Premis C-01, C-03, dan
C-05 berubah karena perbaikan E-05, E-09, dan R4-03 (lihat §3).

---

## 2. Tabel vonis

Singkatan bukti: **v01** = `verifikasi/v1/out/v01_peran_9e4bb3d.json`, **v02** = `v02_keuangan_9e4bb3d.json`,
**v03** = `v03_operasional_9e4bb3d.json`, **v04** = `v04_instal_9e4bb3d.json`; akhiran `_fix` = skrip yang sama
@ 4a23ca7. Kode lain @ 9e4bb3d.

| ID | Vonis | Bukti (milik verifikator) | Syarat | Usulan severity | Status di 4a23ca7 |
|---|---|---|---|---|---|
| E-01 | **DIKONFIRMASI** | v01: marketing `GET /api/trips` 200 (4 trip, field `revenue`/`profit`/`customer_name`), `GET /trips/{id}` & `/track` 200, `POST /trips/{id}/status` standby→to_pickup **200** dan tersimpan. Sopir dan marketing membaca `locations/live` dan `history` armada/trip sopir lain (200). Tidak ada penahan lapisan lain: router dipasang tanpa `dependencies` (`server.py:154-156`), `trips.py:16` dan `locations.py:18` hanya `get_current_user`. | — | Kritis (tetap) | **DIPERBAIKI**: `routers/trips.py:23,64,93…` `require_section("gps")`; `routers/locations.py:24,50,104,122` (scope sopir). v01_fix: marketing 403, histori trip lain 0 titik. |
| E-02 | **DIKONFIRMASI** | v01: bukti transfer pelanggan (`source=payment_proof`) terlihat di `GET /api/media` marketing; marketing get/download/**replace**/**delete** semuanya 200 (aset jadi `deleted:true`, versi 2). `GET /api/public/media/{id}?v=1` tanpa login 200 dengan `public, max-age=31536000, immutable`. Sopir 403 (kontrol). | Jalur publik butuh `media_id` (64 bit acak, `core_utils.py:28-29`), jadi jalur utamanya peran marketing | Kritis (tetap) | **SEBAGIAN**: disembunyikan dari pustaka (`services/media_lib.py:49-54` + filter `NOT_PRIVATE`), tetapi `/api/public/media/{id}` **tetap menyajikan tanpa login**; hanya cache diubah ke `private, no-store` (`routers/public.py:667-669`). v01_fix `public_noauth` 200. |
| E-03 | **DIKONFIRMASI** | v01: `GET /api/dashboard` sopir & marketing → 6 `recent_bookings` dengan `customer_name`, `total_amount`, `payment_status`; 4 dari 6 bukan milik sopir. `my_active_bookings` sopir = 5 (global), seharusnya 2. Kontrol: `/api/bookings` sopir hanya 3 miliknya, marketing 403, jadi dasbor menembus pembatas yang ada di modul. | — | Kritis (tetap; batas bawah kelas, 6 baris tanpa telepon) | **DIPERBAIKI**: `routers/dashboard.py:77-81` (section + scope, sopir tanpa nominal), `:101-103`. v01_fix: marketing 0 baris, sopir 3 miliknya, `my_active_bookings` 2. |
| E-04 | **DIKONFIRMASI** (dampak PDF kini terbukti) | v01: setelah ops membayar pencairan dengan unggah bukti, aset `source=withdrawal` terlihat dan bisa diunduh marketing (200). Gambar dokumen (`POST /api/doc-assets`) terlihat di pustaka marketing; marketing "ganti berkas" 200, lalu `media_store.fetch(storage_path)` → `MediaError` dan `doc_layout.images()` **tidak lagi memuat logo**, jadi PDF kehilangan gambar (`media_lib.py:409-411`, `doc_layout.py:196-204`). | Isi rekening/nama hanya ada di **gambar** bukti, bukan di metadata | Kritis (tetap) | **SEBAGIAN**: `withdrawal` & `documents` disembunyikan dari pustaka (`media_lib.py:49-54`). v01_fix: marketing 404, berkas dokumen utuh. Sisa: `/api/public/media/{id}` tetap menyajikan bukti pencairan tanpa login (sama dengan E-02). |
| E-05 | **DIKONFIRMASI** | v02: (a) hold DP Rp600 rb, dibayar Rp100 rb, batas lewat → `scan()` → `cancelled`, 0 baris refund, invoice DP tetap **`partial`** (masuk pemindai lewat-tempo `notifications.py:180-203`), 0 audit `cancel`, notifikasi berbunyi "DP tak masuk" (`:276`, menyesatkan). (b) Batal-mandiri publik setelah DP sebagian → 200 `cancelled`, paid Rp100 rb, tanpa refund. Booking batal tidak masuk AR. | Hanya bila 0 < terbayar < DP dan tak ada bukti `pending` | Tinggi (tetap) | **DIPERBAIKI**: `services/notifications.py:279-292,296` (paid>0 tidak dibatalkan, ada tugas ops); `services/booking_public.py:459-498` (batal-mandiri ditolak bila paid>0, plus `apply_cancel_effects`). v02_fix: tetap `hold`, batal-mandiri 400. |
| E-06 | **DIKONFIRMASI** | v02: `type="DP"` → 400, paid +300 rb, Σpayments 0; `method="Transfer"` → 400, paid +300 rb lagi. **Variasi peran/jalur:** ops memverifikasi bukti dengan `method="BCA"` → 400 tetapi paid +100 rb; verifikasi ulang → 200, paid 200 rb dan Σ 100 rb (terbayar ganda). Deteksi lebih lemah dari dugaan: rekonsiliasi berbasis invoice (`finance_automation.py:152-190`) **tidak menampilkan apa pun** bila booking belum punya invoice, sementara AR ikut mengecil. | Klien API/integrasi atau verifikasi bukti dengan `method` di luar daftar; UI hanya mengirim nilai sah (`PaymentDialog.jsx:15-16`, `PaymentProofsPanel.jsx:40-41`) | Tinggi (tetap) | **DIPERBAIKI**: validasi sebelum `$inc` (`routers/payments.py:44-49`). v02_fix: paid tetap 0. |
| E-07 | **DIKONFIRMASI** | v02: `type=refund` Rp600 rb ke booking `hold` → 200, paid +600 rb, status **hold→confirmed**, payload WA `type_label="pengembalian"`. `type=penalty` positif oleh ops ke booking aktif → 200, paid +250 rb. | Hanya lewat API (UI menawarkan dp/settlement saja) | Tinggi (tetap) | **SEBAGIAN**: refund ditolak (`routers/payments.py:49-52`), tetapi `penalty` positif ke booking aktif masih diterima dan ikut DP-gate (v02_fix 200, paid +250 rb). |
| E-08 | **DIKONFIRMASI** | v02 (jalur UI, `CancelBookingDialog.jsx:58-59` justru memberi tahu "sisa denda ditagihkan lewat invoice denda"): terbayar 500 rb, batal dengan denda 1 jt → invoice denda `partial`; `POST /payments` 500 rb `penalty` → **400** "Booking dibatalkan"; booking tidak masuk AR; invoice tidak bisa diset `paid` manual (`invoices.py:31-32`). | Denda > uang yang ditahan | Tinggi (tetap) | **SEBAGIAN**: sisa denda kini bisa dibayar (`routers/payments.py:56-64`; v02_fix 200, invoice `paid`). AR tetap mengecualikan booking batal (`services/finance.py:153`), jadi sisa denda tidak tampil di piutang. |
| E-09 | **DIKONFIRMASI** | v02: invoice DP lunas → batal dengan refund penuh (invoice tetap `paid`, tidak di-void) → tombol Selaraskan (`POST /finance/reconciliation/sync`, UI `FinanceReconciliation.jsx:34`) → invoice **`sent`**; kueri pemilih `send-invoice-wa` untuk booking batal memilih invoice itu. Bila `due_at` lewat, pemindai otomatis memancarkan `invoice.overdue` (`notifications.py:180-203`). | — | Tinggi (tetap) | **DIPERBAIKI**: `services/finance_automation.py:148-152` (paid tidak diturunkan), `:207-212` (booking batal dilewati). v02_fix: tetap `paid`, tidak ada yang dipilih. |
| E-10 | **DIKONFIRMASI** (dugaan menjadi terbukti) | v03: confirm paralel (ops + owner) → 200/200, **2 expense COGS**; settle paralel → 200/200, **2 pelunasan**. Tanpa balapan: pelunasan parsial 400 rb lalu tombol settle → total dibayar 1,2 jt untuk cost 800 rb; AP mitra **−1,4 jt** (terlihat di halaman mitra). Booking dibatalkan: sub-charter tetap `settled`. Arus kas menghitung `sewa_mitra` pada tanggal konfirmasi (`finance_automation.py:227-232`); kas pelunasan nyata dan lebih-bayar tak terbaca. | Ganda: dua permintaan bersamaan (single worker tetap rentan). Lebih-bayar: pelunasan parsial sebelum settle (tanpa balapan) | Tinggi (tetap) | **SEBAGIAN**: CAS (`routers/subcharters.py:193,223`) + indeks unik (`server.py:336-343`), v03_fix 200/409; batal booking membatalkan sub-charter `requested` dan membuat tugas (`services/booking_cancel.py:17-54`). Sisa: settle setelah pelunasan parsial → **HTTP 500** (lampiran A-1); arus kas tetap tanpa pelunasan. |
| E-11 | **DIKONFIRMASI** | v03: trip Rp1 jt; jadwal ulang dengan harga baru → booking Rp9,06 jt, trip **tetap Rp1 jt**; booking dibatalkan → trip `cancelled` tetap dihitung Fleet ROI (V-02 revenue/trips sama sebelum dan sesudah batal). | Uang (komisi %): hanya bila `enable_commission_pct` aktif (bawaan off, `payroll.py:20-29`). Laporan: tanpa syarat. | Tinggi (tetap) | **SEBAGIAN**: `services/trips.py:504-518` `sync_trip_revenue` dipanggil di `routers/bookings.py:446-447,706-707` (v03_fix revenue ikut 9,06 jt). Fleet ROI **masih** menghitung trip batal (`services/analytics.py:199-216`, v03_fix sama). |
| E-12 | **DIPERSEMPIT** (tetapi kini terbukti) | v03: 40× `next_seq` paralel pada scope baru → **2 dokumen counter** ber-`id` sama, 1 nilai kembar; 5 ulangan 20× → 2 dari 5 ulangan membuat 3 dokumen dan 2 kembar. `numbering.generate("receipt")` dengan `start=500` pada scope baru, 8 paralel → **5 nomor kembar** (KWT-…-0500 ×4). Setelah scope ada: 20 paralel 0 kembar; 20 kode booking paralel 0 kembar. Tidak ada indeks unik di tempat lain (grep `create_index` seluruh `backend/`, `scripts/`, `deploy/`). INV-8 tidak dijalankan `scripts/gate.sh`. | Hanya pada **nomor pertama scope counter baru** (awal tahun untuk aturan bawaan; awal bulan/hari bila reset diubah; scope baru setelah aturan diganti) dengan permintaan bersamaan, atau aturan `start`>1 di awal scope. `bookings.code` (scope tetap `booking`) aman setelah booking pertama. | Tinggi (tetap, bersyarat) | **SEBAGIAN**: indeks unik `counters.id`, `bookings.code`, `invoices.number`, `payments.receipt_no`, `quotations.number` (`server.py:322-331`); `next_free_code` (`services/counters.py:29-42`). Sisa: `subcharters.code` tanpa unik; balapan `start` di `numbering.generate` masih menghasilkan nomor identik (v03_fix 7 dari 8), kini ditolak indeks saat ditulis (lampiran A-2). |
| E-13 | **DIPERSEMPIT** | v02: invoice `sent→void` dihapus ops → hilang dari koleksi, nomor INV-2026-0004 bolong (berikutnya 0005); expense manual bulan lalu Rp777 rb dihapus → beban P&L bulan lalu dari 777 rb menjadi 0. **Tetapi** `audit_logs` menyimpan `before` lengkap (25 field invoice, nominal expense) dan tak ada endpoint penghapus audit log (`routers/audit_logs.py:17`, hanya GET). | Catatan hilang dari koleksi dan laporan, tetapi salinan lengkap ada di `audit_logs` (jejak tidak terpotong) | Tinggi (tetap) | **SEBAGIAN**: invoice diarsipkan, bukan dihapus (`routers/invoices.py:325-330`; v02_fix `masih_ada:1`). Hapus expense/perawatan tak berubah; v02_fix P&L bulan lalu tetap berubah. |
| E-14 | **DIPERSEMPIT** | v03: `/complete` dari `cancelled` → 200 `done` cost 3 jt; `/complete` ulang → biaya 5 jt dan `completed_at` dipindah ke **Jan 2026**, audit `complete` `before=null` (2×). **Pembanding:** `PATCH` oleh peran yang sama `cancelled→done` + cost 4 jt → 200, dengan `before` di audit. UI hanya menampilkan tombol untuk status ≠ done/cancelled (`Maintenance.jsx:123`) dan mengirim `{}` (`:84`). | Hanya lewat API oleh owner/ops. Efek unik: `completed_at` bisa dipindah dan biaya ditimpa tanpa `before` | **Sedang** | **DIPERBAIKI**: `routers/maintenance.py:228-232` (status terminal), `:270-273` (hanya scheduled/in_progress), `:292-295` (CAS), `:307` (`before` di audit). v03_fix 400. |
| E-15 | **DIPERSEMPIT** | Kode: pendapatan = Σ`payments.paid_at` (`finance.py:85`, `finance_automation.py:51-55`); beban = `expenses.created_at` (`:58-61`); perawatan = `completed_at` (`:69-81`); P&L per unit = trip `completed` (`:87-90`). Basis campuran terkonfirmasi; docstring menyatakan basis kas secara sadar (`finance.py:79-81`). Bagian hukum (PSAK 72/pajak) tidak bisa diverifikasi di sini. | Masalah standar/desain, bukan korupsi data; menjadi berat bila laporan dipakai untuk pajak/pihak luar (perlu dikonfirmasi ke konsultan) | **Sedang** (sementara; K-03) | **BELUM** (hanya batas bulan menjadi WIB, `finance_automation.py:50-59`). |
| E-16 | **DIKONFIRMASI** | v02: ops membuat pencairan atas nama Driver Dua ke rekening bebas ("Bukan Sopir") → 200, lalu ops sendiri membayar dengan bukti → 200 `paid`, `requested_by == paid_by == ops`. Batasnya: saldo (melebihi saldo → 400). Payroll approve/pay tanpa cek pelaku (`routers/payroll.py:145-150,170-176`). | Butuh orang dalam ber-peran owner/ops; dibatasi saldo fee sopir; sopir bisa melihat pencairannya | Tinggi (tetap) | **BELUM** (`routers/driver_fees.py` identik). |
| E-17 | **DIKONFIRMASI** (bersyarat data) | v01: owner membuat akun peran driver bernama "Driver Satu" (orang lain, telepon berbeda, tak ditautkan) → akun itu melihat **3 trip** dan **3 booking** milik Driver Satu yang asli, juga saldo fee-nya. Kueri `$or` identik `locations.py:47-49` untuk akun bertelepon kosong cocok dengan sopir lain yang teleponnya juga kosong ("Sopir Tanpa HP"). | Akun driver tak tertaut `user_id` dan bernama/bertelepon sama dengan sopir lain, atau telepon kosong (jalur `locations`) | Tinggi (tetap) | **SEBAGIAN**: `locations.py:50` memakai SSOT `own_driver_id`. Fallback nama di `services/rbac_scope.py:24-33` tetap (v01_fix: akun kembar tetap melihat 3 trip); `drivers.user_id` tanpa indeks unik; hapus sopir tidak menonaktifkan akun. |
| E-18 | **DIKONFIRMASI** | v03 (API nyata, bukan hanya fungsi): perawatan 2 hari tanggal-saja → hari terakhir 09–18 WIB `available:true`, subuh hari pertama 05–06.30 `available:true`, kontrol 10–15 `false`. Perawatan 1 hari → booking 08–17 WIB **dibuat (200)**. Format `dd/mm/yyyy` diterima (200) dan tidak memblok. Skrip A1 E1 diulang: identik. | — | Tinggi (tetap) | **DIPERBAIKI**: `services/geo.py:83-103` `window_bounds`, `services/availability.py:154`, `routers/maintenance.py:79-82`. v03_fix: ketiga kasus memblok, booking 400, format DMY ditolak 400. |
| E-19 | **DIPERSEMPIT** | v04 (instalasi baru tanpa seed): 3 WA masuk → event `wa.inbound` tetap 1, ada 2 warning E11000; pesan & lead tetap tercatat (3/3). Setelah owner memasang ulang aturan default (24), WA masuk berikutnya → **0 automation run, 0 notifikasi**. Hanya `wa.inbound` yang memanggil `emit` tanpa `dedupe_key` (`whatsapp.py:647-651`; emit lain berkunci). | Berdampak hanya bila aturan `wa.inbound` ada (seed, tombol reset, DB lama); hook konversi tak terdampak; lead dan agen untuk kontak baru tetap jalan | **Sedang** | **DIPERBAIKI**: `services/events.py:92-98` (`dedupe_key` hanya ditulis bila ada) + pembersihan null `server.py:350-355`. v04_fix: 3 event, run & notifikasi 1/1. |
| E-20 | **DIKONFIRMASI** | v04: boot pertama DB kosong → **4** aturan (hold_created, hold_expired, proof_uploaded, proof_rejected), penanda 24; restart (proses kedua) → tetap 4. Satu-satunya penahan = tombol "pasang default" manual (`AutomationSettings.jsx:53`). | Instalasi tanpa `SEED_DEMO` (bawaan `install_vps.sh:122`) | **Sedang** (rubrik data; prioritas P0 boleh dipertahankan) | **DIPERBAIKI**: `services/automation.py:364-376,398-399`. v04_fix: 24 aturan. |
| E-21 | **DIPERSEMPIT** | v04: owner asli (simulasi `create_owner.py`) lalu `seed_data.py` → owner tersisa **0**, akun `@demo.local` 4 (kata sandi di repo, lokasi `scripts/seed_data.py:97`, juga komentar `deploy/install_vps.sh:11`). | Hanya `SEED_DEMO=true`. Langsung terlihat: `install_vps.sh:147` mencetak kredensial owner yang kemudian gagal login. Risiko yang tersisa: akun demo bersandi publik dipakai di produksi. | Tinggi (tetap, bersyarat) | **DIPERBAIKI** (inti): urutan seed lalu owner (`deploy/install_vps.sh:121-128`) + seed menolak bila ada akun non-demo (`scripts/seed_data.py:61-68`); v04_fix `SystemExit(2)`, owner 1. Akun demo tetap dibuat bila `SEED_DEMO=true` (desain). |
| E-22 | **DIPERSEMPIT** (sekaligus dikoreksi melebar) | v03: konversi paralel armada berbeda (ops + owner) → 200/200, **2 booking**; **armada sama, tanggal berbeda** → 200/200, 2 booking; armada & tanggal sama → 400/200, 1 booking; sekuensial → 200/400. | Dua permintaan **bersamaan** (dua admin/tab) dengan armada **atau** tanggal berbeda; klik ganda isian sama ditolak | **Sedang** | **SEBAGIAN**: kunci per penawaran (`routers/quotations.py:262-268`) + indeks unik `bookings.quotation_id` (`server.py:333-335`); v03_fix semua variasi 1 booking. `valid_until`/`expired` & `origin` kosong tidak berubah. |
| E-23 | **DIPERSEMPIT** | v03: odometer armada 84.000; check-in sopir `odometer_start=10` → 200, check-in ulang `=5` → 200 (ditimpa); checkout 89.000 → `distance_km` **88.995**; dengan `enable_allowance_km` + Rp1.000/km → draft payout `allowance_km` **Rp89.245.000**. | Uang: hanya bila uang jalan/km aktif (bawaan off) dan trip tanpa fee keberangkatan; payout perlu approve manusia. Statistik km sopir/armada: tanpa syarat | Tinggi (tetap) | **DIPERBAIKI**: `routers/driver.py:121-131` (awal ≥ odometer armada, sekali tulis) + `services/trips.py:16,214-218` (`MAX_TRIP_KM`). v03_fix 400. |
| C-01 | **DIKONFIRMASI** (hitungan) | `prototipe/alokasi_dp.py` diulang: identik (contoh deterministik 0 dari 5 anak lolos DP-gate). Mekanisme kode benar: gerbang per anak `payments.py:132-147`, penyapu `notifications.py:238-284`. | Bila dibangun dengan rumus rencana (DP grup = 30% × total, alokasi proporsional) | **Tinggi** (dari Kritis) | **BELUM** (fitur belum ada). Premis berubah: penyapu 4a23ca7 tidak membatalkan hold ber-DP sebagian (`notifications.py:279-292`), jadi akibatnya menjadi "unit tertahan hold", bukan "dibatalkan otomatis". |
| C-03 | **DIKONFIRMASI** | `prototipe/rekonsiliasi_grup.py` diulang: identik (Bentuk A `paid→sent`, Bentuk B `paid→partial`, rekonsiliasi salah). Semua pembaca berkunci `booking_id` (dibaca ulang). | Bila invoice grup dibangun tanpa mengubah 6 pembaca | Tinggi (tetap) | **BELUM**. Premis berubah: `_status_from_paid(…,'paid')` kini `'paid'` (`finance_automation.py:148-152`; salinan skrip di `v1/fixcopy`), jadi invoice lunas tak turun. Rekonsiliasi per `booking_id` tetap salah. |
| C-04 | **DIKONFIRMASI** | Loop insert anak tanpa transaksi (`routers/bookings.py:323-355`), audit setelah loop; kunci basi 20 dtk (`availability.py:28`); `mongo:7` standalone (`deploy/docker-compose.yml:3-5`). | Kegagalan/restart di tengah operasi multi-dokumen | Tinggi (tetap) | **BELUM** (pelepasan kunci kini oleh pemilik, `availability.py:34-59`; tanpa saga/transaksi). |
| C-05 | **DIKONFIRMASI** (eksperimen) | v03: `paid_amount` ditulis langsung 3,8 jt (meniru alokasi tanpa baris payments) → trip selesai → **kembali 1,5 jt** (= Σpayments) lewat `recompute_booking_payment` (`trips.py:237`, `finance.py:39-52`). | Bila alokasi grup tidak membuat baris `payments` per anak | Tinggi (tetap) | **BELUM**. Premis berubah: selesai-trip tak lagi recompute (`services/trips.py:245` `refresh_payment_status`); v03_fix nilai 3,8 jt **bertahan**, jadi menyimpang diam-diam dari Σpayments. Tuntutan desain (baris per anak) tetap. |
| C-06 | **DIKONFIRMASI** | Refund idempoten sekali per booking (`booking_cancel.py:34-36`), aturan "tertahan ≤ denda" (`bookings.py:537-545`), jenis hanya dp/settlement/refund/penalty (`refs.py:43`). | Bila pembatalan sebagian grup dibangun tanpa jenis realokasi | Tinggi (tetap) | **BELUM** (catatan: `type=refund` kini ditolak endpoint pembayaran, `payments.py:49-52`, sehingga jalan pintas makin tertutup dan modelnya makin dibutuhkan). |
| C-07 | **DIKONFIRMASI** | Status/unggah/batal per booking (`booking_public.py:329-494`); verifikasi menolak nominal > sisa booking itu (`booking_admin.py:91-96`); grup ERP tanpa token/WA DP (`bookings.py:356-363`). | Bila "satu instruksi DP per grup" ditautkan ke halaman anak | Tinggi (tetap) | **BELUM**. |
| C-08 | **DIPERSEMPIT** | Kwitansi per baris payment (`invoices.py:356-371`), meterai = sakelar layout manual (`doc_layout.py:74`, `pdf_layout.py:255-256`). Kewajiban meterai untuk kwitansi > Rp5 jt sudah relevan bagi booking tunggal. | Aspek hukum perlu dikonfirmasi ke konsultan; aspek khas grup = N kwitansi untuk 1 transfer | **Sedang** (menunggu konsultan) | **BELUM**. |

---

## 3. Catatan per temuan (apa yang dicoba untuk membantah)

**E-01.** Saya mencari penahan di lapisan lain: middleware (`server.py:199` hanya CORS), `dependencies=` pada
`include_router` (tidak ada), dan filter di service (`_driver_scope` mengembalikan `None` untuk non-sopir).
Tidak ada penahan. Perubahan status oleh marketing tersimpan, padahal jalur `apply_trip_status` ke `completed`
memicu selesainya booking, akrual fee, dan WA. Saya hanya menguji ke `to_pickup` agar efeknya minimal.

**E-02/E-04.** Saya mencoba membantah lewat "ops/marketing memang pengelola media". Ternyata section `media`
memuat marketing (`permissions_config.py:55`), sedangkan bukti bayar adalah data keuangan (section `finance`
tidak memuat marketing). Jalur publik `/api/public/media/{id}` butuh id 64 bit acak, jadi jalur itu sempit.
Jalur marketing tetap kuat. Dampak PDF di E-04 yang tadinya "dugaan" kini terbukti: `doc_assets.storage_path`
menunjuk berkas lama yang dihapus `replace_file`.

**E-03.** Pembantah terkuat: severity. Hanya 6 baris, tanpa telepon. Namun rubrik secara harfiah menaruh
"sopir/marketing ke data di luar haknya" di Kritis, dan `/api/bookings` sopir dibatasi ke 3 miliknya, jadi
dasbor memang menembus pembatas. Kritis dipertahankan sebagai batas bawah kelas.

**E-05.** Saya mencari jalur di mana hold ber-DP sebagian tidak mungkin terjadi. Ternyata pembayaran < DP pada
hold diterima (`payments.py:132-136` hanya mempromosikan bila cukup). Jadi kondisinya realistis (pelanggan
mentransfer kurang). Penyapu memang mengirim notifikasi ke manajer, tetapi teksnya "DP tak masuk", yang salah.

**E-06/E-07.** Saya mencari validasi frontend yang juga ada di backend. UI aman, backend tidak. Variasi baru:
`verify_proof` meneruskan `method` bebas dari body (`booking_admin.py:102`, skema `schemas_booking.py:112`).
Gagal lalu diulang = terbayar ganda.

**E-08/E-09.** Keduanya tercapai lewat UI biasa (dialog batal dan tombol Selaraskan). Tidak ada penahan.

**E-10.** "Uvicorn 1 worker" tidak meniadakan balapan: ada `await` di antara cek dan tulis, dan in-process
`asyncio.gather` mereproduksinya. Lebih-bayar bahkan terjadi tanpa balapan (pelunasan parsial lalu settle).
Klaim arus kas diluruskan (lihat ringkasan).

**E-11.** Klaim komisi sudah dikoreksi penggabung menjadi bersyarat. Dampak laporan (Fleet ROI menghitung trip
batal) tanpa syarat dan terbukti.

**E-12.** Dipersempit ke jendela "nomor pertama scope baru". Di luar jendela itu `$inc` atomik menjamin keunikan
(0 kembar pada 20 paralel). Tetapi jendela itu berulang setiap periode reset (tahunan untuk aturan bawaan) dan
setiap kali aturan diubah. Fitur `start` memperburuknya (5 dari 8). Hasil yang sama di Mongo 8 lokal berlaku
untuk `mongo:7`: upsert tanpa indeks unik memang tidak dijamin tunggal di kedua versi.

**E-13.** Dipersempit karena `audit_logs` menyimpan salinan lengkap. Tetap Tinggi: laporan bulan lalu
berubah, nomor dokumen bolong, dan pemulihannya manual.

**E-14.** Dipersempit dan diturunkan (lihat ringkasan). Celah unik yang tersisa: `/complete` memindah
`completed_at` (yang tidak bisa dilakukan PATCH) tanpa `before`.

**E-15.** Bukan bug kode. Severity diturunkan sementara sampai K-03 dan konsultan menentukan apakah laporan ini
dipakai untuk pajak atau pihak eksternal.

**E-16.** Saya mencari penahan: saldo (ada, membatasi nominal) dan jejak (audit + `requested_by`/`paid_by`).
Tidak ada pemisahan tugas. Tinggi dipertahankan ("eskalasi hak" oleh orang dalam).

**E-17.** Bersyarat data, sudah tercantum. Dikonfirmasi dengan akun nyata.

**E-18.** Tidak ada normalisasi tanggal di backend (`maintenance.py:175` menyimpan apa adanya). Dikonfirmasi
lewat API, bukan hanya fungsi murni.

**E-19.** Dipersempit (lihat ringkasan). Interaksi dengan E-20: di instalasi baru, aturan `wa.inbound` tidak
terpasang, jadi E-19 baru menggigit setelah aturan ada. Saya buktikan setelah reset default: 0 run.

**E-20.** Dikonfirmasi lewat dua proses boot (install dan restart).

**E-21.** Dipersempit ke `SEED_DEMO=true`. Kegagalan langsung kelihatan saat instal.

**E-22.** Dipersempit ke "dua permintaan bersamaan" tetapi dilebarkan ke "armada atau tanggal berbeda".

**E-23.** Dipersempit untuk dampak uang. Statistik km tetap rusak tanpa syarat. Odometer armada sendiri
mengikuti odometer akhir (`trips.py:229`), jadi tidak ikut rusak oleh odometer awal yang rendah.

**C-xx.** Penilaian "bila dibangun sesuai rencana" bersifat bersyarat. Fakta kode yang dikutip semuanya benar
dan dua skrip prototipe identik saat diulang. C-01 diturunkan karena syarat "tanpa terdeteksi" tidak terpenuhi.
C-08 diturunkan sampai ada kepastian hukum.

---

## 4. Metode & batasan

- Setiap skrip di-boot in-process lewat `boot.py` (startup asli, indeks, sync rule, scheduler) dengan
  `UPLOAD_DIR`/`MEDIA_LOCAL_DIR` diarahkan ke `verifikasi/v1/uploads`. Geocoder/OSRM diarahkan ke
  `127.0.0.1:9`, jadi tidak ada request jarak jauh. Seed dijalankan dengan stdout dibuang (seed mencetak sandi
  demo). Akun uji tambahan memakai sandi acak sekali pakai yang tidak dicetak.
- Variasi yang dicoba: peran (owner/ops/marketing/driver dan akun driver kedua), urutan (paralel vs sekuensial,
  ulang 5×), jalur (UI-equivalent vs API, verifikasi bukti vs `POST /payments`), dan instalasi (seed vs tanpa
  seed, restart).
- Penyiapan singkat yang didokumentasikan: saldo fee sopir untuk E-04/E-16 disisipkan langsung
  (`driver_fee_entries`) karena semua armada demo sedang terpakai hari ini; payout seed bulan ini untuk Driver
  Satu dihapus agar generate E-23 tidak tumpang-tindih. Keduanya tidak memengaruhi jalur yang diuji.
- Empat skrip fungsi murni putaran 1 (`a1/exp_pure.py`, `a2/a2_pure_checks.py`, `prototipe/alokasi_dp.py`,
  `prototipe/rekonsiliasi_grup.py`) diulang: **keluaran identik** (`v1/out/rerun_*.out`). Untuk 4a23ca7, salinan
  dengan path `src_fix` ada di `v1/fixcopy/`. `rekonsiliasi_grup` @ 4a23ca7 berhenti di tengah karena DB tiruannya
  tak punya `distinct`; hanya baris status helper yang dipakai.
- Snapshot tidak berubah: tidak ada berkas di `src`/`src_fix` yang lebih baru dari awal kerja; jumlah `.pyc`
  `src` tetap 158 (semua skrip `-I -B`). Tidak membaca `/home/user/travelhost` (termasuk tanpa `git`, karena
  `.git` snapshot menunjuk ke sana; status perbaikan diperiksa dengan `diff -r src src_fix`).
- Mongo lokal ≠ `mongo:7` produksi. Perilaku yang diandalkan (indeks unik sparse tetap mengindeks `null`
  eksplisit; upsert tanpa indeks unik bisa ganda) sama di kedua versi menurut dokumentasi MongoDB.

---

## Lampiran A. Temuan sampingan (tanpa severity)

1. **[4a23ca7] Settle sub-charter setelah pelunasan parsial → HTTP 500.** Indeks unik baru
   `partner_settlements.subcharter_id` (`server.py:341-343` @4a23ca7) bertabrakan dengan pelunasan parsial
   ber-`subcharter_id` dari `POST /partners/{id}/settlements`. `settle` mengembalikan status lalu melempar ulang
   (`routers/subcharters.py:233-238` @4a23ca7). Pelunasan parsial kedua untuk sub-charter yang sama juga akan
   bentrok (`routers/partners.py` tidak berubah). Bukti: `out/v03_operasional_fix.json` → `E-10.parsial_lalu_settle.http = [200, 500]`.
2. **[4a23ca7] Balapan `start` di `numbering.generate` masih ada.** 8 permintaan paralel pada scope baru dengan
   `start=500` menghasilkan 7 nomor identik. Kini ditolak indeks unik saat ditulis (kemungkinan galat bagi
   pengguna, tidak diuji). Bukti: `out/v03_operasional_fix.json` → `E-12.generate_receipt_start500_8_paralel`.
3. **[9e4bb3d & 4a23ca7] Kata sandi demo juga tertulis di komentar** `deploy/install_vps.sh:11`, selain di
   `scripts/seed_data.py:97`. Hanya lokasi yang disebut di sini.

## Lampiran B. Cara mengulang

```bash
cd <folder-kerja-audit>/verifikasi/v1
PY=python
$PY -I -B v01_peran.py         # E-01..E-04, E-17
$PY -I -B v02_keuangan.py      # E-05..E-09, E-13, E-16
$PY -I -B v03_operasional.py   # E-10..E-12, E-14, E-18, E-22, E-23, C-05
for f in 1 2 3; do $PY -I -B v04_instal.py $f; done   # E-19..E-21 (tiga proses)
# snapshot perbaikan: awali dengan SRC=fix
```
Setiap skrip men-drop `audit_verifikasi_v1` sebelum dan sesudah jalan. Keluaran JSON ada di `out/`.
