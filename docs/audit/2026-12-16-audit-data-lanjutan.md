# Audit Data RahazaTrans — Laporan Gabungan Putaran 2 (lanjutan)

| | |
|---|---|
| Tanggal | 2026-12-16 |
| Kode yang diaudit | snapshot baca-saja **9e4bb3d**. Rujukan `berkas:baris @ 9e4bb3d` relatif terhadap root snapshot |
| Kode setelah perbaikan | snapshot baca-saja **e9ebc1f** (18 commit `625440f..e9ebc1f`; daftar di §10.4). Rujukan bertanda `@ e9ebc1f` |
| Masukan | laporan gabungan putaran 1 (E-xx, AM-1..AM-10, K-xx) + rincian A1/A2/B/C; putaran 2 R1 (akar & standar), R2 (relasi & siklus hidup), R3 (keamanan), R4 (jalur tidak bahagia), R5 (fitur multi-unit); tiga laporan verifikasi adversarial |
| Penyusun | subagen penggabung. Tanpa DB, tanpa test suite, tanpa subagen. Membaca ulang kode `@ e9ebc1f` untuk semua temuan Kritis dan sampel Tinggi |
| Lokasi akhir | dirancang untuk `docs/audit/`. Laporan rinci di `docs/audit/rincian/putaran2/` dan `docs/audit/rincian/verifikasi/` (tautan §10.3) |

**Skema ID gabungan:** **L-xx** temuan sistem (integritas, uang, operasional, proses) · **S-xx** keamanan ·
**H-xx** fitur rencana multi-unit · **KP-xx** keputusan pemilik · **P0/P1/P2** peta jalan. ID asal (E-, A1-, A2-, B-,
C-, R1..R5-, K-, R1-K, K-R3-, KP-R5-) selalu dicantumkan. Letak register: **S** di §5, **H** di §7.2, **L** di §8.1;
keputusan di §9; peta ID asal → gabungan di §10.1.

**Kode verifikasi (kolom "Ver"):**
**TK** = penggabung membaca sendiri kode `@ e9ebc1f` (dan `@ 9e4bb3d` bila perlu) pada baris yang dikutip ·
**DE** = dibuktikan eksperimen di laporan asal atau laporan verifikasi (skrip dapat diulang) ·
**ST** = bukti statis dari laporan sumber, tidak diverifikasi ulang di sini · **DG** = dugaan (belum direproduksi).
Dugaan tidak dinaikkan menjadi fakta.

**Kolom "Status di e9ebc1f":** **DIPERBAIKI** · **SEBAGIAN** (sisa disebut) · **BELUM**. Singkatan tes regresi:
`r6:` = `backend/tests/test_audit_fixes_r6.py`, `r6b:` = `test_audit_fixes_r6b.py`, `grp:` = `test_booking_groups_r6.py`,
`kal:` = `test_calendar_multiday_r6.py` (semua `@ e9ebc1f`). Tes hanya dicatat keberadaannya; **tidak dijalankan**
dalam penggabungan ini (aturan keselamatan).

---

## Adendum status AKHIR — setelah perbaikan putaran 1 & 2 (orkestrator, 2026-12-16)

Menggantikan kolom "Status di e9ebc1f" di seluruh laporan ini untuk keperluan tindak lanjut. Perbaikan dikerjakan per
domain (catatan rinci, berkas, tes, dan catatan deploy di `docs/audit/perbaikan/`): putaran 1 `keuangan`, `operasional`,
`keamanan`, `master`, `grup` (+ `grup-spek`), `infra`; putaran 2 `keuangan2`, `grup2`, `keamanan2`; ditambah perbaikan
orkestrator saat penggabungan (tes `backend/tests/test_fix_merge_r2.py`). Branch `claude/nice-faraday-e2ohg0`, PR #2.

| Register | Total | DIPERBAIKI | DIPERBAIKI¹ | SEBAGIAN | BELUM |
|---|---|---|---|---|---|
| L (sistem) | 82 | 76 | 6 | 0 | 0 |
| S (keamanan) | 20 | 14 | 4 | 2 | 0 |
| H (fitur multi-unit) | 20 | 20 | 0 | 0 | 0 |
| **Total** | **122** | **110** | **10** | **2** | **0** |

¹ Kode selesai dan aman dengan *default sementara*; sisanya **keputusan pemilik, konfirmasi konsultan, atau konfigurasi
server** (tertulis per baris). Tidak ada temuan yang dibiarkan tanpa kode karena kesulitan teknis.

**Celah yang ditemukan saat menggabungkan (bukan temuan audit asli, sudah diperbaiki + tes):**
(1) pemeriksa INV-G3/G12 belum mengenal pembalik penerimaan grup → alarm palsu pada grup yang dibalik;
(2) pemantau integritas & beberapa agregat menghitung baris payment `pending` (belum berlaku);
(3) pemasukan di Ringkasan/Analitik/Payroll memakai Σ semua baris, sedangkan Laba-Rugi memakai definisi kas → kini satu
definisi `services.finance.cash_payments_match`; (4) guardrail INV-REF-02 masih mencari jalur rombongan lama di
`routers/bookings.py` → diarahkan ke `services/booking_groups.py`.

**Pengujian akhir (lokal, Mongo + backend dev):** semua berkas `test_fix_*`, `test_audit_fixes_r6*`,
`test_booking_groups_r6`, `test_calendar_multiday_r6`, `test_flow_fixes` lulus; seluruh suite backend dibandingkan
dengan baseline `9e4bb3d` — tidak ada kegagalan baru selain yang bergantung lingkungan (OpenWA tak terpasang, path
`/app`, berkas impor konten, tanggal uji yang sudah lewat), sama dengan baseline; 28 guardrail lulus; lint FE 0 warning;
build produksi FE berhasil. **Belum** dijalankan pada data produksi (menunggu izin pemilik; skrip baca-saja
`docs/audit/produksi/kueri-dampak.py`).

**Masih butuh keputusan (tidak bisa diputuskan oleh kode):** K-13 replica set · target backup off-site + kunci enkripsi ·
K-05 retensi data & kunci periode · K-02/KP-02 mode pemisahan tugas ketat · KP-21 MFA wajib · daftar domain pihak ketiga
untuk CSP ketat · konsultan: PSAK 115 (akrual), PPh 23, meterai (K-03/K-04), dasar hukum retensi UU PDP (S-14).

| ID | Sev | Temuan (ringkas) | Di e9ebc1f | Sekarang | Di mana / sisa |
|---|---|---|---|---|---|
| L-01 | Kritis | Hold hangus / batal pelanggan pada booking yang sudah dibayar sebagian → bata… | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-02 | Tinggi | Bayar ∥ batal admin/tolak → batal dengan uang | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-03 | Tinggi | Invoice DP & sub-charter tidak ikut batal di 3 dari 4 jalur → WA "mohon pelun… | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-04 | Tinggi | `POST /payments` menaikkan terbayar sebelum validasi jenis/metode | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-05 | Tinggi | `type=refund/penalty` lewat `POST /payments` menaikkan terbayar dan DP-gate | SEBAGIAN | **DIPERBAIKI** | keuangan |
| L-06 | Tinggi | Sisa denda batal tak bisa dibayar; tak tampil di piutang | SEBAGIAN | **DIPERBAIKI** | keuangan |
| L-07 | Tinggi | "Selaraskan" menurunkan invoice lunas → invoice DP hidup lagi & terkirim | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-08 | Tinggi | Approve/approve-hold menurunkan total di bawah terbayar (mode `ops_approval`)… | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-09 | Tinggi | `paid_amount` dua semantik: recompute saat trip selesai menimpa reservasi `$i… | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-10 | Tinggi | Bukti transfer 2× → DP 2×; `proof_status` cermin bukti terakhir; bukti ditola… | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-11 | Tinggi | Idempotensi pembayaran: tanpa kunci → N catatan; kunci global, tanpa sidik; d… | SEBAGIAN | **DIPERBAIKI** | keuangan |
| L-12 | Tinggi | Sub-charter: confirm/settle ganda; settle membukukan biaya penuh setelah pelu… | SEBAGIAN | **DIPERBAIKI** | keuangan, keuangan2 |
| L-13 | Tinggi | `trips.revenue` basi; Fleet ROI/kinerja sopir menghitung trip batal; komisi %… | SEBAGIAN | **DIPERBAIKI** | keuangan |
| L-14 | Tinggi | Crash di tengah batal berbayar → invoice denda tak dibuat, armada/sopir tak d… | BELUM | **DIPERBAIKI** | 0e16c4b (adendum lama) |
| L-15 | Tinggi | Crash setelah trip `completed` → booking `ongoing`, fee sopir 0 permanen | BELUM | **DIPERBAIKI** | 0e16c4b (adendum lama) |
| L-16 | Tinggi | Payroll: generate ganda; PATCH payout tanpa CAS & audit; persen komisi tanpa … | SEBAGIAN | **DIPERBAIKI** | keuangan |
| L-17 | Sedang | Piutang terlalu lebar (pending/hold, tanpa write-off, `$limit 1000`, aging da… | BELUM | **DIPERBAIKI** | keuangan |
| L-18 | Sedang | Tanpa jalur koreksi pembayaran & penyesuaian tagihan | BELUM | **DIPERBAIKI** | keuangan, keuangan2 + orkestrator: penyesuaian tagihan anak grup |
| L-19 | Sedang | Refund dicatat kas keluar saat keputusan, tanpa status transfer/bukti | BELUM | **DIPERBAIKI** | keuangan |
| L-20 | Sedang | Arus kas: saldo kumulatif mulai 0; pelunasan mitra tak dibaca | BELUM | **DIPERBAIKI** | keuangan |
| L-21 | Sedang | Pemotongan diam-diam (`to_list`/`$limit`) di AR/rekonsiliasi/BI | BELUM | **DIPERBAIKI** | keuangan |
| L-22 | Sedang | Laba-rugi berbasis kas campuran (bukan PSAK 115/SAK EP — perlu dikonfirmasi k… | BELUM | **DIPERBAIKI¹** | keuangan — akrual PSAK 115: default sementara K-03 — konfirmasi konsultan |
| L-23 | Sedang | Pajak & meterai tidak dimodelkan untuk booking tunggal | BELUM | **DIPERBAIKI¹** | keuangan — PPh 23/meterai: konfirmasi konsultan; penanggung meterai K-04 |
| L-24 | Sedang | DP 0% dibaca 30% → hold dibatalkan otomatis | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-25 | Rendah | Pencairan fee parsial tak menandai akrual lunas | BELUM | **DIPERBAIKI** | keuangan |
| L-26 | Sedang | `payment_status` booking batal = rasio uang tertahan, FE menamai "Denda ditah… | BELUM | **DIPERBAIKI** | keuangan |
| L-27 | Rendah | Fee, pencairan, payroll terhubung implisit (FIFO nominal, tanpa tautan) | BELUM | **DIPERBAIKI** | keuangan, keuangan2 |
| L-28 | Rendah | Jadwal ulang membaca `paid` di luar CAS (TOCTOU) | BELUM | **DIPERBAIKI** | keuangan |
| L-29 | Tinggi | Nomor dokumen tanpa indeks unik; counter upsert ganda pada scope baru; `start… | SEBAGIAN | **DIPERBAIKI** | e9ebc1f + orkestrator: indeks unik kunci kecil + pemantau indeks wajib |
| L-30 | Tinggi | Hapus permanen dokumen bernomor & biaya → nomor bolong, laporan bulan lalu be… | SEBAGIAN | **DIPERBAIKI¹** | keuangan — kunci periode K-05 (keputusan pemilik) |
| L-31 | Sedang | `void→draft` tanpa cek tumpang-tindih → dua invoice lunas atas uang yang sama | BELUM | **DIPERBAIKI** | keuangan |
| L-32 | Sedang | Invoice: alokasi implisit, tiga penghitung status, `sent` ganda arti | SEBAGIAN | **DIPERBAIKI** | keuangan, keuangan2 |
| L-33 | Sedang | Semua indeks startup dalam satu `try` | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-34 | Tinggi | Jendela perawatan tanggal-saja tak memblok hari terakhir/1 hari | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-35 | Sedang | Perawatan tanpa mesin status (`done→scheduled`, `/complete` dari batal) | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-36 | Tinggi | Odometer awal bebas → jarak & uang jalan digelembungkan | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-37 | Tinggi | Konversi penawaran ganda; `valid_until` tak ditegakkan; `origin` kosong | SEBAGIAN | **DIPERBAIKI** | operasional |
| L-38 | Tinggi | Batal admin saat trip berjalan membatalkan trip & melepas armada | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-39 | Sedang | Sopir dobel antar-booking | SEBAGIAN | **DIPERBAIKI** | operasional |
| L-40 | Sedang | `/confirm` menerima booking tanpa armada & harga | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-41 | Sedang | Lifecycle armada tak ditegakkan; `vehicles.status` dua dimensi; armada macet … | SEBAGIAN | **DIPERBAIKI** | operasional |
| L-42 | Sedang | Sopir/armada di booking ≠ di trip | BELUM | **DIPERBAIKI** | operasional |
| L-43 | Rendah | Trip ganda per booking (assign paralel / check-in) | BELUM | **DIPERBAIKI** | operasional |
| L-44 | Sedang | Servis selesai tak memperbarui `last_service_odometer` | BELUM | **DIPERBAIKI** | operasional |
| L-45 | Rendah | Balapan lintas agregat (checkout ∥ batal; assign cek status sebelum kunci) | SEBAGIAN | **DIPERBAIKI** | operasional |
| L-46 | Rendah | Mutex tanpa token pagar: pemegang lama menghapus kunci pemegang baru | SEBAGIAN | **DIPERBAIKI** | operasional |
| L-47 | Tinggi | Periode laporan, payroll, tahun/bulan penomoran dari string UTC | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-48 | Sedang | "Hari ini" operasional = tanggal UTC | SEBAGIAN | **DIPERBAIKI** | operasional |
| L-49 | Sedang | Tanggal/periode bisnis diterima sebagai teks bebas | SEBAGIAN | **DIPERBAIKI** | operasional |
| L-50 | Rendah | Waktu tanpa zona ditafsirkan UTC; form rombongan memakai zona browser; zona B… | BELUM | **DIPERBAIKI** | operasional |
| L-51 | Sedang | Event `wa.inbound` ke-2 dst. gagal (dedupe null) | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-52 | Sedang | Instalasi baru hanya 4 dari 24 aturan otomasi | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-53 | Sedang | Kampanye WA ganda; penjadwal paralel; outbox konversi terkirim 2× | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| L-54 | Sedang | WA masuk paralel → pesan, lead, balasan otomatis ganda | BELUM | **DIPERBAIKI** | master |
| L-55 | Rendah | Kunci dedupe event terlalu lebar | BELUM | **DIPERBAIKI** | master |
| L-56 | Sedang | Permintaan ulasan hanya `contact_phone` | BELUM | **DIPERBAIKI** | master |
| L-57 | Sedang | Efek samping fail-open tanpa outbox; aksi WA sebelum klaim idempotensi | BELUM | **DIPERBAIKI** | master |
| L-58 | Sedang | Submit publik kunci sama ditolak "dipesan orang lain"; form permintaan tanpa … | BELUM | **DIPERBAIKI** | master |
| L-59 | Sedang | Identitas pelanggan & percakapan terfragmentasi (`0062…`, `+62 0…`, lebar-pen… | BELUM | **DIPERBAIKI** | master |
| L-60 | Sedang | Hapus sopir = hard delete; akun tetap aktif | SEBAGIAN | **DIPERBAIKI** | master |
| L-61 | Sedang | Hapus master lain meninggalkan rujukan (pelanggan, armada, bengkel, lead); ha… | BELUM | **DIPERBAIKI** | master |
| L-62 | Sedang | `customers.total_trips` tak ditulis; laporan per status tanpa hold/pending; R… | BELUM | **DIPERBAIKI** | master |
| L-63 | Sedang | Nama & koordinat denormalisasi basi (`dest_lat/lng` tak ikut ganti tujuan) | BELUM | **DIPERBAIKI** | operasional |
| L-64 | Sedang | Kamus enum & status tanpa SSOT (15 salinan status booking; koersi diam-diam) | BELUM | **DIPERBAIKI** | master |
| L-65 | Sedang | Rombongan dihitung per unit di BI/RFM/konversi iklan | BELUM | **DIPERBAIKI** | master, grup2 |
| L-66 | Sedang | Penawaran rombongan dikonversi jadi 1 booking 1 armada | BELUM | **DIPERBAIKI** | operasional |
| L-67 | Sedang | Lead `won` & penawaran `converted` tak ikut nasib booking | BELUM | **DIPERBAIKI** | operasional |
| L-68 | Rendah | Field & aktor pembatalan tidak seragam | SEBAGIAN | **DIPERBAIKI** | operasional |
| L-69 | Rendah | Validasi lemah (`max_length`, `assigned_to` boleh sopir) | BELUM | **DIPERBAIKI** | operasional |
| L-70 | Rendah | Uang `float` di API; pembulatan BE/FE beda | BELUM | **DIPERBAIKI** | keuangan, keuangan2 |
| L-71 | Rendah | Rute antar-jemput kedua tanpa kode → HTTP 500 | BELUM | **DIPERBAIKI** | operasional |
| L-72 | Sedang | Jendela crash lain: approve payroll tanpa biaya; DP tercatat tapi hold tak pe… | BELUM | **DIPERBAIKI** | keuangan, keuangan2 |
| L-73 | Tinggi | Backup lokal 14 hari tanpa oplog, tanpa offsite, tanpa uji pulih; tar unggaha… | BELUM | **DIPERBAIKI¹** | infra — target offsite + kunci enkripsi backup = konfigurasi pemilik |
| L-74 | Rendah | Daya tahan tulis `w:1` di memori pada standalone | BELUM | **DIPERBAIKI¹** | infra — replica set opsional (K-13, keputusan pemilik) |
| L-75 | Sedang | Pemeriksa integritas hanya di seed yang dipoles; INV-26 positif palsu; regist… | BELUM | **DIPERBAIKI** | infra |
| L-76 | Rendah | Drift dokumen SSOT | SEBAGIAN | **DIPERBAIKI** | infra + orkestrator: 03/04/10 diselaraskan |
| L-77 | Rendah | Seed ulang tak membersihkan data aktivitas | BELUM | **DIPERBAIKI** | infra |
| L-78 | Sedang | Keyakinan single-worker, register temuan mati, perbaikan per gejala | SEBAGIAN | **DIPERBAIKI** | infra |
| L-79 | Sedang | Migrasi tak berversi; heuristik di startup | BELUM | **DIPERBAIKI** | infra |
| L-80 | Sedang | Tak ada pemantauan integritas di produksi | BELUM | **DIPERBAIKI** | infra |
| L-81 | Rendah | Riwayat perubahan program keuangan sulit ditelusuri; tanpa review | BELUM | **DIPERBAIKI¹** | infra — branch protection GitHub diaktifkan pemilik |
| L-82 | Rendah | Impor konten & folder media ganda saat paralel | BELUM | **DIPERBAIKI** | infra |
| S-01 | Kritis | Unggah bukti/status publik menerima token kosong untuk booking ERP: PII + nom… | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| S-02 | Kritis | Marketing dan sopir membaca trip (pelanggan, rute, pendapatan), GPS semua arm… | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| S-03 | Kritis | Dasbor mengirim booking terbaru (pelanggan, total) ke sopir & marketing; KPI … | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| S-04 | Kritis | Aset privat (bukti transfer pelanggan, bukti pencairan berisi rekening sopir,… | SEBAGIAN | **DIPERBAIKI** | keamanan |
| S-05 | Tinggi | Notifikasi bertarget pengguna terlihat dan dapat ditutup semua peran | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| S-06 | Tinggi | Webhook Lead Ads publik tanpa tanda tangan: lead ber-consent palsu + WA teks … | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| S-07 | Tinggi | Autentikasi & sesi: tanpa batas per akun, IP dari XFF, enumerasi via waktu, s… | SEBAGIAN | **SEBAGIAN** | keamanan, keamanan2 — MFA owner tersedia (bawaan OFF, KP-21); CSP ketat butuh daftar domain pihak ketiga; token sesi di localStorage |
| S-08 | Sedang | Operator Mongo lewat `dict` body dan regex tanpa escape → HTTP 500, potensi R… | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| S-09 | Sedang | Rahasia & data at-rest: token WA Meta plaintext di `settings`; kunci vault ti… | BELUM | **DIPERBAIKI¹** | keamanan, keamanan2 — backup terenkripsi off-site = konfigurasi pemilik |
| S-10 | Tinggi | Pemetaan akun→sopir jatuh ke telepon lalu **nama**; `drivers.user_id` unik ha… | SEBAGIAN | **DIPERBAIKI** | master |
| S-11 | Tinggi | Tanpa pemisahan tugas: ops membuat pencairan atas nama sopir mana pun ke reke… | BELUM | **DIPERBAIKI¹** | keuangan — mode SoD ketat = K-02/KP-02 (default sementara) |
| S-12 | Sedang | Lookup kode+telepon membuat token untuk booking apa pun, batas hanya per IP; … | BELUM | **DIPERBAIKI** | keamanan, keamanan2 |
| S-13 | Sedang | Jejak audit tak lengkap & tak tahan ubah: buat booking ERP, PATCH payout, eks… | BELUM | **DIPERBAIKI¹** | keamanan, keamanan2 — ekspor WORM/jangkar head.hash di luar server |
| S-14 | Sedang | Siklus PII (UU PDP): consent diasumsikan, siaran tanpa saring consent, tanpa … | SEBAGIAN | **SEBAGIAN** | keamanan, keamanan2 — retensi/dasar hukum UU PDP — perlu konsultan (K-05); consent broadcast & ekspor/anonimisasi sudah |
| S-15 | Sedang | `/api/uploads` tanpa autentikasi; nama foto POD = `trip_id`+detik dapat ditebak | SEBAGIAN | **DIPERBAIKI** | keamanan |
| S-16 | Sedang | Wewenang marketing berlebih: promo hingga 100%; ganti kredensial/penyedia WA … | BELUM | **DIPERBAIKI** | keamanan |
| S-17 | Sedang | Bawaan konfigurasi: webhook WA Meta tanpa autentikasi bila `app_secret` koson… | BELUM | **DIPERBAIKI¹** | keamanan, keamanan2 — URL halaman status FE tetap ber-token (sengaja: tautan bisa dibagikan); log & Referer disaring |
| S-18 | Rendah | Batas sumber daya: tanpa batas ukuran body; unggahan dibaca penuh ke memori; … | BELUM | **DIPERBAIKI** | keamanan, keamanan2 |
| S-19 | Tinggi | Instal dengan `SEED_DEMO=true` menghapus owner asli; akun demo bersandi publik | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| S-20 | Sedang | Ekspor Excel menyimpan nama berawalan `=` sebagai rumus (CSV/formula injection) | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| H-01 | Tinggi | DP grup = 30% × total dibagi proporsional → unit terbayar tetap hold/hangus | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| H-02 | Tinggi | Rencana alokasi tak disimpan sebelum diterapkan → ulang setelah crash salah c… | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| H-03 | Sedang | Gerbang DP per unit memecah grup; penyapu per unit | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| H-04 | Tinggi | Tidak ada tempat untuk uang yang tidak muat (lebih bayar, transfer terlambat) | BELUM | **DIPERBAIKI** | grup |
| H-05 | Tinggi | Potongan PPh 23 tidak dimodelkan | BELUM | **DIPERBAIKI** | grup |
| H-06 | Sedang | Kwitansi per baris alokasi memecah satu penerimaan; tanpa penanda meterai/pen… | BELUM | **DIPERBAIKI** | grup |
| H-07 | Tinggi | Invoice grup bertabrakan dengan 6 pembaca invoice per `booking_id` | BELUM | **DIPERBAIKI** | grup |
| H-08 | Tinggi | Operasi grup tanpa atomisitas: pembuatan setengah jadi; event hilang bila cra… | SEBAGIAN | **DIPERBAIKI** | grup |
| H-09 | Tinggi | "Terbayar grup" harus baris `payments` per anak | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| H-10 | Tinggi | Batal sebagian / realokasi uang antar-unit tak punya model | BELUM | **DIPERBAIKI** | grup |
| H-11 | Tinggi | Halaman publik, bukti dan token grup | BELUM | **DIPERBAIKI** | grup |
| H-12 | Sedang | WA berlipat per unit | SEBAGIAN | **DIPERBAIKI** | grup |
| H-13 | Sedang | Angka induk yang disimpan akan basi | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| H-14 | Sedang | Jadwal ulang grup, harga paket berbobot | BELUM | **DIPERBAIKI** | grup |
| H-15 | Sedang | Rombongan lama E20 tidak homogen | SEBAGIAN | **DIPERBAIKI** | grup |
| H-16 | Rendah | Validasi grup lemah | SEBAGIAN | **DIPERBAIKI** | grup |
| H-17 | Rendah | Kode GRP lewat counter + unik | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| H-18 | Rendah | Sisa pembayaran proporsional tidak melunasi unit yang berangkat duluan | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| H-19 | Rendah | Transaksi tak menghapus kebutuhan kunci | DIPERBAIKI | **DIPERBAIKI** | e9ebc1f |
| H-20 | Sedang | Spesifikasi wajib: model, kontrak API, invarian, validator, tes alur uang | SEBAGIAN | **DIPERBAIKI** | grup, grup2 |

## Adendum status — perbaikan sesudah e9ebc1f (orkestrator, 2026-12-16)

Laporan ini mengukur status pada e9ebc1f. Sesudahnya masuk 3 commit perbaikan (branch
`claude/nice-faraday-e2ohg0`), masing-masing dengan tes regresi di `backend/tests/test_audit_fixes_r6b.py`:

| ID | Status di e9ebc1f | Status sekarang | Commit | Bukti / sisa |
|---|---|---|---|---|
| S-04 (Kritis) | SEBAGIAN | **SEBAGIAN — bagian Kritis tertutup** | 81a8a90 | Bukti transfer & bukti pencairan hanya tersaji lewat URL bertanda tangan HMAC (6 jam) yang dibuat untuk pihak berhak (`backend/services/media_lib.py` `signed_url`/`verify_signed`; `backend/routers/public.py` `public_media`); URL mentah → 404 (`test_private_media_requires_signed_url`). **Sisa:** gambar dokumen (logo/TTD/cap, source `documents`) tetap publik karena logo dipakai header situs — memisahkan TTD/cap dari logo butuh penandaan peran aset (P1). |
| L-14 (Tinggi) | BELUM | **DIPERBAIKI** | 0e16c4b | Batal berbayar yang terputus dilanjutkan saat Batalkan diklik lagi (`_finish_cancellation`, penanda `cancel_posted_at` & `refund_posted`; `test_interrupted_cancellation_and_checkout_resume_on_retry`). |
| L-15 (Tinggi) | BELUM | **DIPERBAIKI** | 0e16c4b | Trip `completed` dengan booking masih `ongoing`/fee belum terkredit diperbaiki saat penyelesaian dipanggil ulang (`services/trips.py` `_repair_completed`, `_credit_driver_fee`). Sisa kecil: crash di antara insert fee & `accrue_fee` (R4-16). |
| L-73 (Tinggi) | BELUM | **SEBAGIAN** | c1f53ad | `deploy/update.sh` kini berhenti bila backup gagal (paksa: `ALLOW_NO_BACKUP=1`); `backup.sh` menolak arsip kosong & tidak menyenyapkan gagal unggahan. **Sisa P0-1:** backup offsite terenkripsi, `--oplog`, uji pulih berkala. |

Dengan ini Kritis tersisa: **0 penuh terbuka**; S-04 tinggal bagian aset dokumen (TTD/cap) yang diturunkan
risikonya oleh id acak 64-bit dan kini tidak lagi bisa diganti/dihapus dari Media Library (E-04).

## 1. Ringkasan eksekutif

**Yang ditambahkan putaran 2.** Putaran 1 menemukan 71 temuan pada sistem dan 14 risiko desain fitur rombongan.
Putaran 2 memeriksa dari lima sudut baru dan mengujinya dengan aplikasi yang benar-benar dijalankan:
(R1) mengapa masalah terjadi dan seberapa jauh dari standar; (R2) apakah data yang saling terkait tetap konsisten
sepanjang umur pesanan; (R3) siapa bisa melihat atau mengubah apa; (R4) 62 eksperimen "dunia nyata"
(klik ganda, server mati di tengah proses, penjadwal ganda, tengah malam tanggal 1); (R5) desain ideal booking
multi-unit. Tiga verifikator lalu mencoba **membantah** semua temuan berat. Tidak ada yang terbantah utuh;
ada 14 usulan penurunan severity karena bersyarat, 13 diikuti (E-22 tidak, lihat §10.2).

**Angka gabungan (setelah verifikasi dan deduplikasi): 122 temuan.**

| Register | Kritis | Tinggi | Sedang | Rendah | Total | DIPERBAIKI | SEBAGIAN | BELUM |
|---|---|---|---|---|---|---|---|---|
| L (sistem) | 1 | 23 | 41 | 17 | 82 | 19 | 20 | 43 |
| S (keamanan) | 4 | 6 | 9 | 1 | 20 | 8 | 5 | 7 |
| H (fitur multi-unit) | 0 | 9 | 7 | 4 | 20 | 8 | 5 | 7 |
| **Total** | **5** | **38** | **57** | **22** | **122** | **35** | **30** | **57** |

**Kabar baik.** Dari lima temuan Kritis, empat sudah ditutup penuh di kode `e9ebc1f` dan satu sebagian (S-04):
siapa pun bisa membuka ringkasan pesanan dengan menebak kode booking (S-01); sopir/marketing
melihat trip, pelanggan, pendapatan, GPS semua armada (S-02); dasbor bocor (S-03); uang DP menggantung saat booking
dibatalkan otomatis atau oleh pelanggan (L-01). Booking multi-unit "satu transaksi" sudah dibangun sesuai desain R5
untuk bagian inti (DP grup = jumlah DP per unit, rencana pembayaran disimpan dulu, semua unit dikonfirmasi bersama).

**Paling mendesak SEKARANG (setelah perbaikan):**
1. **Belum ada salinan data di luar server.** Backup harian disimpan di disk VPS yang sama, 14 hari, tanpa uji
   pulih; skrip update tetap jalan walau backup gagal (L-73, Tinggi, BELUM). Rusak disk = seluruh catatan
   keuangan dan bukti transfer hilang. Ini syarat sebelum perubahan besar lain.
2. **Pasang perbaikan dengan aman lalu periksa apakah pagar database benar-benar terbentuk.** Kode baru membuat
   indeks unik nomor dokumen saat start. Bila data produksi sudah berisi nomor kembar, indeks **gagal dibuat dan
   aplikasi tetap jalan** (hanya baris ERROR di log). Kueri dampak produksi sudah siap tetapi **belum dijalankan**
   dan menunggu izin Anda.
3. **Bersihkan data lama** dari bug yang sudah ditutup kodenya (booking batal yang masih memegang uang, invoice
   DP yang hidup lagi, biaya mitra dan payroll ganda). Perbaikan kode tidak memperbaiki data yang sudah rusak.
4. **Sisa akses tanpa login** ke foto bukti transfer, bukti pencairan (rekening sopir) dan gambar TTD/cap lewat
   `/api/public/media/{id}` bila id-nya diketahui (S-04, SEBAGIAN; id acak 64-bit).
5. **Server mati di tengah pembatalan atau checkout** masih meninggalkan data setengah jadi: invoice denda tidak
   pernah dibuat, atau upah sopir hilang permanen (L-14, L-15, Tinggi, BELUM). Pemicunya termasuk restart saat update.

**Vonis terhadap standar.** Kematangan rata-rata naik dari **≈1,1 ke ≈1,5** (skala 0–4; target 12 bulan **3**).
Yang membaik: keunikan, konkurensi, waktu bisnis WIB, isolasi peran. Yang belum bergerak sama sekali: **transaksi
database (Mongo masih standalone)**, **buku besar dan tutup buku**, **backup/pemulihan**, **validasi skema di
database (0 dari 78 koleksi)**, **CI**. Tanpa replica set, sistem tetap mengandalkan "kunci + kompensasi" di kode
aplikasi, dan setiap alur multi-langkah yang belum dibuat bisa-dilanjutkan tetap rapuh saat crash (§3).

**Daftar jujur.**
- *Terbantah (sub-klaim):* "hook konversi iklan mati karena E-19"; "jejak penghapusan hanya snapshot terpotong"
  (E-13, `audit_logs` menyimpan `before` utuh); "konversi ganda butuh armada berbeda" (dikoreksi: tanggal berbeda
  juga); "jalur HTTP invoice DP aman dari nomor kembar" (R4 X09, dibantah verifikator: kembar terjadi); dugaan R4
  "penyapu membatalkan booking yang DP-nya masuk bersamaan" (kontrol bekerja); putaran 1 "klik ganda pembayaran
  tidak pernah tercatat dua kali" (hanya benar bila kunci sama); "pemalsuan IP lewat Caddy" pada mode `own`;
  paparan `/docs` di produksi.
- *Dipersempit:* R2-01 (hanya invoice yang sudah terkirim), R2-03 (hanya mode `ops_approval`), R3-04 (relay WA
  hanya bila rule auto-ack aktif), R3-06 (ganti berkas menghapus TTD, tidak bisa memalsukannya), R4-01/R4-06/
  R4-07/R4-10 (jendela 2–20 ms, melebar saat login berjalan karena bcrypt sinkron), R5-02 (angka 89,4% artefak
  distribusi), R5-04 (jalan pintas ada tetapi menggelembungkan kas).
- *Masih dugaan:* trip ganda per booking (L-43), pengambilalihan kunci > 20 detik (L-46), balapan checkout vs batal
  (L-45), kehilangan tulisan saat crash keras (L-74), pemeriksaan `paid` di luar CAS saat jadwal ulang (L-28), mode
  proxy `behind` (S-07), frekuensi semua balapan di produksi, dan **semua butir hukum/pajak (perlu dikonfirmasi ke
  konsultan)**.

**Yang diminta dari Anda (§9):** izin menjalankan kueri dampak produksi; KP-14 (backup offsite, RPO/RTO);
KP-13 (replica set 1 node, jendela pemeliharaan ±15 menit); KP-02 (pemisahan tugas keuangan); konsultasi
akuntan/pajak untuk KP-03/KP-04. Lima belas default sudah diambil (atau berlaku efektif) di implementasi dan perlu Anda setujui atau koreksi.

---

## 2. Peta sebab-akibat (proses → desain → teknis → temuan)

Hierarki ini menyatukan AM-1..AM-10 (putaran 1), AM-11..AM-16 (R1), akar R2 (AR2-a..e), akar keamanan R3,
klaster R4 (A–G) dan akar rombongan lama R5 (AR-1..AR-5) tanpa duplikat.

```mermaid
flowchart TD
  subgraph PR["Proses dan organisasi"]
    P1["P1 Sesi agen bergantian, memori proyek hilang,<br/>keputusan non-fungsional tak dibawa ke pemilik"]
    P2["P2 Verifikasi di seed bersih dan happy path,<br/>tanpa CI, tanpa rekonsiliasi produksi"]
    P3["P3 Perbaikan per gejala, bukan per kelas"]
    P4["P4 Keyakinan 1 worker berarti serial"]
  end
  subgraph DE["Desain"]
    D1["D1 Tanpa agregat dan penulis tunggal per transisi"]
    D2["D2 Keuangan tanpa buku besar, periode, reversal"]
    D3["D3 Izin halaman dipakai sebagai izin data;<br/>penyimpanan serba guna; token opsional"]
    D4["D4 Salinan dan turunan tanpa kebijakan;<br/>satu field banyak arti"]
    D5["D5 Tanggal bisnis dan tipe domain tak dimodelkan"]
    D6["D6 Efek samping fail-open tanpa outbox"]
    D7["D7 Bawaan deploy, rahasia, pemulihan tidak aman"]
  end
  subgraph TE["Teknis"]
    T1["T1 Database tanpa constraint"]
    T2["T2 Cek-lalu-tulis tanpa CAS"]
    T3["T3 Standalone: tanpa transaksi dan kompensasi"]
    T4["T4 Validasi tepi lemah"]
  end
  subgraph TM["Kelompok temuan"]
    F1["Uang menggantung, ganda, salah catat<br/>L-01..L-28"]
    F2["Nomor dan dokumen legal<br/>L-29..L-33"]
    F3["Operasional armada dan sopir<br/>L-34..L-46"]
    F4["Hari, bulan, tahun salah<br/>L-47..L-50"]
    F5["Otomasi dan WA hilang atau ganda<br/>L-51..L-58"]
    F6["Master data dan turunan basi<br/>L-59..L-71"]
    F7["Crash, pemulihan, proses<br/>L-72..L-82"]
    F8["Akses dan PII<br/>S-01..S-20"]
    F9["Fitur multi-unit<br/>H-01..H-20"]
  end
  P1 --> D1
  P1 --> D2
  P1 --> D7
  P3 --> D1
  P4 --> T2
  P2 --> F7
  P2 --> T1
  D1 --> T2
  D1 --> T3
  D1 --> F1
  D1 --> F9
  D2 --> F1
  D2 --> F2
  D3 --> F8
  D4 --> F6
  D5 --> T4
  D6 --> F5
  D7 --> F7
  D7 --> F8
  T1 --> F2
  T1 --> F5
  T2 --> F1
  T2 --> F3
  T3 --> F7
  T3 --> F9
  T4 --> F4
  T4 --> F6
```

| Node | Akar gabungan | ID asal | Bukti utama | Kondisi di e9ebc1f |
|---|---|---|---|---|
| P1 | Proyek dikerjakan sesi agen AI bergantian; register bug, handoff dan ADR integritas tidak ada; keputusan transaksi, basis laba-rugi, retensi tak pernah dibawa ke pemilik | AM-16, R5 AR-4 | `docs/15_POSTMORTEM_AND_MITIGATION.md:35`; `memory/INVARIANTS.md:3-6`; 0 dari 9 ADR tentang integritas (R1 Q23) @ 9e4bb3d | Laporan ini dan register KP menjadi pengganti; tetap tanpa register temuan hidup di repo |
| P2 | Gate di atas seed yang dipoles, uji konkurensi 1 kelas, tanpa CI dan tanpa pemeriksaan data produksi | AM-10, AM-13, R4-G, R5 AR-3, AR2-e | `scripts/seed_reset.sh:20,29`; `scripts/verify_concurrency.py:144-147`; R4 §8: 11 dari 18 kelas kerusakan tak tertangkap | 4 berkas tes regresi baru (r6, r6b, grp, kal) termasuk uji paralel; `scripts/verify_data_integrity.py` identik; tanpa CI (TK) |
| P3 | Pola benar dipasang lokal, tidak diseragamkan | AM-12 | `post_cancellation` 1 dari 4 jalur; perbaikan 72dbe07/cdca053 memasukkan E-08/E-20 (R1 §3.2) | Perbaikan putaran ini lebih per kelas (satu `apply_cancel_effects` untuk 4 jalur) — DIPERBAIKI untuk kelas batal |
| P4 | "Backend 1 worker = request terserialisasi" | AM-11 | `scripts/verify_concurrency.py:7`; `scripts/forensic_repro.py:149`; dibantah B7, R4, V07 | Dibantah empiris; komentar di skrip lama tetap |
| D1 | Tidak ada agregat atau penulis tunggal per transisi; relasi dicek keberadaannya, bukan keadaannya | AM-14, AM-2 (koreksi R1), AR2-a, AR2-d, R5 AR-1/AR-2, R4-A/F | 372 situs tulis di 92 berkas, 58% di router (R1 Q1) | Layanan tunggal baru: `apply_cancel_effects`, `payments_core.record_payment`, `services/booking_groups.py`; sebagian besar penulis lain tetap di router |
| D2 | Keuangan tanpa buku besar, periode, reversal | AM-6 | tak ada koleksi jurnal/periode (R1 G-09/G-10) | BELUM (L-22) |
| D3 | Izin section = izin data; Media Library menampung bukti keuangan; token publik opsional; endpoint mock publik | AM-4, akar R3-01/02/04/06/12 | R3 §1: 0 dari 1.060 GET lolos deklarasi, tetapi deklarasinya terlalu longgar | Scope sopir dan token wajib ditambahkan; `/api/public/media` dan `/api/uploads` masih terbuka (S-04, S-15) |
| D4 | Salinan/turunan tanpa kebijakan; `payment_status`, `vehicles.status`, `invoices.status=sent` bermakna ganda | AM-8, AR2-b, AR2-c | R2-08, R2-11, R2-16 | `trips.revenue` disinkronkan; grup tidak menyimpan angka (INV-G5); sisanya BELUM |
| D5 | Hari/bulan/tahun dari potongan string UTC; uang `float` dan tanggal `str` di API | AM-5, AM-7 (tipe), R1-10 | 50 potongan string vs 19 rujukan helper @ 9e4bb3d (R1 Q17) | 51 potongan vs **54** rujukan helper tanggal bisnis @ e9ebc1f (TK, grep); tipe tetap `str`/`float` |
| D6 | Efek samping "tidak boleh menggagalkan bisnis" tanpa antrean ulang | AM-15 | `backend/services/events.py:84-113` @ 9e4bb3d | Outbox konversi kini punya klaim; outbox umum BELUM (L-57) |
| D7 | Bawaan deploy, rahasia dan pemulihan | AM-9, R3-08, R3-13 | `deploy/backup.sh` lokal 14 hari; Mongo tanpa autentikasi; token WA plaintext | Secret lead-ads diprovisi; backup, Mongo auth, kunci vault BELUM (TK `deploy/*`) |
| T1 | Keunikan dan rujukan dijaga kode, bukan DB; 0 validator | AM-1, R4-C | 0/6 nomor dokumen unik @ 9e4bb3d | Deklarasi indeks unik 31 → 46; nomor dokumen 5/6 unik (`subcharters.code` belum); validator tetap 0 (TK) |
| T2 | Cek-lalu-tulis tanpa CAS | AM-2, R4-B | 31,5% transisi status ber-CAS (R1 Q6) | CAS ditambahkan di sub-charter, perawatan, approve, batal, kampanye, outbox; tetap tanpa field `version` |
| T3 | Mongo standalone, tanpa transaksi; alur multi-langkah tanpa kompensasi | AM-3, R4-D, R5 AR-5 | `deploy/docker-compose.yml:3-5` | 0 transaksi @ e9ebc1f (TK); saga + penyapu hanya untuk grup |
| T4 | Format/enum lemah di tepi | AM-7, R4-E | 37/37 uang `float`, ≈55/55 tanggal `str` (R1 Q15–Q16) | Validasi titik (DMY ditolak, odometer, periode); tipe dasar tetap |

---

## 3. Penilaian terhadap standar

### 3.1 Matriks kesenjangan (ringkas; rinci R1 §7 dan R3 §3)

| # | Standar (sumber; hukum = perlu dikonfirmasi ke konsultan) | Gap @ 9e4bb3d | Kondisi @ e9ebc1f | Temuan |
|---|---|---|---|---|
| G-01 | MongoDB `$jsonSchema` validator | 0/78 koleksi | tetap 0 (TK grep `collMod`/`$jsonSchema`) | L-70, L-64, H-20 |
| G-02 | Indeks unik/partial untuk kunci bisnis | 0/6 nomor legal unik; sparse mengindeks null | 5/6 unik + `quotation_id`, COGS mitra, `settle_of`, bukti pending, grup; tanpa health check indeks | L-29, L-43, L-54 |
| G-03/04/05 | Transaksi, write concern, retryable writes (butuh replica set) | standalone | tetap standalone (TK `docker-compose.yml:5`) | L-14, L-15, L-72, L-74, H-08 |
| G-06 | Idempotency-Key (draf IETF, Stripe) | 1/11 jalur uang; kunci global | header diterima, konflik 409; kunci tetap opsional, tanpa sidik/TTL | L-11 |
| G-07 | Transactional outbox | hanya konversi iklan | konversi dengan klaim; lainnya fail-open | L-57, H-08 |
| G-08 | Optimistic concurrency/fencing | 31,5% CAS; 0 versi; kunci tanpa pemilik | CAS di jalur yang diuji; pelepasan kunci berpemilik; takeover 20 dtk tetap | L-46, L-39 |
| G-09/10/11 | Buku besar, reversal, lock date; PSAK 115 (d/h 72)/SAK EP | P&L = kas masuk; koreksi = hapus | invoice diarsipkan; biaya/perawatan tetap dihapus; tanpa jurnal/periode | L-22, L-30, L-18–L-20 |
| G-12 | Retensi 10 tahun (UU KUP Ps 28(11)) | hapus permanen; backup 14 hari | sebagian (invoice) | L-30, L-73 |
| G-13 | Bea Meterai UU 10/2020 Ps 3(2)g, 5, 9(1) | sakelar statis | tetap | L-23, H-06 |
| G-14 | UU PDP Ps 16(2), 20–22, 29, 43–46 | consent diasumsikan, tanpa retensi/alat hak subjek | tautan lacak dicabut saat batal; lainnya tetap | S-14, S-06 |
| G-15 | RFC 3339 + tanggal bisnis | potongan string UTC | helper WIB di laporan, payroll, penomoran, dispatch; waktu naif tetap UTC | L-47–L-50 |
| G-16 | Uang bukan `double` | 37/37 `float` | tetap | L-70 |
| G-17 | Mutu data diukur (ISO 8000-8, ISO/IEC 25012, DAMA) | hanya seed | kueri produksi siap, belum dijalankan; tanpa job harian | L-80, L-75 |
| G-18 | Backup point-in-time + uji pulih | lokal, tanpa oplog | identik (TK `deploy/backup.sh`) | L-73 |
| G-19 | Manajemen perubahan & migrasi | tanpa CI; migrasi heuristik | commit kecil per masalah + tes; migrasi startup heuristik bertambah; tanpa CI | L-78, L-79 |
| OWASP API1/3/5 2023, ASVS 5.0 V8 | Otorisasi objek/properti/fungsi | section terlalu longgar | sopir discope; aset privat masih via id | S-02, S-04, S-16 |
| OWASP API2, ASVS V6/V7 | Autentikasi & sesi | per IP+email; sesi tak dicabut | per akun (perlambatan), sesi dicabut, sandi ≥ 8; token plaintext, XFF, CSP, MFA belum | S-07 |
| OWASP API6/API8 | Alur sensitif & konfigurasi | lead-ads mock publik; CORS `*`; tanpa CSP | lead-ads wajib secret; sisanya tetap | S-06, S-17 |

### 3.2 Kematangan (0–4; skala R1 §8)

| Area | 9e4bb3d | e9ebc1f | Target 12 bln | Alasan perubahan (bukti) |
|---|---|---|---|---|
| Skema | 1 | 1 | 3 | 0 validator; dokumen model grup ditulis (`docs/03_DATA_MODEL.md:54-56` @ e9ebc1f) |
| Keunikan | 1 | **2** | 3 | indeks unik nomor dokumen, satu `try` per indeks (`backend/server.py:212-218,323-360` @ e9ebc1f); tanpa health check |
| Idempotensi | 2 | 2 | 3 | header + 409 (`backend/services/payments_core.py:58-66`); grup ber-kunci + sidik (`backend/services/booking_groups.py:146-151`) |
| Konkurensi | 1 | **2** | 3 | CAS dan kunci di jalur terbukti; tanpa `version` |
| Transaksi | 0 | **1** | 3 | saga + kompensasi + penyapu hanya untuk grup; 0 transaksi |
| Buku besar & periode | 1 | 1 | 3 | tidak berubah |
| Waktu | 1 | **2** | 3 | helper WIB 54 rujukan; waktu naif masih UTC |
| Uang | 2 | 2 | 3 | tidak berubah |
| Isolasi peran/publik | 1 | **2** | 3 | S-01..S-03, S-05 ditutup; aset privat & uploads tersisa |
| Retensi | 0 | **1** | 3 | invoice diarsipkan, bukan dihapus |
| Audit trail | 2 | 2 | 3 | audit grup ditambah; booking ERP tanpa audit |
| Backup & pemulihan | 1 | 1 | 3 | identik |
| Observabilitas | 1 | 1 | 3 | kegagalan indeks kini ERROR; tanpa alarm |
| Proses/CI | 1 | 1 | 3 | tes regresi bertambah; tanpa CI |
| **Rata-rata** | **≈1,1** | **≈1,5** | **3,0** | |

---

## 4. Relasi & siklus hidup

### 4.1 Kesimpulan

Status **booking** dan **trip** sudah terjaga (11/11 penulis status booking ber-CAS; trip maju-saja). Masalah R2
ada pada **anak-anak pesanan**: invoice, sub-charter, bukti transfer, trip berjalan, dan kolom yang menyimpan
banyak arti. Di `e9ebc1f` kelas terberat sudah ditutup: satu fungsi efek batal (`apply_cancel_effects`) kini
dipanggil keempat jalur batal; batal saat trip berjalan ditolak; approve menjaga terbayar ≤ total; unit
terjual/nonaktif ditolak; bukti pending dibatasi satu. Yang tersisa: dua buku reservasi untuk unit mitra (R2-05),
`vehicles.status` dua dimensi, `payment_status` bermakna ganda, alokasi invoice implisit, lead/penawaran tidak
mengikuti nasib booking, dan aksi hapus master yang tidak seragam.

### 4.2 Diagram ER aktual (dipakai ulang dari R2 §1.1, @ 9e4bb3d)

```mermaid
erDiagram
  CUSTOMER ||--o{ BOOKING : "customer_id; dicek saat tulis; hapus customer DIBLOK bila ada booking"
  LEAD }o--o| CUSTOMER : "converted_/linked_customer_id; hapus customer TIDAK cek -> yatim"
  LEAD ||--o{ QUOTATION : "lead_id opsional; hapus lead TIDAK cek -> yatim"
  QUOTATION |o--o| BOOKING : "quotation.booking_id + booking.quotation_id; tanpa unik"
  VEHICLE |o--o{ BOOKING : "vehicle_id null saat pending; hapus armada diblok bila ada booking"
  DRIVER |o--o{ BOOKING : "driver_id; hapus sopir diblok hanya bila booking aktif"
  BOOKING ||--o{ TRIP : "booking_id; kode anggap 0..1 aktif, DB tanpa unik"
  VEHICLE |o--o{ TRIP : "vehicle_id; bisa beda dari booking.vehicle_id"
  DRIVER |o--o{ TRIP : "driver_id; bisa beda dari booking.driver_id"
  BOOKING ||--o{ PAYMENT : "booking_id; booking.paid_amount = cache inc/recompute"
  BOOKING ||--o{ INVOICE : "booking_id; alokasi IMPLISIT rentang paid_before..+amount"
  BOOKING ||--o{ PAYMENT_PROOF : "booking_id; booking.proof_status = cermin tunggal"
  PAYMENT_PROOF |o--o| PAYMENT : "payment_id + idempotency proof:id (unik parsial)"
  BOOKING ||--o{ SUBCHARTER : "booking_id; TANPA cek status booking"
  PARTNER ||--o{ SUBCHARTER : "partner_id"
  SUBCHARTER |o--o| EXPENSE : "expense_id COGS; dihapus permanen saat batal"
  SUBCHARTER |o--o{ PARTNER_SETTLEMENT : "subcharter_id nullable; tanpa batas sisa"
  TRIP ||--o| DRIVER_FEE_ENTRY : "trip_id UNIK parsial (satu-satunya FK berindeks unik)"
  DRIVER_FEE_ENTRY ||--|| EXPENSE : "expense akrual gaji_driver"
  DRIVER ||--o{ DRIVER_WITHDRAWAL : "driver_id; melunasi fee FIFO per nominal, tanpa tautan"
  DRIVER ||--o{ DRIVER_PAYOUT : "driver_id; trip dihitung per periode, tanpa tautan"
  BOOKING |o--o{ EXPENSE : "booking_id opsional"
  TRIP |o--o{ EXPENSE : "trip_id opsional; tidak dicek sejalan booking_id"
  VEHICLE ||--o{ MAINTENANCE : "vehicle_id; hapus armada TIDAK cek perawatan"
  WORKSHOP |o--o{ MAINTENANCE : "workshop_id + salinan nama; hapus bengkel tanpa cek"
  TRIP ||--o{ TRIP_SHARE : "trip_id; token hidup lepas dari status trip"
  TRIP ||--o{ LOCATION : "trip_id"
  CUSTOMER |o--o{ CONVERSATION : "customer_id/lead_id; tanpa cek saat hapus"
  CONVERSATION ||--o{ MESSAGE : "conversation_id (INV-23)"
  EVENT ||--o{ AUTOMATION_RUN : "event_id; dedupe rule:event"
  BOOKING ||--o{ EVENT : "ref_type/ref_id polimorfik"
```

**Perubahan relasi di e9ebc1f** (TK kecuali disebut):

| Relasi (diagram di atas) | Yang berubah | Bukti @ e9ebc1f |
|---|---|---|
| QUOTATION–BOOKING "tanpa unik" | indeks unik parsial `bookings.quotation_id` + kunci per penawaran | `backend/server.py:338-340`; `backend/routers/quotations.py` (ST, verifikator v2) |
| BOOKING–SUBCHARTER "tanpa cek status" | sub-charter ke booking batal ditolak; batal booking membatalkan `requested`, membuat tugas untuk `confirmed/settled` | `backend/services/booking_cancel.py:35-45`; `r6b:test_subcharter_rejected_for_cancelled_booking` |
| SUBCHARTER–EXPENSE / PARTNER_SETTLEMENT | satu COGS per sub-charter (unik); pelunasan-akhir unik `settle_of`, hanya sisa; pelunasan parsial lewat halaman mitra tetap tanpa batas | `backend/server.py:341-356`; `backend/routers/subcharters.py:227-241`; `backend/routers/partners.py` identik |
| BOOKING–PAYMENT_PROOF "cermin tunggal" | satu bukti `pending` per booking (unik parsial); cermin tetap `pending` selama ada bukti menunggu; bukti `rejected` tak bisa disahkan | `backend/server.py:357-360`; `backend/routers/booking_admin.py:70-74,96-97` |
| BOOKING–PAYMENT "inc/recompute" | recompute dihapus dari jalur trip/selesai/batal (tinggal alat manual) | `backend/services/finance.py:42,63` (grep: tanpa pemanggil lain) |
| TRIP–TRIP_SHARE "token hidup lepas" | tautan lacak dicabut saat booking batal | `backend/services/booking_cancel.py:51` |
| BOOKING–TRIP "DB tanpa unik" | tidak berubah | — |
| **Baru:** CUSTOMER → BOOKING_GROUP → BOOKING (2–30), BOOKING_GROUP → GROUP_PAYMENT → PAYMENT (baris per unit) | induk tipis tanpa angka; `(group_id, group_index)` unik; kode GRP unik | `backend/services/booking_groups.py:599-611` |

### 4.3 Mesin status booking aktual (dipakai ulang dari R2 §2.1, @ 9e4bb3d)

```mermaid
stateDiagram-v2
  [*] --> pending: web request-only / ops_approval
  [*] --> hold: ERP require_dp / web hold_dp / grup
  [*] --> confirmed: ERP / grup / konversi penawaran
  pending --> confirmed: approve (armada+harga) / confirm (TANPA armada)
  pending --> hold: approve-hold
  pending --> cancelled: tolak / batal pelanggan / batal admin
  hold --> confirmed: bayar >= DP / confirm manual
  hold --> cancelled: penyapu (tanpa pembukuan) / batal pelanggan / tolak / batal admin
  confirmed --> ongoing: trip mulai
  confirmed --> completed: trip selesai / tutup ops
  confirmed --> cancelled: batal admin (pembukuan lengkap)
  ongoing --> completed: trip selesai / tutup ops
  ongoing --> cancelled: batal admin (trip on_trip ikut batal)
  completed --> [*]
  cancelled --> [*]
  note right of pending : draft ada di registri FE/dokumen, tak pernah ditulis
```

**Perubahan transisi di e9ebc1f:** `confirm` tanpa armada ditolak (L-40); `hold → cancelled` oleh penyapu dan
pelanggan hanya bila `paid_amount = 0`, selain itu tugas ops (`backend/services/notifications.py:304-325`,
`backend/services/booking_public.py:463,479-487`); `ongoing → cancelled` dan batal saat trip `to_pickup/on_trip`
ditolak (`backend/routers/bookings.py:445-447`); batal admin dan tolak memakai CAS `paid_amount`
(`backend/routers/bookings.py:489-491`; `backend/routers/booking_lifecycle.py:142`); semua jalur batal memanggil
`apply_cancel_effects`; DP 0% tidak lagi membuat hold (`backend/routers/bookings.py:220-221`); anak grup
`hold → confirmed` hanya lewat gerbang DP grup (`backend/services/booking_groups.py:470-494`). Mesin status ideal
(R2 §4.5: `awaiting_deposit`, `cancel_review`, `terminated_early`, posisi keuangan turunan) **belum** dibangun.

### 4.4 Invarian lintas entitas (R2 §5, diperbarui)

Lapisan: **DB** = indeks/validator · **AGG** = layanan penulis tunggal + CAS · **REK** = rekonsiliasi berkala.

| ID | Invarian | @ 9e4bb3d | @ e9ebc1f | Seharusnya | Temuan |
|---|---|---|---|---|---|
| I-01 | Satu sumber daya ≤ 1 reservasi aktif per rentang | AGG armada; sub-charter buku terpisah | sama (unit mitra tetap dua buku) | AGG reservasi tunggal + REK | L-12 |
| I-02 | Sopir ≤ 1 penugasan aktif per rentang | cek tanpa kunci | `driver_lock` di buat, PATCH, dispatch, grup; belum di approve/jadwal ulang/konversi | kunci urut armada→sopir di semua jalur | L-39 |
| I-03 | `paid = Σ entri` dan `paid ≤ total` | `$inc` + recompute bertabrakan; approve tanpa guard | recompute dihapus; approve CAS `paid_amount`; jadwal ulang membaca `paid` di luar CAS (DG) | turunan dari buku besar + REK harian | L-08, L-09, L-28 |
| I-04 | Booking batal ⇒ uang punya nasib (denda/refund) | hanya jalur admin | 4 jalur: tolak/hold dibiarkan bila ada uang; CAS `paid_amount` | sama + REK "batal dengan uang" | L-01, L-02 |
| I-05 | Invoice ikut siklus booking | void hanya admin | void di 4 jalur; `void→draft` tanpa cek tumpang-tindih | + unik parsial invoice terbuka | L-03, L-31 |
| I-06 | Satu fee per trip selesai | DB ✓ | DB ✓; fee bisa **hilang** saat crash | + langkah idempoten/backfill | L-15 |
| I-07 | Trip selesai ⇔ booking selesai | AGG; dilanggar batal `ongoing` | batal `ongoing` ditolak; crash checkout masih memutus | + REK | L-15, L-38 |
| I-08 | ≤ 1 trip aktif per booking | ✗ | ✗ | DB unik parsial | L-43 |
| I-09 | Booking ≥ confirmed ⇒ armada aktif & total > 0 | ✗ | AGG ✓ (`assert_vehicle_bookable`, `/confirm`) | + REK | L-40, L-41 |
| I-10 | Nomor dokumen unik | ✗ | DB ✓ 5/6 (`subcharters.code` belum) | DB 6/6 + health | L-29 |
| I-11 | Penawaran ↔ booking 1:1 | ✗ | DB ✓ + kunci; `converted` tak ikut batal | + REK | L-37, L-67 |
| I-12 | Bukti ↔ tepat 1 penerimaan; ≤ 1 pending | sebagian | DB ✓ pending unik; identitas transfer belum | + referensi bank | L-10 |
| I-13 | Ketersediaan armada konsisten | ✗ | ✗ | turunan | L-41 |
| I-14 | Sub-charter aktif ⇒ booking aktif; Σ pelunasan ≤ biaya | ✗ | booking aktif ✓, satu COGS ✓; Σ pelunasan ✗ | + batas sisa AP | L-12 |
| I-15 | Kuota promo = pemakaian | AGG sebagian | sama | REK | — |
| I-16 | Lead `won` ⇔ booking non-batal | ✗ | ✗ | turunan | L-67 |
| I-17 | Pencairan ≤ saldo; pembayar ≠ pengaju | saldo ✓; SoD ✗ | sama | + KP-02 | S-11 |
| I-18 | Payout tak tumpang-tindih | ✗ | kunci per sopir ✓; tanpa unik | + unik (sopir, periode) | L-16 |
| I-19 | Perawatan selesai/batal terminal | ✗ | AGG ✓ CAS | — | L-35 |
| I-20 | Status invoice monoton; tidak dihapus | ✗ | `paid` tak turun ✓; arsip ✓; alokasi implisit | alokasi eksplisit | L-07, L-30, L-32 |

**Invarian grup (R5 INV-G1..G16) di e9ebc1f:** ditegakkan di layanan — G1 (2–30 unit, saga), G2 (DB unik),
G3 (rencana + kunci `gp:{id}:{baris}`), G5 (tanpa angka tersimpan), G6 (satu batas hold), G7 (gerbang grup),
G11 (`POST /payments` 409 untuk anak grup, `backend/routers/payments.py:33-39`), G13 (sopir antar-unit + kunci).
Sebagian: G9 (lewat perbaikan L-01), G10 (kunci `group:{id}` tanpa lease di dokumen). **Belum:** G4 (realokasi),
G8 (invoice grup), G12 (kas grup/titipan), G14 (token publik grup), G15 (waktu wajib ber-offset), G16 (harga
paket). **Tidak ada** pemeriksa INV-G di `scripts/verify_data_integrity.py` (identik dengan 9e4bb3d, TK).

---

## 5. Keamanan (register S, dideduplikasi)

| ID | Temuan | Sev | Standar | Asal | Ver | Status di e9ebc1f |
|---|---|---|---|---|---|---|
| S-01 | Unggah bukti/status publik menerima token kosong untuk booking ERP: PII + nominal bocor, bukti palsu masuk antrean, kode berurutan bisa dienumerasi | Kritis | OWASP API1/API2; UU PDP Ps 35, 39 | R3-01 | TK, DE | **DIPERBAIKI**: token wajib + `hmac.compare_digest` (`backend/routers/booking_public.py:243-252`, dipakai status/proof/cancel); `r6b:test_public_booking_routes_reject_empty_token`. Sisa → S-12 |
| S-02 | Marketing dan sopir membaca trip (pelanggan, rute, pendapatan), GPS semua armada, biaya bengkel; sopir menulis master titik jemput | Kritis | OWASP API1/API3/API5 | E-01, A1-01, B-24, R3-02 | TK, DE | **DIPERBAIKI**: `require_section("gps")` + scope sopir (`backend/routers/trips.py:23`; `backend/routers/locations.py:50`); `backend/routers/vehicles.py:118-125` (trip sendiri tanpa revenue); `backend/routers/gps.py:62-80`; biaya disaring untuk sopir; `r6:test_trips_and_gps_require_gps_section`, `r6b:test_driver_cannot_read_other_vehicles_revenue_gps_or_costs`. Catatan: scope sopir bergantung pada pemetaan akun (S-10); `/gps/summary` hanya hitungan |
| S-03 | Dasbor mengirim booking terbaru (pelanggan, total) ke sopir & marketing; KPI FE marketing | Kritis | OWASP API1 | E-03, A2-01, A1-08, A1-35, E-63 | TK, DE | **DIPERBAIKI**: `backend/routers/dashboard.py:76-81,101-103`; `r6:test_dashboard_recent_bookings_scoped_by_role` |
| S-04 | Aset privat (bukti transfer pelanggan, bukti pencairan berisi rekening sopir, gambar TTD/cap/logo) di Media Library: marketing melihat, mengganti (PDF kehilangan TTD), menghapus; disajikan `/api/public/media` tanpa login; klik ganda pencairan meninggalkan aset yatim | Kritis | OWASP API1/API5; ASVS V5 | E-02, E-04, A1-02, R3-06, R4-32 | TK, DE | **SEBAGIAN**: disembunyikan dari pustaka dan `replace` (`backend/services/media_lib.py:53-54,273,283`; `r6:test_payment_proofs_hidden_from_media_library`). **Sisa:** `GET /api/public/media/{id}` tetap menyajikan sumber privat tanpa login, hanya header cache diubah (`backend/routers/public.py:656-669`); aset bukti pencairan ganda per klik (`backend/routers/driver_fees.py` identik). Sisa risiko ≈ Sedang (id acak 64-bit) |
| S-05 | Notifikasi bertarget pengguna terlihat dan dapat ditutup semua peran | Tinggi | OWASP API1 | R3-03 | DE | **DIPERBAIKI**: `backend/services/notifications.py:31-35`; `r6b:test_user_targeted_notification_hidden_from_other_roles` |
| S-06 | Webhook Lead Ads publik tanpa tanda tangan: lead ber-consent palsu + WA teks penyerang | Tinggi | OWASP API6; UU PDP Ps 20–22 | R3-04 | DE | **DIPERBAIKI**: shared secret fail-closed (`backend/routers/public.py:379-386` @ 4a23ca7, identik), diprovisi `deploy/docker-compose.yml`, `deploy/install_vps.sh`, `deploy/update.sh`; `r6b:test_lead_ads_webhook_requires_secret`. Catatan: secret bersama, bukan HMAC per penyedia |
| S-07 | Autentikasi & sesi: tanpa batas per akun, IP dari XFF, enumerasi via waktu, sesi tak dicabut saat reset, sandi 1 huruf, token sesi plaintext, token di `localStorage` tanpa CSP, tanpa MFA; bcrypt sinkron menahan event loop ±240 ms | Tinggi | OWASP API2; ASVS V6/V7 | R3-05, TS-1, TS-2 | TK, DE | **SEBAGIAN**: per akun kini **perlambatan** (bukan kunci) agar akun owner tak bisa dikunci orang lain (`backend/routers/auth.py:49-54`, ea0a76a); hash dummy (`:29,57`); sesi dicabut (`backend/routers/users.py:113`); sandi minimal 8; `r6b:test_password_reset_policy_and_session_revocation`. **Belum:** token sesi plaintext (`backend/routers/auth.py:80-90`), `client_ip` dari XFF (`backend/services/ratelimit.py:65-70`), spray lintas email, CSP/HSTS, MFA, bcrypt di thread pool. Mode `PROXY_MODE=behind`: tidak bisa diverifikasi |
| S-08 | Operator Mongo lewat `dict` body dan regex tanpa escape → HTTP 500, potensi ReDoS, kriteria segmen melebar | Sedang | OWASP WSTG-INPV-05.6 | R3-07 | TK | **DIPERBAIKI**: `re.escape` (`backend/routers/leads.py:57-59`, `inbox.py:56-58`, `quotations.py:64-66`, `audit_logs.py:33`); `segment_id` dipaksa string (`backend/routers/ads_manage.py:184,206`); `r6b:test_regex_metacharacters_do_not_crash_search`, `test_segment_criteria_operator_values_are_ignored`. Sisa DG: tanpa `maxTimeMS` |
| S-09 | Rahasia & data at-rest: token WA Meta plaintext di `settings`; kunci vault tidak diprovisi; Mongo tanpa autentikasi sejaringan OpenWA; backup tak terenkripsi di host sama | Sedang | ASVS V11/V13/V14 | R3-08 | TK | **BELUM**: `backend/routers/whatsapp.py` identik; `SETTINGS_ENCRYPTION_KEY_B64` tidak ada di `deploy/docker-compose.yml`; `deploy/backup.sh` identik |
| S-10 | Pemetaan akun→sopir jatuh ke telepon lalu **nama**; `drivers.user_id` unik hanya di kode; hapus sopir tak menonaktifkan akun | Tinggi | OWASP API1 | E-17, A1-03, A1-28 | TK, DE | **SEBAGIAN**: `locations.py` memakai SSOT (`backend/routers/locations.py:50`). Fallback nama tetap (`backend/services/rbac_scope.py:24-33`); tanpa indeks unik `drivers.user_id` |
| S-11 | Tanpa pemisahan tugas: ops membuat pencairan atas nama sopir mana pun ke rekening diketik bebas lalu membayarnya sendiri; payroll satu orang | Tinggi | ASVS V8 (SoD) | E-16, A2-09 | TK, DE | **BELUM**: `backend/routers/driver_fees.py` identik; menunggu KP-02 |
| S-12 | Lookup kode+telepon membuat token untuk booking apa pun, batas hanya per IP; token plaintext tanpa kedaluwarsa; `public_token` ikut di `GET /api/bookings` (juga ke sopir) | Sedang | OWASP API2/API4 | E-30, A1-15, R5-09 | TK | **BELUM**: `backend/routers/booking_public.py:232` (12/menit/IP); proyeksi `{"_id": 0}` di `backend/routers/bookings.py:74` |
| S-13 | Jejak audit tak lengkap & tak tahan ubah: buat booking ERP, PATCH payout, ekspor/baca massal PII tanpa audit; gagal tulis ditelan; tanpa hash berantai; DB tanpa auth | Sedang | OWASP Logging CS; ASVS V16 | R3-10, R1-14, E-64 (audit) | TK | **BELUM**: `backend/routers/bookings.py:160-262` tanpa `record`; `backend/routers/payroll.py:131-152` tanpa `record` |
| S-14 | Siklus PII (UU PDP): consent diasumsikan, siaran tanpa saring consent, tanpa retensi (GPS, chat, event, lead, bukti, audit), tanpa alat hak subjek, data ke Nominatim/OSRM publik, share jadwal default menampilkan nama, tautan lacak hidup setelah batal | Sedang | UU PDP (perlu dikonfirmasi ke konsultan) | R3-09, E-61, A1-33, R2-15 | TK | **SEBAGIAN**: tautan lacak dicabut saat batal (`backend/services/booking_cancel.py:51`). TTL hanya sesi/kegagalan login/kunci (`backend/server.py:229-239`); consent & retensi BELUM |
| S-15 | `/api/uploads` tanpa autentikasi; nama foto POD = `trip_id`+detik dapat ditebak | Sedang | OWASP API1 | R3-11, E-70 | TK | **SEBAGIAN**: nama POD + `uuid4` (`backend/routers/driver.py:277`, `backend/routers/dispatch.py:349`, 89f7f05). Mount statis tetap tanpa auth; tanpa tes regresi |
| S-16 | Wewenang marketing berlebih: promo hingga 100%; ganti kredensial/penyedia WA & reset sesi OpenWA; `chat_token` pelanggan dikirim ke admin dan dapat dipakai menulis atas nama pelanggan | Sedang | OWASP API5/API6 | R3-12 | TK | **BELUM**: `backend/services/promos.py:103`; `backend/routers/whatsapp.py:50,183`; `backend/core_utils.py:24` (hanya `password_hash` disaring). Menunggu KP-18/KP-19 |
| S-17 | Bawaan konfigurasi: webhook WA Meta tanpa autentikasi bila `app_secret` kosong; `verify_token` bawaan; CORS `*`; token di query string; tanpa CSP/HSTS/X-Frame-Options | Sedang | OWASP API8 | E-36, A1-21, R3-13 | TK | **BELUM**: `backend/routers/whatsapp.py` dan `deploy/render_caddyfile.sh` tanpa perubahan relevan |
| S-18 | Batas sumber daya: tanpa batas ukuran body; unggahan dibaca penuh ke memori; limiter in-memory per IP | Rendah | OWASP API4 | R3-14 | ST, DG | **BELUM** |
| S-19 | Instal dengan `SEED_DEMO=true` menghapus owner asli; akun demo bersandi publik | Tinggi | ASVS V13 | E-21, B-04 | TK, DE | **DIPERBAIKI**: urutan seed lalu owner (`deploy/install_vps.sh:121-129`); seed menolak DB berisi akun non-demo (`scripts/seed_data.py:63-67`). Sandi demo masih tertulis di repo (lokasi: `scripts/seed_data.py:97`) |
| S-20 | Ekspor Excel menyimpan nama berawalan `=` sebagai rumus (CSV/formula injection) | Sedang | OWASP CSV Injection | R4-30 | ST | **DIPERBAIKI**: `backend/services/xlsx_safe.py` (baru); `r6b:test_excel_export_defuses_formulas` |

**Tetap baik (R3 §5, tidak berubah):** hash sandi tak pernah keluar; logout/nonaktif langsung memutus sesi; token
share/ulasan/chat kuat; mass assignment memakai allowlist; sanitasi HTML; webhook OpenWA/GPS/Meta Lead Ads resmi
fail-closed; kredensial iklan terenkripsi.

---

## 6. Jalur tidak bahagia

### 6.1 FMEA teratas (R4, diurutkan RPN asal) dengan vonis dan status

RPN = keparahan × kemungkinan × sulit-terdeteksi (R4 §2). Verifikator menyatakan **kemungkinan (O) untuk balapan
R4-01/03/06/07/10 terlalu tinggi** (jendela 2–20 ms), tetapi tidak nol (V07: 4 dari 4 saat login berlangsung).

| # | ID R4 | Mode kegagalan | RPN asal | Sev setelah verifikasi | Vonis | ID gabungan | Status di e9ebc1f |
|---|---|---|---|---|---|---|---|
| 1 | R4-04 | Bukti transfer 2× → DP tercatat 2× | 405 | Tinggi (dari Kritis) | dipersempit | L-10 | DIPERBAIKI |
| 2 | R4-02 | Hold hangus / batal pelanggan setelah bayar sebagian | 360 | Kritis | dikonfirmasi | L-01 | DIPERBAIKI |
| 3 | R4-06 | Sub-charter confirm/settle ganda; confirm ∥ cancel | 324 | Tinggi (dari Kritis) | dipersempit | L-12 | SEBAGIAN (balapan tutup; pelunasan parsial tanpa batas) |
| 4 | R4-28 | `trips.revenue` basi setelah jadwal ulang | 324 | Tinggi | dikonfirmasi | L-13 | SEBAGIAN (sinkron; Fleet ROI masih hitung trip batal) |
| 5 | R4-21 | Hari/bulan/tahun UTC (nomor, laba-rugi, payroll) | 315 | Tinggi | dipersempit | L-47 | DIPERBAIKI (payroll menyusul di ea0a76a) |
| 6 | R4-05 | Idempotensi pembayaran lemah | 288 | Tinggi | dipersempit | L-11 | SEBAGIAN |
| 7 | R4-01 | Bayar ∥ batal admin | 243 | Tinggi (dari Kritis) | dipersempit | L-02 | DIPERBAIKI |
| 8 | R4-19 | Submit publik kunci sama → 9 respons "dipesan orang lain"; form permintaan tanpa kunci | 200 | Sedang | (tidak diverifikasi) | L-58 | BELUM |
| 9 | R4-32 | Bayar pencairan ×5 → 5 aset bukti berisi rekening | 180 | Sedang | (tidak diverifikasi) | S-04 | BELUM (bagian ini) |
| 10 | R4-10 | Konversi penawaran ganda | 168 | Tinggi | dipersempit | L-37 | DIPERBAIKI (balapan); L-37 SEBAGIAN |
| 11 | R4-23 | Telepon `0062…`/`+62 0…`/lebar-penuh → pelanggan ganda | 168 | Sedang | (tidak diverifikasi) | L-59 | BELUM |
| 12 | R4-24 | Batal saat trip berjalan | 168 | Tinggi | dikonfirmasi | L-38 | DIPERBAIKI |
| 13 | R4-26 | Refund → Selaraskan → invoice hidup → WA tagihan | 168 | Tinggi | dikonfirmasi (lebih luas: WA lewat tempo otomatis) | L-07 | DIPERBAIKI |

**Mode kegagalan yang MASIH terbuka, urut RPN asal:** R4-05 (288, sisa: tanpa kunci → N catatan; dialog dibuka ulang
→ kunci baru), R4-19 (200), R4-32 (180), R4-23 (168), R4-11 (144, crash batal), R4-12 (128, crash checkout),
R4-18 (120, WA masuk paralel), R4-25 (108, `void→draft`), R4-17 (96, Lead Ads crash), R4-16 (64), R4-14 (48),
R4-13 (36), R4-31 (28). Deteksi: dari 18 kelas kerusakan R4 hanya 5 tertangkap pemeriksa bawaan; pemeriksa itu
**tidak berubah** di e9ebc1f dan tidak dijadwalkan (L-75, L-80).

### 6.2 Status setiap temuan putaran 1 yang disentuh putaran 2

Vonis verifikator: **K** = dikonfirmasi, **P** = dipersempit. Hasil R4: **T** = terbukti empiris, **TB** = terbantah,
**—** = tidak diuji R4.

| E | R4 | Verifikator (putaran 1) | Sev akhir | ID | Status di e9ebc1f |
|---|---|---|---|---|---|
| E-01 | — | K (DE v01) | Kritis | S-02 | DIPERBAIKI |
| E-02 | — | K | Kritis | S-04 | SEBAGIAN |
| E-03 | — | K | Kritis | S-03 | DIPERBAIKI |
| E-04 | T (aset yatim X13) | K (dampak PDF terbukti) | Kritis | S-04 | SEBAGIAN |
| E-05 | T (R01, R02, S01) + pemicu baru X20 | K | Kritis (gabung R4-02) | L-01 | DIPERBAIKI |
| E-06 | — | K (+ variasi verifikasi bukti `method` bebas) | Tinggi | L-04 | DIPERBAIKI |
| E-07 | — | K | Tinggi | L-05 | SEBAGIAN |
| E-08 | — | K | Tinggi | L-06 | SEBAGIAN |
| E-09 | T (R06) | K | Tinggi | L-07 | DIPERBAIKI |
| E-10 | T (X12, dugaan → terbukti) | K | Tinggi | L-12 | SEBAGIAN |
| E-11 | T (R08) | K | Tinggi | L-13 | SEBAGIAN |
| E-12 | T (X07b, X10, X10b; X09 oleh verifikator) | P (scope counter baru, `start`) | Tinggi | L-29 | SEBAGIAN |
| E-13 | — | P (audit menyimpan `before` utuh) | Tinggi | L-30 | SEBAGIAN |
| E-14 | — | P | Sedang (dari Tinggi) | L-35 | DIPERBAIKI |
| E-15 | — | P | Sedang (sementara, K-03) | L-22 | BELUM |
| E-16 | — | K | Tinggi | S-11 | BELUM |
| E-17 | — | K (bersyarat data) | Tinggi | S-10 | SEBAGIAN |
| E-18 | — | K (lewat API) | Tinggi | L-34 | DIPERBAIKI |
| E-19 | T (W02) | P (hook konversi tidak terdampak) | Sedang (dari Tinggi) | L-51 | DIPERBAIKI |
| E-20 | — | K | Sedang (dari Tinggi; prioritas P0 dipertahankan) | L-52 | DIPERBAIKI |
| E-21 | — | P (`SEED_DEMO=true`) | Tinggi | S-19 | DIPERBAIKI |
| E-22 | T (X16) | P (dilebarkan: tanggal berbeda juga) | Tinggi (konflik, §10.2) | L-37 | SEBAGIAN |
| E-23 | T (B04 penerimaan angka) | P (dampak payroll terbukti Rp89.245.000 bila uang jalan/km aktif) | Tinggi | L-36 | DIPERBAIKI |
| E-24 | T (X15) | — | Sedang | L-39 | SEBAGIAN |
| E-26 | T (B01–B03) | P (R4-21) | Tinggi (gabung R4-21) | L-47 | DIPERBAIKI |
| E-28 | T (B06; format umum terlindungi) | — | Sedang | L-59 | BELUM |
| E-30 | — (R3: cabang token kosong lebih parah) | — | Sedang | S-12 | BELUM |
| E-35 | — | — | Sedang | L-24 | DIPERBAIKI |
| E-37 | T (S04) | — | Sedang | L-53 | DIPERBAIKI |
| E-41 | T (R05) | — | Sedang | L-31 | BELUM |
| E-42 | T (X14) | P (R4-07) | Tinggi (gabung R4-07) | L-16 | SEBAGIAN |
| E-45 | T (B03 periode `2027-02-30`) | — | Sedang | L-49 | SEBAGIAN |
| E-47 | T (R07) | — | Sedang | L-60 | SEBAGIAN |
| E-48 | T (varian X25 hapus ∥ buat) | — | Sedang | L-61 | BELUM |
| E-55 | belum diuji | — | Rendah (DG) | L-43 | BELUM |
| E-56 | T (W01 paralel; berurutan aman) | — | Sedang (gabung R4-18) | L-54 | BELUM |
| E-64 | T (F01–F06 diperluas) | — | Sedang | L-72 | BELUM |
| E-68 | T (varian crash F03) | — | Rendah | L-25 | BELUM |
| C-01 | — (prototipe diulang identik) | K, usul Tinggi | Tinggi | H-01 | DIPERBAIKI (desain dibangun) |
| C-03..C-07 | F01 (C-04) | K | Tinggi | H-07..H-11 | lihat §7 |
| C-08 | — | P | Sedang | H-06 | BELUM |

---

## 7. Fitur rencana: booking multi-unit "satu transaksi"

### 7.1 Kesimpulan desain R5 (setelah verifikasi)

Rencana "1 booking per unit + induk grup tipis" **layak** dan sudah menjadi dasar implementasi. Koreksi R5 terhadap
putaran 1: (a) gerbang DP **per grup** (semua unit dikonfirmasi bersama); (b) sisa pembayaran setelah DP ke unit
yang **berangkat paling awal**, bukan proporsional (K-C2 dikoreksi); (c) rencana alokasi **disimpan sebelum
diterapkan**, karena pola "hitung ulang saat diulang" salah catat pada 87,4% titik crash yang diuji verifikator
(maks +Rp22,9 jt; R5-01); (d) uang yang tidak muat (lebih bayar, transfer terlambat) dicatat sebagai **titipan**,
bukan ditolak; (e) transaksi DB (bila replica set) **tidak** menghapus kebutuhan kunci armada/sopir (write skew).

**Regulasi yang mengubah model data (semua perlu dikonfirmasi ke konsultan):**
- UU 10/2020 Bea Meterai Ps 3(2)g, 5, 9(1): kwitansi **per transfer**, penanda `stamp_duty_required` untuk nominal
  > Rp5.000.000, siapa menanggung. Verifikator menilai eksposurnya Rp10.000/dokumen + sanksi pemeteraian kemudian
  (sumber sekunder).
- PSAK 115 (d/h PSAK 72, setara IFRS 15) atau SAK EP: grup = satu kontrak, unit = kewajiban pelaksanaan; harga
  paket dibagi **berbobot tarif**; DP = **liabilitas kontrak**; batal sebagian = modifikasi kontrak → realokasi
  non-kas sah.
- PPh 23 atas sewa kendaraan oleh pemotong (sumber sekunder): potongan sebagai baris non-kas; tanpa itu grup
  korporat terlihat kurang bayar (atau, dengan jalan pintas metode `other`, kas tergelembung).
- UU PDP Ps 4, 25: manifest penumpang (data anak) **di luar MVP**; satu PIC per grup.
- PM Perhubungan 117/2018 (tidak dalam trayek; PM 15/2019 mengatur **dalam** trayek): dokumen operasional per
  kendaraan memperkuat "1 booking per unit". Teks primer tidak dapat diambil (HTTP 403/503) — kewajiban manifest
  belum terverifikasi.

### 7.2 Yang sudah dibangun di e9ebc1f (commit 3b5b515, ea0a76a)

`backend/services/booking_groups.py` (611 baris), `backend/routers/booking_groups.py` (7 endpoint: buat, matriks
ketersediaan, daftar, detail, pratinjau bayar, bayar, batal grup; owner/ops saja), `backend/services/payments_core.py`
(satu jalur pencatatan pembayaran untuk `POST /payments`, verifikasi bukti, dan grup),
`frontend/src/components/app/GroupBookingDialog.jsx`, `frontend/src/features/app/BookingGroupDetail.jsx`; 8 tes `grp:`.

| ID | Temuan | Sev | Asal | Ver | Status di e9ebc1f |
|---|---|---|---|---|---|
| H-01 | DP grup = 30% × total dibagi proporsional → unit terbayar tetap hold/hangus | Tinggi (dari Kritis) | C-01, K-14 | TK | **DIPERBAIKI**: DP grup = Σ DP unit (`booking_groups.py:268-272,289`); alokasi DP-dulu (`:355-383`); `grp:test_allocation_dp_first_then_earliest_departure` |
| H-02 | Rencana alokasi tak disimpan sebelum diterapkan → ulang setelah crash salah catat tanpa error | Tinggi (dari Kritis) | R5-01 | TK | **DIPERBAIKI**: `group_payments` `planned` + `plan` disimpan dulu (`:419-427`), baris berkunci `gp:{id}:{baris}` (`:438`), lanjut saat diulang (`:411-412`) dan oleh penyapu (`:578-587`), perubahan di sela → `needs_review` (`:441-447`). Belum ada tes injeksi crash pembayaran grup |
| H-03 | Gerbang DP per unit memecah grup; penyapu per unit | Sedang (dari Tinggi) | R5-02, C-02 (grup) | TK | **DIPERBAIKI**: `evaluate_dp_gate` (`:470-494`); penyapu memperlakukan grup sebagai satu (`backend/services/notifications.py:258-272`); `grp:test_partial_dp_keeps_group_together_then_confirms_all`, `test_hold_sweeper_treats_group_as_one` |
| H-04 | Tidak ada tempat untuk uang yang tidak muat (lebih bayar, transfer terlambat) | Tinggi | R5-03, E-39 (lebih bayar) | TK | **BELUM**: lebih bayar grup ditolak (`:416-418`); bayar ke booking batal ditolak (`payments_core.py:43-54`, kecuali sisa denda) |
| H-05 | Potongan PPh 23 tidak dimodelkan | Tinggi (bersyarat; konsultan) | R5-04, E-39 (PPh) | TK | **BELUM** |
| H-06 | Kwitansi per baris alokasi memecah satu penerimaan; tanpa penanda meterai/penanggung | Sedang (dari Tinggi) | R5-05, C-08, K-17 | TK | **BELUM**: tidak ada kwitansi di level `group_payments` |
| H-07 | Invoice grup bertabrakan dengan 6 pembaca invoice per `booking_id` | Tinggi | C-03, K-16 | ST | **BELUM** (MVP: invoice per unit). Premis berubah: invoice lunas tak lagi diturunkan (L-07) |
| H-08 | Operasi grup tanpa atomisitas: pembuatan setengah jadi; event hilang bila crash setelah aktivasi | Tinggi | C-04, R4-15, R5-08 | TK | **SEBAGIAN**: saga `creating→active` + kompensasi + penyapu `failed` (`:180-221,568-577`); kunci idempoten + sidik (`:146-151,230-239`); `grp:test_parallel_create_same_key_makes_one_group`. **Sisa:** WA/event dipancarkan setelah aktivasi tanpa outbox (`:219-226`); kompensasi menghapus anak yang sudah bernomor BK (nomor bolong, bukan dokumen legal) |
| H-09 | "Terbayar grup" harus baris `payments` per anak | Tinggi | C-05 | TK | **DIPERBAIKI**: `record_payment` per baris dengan `group_payment_id` (`:435-440`) |
| H-10 | Batal sebagian / realokasi uang antar-unit tak punya model | Tinggi | C-06, K-18 | TK | **BELUM**: batal grup hanya bila belum ada uang (`:499-533`); unit berbayar dibatalkan per unit dengan denda/refund |
| H-11 | Halaman publik, bukti dan token grup | Tinggi | C-07, R5-09 (grup) | TK | **BELUM** (P1): instruksi DP lewat WA "balas pesan ini", `status_url` kosong (`:254-255`) |
| H-12 | WA berlipat per unit | Sedang | C-10, K-21 | ST | **SEBAGIAN**: satu WA per grup untuk dibuat, bayar, konfirmasi, hangus, batal grup; WA tingkat trip (penugasan, H-1, selesai, ulasan) masih per unit |
| H-13 | Angka induk yang disimpan akan basi | Sedang | C-12 | TK | **DIPERBAIKI**: `derive_group` murni (`:279-310`) |
| H-14 | Jadwal ulang grup, harga paket berbobot | Sedang | C-13, R5-07, K-19 | TK | **BELUM**: tak ada jadwal ulang grup; jadwal ulang per unit anak grup tidak diblok; tak ada mode paket |
| H-15 | Rombongan lama E20 tidak homogen | Sedang | C-14, R5-10 | TK | **SEBAGIAN**: rombongan lama (tanpa `group_code`) tetap diperlakukan per unit; tanpa migrasi/kode GRP; `POST /bookings/group` membungkus layanan baru (`backend/routers/bookings.py:265-274`; `grp:test_legacy_group_endpoint_wraps_new_service`) |
| H-16 | Validasi grup lemah | Rendah | C-17 | TK | **SEBAGIAN**: 2–30 unit, satu batas hold, sopir antar-unit (`:41,104-113,163-169`); catatan masih disalin ke anak (`:206`) |
| H-17 | Kode GRP lewat counter + unik | Rendah | C-19 | TK | **DIPERBAIKI**: `next_free_code` (`:172`) + indeks unik (`:601`) |
| H-18 | Sisa pembayaran proporsional tidak melunasi unit yang berangkat duluan | Rendah | R5-11 | TK | **DIPERBAIKI** (`:369-375`) |
| H-19 | Transaksi tak menghapus kebutuhan kunci | Rendah (catatan) | R5-13 | TK | **DIPERBAIKI** (desain dipatuhi): kunci armada lalu sopir terurut (`:187-193`) |
| H-20 | Spesifikasi wajib: model, kontrak API, invarian, validator, tes alur uang | Sedang | R5-14, R5 AR-1..AR-5 | TK | **SEBAGIAN**: `docs/03_DATA_MODEL.md`, `04_API_CONTRACT.md`, `05_NAVIGATION_MAP.md`, `10_CODEBASE_MAP.md` diperbarui; 8 tes grup. **Belum:** validator koleksi, INV-G di pemeriksa, guardrail INV-GROUP-01 |

### 7.3 Masih P1 fitur (urutan dan ketergantungan)

1. **Titipan/unapplied + `cash_effect`** (H-04, KP-35) → prasyarat realokasi non-kas.
2. **Batal sebagian dengan realokasi** (H-10, KP-29) → memakai `cash_effect = none`; refund idempoten per operasi.
3. **Invoice grup bernomor** (H-07, KP-27) → basis `paid_basis` grup; eksklusivitas invoice grup vs unit (INV-G8).
4. **Kwitansi grup per transfer + penanda meterai** (H-06, KP-28, KP-04 konsultan).
5. **Halaman publik grup** (H-11): token HMAC berversi + kedaluwarsa; butuh kunci vault diprovisi (S-09).
6. **PPh 23** (H-05, KP-04 konsultan): baris `withholding` non-kas.
7. **Jadwal ulang subset & harga paket berbobot** (H-14, KP-30).
8. **Validator koleksi + INV-G di pemeriksa + guardrail penulis tunggal** (H-20); outbox event grup (H-08).
9. Laporan "transaksi vs unit" (L-65, KP-34) dan konversi penawaran → grup (L-66).

---

## 8. Register sistem (L) dan peta jalan terpadu

### 8.1 Register L

**A. Uang, pembayaran, pembatalan**

| ID | Temuan | Sev | Asal | Ver | Status di e9ebc1f |
|---|---|---|---|---|---|
| L-01 | Hold hangus / batal pelanggan pada booking yang sudah dibayar sebagian → batal tanpa refund/denda/audit; tak ada pemeriksa yang menangkap | Kritis | E-05, A1-05, A2-02, C-02, R4-02 | TK, DE | **DIPERBAIKI**: `backend/services/notifications.py:304-325`; `backend/services/booking_public.py:463,479-487`; `r6:test_partially_paid_hold_is_not_auto_cancelled_or_self_cancelled`. Data lama: kueri `E-05/R4-02` |
| L-02 | Bayar ∥ batal admin/tolak → batal dengan uang | Tinggi (dari Kritis) | R4-01 | TK, DE | **DIPERBAIKI**: CAS `paid_amount` (`backend/routers/bookings.py:489-491`; `backend/routers/booking_lifecycle.py:142`) |
| L-03 | Invoice DP & sub-charter tidak ikut batal di 3 dari 4 jalur → WA "mohon pelunasan" untuk pesanan batal, berulang tiap 14 hari | Tinggi | R2-01 | TK, DE | **DIPERBAIKI**: `apply_cancel_effects` (`backend/services/booking_cancel.py:17-54`) di penyapu, pelanggan, tolak, admin; `r6b:test_expired_hold_voids_open_dp_invoice_and_requested_subcharter` |
| L-04 | `POST /payments` menaikkan terbayar sebelum validasi jenis/metode | Tinggi | E-06, B-01, A2-27 | TK, DE | **DIPERBAIKI**: validasi `backend/services/payments_core.py:34-41` sebelum `$inc` `:78`; `r6:test_rejected_payment_does_not_change_paid_amount` |
| L-05 | `type=refund/penalty` lewat `POST /payments` menaikkan terbayar dan DP-gate | Tinggi | E-07, A2-03 | TK, DE | **SEBAGIAN**: refund ditolak (`payments_core.py:36-41`); `penalty` positif ke booking aktif tetap diterima & dapat mempromosikan hold (tanpa pemeriksaan) |
| L-06 | Sisa denda batal tak bisa dibayar; tak tampil di piutang | Tinggi | E-08, A2-08, B-12 | TK, DE | **SEBAGIAN**: bisa dibayar (`payments_core.py:43-54`; `r6:test_remaining_cancellation_fee_can_be_paid`); piutang tetap mengecualikan booking batal (`backend/services/finance.py:153`) |
| L-07 | "Selaraskan" menurunkan invoice lunas → invoice DP hidup lagi & terkirim | Tinggi | E-09, A2-06, R4-26 | TK, DE | **DIPERBAIKI**: `backend/services/finance_automation.py:145-152,210-212`; `r6:test_invoice_sync_never_revives_cancelled_or_demotes_paid` |
| L-08 | Approve/approve-hold menurunkan total di bawah terbayar (mode `ops_approval`), termasuk balapan approve ∥ bayar | Tinggi | R2-03 | TK, DE | **DIPERBAIKI**: guard berurutan + CAS `paid_amount` (`backend/routers/booking_lifecycle.py:109-111`; `backend/routers/booking_admin.py:213`, ea0a76a); `r6b:test_approve_cannot_lower_total_below_paid_and_confirm_needs_vehicle` |
| L-09 | `paid_amount` dua semantik: recompute saat trip selesai menimpa reservasi `$inc` → terbayar > total | Tinggi | R4-03, R1-01 | TK, DE | **DIPERBAIKI**: recompute tak dipanggil lagi (`backend/services/finance.py:42,63`); `r6b:test_completion_does_not_overwrite_paid_amount` |
| L-10 | Bukti transfer 2× → DP 2×; `proof_status` cermin bukti terakhir; bukti ditolak dapat disahkan | Tinggi (dari Kritis) | R4-04, R2-04 | TK, DE | **DIPERBAIKI**: `backend/services/booking_public.py:419-421,445`; indeks `backend/server.py:357-360`; `backend/routers/booking_admin.py:70-74,96-97`; `r6b:test_second_pending_proof_upload_rejected`, `test_hold_with_second_pending_proof_is_not_expired`. Sisa DG: bukti kedua setelah yang pertama diverifikasi (tanpa referensi bank) |
| L-11 | Idempotensi pembayaran: tanpa kunci → N catatan; kunci global, tanpa sidik; dialog dibuka ulang = kunci baru | Tinggi | R4-05, R1-12 | TK, DE | **SEBAGIAN**: header + kunci beda booking/nominal → 409 (`payments_core.py:58-66`; `r6b:test_idempotency_key_reused_for_other_booking_conflicts`). Belum: kunci wajib, sidik, TTL, kunci per niat di FE |
| L-12 | Sub-charter: confirm/settle ganda; settle membukukan biaya penuh setelah pelunasan parsial; pelunasan mitra tanpa batas sisa; arus kas tak membaca pelunasan; unit mitra punya dua buku jadwal | Tinggi (dari Kritis) | E-10, A1-07, A2-07, R4-06, R2-05 | TK, DE | **SEBAGIAN**: CAS (`backend/routers/subcharters.py:193,223`); satu COGS (`backend/server.py:341-345`); settle hanya sisa + `settle_of` unik (`subcharters.py:227-241`; `server.py:346-356`; `r6b:test_subcharter_settle_after_partial_payment_records_only_remaining`). **Sisa:** `backend/routers/partners.py` identik (tanpa batas sisa AP), arus kas, dua buku reservasi |
| L-13 | `trips.revenue` basi; Fleet ROI/kinerja sopir menghitung trip batal; komisi % memakai angka basi | Tinggi | E-11, A1-04, A2-12, C-16, R4-28 | TK, DE | **SEBAGIAN**: `sync_trip_revenue` dipanggil saat harga berubah; `r6b:test_reschedule_price_updates_trip_revenue`. Fleet ROI masih tanpa saring status (`backend/services/analytics.py:199-216`) |
| L-14 | Crash di tengah batal berbayar → invoice denda tak dibuat, armada/sopir tak dilepas; retry "sudah batal" | Tinggi | R4-11 | TK, DE | **BELUM**: `backend/routers/bookings.py:441-442` keluar awal bila `cancelled` |
| L-15 | Crash setelah trip `completed` → booking `ongoing`, fee sopir 0 permanen | Tinggi | R4-12 | TK, DE | **BELUM**: `backend/services/trips.py:201` keluar awal bila `completed`; tak ada backfill fee |
| L-16 | Payroll: generate ganda; PATCH payout tanpa CAS & audit; persen komisi tanpa batas | Tinggi | E-42, A2-18, R4-07 | TK, DE | **SEBAGIAN**: generate dikunci per sopir (`r6b:test_parallel_payroll_generate_creates_one_payout_and_rejects_bad_dates`). PATCH `backend/routers/payroll.py:131-152` tanpa CAS/audit; `backend/schemas.py:787` tanpa `le`; tanpa unik (sopir, periode) |
| L-17 | Piutang terlalu lebar (pending/hold, tanpa write-off, `$limit 1000`, aging dari keberangkatan); tombol Bayar untuk `pending` di halaman Piutang | Sedang | E-38, A2-13, verif S-1 | TK | **BELUM** (`backend/services/finance.py:150-160`) |
| L-18 | Tanpa jalur koreksi pembayaran & penyesuaian tagihan | Sedang | E-39, A2-14 | ST | **BELUM** (lebih bayar → H-04; PPh 23 → H-05) |
| L-19 | Refund dicatat kas keluar saat keputusan, tanpa status transfer/bukti | Sedang | E-40, A2-15 | ST | **BELUM** |
| L-20 | Arus kas: saldo kumulatif mulai 0; pelunasan mitra tak dibaca | Sedang | E-43, A2-20 | ST | **BELUM** |
| L-21 | Pemotongan diam-diam (`to_list`/`$limit`) di AR/rekonsiliasi/BI | Sedang | E-44, A2-21 | TK | **BELUM** |
| L-22 | Laba-rugi berbasis kas campuran (bukan PSAK 115/SAK EP — perlu dikonfirmasi ke konsultan) | Sedang (sementara) | E-15, A2-04 | ST | **BELUM** (hanya batas bulan WIB) |
| L-23 | Pajak & meterai tidak dimodelkan untuk booking tunggal | Sedang | E-46, A2-22 | ST | **BELUM** |
| L-24 | DP 0% dibaca 30% → hold dibatalkan otomatis | Sedang | E-35, A1-20, A2-17 | TK | **DIPERBAIKI** (ea0a76a): `payments_core.py:145-146`; `notifications.py:276-287`; `backend/routers/bookings.py:220-221`; `backend/services/booking_public.py:184`; `r6b:test_dp_zero_percent_is_not_read_as_thirty` |
| L-25 | Pencairan fee parsial tak menandai akrual lunas | Rendah | E-68, B-22 | ST | **BELUM** |
| L-26 | `payment_status` booking batal = rasio uang tertahan, FE menamai "Denda ditahan"; `selesai` mati | Sedang | R2-08 | TK | **BELUM** (`frontend/src/lib/statusLabels.js:43,49`) |
| L-27 | Fee, pencairan, payroll terhubung implisit (FIFO nominal, tanpa tautan) | Rendah | R2-18 | ST | **BELUM** |
| L-28 | Jadwal ulang membaca `paid` di luar CAS (TOCTOU) | Rendah | verifikator v3 S-3 | TK (kode), DG (dampak) | **BELUM** (`backend/routers/bookings.py:584-585`) |

**B. Dokumen & penomoran**

| ID | Temuan | Sev | Asal | Ver | Status di e9ebc1f |
|---|---|---|---|---|---|
| L-29 | Nomor dokumen tanpa indeks unik; counter upsert ganda pada scope baru; `start` non-atomik; upsert lain tanpa unik | Tinggi | E-12, A2-05, A1-12, B-13, R4-08, E-71 | TK, DE | **SEBAGIAN**: unik `counters.id`, `bookings.code`, `invoices.number`, `payments.receipt_no`, `quotations.number` (`backend/server.py:327-336`); retry upsert (`backend/services/counters.py:19-31`); `$max` atomik (`counters.py:33-41`; `backend/services/numbering.py:212`); `ga4` dipanggil (`server.py:323`); `r6:test_business_numbers_are_unique_in_database_and_skip_taken`, `r6b:test_counter_floor_and_new_scope_are_race_free`. **Sisa:** `subcharters.code` tanpa unik; tak ada health check indeks wajib; `geocode_cache.q`, `numbering_rules.key`, `user_onboarding.user_id` |
| L-30 | Hapus permanen dokumen bernomor & biaya → nomor bolong, laporan bulan lalu berubah | Tinggi | E-13, A2-10, A1-09 | TK, DE | **SEBAGIAN**: invoice diarsipkan (`backend/routers/invoices.py:319-333`); biaya manual & perawatan masih dihapus (`backend/routers/expenses.py:104-116`; `backend/routers/maintenance.py:312-323`) |
| L-31 | `void→draft` tanpa cek tumpang-tindih → dua invoice lunas atas uang yang sama | Sedang | E-41, A2-16, R4-25 | TK, DE | **BELUM** (`backend/routers/invoices.py:285-288` hanya cek booking batal) |
| L-32 | Invoice: alokasi implisit, tiga penghitung status, `sent` ganda arti | Sedang | R2-16 | ST | **SEBAGIAN** (tak lagi turun dari `paid`; alokasi tetap implisit) |
| L-33 | Semua indeks startup dalam satu `try` | Sedang | E-25, A1-11 | TK | **DIPERBAIKI**: `_ix` per indeks + log ERROR (`backend/server.py:212-218`) |

**C. Operasional, armada, sopir**

| ID | Temuan | Sev | Asal | Ver | Status di e9ebc1f |
|---|---|---|---|---|---|
| L-34 | Jendela perawatan tanggal-saja tak memblok hari terakhir/1 hari | Tinggi | E-18, A1-06 | ST (DE v1) | **DIPERBAIKI**: `window_bounds`; `r6:test_one_day_maintenance_blocks_whole_wib_day` |
| L-35 | Perawatan tanpa mesin status (`done→scheduled`, `/complete` dari batal) | Sedang (dari Tinggi) | E-14, A1-09, R2-13 | ST (DE v1) | **DIPERBAIKI**: `r6b:test_done_maintenance_status_is_terminal` |
| L-36 | Odometer awal bebas → jarak & uang jalan digelembungkan | Tinggi | E-23, B-08, R4-22 | DE | **DIPERBAIKI**: `backend/routers/driver.py` (awal ≥ odometer armada, sekali tulis), `MAX_TRIP_KM` |
| L-37 | Konversi penawaran ganda; `valid_until` tak ditegakkan; `origin` kosong | Tinggi (konflik §10.2) | E-22, B-05, A1-23, R4-10 | TK, DE | **SEBAGIAN**: kunci per penawaran + unik `bookings.quotation_id` (`backend/server.py:338-340`). `expired` tak pernah ditulis (TK grep) |
| L-38 | Batal admin saat trip berjalan membatalkan trip & melepas armada | Tinggi | R2-07, R4-24 | TK, DE | **DIPERBAIKI**: ditolak bila `ongoing/to_pickup/on_trip` (`backend/routers/bookings.py:445-447`). Status ideal `terminated_early` belum ada |
| L-39 | Sopir dobel antar-booking | Sedang | E-24, A1-10, C-09, R4-09 | TK, DE | **SEBAGIAN**: `driver_lock` di buat (`backend/routers/bookings.py:244-257`), PATCH (`:325-327`), dispatch (`backend/routers/dispatch.py:203`), grup; `r6b:test_parallel_bookings_same_driver_only_one_wins`. Belum: approve, approve-hold, jadwal ulang, konversi penawaran |
| L-40 | `/confirm` menerima booking tanpa armada & harga | Sedang | R2-02 | ST | **DIPERBAIKI** (`r6b:test_approve_cannot_lower_total_below_paid_and_confirm_needs_vehicle`) |
| L-41 | Lifecycle armada tak ditegakkan; `vehicles.status` dua dimensi; armada macet `on_trip` oleh trip standby | Sedang | R2-06, E-57 (status), E-31 | ST | **SEBAGIAN**: unit terjual/nonaktif ditolak (`r6b:test_sold_vehicle_cannot_be_booked`); dua dimensi & E-31 tetap |
| L-42 | Sopir/armada di booking ≠ di trip | Sedang | E-32, A1-17 | ST | **BELUM** |
| L-43 | Trip ganda per booking (assign paralel / check-in) | Rendah | E-55, A1-25 | DG | **BELUM** (tanpa unik parsial `trips.booking_id`) |
| L-44 | Servis selesai tak memperbarui `last_service_odometer` | Sedang | E-51, B-21 | TK | **BELUM** |
| L-45 | Balapan lintas agregat (checkout ∥ batal; assign cek status sebelum kunci) | Rendah | R2-14 | DG | **SEBAGIAN** (batal ditolak saat trip berjalan) |
| L-46 | Mutex tanpa token pagar: pemegang lama menghapus kunci pemegang baru | Rendah (seragam R1-16/R5-06) | R1-16, R5-06 | TK, DE | **SEBAGIAN**: pelepasan hanya oleh pemilik (`backend/services/availability.py:34-61`; `r6b:test_named_lock_release_only_by_owner`); ambil-alih setelah 20 dtk tetap |

**D. Waktu bisnis**

| ID | Temuan | Sev | Asal | Ver | Status di e9ebc1f |
|---|---|---|---|---|---|
| L-47 | Periode laporan, payroll, tahun/bulan penomoran dari string UTC | Tinggi | E-26, A2-11, B-18, R4-21 | TK, DE | **DIPERBAIKI**: penomoran & laba-rugi WIB (4a23ca7); payroll `business_date` (`backend/services/payroll.py:56-62`, ea0a76a); `r6:test_month_boundaries_follow_wib_calendar` |
| L-48 | "Hari ini" operasional = tanggal UTC | Sedang | E-27, A1-13 | TK | **SEBAGIAN**: backend WIB (`backend/routers/dispatch.py:54-56`; `backend/routers/driver.py:215`). Belum: tombol "Hari Ini" FE (`frontend/src/features/app/Dispatch.jsx:30`), `backend/services/attention.py:171` |
| L-49 | Tanggal/periode bisnis diterima sebagai teks bebas | Sedang | E-45, B-06, B-07, A2-26, A1-31, R4-22 | ST | **SEBAGIAN**: format DMY perawatan ditolak, periode payroll divalidasi; tipe skema tetap `str` |
| L-50 | Waktu tanpa zona ditafsirkan UTC; form rombongan memakai zona browser; zona Bali (WITA) | Rendah | E-66, B-19, C-18, R5-12 | TK | **BELUM** (`backend/services/geo.py` `parse_iso`; `frontend/src/components/app/GroupBookingDialog.jsx:23-27`) |

**E. Otomasi, WhatsApp, integrasi**

| ID | Temuan | Sev | Asal | Ver | Status di e9ebc1f |
|---|---|---|---|---|---|
| L-51 | Event `wa.inbound` ke-2 dst. gagal (dedupe null) | Sedang (dari Tinggi) | E-19, B-02 | ST (DE v1) | **DIPERBAIKI**: `r6:test_events_without_dedupe_key_are_all_recorded`; pembersihan null `backend/server.py:362-367` |
| L-52 | Instalasi baru hanya 4 dari 24 aturan otomasi | Sedang (dari Tinggi) | E-20, B-03 | ST (DE v1) | **DIPERBAIKI** (40e2b6a) |
| L-53 | Kampanye WA ganda; penjadwal paralel; outbox konversi terkirim 2× | Sedang | E-37, A1-22, R4-20 | TK | **DIPERBAIKI**: klaim kampanye (`backend/services/campaigns.py:32-35`), klaim outbox (`backend/services/conversions.py:356-369`), notifikasi `DuplicateKeyError` ditangani; `r6b:test_campaign_send_claims_once`. Sisa DG: tanpa lease pemimpin scheduler |
| L-54 | WA masuk paralel → pesan, lead, balasan otomatis ganda | Sedang | E-56, A1-26, R4-18 | TK, DE | **BELUM** (`backend/services/whatsapp.py` identik; tanpa unik `messages.wa_message_id`) |
| L-55 | Kunci dedupe event terlalu lebar | Rendah | E-60, A1-32 | ST | **BELUM** |
| L-56 | Permintaan ulasan hanya `contact_phone` | Sedang | E-34, A1-19 | ST | **BELUM** |
| L-57 | Efek samping fail-open tanpa outbox; aksi WA sebelum klaim idempotensi | Sedang | R1-02 | ST | **BELUM** |
| L-58 | Submit publik kunci sama ditolak "dipesan orang lain"; form permintaan tanpa kunci | Sedang | R4-19 | ST | **BELUM** |

**F. Data master, identitas, turunan**

| ID | Temuan | Sev | Asal | Ver | Status di e9ebc1f |
|---|---|---|---|---|---|
| L-59 | Identitas pelanggan & percakapan terfragmentasi (`0062…`, `+62 0…`, lebar-penuh, email tak terverifikasi) | Sedang | E-28, E-29, A1-14, B-09, B-10, R4-23 | TK, DE | **BELUM** (`backend/services/identity.py` identik) |
| L-60 | Hapus sopir = hard delete; akun tetap aktif | Sedang | E-47, A2-23, A1-28, R4-27 | TK, DE | **SEBAGIAN**: ditolak bila ada saldo/pengajuan/payout (`backend/routers/drivers.py:183-192`; `r6b:test_driver_with_fee_balance_cannot_be_deleted`); tetap hard delete, akun tak dinonaktifkan |
| L-61 | Hapus master lain meninggalkan rujukan (pelanggan, armada, bengkel, lead); hapus ∥ buat | Sedang | E-48, B-11, E-57 (hapus), R2-10, R4-29 | TK | **BELUM** (`backend/routers/customers.py` identik; `backend/routers/vehicles.py:213` cek booking saja) |
| L-62 | `customers.total_trips` tak ditulis; laporan per status tanpa hold/pending; ROAS dari estimasi | Sedang | E-33, A1-18, A2-19, B-17 | ST | **BELUM** |
| L-63 | Nama & koordinat denormalisasi basi (`dest_lat/lng` tak ikut ganti tujuan) | Sedang | E-49, B-14, A1-27, A1-29, R2-11 | TK | **BELUM** |
| L-64 | Kamus enum & status tanpa SSOT (15 salinan status booking; koersi diam-diam) | Sedang | E-50, A2-24, R1-11, R2-17 | ST | **BELUM** |
| L-65 | Rombongan dihitung per unit di BI/RFM/konversi iklan | Sedang | E-52, C-11 | ST | **BELUM** |
| L-66 | Penawaran rombongan dikonversi jadi 1 booking 1 armada | Sedang | E-53, C-15 | ST | **BELUM** |
| L-67 | Lead `won` & penawaran `converted` tak ikut nasib booking | Sedang | R2-12 | TK | **BELUM** |
| L-68 | Field & aktor pembatalan tidak seragam | Rendah | E-54, A1-24, B-25, C-20 | ST | **SEBAGIAN** (audit grup `entity_type=booking_group`) |
| L-69 | Validasi lemah (`max_length`, `assigned_to` boleh sopir) | Rendah | E-58, A1-30 | ST | **BELUM** |
| L-70 | Uang `float` di API; pembulatan BE/FE beda | Rendah | E-59, A1-31, A2-25, B-16, R1-10 | ST | **BELUM** |
| L-71 | Rute antar-jemput kedua tanpa kode → HTTP 500 | Rendah | E-67, B-20 | ST | **BELUM** |

**G. Pemulihan, deteksi, proses**

| ID | Temuan | Sev | Asal | Ver | Status di e9ebc1f |
|---|---|---|---|---|---|
| L-72 | Jendela crash lain: approve payroll tanpa biaya; DP tercatat tapi hold tak pernah confirmed (replay tak menilai ulang); pencairan tanpa settle akrual; Lead Ads hilang; audit ditelan | Sedang | E-64, A2-27, R4-13, R4-14, R4-16, R4-17 | TK, DE | **BELUM** (`backend/routers/payroll.py:168-174`; `payments_core.py:58-66` replay tanpa DP-gate; `backend/services/lead_ads.py` & `driver_fee_ledger.py` identik) |
| L-73 | Backup lokal 14 hari tanpa oplog, tanpa offsite, tanpa uji pulih; tar unggahan gagal disenyapkan; update lanjut walau backup gagal | Tinggi | R1-08 | TK, DE | **BELUM**: `deploy/backup.sh` identik; `deploy/update.sh` tetap "lanjut"; log mongod `/dev/null` |
| L-74 | Daya tahan tulis `w:1` di memori pada standalone | Rendah | R1-09 | ST | **BELUM** |
| L-75 | Pemeriksa integritas hanya di seed yang dipoles; INV-26 positif palsu; registri relasi bertentangan | Sedang | E-69, B-23, R1-03, R2-09 | TK | **BELUM** (`scripts/verify_data_integrity.py` identik) |
| L-76 | Drift dokumen SSOT | Rendah | E-62, A1-34 | ST | **SEBAGIAN** (dokumen grup ditambah) |
| L-77 | Seed ulang tak membersihkan data aktivitas | Rendah | E-65, B-15 | TK | **BELUM** |
| L-78 | Keyakinan single-worker, register temuan mati, perbaikan per gejala | Sedang | R1-04, R1-05, R1-06 | ST | **SEBAGIAN** (uji paralel di tes r6; tanpa register/CI) |
| L-79 | Migrasi tak berversi; heuristik di startup | Sedang | R1-07 | TK | **BELUM** (heuristik startup bertambah, mis. lepas indeks lama `backend/server.py:347-352`) |
| L-80 | Tak ada pemantauan integritas di produksi | Sedang | R1-13 | ST | **BELUM** (kueri siap di `produksi/`, belum dijalankan) |
| L-81 | Riwayat perubahan program keuangan sulit ditelusuri; tanpa review | Rendah | R1-15 | ST | **BELUM** |
| L-82 | Impor konten & folder media ganda saat paralel | Rendah | R4-31 | ST | **BELUM** |

### 8.2 Peta jalan terpadu (yang MASIH terbuka)

Prinsip: setiap langkah = perubahan + perbaikan data + cara memverifikasi. Ketergantungan ditulis eksplisit.

**P0 — sekarang (bahaya aktif, langkah kecil berdampak besar)**

| Paket | Isi | Bergantung pada | Perbaikan data | Cara memverifikasi |
|---|---|---|---|---|
| P0-1 Pengaman data (M0) | Backup penuh + salinan offsite terenkripsi; `deploy/update.sh` berhenti bila backup gagal; tar unggahan gagal = error; uji pulih ke DB sementara | KP-14 | — | Pulihkan ke DB sementara: jumlah dokumen per koleksi sama; arsip 0 byte → skrip keluar ≠ 0 (ulang `verifikasi/v3/r1_08_sim.sh`) |
| P0-2 Ukur dampak (izin pemilik) | Jalankan `produksi/kueri-dampak.py` (19 kelompok, 34 angka) pada **salinan** hasil P0-1 | P0-1 | — | Keluaran `hasil-kueri.json`; `hasil-uji-lokal.json` hanya data demo, **bukan** angka produksi |
| P0-3 Pasang e9ebc1f dan pastikan pagar DB terbentuk | Deploy; periksa log startup `INDEKS GAGAL`; bila gagal: selesaikan duplikat (tanpa menomori ulang dokumen terbit, KP-06) lalu restart | P0-1, P0-2 (daftar duplikat E-12/R4-08) | Nomor kembar ditandai `duplicate_of` | `index_information()` tiap koleksi memuat indeks unik; uji paralel counter scope baru → nomor berbeda |
| P0-4 Perbaiki data dari bug yang sudah ditutup | L-01 batal dengan uang; L-03/L-07 invoice terbuka/hidup pada booking batal; L-04/L-09 `paid ≠ Σ`; L-10 bukti ganda; L-12 COGS/pelunasan ganda; L-16 payout tumpang-tindih; L-13 revenue basi; L-37 penawaran > 1 booking; S-01 bukti dari booking tanpa token | P0-2 | Keputusan ops per kasus; refund/denda dicatat lewat jalur resmi; void dengan alasan "perbaikan audit" | Jalankan ulang kueri → 0 atau daftar pengecualian beralasan |
| P0-5 Tutup sisa akses tanpa login | `/api/public/media/{id}` → 404 untuk `payment_proof`, `withdrawal`, `documents`; sajikan lewat endpoint ber-section `finance`/perender PDF; batasi mount `/api/uploads` ke `cms/` atau ber-auth | — | Anggap URL lama sudah terpapar (catat di log insiden) | Anonim GET id bukti/bukti pencairan/TTD → 404; anonim GET jalur POD → 401/404; tambahkan ke `r6.py` |
| P0-6 Jendela crash batal & checkout | `cancel_booking` melanjutkan `post_cancellation` bila `cancellation_posted_at` kosong; `finalize_trip_completion` menjalankan langkah 2–5 idempoten walau trip sudah selesai; backfill fee untuk trip selesai tanpa entri | — (transaksi di P1-1 menyederhanakan) | Daftar booking batal tanpa pembukuan; trip selesai tanpa fee padahal ber-fee | Injeksi kegagalan F02/F04 (`verifikasi/v2/nh/exp_crash.py`) → setelah retry keadaan lengkap |

**P1 — 1–2 bulan**

| Paket | Isi | Bergantung pada | Perbaikan data | Cara memverifikasi |
|---|---|---|---|---|
| P1-1 Replica set 1 node + transaksi | `--replSet rs0`, `rs.initiate()`, `w:majority`, `journal`; transaksi untuk catat bayar, batal, buat/bayar grup, sub-charter, approve/bayar payroll; `mongodump --oplog` | P0-1 (uji pulih), KP-13 | — | `rs.status()` PRIMARY; uji injeksi kegagalan di dalam transaksi → 0 dokumen setengah jadi; retry jaringan tak menggandakan |
| P1-2 Uang tersisa | L-05 `penalty` hanya untuk booking batal; L-06 AR memuat invoice denda terbuka; L-11 kunci idempoten wajib per niat (FE state), sidik → 422, sedang diproses → 409, TTL; L-12 batas sisa AP + arus kas membaca pelunasan; L-16 CAS+audit PATCH payout, batas persen, unik (sopir, periode); L-31 tolak `void→draft` tumpang-tindih; L-17 AR; L-28 CAS `paid_amount` di jadwal ulang | P1-1 dianjurkan | Payout & pelunasan mitra lebih bayar → koreksi manual | Tes paralel `asyncio.gather` per jalur → tepat 1 efek; kunci sama payload beda → 422 |
| P1-3 Keamanan | S-11 (KP-02): rekening dari profil sopir, pembayar ≠ pengaju; S-07: hash token sesi, IP dari `request.client` + `trusted_proxies`, batas spray per IP, CSP/HSTS, MFA owner (KP-21), bcrypt di thread pool; S-10: tautkan semua akun lalu fail-closed + unik `drivers.user_id`; S-12: batas per kode, kedaluwarsa token, buang `public_token` dari `GET /api/bookings`; S-16 (KP-18/19); S-09: vault token WA, kunci vault diprovisi, autentikasi Mongo, jaringan OpenWA terpisah; S-13: audit buat booking/PATCH payout/ekspor; S-17 | KP-02, KP-09, KP-18, KP-19, KP-21 | Tautkan `drivers.user_id`; migrasi token WA ke vault; rotasi token sesi | Matriks 212 GET × 5 peran tetap 0 lolos; akun sopir tak tertaut → 0 trip; tes per butir R3 §7 |
| P1-4 Integritas tersisa | L-29 unik `subcharters.code` + health "indeks wajib"; L-30 soft-delete biaya/perawatan (KP-05); L-39 `driver_lock` di approve/jadwal ulang/konversi; L-43 unik parsial `trips.booking_id`; L-54 unik `messages.wa_message_id` + upsert percakapan; L-58 cek kunci di dalam kunci armada; L-72 langkah idempoten lain; L-13 Fleet ROI tanpa trip batal; L-37 penanda `expired`; L-48 & L-50 WIB di FE/attention, tolak waktu naif | P0-3 (data bersih sebelum indeks unik baru) | Duplikat trip/pesan masuk dibereskan | Uji paralel + injeksi kegagalan per jalur; uji batas 00:30 WIB tanggal 1 |
| P1-5 Fitur grup P1 | urutan §7.3: titipan → realokasi → invoice grup → kwitansi+meterai → halaman publik → PPh 23 → jadwal ulang/paket → validator & INV-G | KP-27..KP-35; KP-04 konsultan; S-09 (kunci HMAC) | Migrasi rombongan lama (KP-36) bila dipilih | Kriteria penerimaan R5 §6.2; uji properti alokasi (port `putaran2/r5/alokasi_ideal.py`); injeksi crash pembayaran grup |
| P1-6 Deteksi | Job harian dari kueri dampak (batal-dengan-uang, `paid ≠ Σ`, nomor kembar, COGS/pelunasan ganda, payout tumpang-tindih, revenue basi) + alarm owner; perbaiki INV-26 | P0-2 | — | Suntik anomali di DB uji → alarm muncul; tanpa anomali → hijau |

**P2 — 3–12 bulan (setelah keputusan)**

| Paket | Isi | Bergantung pada | Cara memverifikasi |
|---|---|---|---|
| P2-1 Buku besar & periode | L-22, L-18, L-19, L-20, L-23, L-25–L-27, L-32: jurnal append-only, DP = liabilitas kontrak, reversal, lock date, alokasi invoice eksplisit | KP-03, KP-04, KP-05; P1-1 | Σ debit = Σ kredit; tulis ke periode tertutup → 409; rekonsiliasi `paid_amount` vs jurnal 20 hari kerja tanpa selisih |
| P2-2 Constraint skema | Validator `$jsonSchema` `moderate+warn` → bersihkan → `moderate+error` → `strict`; uang `int`; `AwareDatetime`/`date` (L-70, L-49, L-64) | P0-2/P1-6 (laporan pelanggaran) | Laporan pelanggaran per aturan turun ke 0; tak ada error validator 2 minggu |
| P2-3 Retensi & PDP | S-14 (KP-12), arsip offsite 10 tahun (KP-05/KP-14), alat hak subjek | konsultan | Job retensi menghapus sesuai jadwal; log pemusnahan |
| P2-4 Master & turunan | L-41, L-42, L-44, L-56, L-57 (outbox umum), L-59–L-69, L-71, L-82 | KP-10 | Pemeriksa relasi tanpa rujukan menggantung |
| P2-5 Proses | L-75, L-76–L-79, L-81: CI dengan Mongo replica set efemeral, migrasi berversi, register temuan tunggal, review manusia modul uang (KP-15) | KP-15, KP-16 | Gate merah pada data anomali yang disuntik |

**Ketergantungan kunci:** backup teruji (P0-1) → replica set (P1-1) → transaksi untuk alur multi-langkah ·
data duplikat dibersihkan (P0-2/P0-4) → indeks unik benar-benar aktif (P0-3, P1-4) · semua akun sopir ditautkan →
fail-closed (S-10) · kolom `cash_effect` & titipan (H-04) → realokasi (H-10) → invoice grup (H-07) · validator
`warn` → bersihkan → `error` (P2-2) · keputusan KP-02/KP-03/KP-04 → SoD dan buku besar.

### 8.3 Di mana putaran 2 mengubah prioritas putaran 1

| Perubahan | Sumber | Akibat pada peta jalan putaran 1 |
|---|---|---|
| Dua Kritis baru di luar P0 lama (token kosong, sopir membaca semua armada) | R3-01, R3-02 | Masuk P0-1 lama; sudah ditutup |
| E-05 naik ke Kritis (tak ada pemeriksa menangkapnya) + R2-01 (invoice tak ikut batal) | R4-02, R2-01 | P0-3 lama diperluas ke "satu fungsi efek batal untuk 4 jalur" |
| Balapan "dugaan" terbukti (E-10, E-12, E-24, E-37, E-42, E-56) | R4, verifikator | P1-2 lama (CAS) dikerjakan lebih dulu; tetap tersisa E-56 |
| Jendela crash adalah kelas tersendiri (6 alur) | R4-11..R4-17 | Paket baru P0-6 / L-72 |
| Replica set dan backup offsite naik sebelum P1-2 dan fitur | R1-08, R1 G-03, KP-R5-8 | Paket baru P0-1, P1-1; K-13 menjadi keputusan terpenting kedua |
| K-15 "proporsional" diganti "jatuh tempo terdekat"; gerbang DP grup; rencana tersimpan; titipan | R5 | Desain fitur dibangun dengan koreksi ini; titipan & invoice grup kini P1 fitur |
| Severity diturunkan karena bersyarat (E-14, E-15, E-19, E-20, C-01, C-08, R4-01/04/06, R5-01/02/05/06; usulan E-22 tidak diikuti) | verifikator | Jumlah Kritis turun; E-19/E-20 tetap dikerjakan cepat karena kecil dan berdampak ke pelanggan |
| Fitur multi-unit dibangun sebelum sebagian prasyarat P1 (titipan, invoice grup, transaksi) | implementasi 3b5b515 | Risiko H-04/H-07/H-10 kini nyata untuk grup yang sudah dipakai; P1-5 harus didahulukan sebelum grup dipakai luas untuk pelanggan korporat |

---

## 9. Keputusan pemilik (digabung)

**Default** = keputusan yang sudah diambil di implementasi e9ebc1f; mohon disetujui atau dikoreksi.

| ID | Pertanyaan | Rekomendasi & alasan | Asal | Default di e9ebc1f |
|---|---|---|---|---|
| KP-01 | Booking hold lewat batas / dibatalkan pelanggan padahal sudah ada uang | Jangan batal otomatis; antrean keputusan ops. Uang pelanggan harus selalu punya nasib tercatat | K-01, K-C7 | **Diambil (a)** |
| KP-02 | Pemisahan tugas keuangan | Pembayar ≠ pengaju; rekening hanya dari profil sopir; owner menyetujui di atas ambang | K-02, KP-R5-9 | Belum |
| KP-03 | Basis laporan & standar akuntansi (PSAK 115/SAK EP/SAK EMKM); sistem jadi buku besar atau ekspor | Tambah laporan akrual + saldo DP diterima di muka; **perlu dikonfirmasi ke konsultan** | K-03, R1-K2 | Belum (hanya batas bulan WIB) |
| KP-04 | Pajak: PKP/PPN, PPh 23 korporat, meterai kwitansi/invoice > Rp5 jt (siapa menanggung) | Model mendukung semua opsi; sementara perusahaan menanggung meterai; **perlu dikonfirmasi ke konsultan** | K-04, K-17 (meterai), KP-R5-6, KP-R5-7 | Belum |
| KP-05 | Koreksi & retensi dokumen keuangan | Void/reversal saja, periode dikunci, arsip ≥ 10 tahun; **retensi UU KUP perlu dikonfirmasi ke konsultan** | K-05, R1-K5 | Sebagian (invoice diarsipkan) |
| KP-06 | Tanggal bisnis & nomor lama; zona per lokasi | WIB mulai sekarang, nomor lama tetap; tetapkan zona eksplisit (Bali = WITA) | K-06, KP-R5-12 | **Diambil** untuk WIB; zona per lokasi belum |
| KP-07 | Arti DP 0% | ERP: langsung confirmed; web: permintaan diproses ops | K-07 | **Diambil** (ea0a76a) |
| KP-08 | Lookup status publik | Hanya booking web + batas per kode; OTP bila ada insiden | K-08 | Belum |
| KP-09 | Pemetaan akun sopir | Fail-closed setelah semua akun ditautkan | K-09 | Belum |
| KP-10 | Nama di dokumen saat master diganti | Snapshot beku untuk dokumen legal, join untuk tampilan operasional | K-10 | Belum |
| KP-11 | Data demo di produksi | Larang di produksi | K-11 | **Sebagian** (seed menolak DB berisi akun non-demo) |
| KP-12 | Privasi & retensi PII (GPS, chat, lead kalah, bukti, audit); manifest penumpang | Usulan 90 hari / 2 th / 1 th / sesuai pembukuan / 10 th; manifest tidak di MVP; **perlu dikonfirmasi ke konsultan** | K-12, K-R3-3, KP-R5-11 | Belum |
| KP-13 | Replica set 1 node (transaksi) | Ya, jendela ±15 menit, setelah backup teruji; saga tetap untuk jejak | K-13, R1-K1, KP-R5-8 | Belum |
| KP-14 | Backup offsite & RPO/RTO | Offsite terenkripsi (harian 35 hari, bulanan 12, tahunan 10 th); RPO ≤ 1 jam, RTO ≤ 4 jam | R1-K3, R1-K4 | Belum |
| KP-15 | Aturan rilis | CI wajib + review manusia untuk modul uang/booking | R1-K6 | Belum |
| KP-16 | Pemilik data per domain | Owner untuk keuangan, ops untuk operasional | R1-K7 | Belum |
| KP-17 | Kegagalan pesan otomatis | Antre ulang + alarm | R1-K8 | Belum |
| KP-18 | Promo oleh marketing | Batas mis. 20%, di atasnya owner | K-R3-1 | Belum |
| KP-19 | Ganti kredensial/penyedia WA | Owner saja | K-R3-2 | Belum |
| KP-20 | Sopir & data armada | Hanya armada & trip miliknya, tanpa nominal | K-R3-4 | **Diambil (b)** |
| KP-21 | MFA owner | TOTP wajib owner | K-R3-5 | Belum |
| KP-22 | Endpoint lead-ads mock | Matikan atau wajib tanda tangan | K-R3-6 | **Diambil** (shared secret) |
| KP-23 | Batas login per akun: kunci atau perlambatan | Perlambatan (kunci bisa dipakai orang lain mengunci akun owner) | TS-2 verifikator | **Diambil** (ea0a76a) |
| KP-24 | DP grup | Σ DP per unit | K-14, K-C1 | **Diambil** |
| KP-25 | Pembagian satu transfer | DP dulu, lalu unit yang berangkat paling awal | K-15, K-C2, KP-R5-2 | **Diambil** |
| KP-26 | DP parsial grup | Semua unit naik bersama saat DP grup lengkap | KP-R5-1 | **Diambil** |
| KP-27 | Invoice grup bernomor | MVP per unit (sekarang); invoice grup bernomor di P1 bersama 6 pembaca | K-16, KP-R5-4 | **Diambil (a)**; (b) terbuka |
| KP-28 | Kwitansi per transfer atau per unit | Per transfer berisi rincian alokasi | K-17 | Belum |
| KP-29 | Uang unit batal di dalam grup | Izinkan realokasi non-kas berpasangan; refund/denda tetap tersedia | K-18, K-C5 | Sementara per unit (refund/denda) |
| KP-30 | Harga paket: batal sebagian & pembagian | Kurangi porsi; pembagian berbobot tarif | K-19, K-C6, KP-R5-5 | Belum (tak ada mode paket) |
| KP-31 | Batal sebagian lewat halaman publik | Tidak | K-20, K-C9 | **Efektif (b)** (anak grup tanpa halaman publik) |
| KP-32 | WA per grup | Per grup; unit hanya ke sopir/internal | K-21, K-C10 | **Diambil** sebagian (H-12) |
| KP-33 | Batas unit | 2–30; > 30 lewat penawaran khusus | K-22, K-C11 | **Diambil** |
| KP-34 | Laporan per unit atau per transaksi | Keduanya; RFM/konversi iklan per transaksi | K-23, K-C12 | Belum |
| KP-35 | Uang lebih/terlambat | Titipan tercatat + antrean refund | KP-R5-3 | Belum (ditolak) |
| KP-36 | Rombongan lama E20 | Biarkan per unit (`per_unit_legacy`), tanpa memindah uang | KP-R5-10 | **Efektif** (tanpa migrasi) |

---

## 10. Lampiran

### 10.1 Tabel silang ID asal → ID gabungan

- **E (putaran 1):** 01→S-02 · 02→S-04 · 03→S-03 · 04→S-04 · 05→L-01 · 06→L-04 · 07→L-05 · 08→L-06 · 09→L-07 ·
  10→L-12 · 11→L-13 · 12→L-29 · 13→L-30 · 14→L-35 · 15→L-22 · 16→S-11 · 17→S-10 · 18→L-34 · 19→L-51 · 20→L-52 ·
  21→S-19 · 22→L-37 · 23→L-36 · 24→L-39 · 25→L-33 · 26→L-47 · 27→L-48 · 28→L-59 · 29→L-59 · 30→S-12 · 31→L-41 ·
  32→L-42 · 33→L-62 · 34→L-56 · 35→L-24 · 36→S-17 · 37→L-53 · 38→L-17 · 39→L-18 (+H-04, H-05) · 40→L-19 ·
  41→L-31 · 42→L-16 · 43→L-20 · 44→L-21 · 45→L-49 · 46→L-23 · 47→L-60 · 48→L-61 · 49→L-63 · 50→L-64 · 51→L-44 ·
  52→L-65 · 53→L-66 · 54→L-68 · 55→L-43 · 56→L-54 · 57→L-41+L-61 · 58→L-69 · 59→L-70 · 60→L-55 · 61→S-14 ·
  62→L-76 · 63→S-03 · 64→L-72 · 65→L-77 · 66→L-50 · 67→L-71 · 68→L-25 · 69→L-75 · 70→S-15 · 71→L-29.
  (Peta A1/A2/B → E ada di laporan putaran 1 §11.)
- **R1:** 01→L-09 · 02→L-57 · 03→L-75 · 04/05/06→L-78 · 07→L-79 · 08→L-73 · 09→L-74 · 10→L-70 (+L-49) ·
  11→L-64 · 12→L-11 · 13→L-80 · 14→S-13 · 15→L-81 · 16→L-46. Akar AM-11..AM-16 → §2.
- **R2:** 01→L-03 · 02→L-40 · 03→L-08 · 04→L-10 · 05→L-12 · 06→L-41 · 07→L-38 · 08→L-26 · 09→L-75 · 10→L-61 ·
  11→L-63 · 12→L-67 · 13→L-35 · 14→L-45 · 15→S-14 · 16→L-32 · 17→L-64 · 18→L-27. I-01..I-20 → §4.4.
- **R3:** 01→S-01 · 02→S-02 · 03→S-05 · 04→S-06 · 05→S-07 · 06→S-04 · 07→S-08 · 08→S-09 · 09→S-14 · 10→S-13 ·
  11→S-15 · 12→S-16 · 13→S-17 · 14→S-18.
- **R4:** 01→L-02 · 02→L-01 · 03→L-09 · 04→L-10 · 05→L-11 · 06→L-12 · 07→L-16 · 08→L-29 · 09→L-39 · 10→L-37 ·
  11→L-14 · 12→L-15 · 13/14/16/17→L-72 · 15→H-08 · 18→L-54 · 19→L-58 · 20→L-53 · 21→L-47 · 22→L-36+L-49 ·
  23→L-59 · 24→L-38 · 25→L-31 · 26→L-07 · 27→L-60 · 28→L-13 · 29→L-61 · 30→S-20 · 31→L-82 · 32→S-04.
- **R5:** 01→H-02 · 02→H-03 · 03→H-04 · 04→H-05 · 05→H-06 · 06→L-46 · 07→H-14 · 08→H-08 · 09→H-11 (+S-12) ·
  10→H-15 · 11→H-18 · 12→L-50 · 13→H-19 · 14→H-20.
- **C (putaran 1):** 01→H-01 · 02→L-01+H-03 · 03→H-07 · 04→H-08 · 05→H-09 · 06→H-10 · 07→H-11 · 08→H-06 · 09→L-39 ·
  10→H-12 · 11→L-65 · 12→H-13 · 13→H-14 · 14→H-15 · 15→L-66 · 16→L-13 · 17→H-16 · 18→L-50 · 19→H-17 · 20→L-68.
- **Temuan sampingan verifikator:** TS-1, TS-2 → S-07 · TS-3 → L-29 (diperbaiki ea0a76a) · TS-4 → S-04 · TS-5 → L-01 (templat WA "DP belum masuk", tidak diperiksa ulang) · S-1 → L-17 · S-2 → L-08 · S-3 → L-28 · S-4 → L-73 · S-5 → L-46 · lampiran A-1 v1 (settle setelah pelunasan parsial → 500) → L-12 (diperbaiki ea0a76a) · A-2 v1 → L-29.
- **Keputusan:** K-01→KP-01 · K-02→KP-02 · K-03→KP-03 · K-04→KP-04 · K-05→KP-05 · K-06→KP-06 · K-07→KP-07 ·
  K-08→KP-08 · K-09→KP-09 · K-10→KP-10 · K-11→KP-11 · K-12→KP-12 · K-13→KP-13 · K-14→KP-24 · K-15→KP-25 ·
  K-16→KP-27 · K-17→KP-28 (+KP-04) · K-18→KP-29 · K-19→KP-30 · K-20→KP-31 · K-21→KP-32 · K-22→KP-33 · K-23→KP-34 ·
  R1-K1→KP-13 · R1-K2→KP-03 · R1-K3/K4→KP-14 · R1-K5→KP-05 · R1-K6→KP-15 · R1-K7→KP-16 · R1-K8→KP-17 ·
  K-R3-1→KP-18 · K-R3-2→KP-19 · K-R3-3→KP-12 · K-R3-4→KP-20 · K-R3-5→KP-21 · K-R3-6→KP-22 ·
  KP-R5-1→KP-26 · KP-R5-2→KP-25 · KP-R5-3→KP-35 · KP-R5-4→KP-27 · KP-R5-5→KP-30 · KP-R5-6/7→KP-04 ·
  KP-R5-8→KP-13 · KP-R5-9→KP-02 · KP-R5-10→KP-36 · KP-R5-11→KP-12 · KP-R5-12→KP-06.

### 10.2 Konflik yang diselesaikan (dengan bukti)

| # | Konflik | Bukti | Resolusi |
|---|---|---|---|
| 1 | E-05 Tinggi (putaran 1, dipertahankan verifikator v1) vs R4-02 Kritis (dikonfirmasi verifikator v2) | R4 §8: tak ada pemeriksa yang menangkap; v2 menolak bantahan "uang tetap tercatat" | **Kritis** (L-01): rubrik "salah catat tanpa terdeteksi" terpenuhi |
| 2 | E-22 Sedang (usul v1) vs R4-10 Tinggi (v2) | v2 V04: jendela ≤ 5 ms tetapi omzet 4× tercatat; v1: duplikat terlihat di daftar | **Tinggi** bersyarat (L-37): uang/omzet ganda bersyarat = Tinggi menurut rubrik; tidak berpengaruh pada prioritas karena balapan sudah ditutup |
| 3 | R1-16 Rendah vs R5-06 Sedang (mekanisme sama) | v3: isi bagian kritis hanya operasi DB; pemicu > 20 dtk = dugaan | **Rendah** (L-46), seragam |
| 4 | E-70 Rendah vs R3-11 Sedang | R3 T10: nama POD tertebak tanpa login | **Sedang** (S-15) |
| 5 | E-04 Kritis vs R3-06 Tinggi | E-04 memuat bukti pencairan berisi rekening; R3-06 hanya gambar dokumen | Digabung **S-04 Kritis**; bagian R3-06 dipersempit (tak bisa memalsukan TTD) |
| 6 | R4 X09 "terbantah" vs verifikator v2 "kembar `DPX1-2026-0001` ×2" | `verifikasi/v2/nh/run_src/out/results_full_rerun.json` | **Terbukti** (bagian L-29) |
| 7 | Kritis → Tinggi: C-01, R5-01 (risiko desain hipotetis), R4-01, R4-04, R4-06 (bersyarat) | v1, v2, v3 | Diikuti; R5-01 dan C-01 tetap prioritas desain (sudah dibangun) |
| 8 | Status di 4a23ca7 (verifikator) vs e9ebc1f | commit ea0a76a, 89f7f05, 3b5b515 | Diperbarui: E-35 → DIPERBAIKI; R2-03 balapan → DIPERBAIKI; E-10 settle setelah parsial (HTTP 500) → DIPERBAIKI; R4-08 `start` → DIPERBAIKI; R4-21 payroll → DIPERBAIKI; TS-2 → perlambatan; R4-09 → kunci sopir di buat/dispatch; R3-11 → nama POD acak; C-01/R5-01/R5-02 → dibangun |
| 9 | Label commit 9813038 menyebut "E-45" untuk hari operasional WIB di Dispatch | isi perubahan `backend/routers/dispatch.py:54-56` | Yang diperbaiki adalah **E-27** (L-48); E-45 (teks bebas) tetap SEBAGIAN |
| 10 | Putaran 1 §0 "klik ganda pembayaran tidak tercatat dua kali" | R4 X01/X03/W05 | Terbantah sebagian: hanya bila kunci sama (L-11) |

### 10.3 Tautan laporan rinci (relatif terhadap `docs/audit/`)

- Putaran 1: [laporan gabungan](2026-12-16-audit-data.md) · [A1](rincian/A1-operasional.md) · [A2](rincian/A2-keuangan.md) · [B](rincian/B-profil-empiris.md) · [C](rincian/C-fitur-rencana.md)
- Putaran 2: [R1 — akar & standar](rincian/putaran2/R1-akar-standar.md) · [R2 — relasi & siklus hidup](rincian/putaran2/R2-relasi-siklus-hidup.md) · [R3 — keamanan](rincian/putaran2/R3-keamanan-data.md) · [R4 — jalur tidak bahagia](rincian/putaran2/R4-non-happy-path.md) · [R5 — fitur ideal](rincian/putaran2/R5-fitur-ideal.md)
- Verifikasi: [putaran 1](rincian/verifikasi/verifikasi-adversarial-p1.md) · [R3 & R4](rincian/verifikasi/verifikasi-adversarial-r3r4.md) · [R1, R2, R5](rincian/verifikasi/verifikasi-adversarial-r1r2r5.md)
- Kueri produksi (menunggu izin pemilik): `produksi/kueri-dampak.py`, `produksi/README.md` di folder kerja audit; `produksi/hasil-uji-lokal.json` = data demo, bukan angka produksi.

### 10.4 Commit perbaikan `9e4bb3d..e9ebc1f` (dari `git log`, baca-saja)

625440f kalender multi-hari · d5fd87e dasbor per peran (E-03) · 95f5edc trip/GPS & bukti transfer (E-01/E-02) ·
cdd9507 pembayaran ditolak & event WA (E-06/E-07/E-19) · 40e2b6a rule otomasi & seed (E-20/E-21) · f0e3428 P0
(aset dokumen, batal berbayar, sinkron invoice, jendela perawatan) · 7da1349 seed menolak DB non-demo · 8877868
indeks unik + per-indeks + penomoran WIB (E-12/E-25/E-26/E-71) · 3272b5e transisi tanpa balapan (E-10/E-14/E-22) ·
b00490d uang & dokumen (E-08/E-13/E-23) · d685c70 laporan/payroll/BI WIB · 9813038 hari operasional WIB ·
1b467e7 putaran 2: batal satu jalur, akses sopir, token publik, kunci berpemilik · 4a23ca7 R4 uang & konkurensi ·
3b5b515 booking multi-unit (grup GRP-xxxx) · 89f7f05 kunci sopir di buat & dispatch; nama POD acak · ea0a76a
tindak lanjut verifikasi (DP 0%, balapan approve, pelunasan mitra, penomoran, payroll WIB, login per akun) ·
e9ebc1f dokumen.

### 10.5 Sumber

Primer (diverifikasi oleh laporan asal): dokumentasi MongoDB (transaksi, validasi skema, indeks unik/partial/sparse,
retryable writes, write concern, journaling, mongodump `--oplog`, konversi ke replica set, data uang); draf IETF
`draft-ietf-httpapi-idempotency-key-header-09` (Internet-Draft, belum RFC); Stripe idempotent requests;
microservices.io transactional outbox; Fowler (Optimistic Offline Lock, Accounting Narrative/Transaction, Reversal
Adjustment, DDD Aggregate, Money); Kleppmann (fencing token); OWASP API Security Top 10 2023; OWASP ASVS 5.0;
OWASP Logging Cheat Sheet; Caddy `reverse_proxy` (`trusted_proxies`); RFC 3339; IAI tabel penomoran PSAK
(PSAK 72 → PSAK 115); IFRS 15 (sebagian paragraf); BDO IFRS FAQ 301; PostgreSQL constraints; dokumentasi Meta
webhooks & Conversions API dedup.

**Sekunder atau belum diverifikasi isinya — perlu dikonfirmasi:** UU KUP Ps 28(11) (kutipan DDTC); UU 8/1997
Ps 11(1); UU 10/2020 Bea Meterai (transkripsi Wikisource; teks JDIH belum dibaca; sanksi pemeteraian kemudian dari
DDTCNews); UU 27/2022 PDP (Wikisource/hukumonline; Ps 16 & 20 belum diverifikasi); PM Perhubungan 117/2018,
16/2019, 15/2019, 32/2016 (teks primer HTTP 403/503; hanya ringkasan/cuplikan); PPh 23 sewa kendaraan (Ortax,
Pajak.com, DDTC); SAK Entitas Privat (IAI/KPMG, dari penelusuran); IFRS 15 ¶106 (via AASB, cuplikan); Vernon
"Effective Aggregate Design" (cuplikan); ISO 4217 minor unit IDR; ISO/IEC 25012 daftar lengkap; DAMA dimensi mutu
(via UK Government Data Quality Framework); WhatsApp Cloud API retry 7 hari (ringkasan); OWASP WSTG NoSQL & ReDoS
(URL dialihkan/belum dibaca); semantik retry OpenWA (tidak diketahui).

### 10.6 Batasan penggabungan

- Tanpa DB dan tanpa test suite. Status `e9ebc1f` untuk perubahan **setelah 4a23ca7** (ea0a76a, 89f7f05, 3b5b515)
  hanya berdasarkan pembacaan kode (TK) dan keberadaan tes; belum ada eksperimen ulang independen.
- Tidak diketahui apakah `e9ebc1f` sudah terpasang di produksi, apakah indeks unik berhasil dibuat di sana, dan
  apakah ada snapshot penyedia VPS di luar repo.
- Frekuensi balapan di produksi adalah taksiran (O pada FMEA); kueri dampak belum dijalankan.
- Nilai rahasia (kata sandi demo, token, kunci) tidak ditulis; hanya lokasinya.
