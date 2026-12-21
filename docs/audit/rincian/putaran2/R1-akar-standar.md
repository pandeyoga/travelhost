# R1 — Akar masalah terdalam & kesenjangan terhadap standar (integritas data)

| | |
|---|---|
| Putaran / sudut | Putaran 2, sudut **R1** (akar masalah + "bagaimana seharusnya menurut standar") |
| Tanggal | 2026-12-16 |
| Kode yang diaudit | snapshot baca-saja **9e4bb3d**; semua rujukan `berkas:baris` relatif terhadap root snapshot @ 9e4bb3d |
| Masukan | laporan gabungan putaran 1 (E-xx, AM-1…AM-10), rincian A1/A2/B/C, inventaris otomatis (`inventaris/*.json`) |
| Metode | baca kode & dokumen sejarah (`memory/`, `docs/AUDIT_REPORT*`, `docs/ERP_*`, `docs/1x_*`), arkeologi git (`git log -S`, `git show`) di snapshot, kuantifikasi ulang dari inventaris (skrip `putaran2/r1/kuant.py`, `schema_types.py`), satu demo asyncio murni (`putaran2/r1/asyncio_interleave.py`), riset web sumber primer (§6, §13) |
| Tanpa | DB (tidak diperlukan), test suite aplikasi, perubahan repo |
| Keluaran mentah | `<folder-kerja-audit>/putaran2/r1/` (`kuant.out`, `schema_types.out`, `asyncio_interleave.out`, `unduhan/iai_penomoran.pdf`) |

**Penomoran.** Temuan baru = **R1-01…R1-16** (ditautkan ke E-xx). AM-10 sudah dipakai putaran 1
("pemeriksa & dokumen tidak mengikuti kode"), jadi **akar baru dimulai dari AM-11** (AM-11…AM-16).
Usulan keputusan pemilik = **R1-K1…R1-K8** (dipetakan ke K-xx bila ada).

**Sudah diperbaiki di repo kerja setelah snapshot (dicatat, tidak dilaporkan ulang sebagai terbuka):**
E-01/E-02/E-03 (akses dasbor, trip/GPS, bukti transfer di Media Library), B-01/A2-03 = E-06/E-07
(validasi pembayaran sebelum `$inc`, refund via `/payments` ditolak), B-02/E-19 (`dedupe_key` null),
E-20 (rule otomasi instalasi baru), E-21 (urutan seed/owner), kalender multi-hari. Di laporan ini temuan
tersebut hanya dipakai sebagai **bukti akar** (kapan & mengapa masuk), bukan sebagai masalah terbuka.
R1 tidak memverifikasi perbaikan tersebut (tidak membaca repo kerja).

---

## 0. Ringkasan untuk pemilik

**Pertanyaan R1:** mengapa 71 temuan putaran 1 bisa terjadi, dan seperti apa sistem ini seharusnya
menurut standar yang berlaku untuk data uang, dokumen legal, dan data pelanggan.

**Jawaban singkat.** Penyebabnya bukan kecerobohan di satu tempat. Ada lima lapis sebab yang saling
mengunci, dari lapisan teknis sampai cara proyek dikerjakan:

1. **Teknis — database tidak menjaga aturan apa pun.** 0 dari 78 koleksi punya validasi skema, 0 transaksi
   (Mongo standalone tidak mendukungnya), 0 dari 6 nomor dokumen bisnis/legal dilindungi indeks unik, dan indeks
   unik yang ada dibuat dalam blok yang ditandai "opsional". Semua aturan bergantung pada 372 titik tulis di 92
   berkas kode.
2. **Desain — tidak ada "satu pintu" per jenis data.** 95,7% data ditulis sebagai dict tangan, 58% langsung dari
   router. Status booking ditulis di 16 tempat (11 pembaruan tersebar di 7 berkas); angka "terbayar" ditulis dengan dua cara yang saling
   menimpa. Akibatnya tiap jalur punya kebijakan sendiri (contoh: 4 jalur pembatalan, hanya 1 yang membukukan uang).
3. **Desain/pengetahuan — anggapan keliru tentang konkurensi dan kegagalan.** Alat uji dan laporan audit lama
   menulis bahwa backend 1 worker membuat request "terserialisasi". Itu tidak benar untuk kode async, dan sudah
   pernah dibuktikan salah oleh audit B7 (16 request paralel → 13 booking ganda). Efek samping (event, WA, audit)
   dibuat "tidak boleh menggagalkan bisnis" tetapi tanpa antrean ulang, sehingga kegagalan hilang tanpa jejak.
4. **Proses — verifikasi memeriksa data contoh, bukan data nyata.** Gerbang mutu (`gate.sh`) dijalankan manual,
   tanpa CI, di atas seed demo yang **dinormalisasi dulu** sebelum diperiksa. Uji konkurensi hanya untuk 1 kasus.
   Perbaikan dikerjakan per gejala (jalur yang dilaporkan), bukan per kelas; dua perbaikan 2026-10-28 justru
   memasukkan temuan baru (E-08, E-20), dan temuan audit Juli (CAMP-RACE) masih terbuka.
5. **Organisasi — keputusan dasar tidak pernah diambil secara sadar.** Proyek dibangun oleh sesi agen AI
   bergantian; berkas memori proyek (register bug, handoff) hilang, riwayat git diringkas ke 1 commit,
   enam fase ditutup pada tanggal yang sama. Prioritas resmi adalah pertumbuhan (iklan, CRM, otomasi), sedangkan
   buku besar ditunda ("LATER"). Keputusan seperti "pakai transaksi?", "basis laba-rugi?", "berapa lama dokumen
   disimpan?" tidak pernah dibawa kepada Anda.

**Kematangan (0–4, §8).** Rata-rata sekarang **≈1,1** (ad hoc), target 12 bulan **3** (ditegakkan mesin &
dipantau). Area terlemah: **transaksi (0)**, **retensi (0)**, buku besar/periode (1), backup (1).

**Lima kesenjangan terbesar terhadap standar (§7):**
1. **Transaksi & daya tahan tulis** — standalone: tanpa transaksi, tanpa retryable writes, konfirmasi tulis hanya
   di memori (standar MongoDB: replica set untuk produksi).
2. **Buku besar, koreksi & periode** — tidak ada jurnal append-only, koreksi = hapus/ubah, tidak ada tutup buku;
   uang muka dicatat sebagai pendapatan, bukan liabilitas kontrak (PSAK 115, dulu PSAK 72; perlu dikonfirmasi konsultan).
3. **Constraint di database** — 0 validator, 0/6 nomor dokumen unik.
4. **Retensi & pemulihan** — dokumen keuangan bisa dihapus permanen; backup lokal 14 hari tanpa point-in-time,
   padahal dokumen dasar pembukuan wajib disimpan 10 tahun (UU KUP; perlu dikonfirmasi konsultan).
5. **Konkurensi, idempotensi & outbox** — 31,5% transisi status ber-CAS, 0 kontrol versi, kunci idempotensi
   hanya di 1 dari 11 jalur pembuat catatan uang, efek samping tanpa outbox.

**Yang diminta dari Anda:** 8 keputusan (§11), terpenting **R1-K1** (pindah ke replica set 1 node + jendela
pemeliharaan ±15 menit), **R1-K2** (standar akuntansi acuan → konsultan), **R1-K3/K4** (backup offsite, RPO/RTO),
**R1-K6** (aturan rilis: CI + review manusia untuk modul uang).

---

## 1. Batasan

- Tanpa DB: semua angka berasal dari inventaris (AST + boot in-process putaran 1) dan pembacaan kode. Heuristik CAS
  inventaris bersifat sintaktis (tidak menilai `matched_count`), sebagian tulisan dinamis (`$set: updates`) tidak
  terselesaikan.
- Arkeologi git terbatas: seluruh kode masuk di satu commit (d5775b9, 2026-10-16); sejarah Juni–Oktober direkonstruksi
  dari dokumen di repo (`docs/`, `memory/`, `test_reports/`). Tanggal penutupan fase di dokumen bisa berarti tanggal
  pembaruan dokumen, bukan tanggal kerja.
- Hal hukum/akuntansi/pajak **perlu dikonfirmasi ke konsultan**. Laporan ini menunjuk pasal dan prinsip, bukan opini hukum.
- Keamanan (R3), mesin status/relasi (R2), eksperimen non-happy (R4), dan desain multi-unit (R5) tidak dikerjakan.

---

## 2. Kuantifikasi (snapshot 9e4bb3d)

Sumber: `inventaris/*.json` + `putaran2/r1/kuant.out`, `schema_types.out` + grep (perintah dapat diulang).

| # | Ukuran | Nilai | Catatan / sumber |
|---|---|---|---|
| Q1 | Situs tulis aplikasi | **372** di **92** berkas; **215 (58%) di `routers/`** | AD-8 "router thin + service layer" (`docs/02_ARCHITECTURE.md:31`) tidak tercermin di kode |
| Q2 | Dokumen tulis dari dict tangan | **313/327 = 95,7%** (296 penuh + 17 sebagian); model Pydantic 8 (2,4%); campuran 5 (1,5%) | `write_sites.json` |
| Q3 | Validator skema DB | **0 / 78** koleksi | `collections.json` (`validator: None` semua) |
| Q4 | Transaksi DB | **0** (`start_session`/`with_transaction`/`start_transaction`: 0 hasil di `backend/`, `scripts/`, `deploy/`) | `deploy/docker-compose.yml:3-5` standalone |
| Q5 | Situs non-insert ber-CAS | **74/275 = 26,9%**; filter hanya `id`: 177 (64,4%) | inventaris §1 |
| Q6 | Situs update yang menulis field status, ber-CAS | **34/108 = 31,5%**; 13 field status kritis: **26/53** | `kuant.out` |
| Q7 | Kontrol versi (optimistic concurrency) | **0** situs memfilter field versi | `kuant.py` (`filter_has_version`) |
| Q8 | Penulis per field kritis (situs update + insert) | `bookings.status` **16** (11 update di 7 berkas, semua ber-CAS + 5 insert) · `bookings.payment_status` **10** (5+5; 2/5 CAS) · `bookings.paid_amount` **8** (3 update di 2 berkas dengan **dua semantik**: `$inc` dan timpa-ulang; +5 insert) · `invoices.status` **7** (5 update di 4 berkas; 3 CAS) · `trips.status` **6** (4 update CAS + 2 insert) | `kuant.out` |
| Q9 | Status kritis tanpa CAS sama sekali | `subcharters.status` 0/3 · `maintenance_records.status` 0/3 · `quotations.status` 0/2 · `drivers.status` 0/5 · `payment_proofs.status` 0/2 · `bookings.proof_status` 0/3 | `kuant.out` |
| Q10 | Salinan daftar status (registri) per field | `bookings.status` **15** registri (8 backend, 7 frontend) dengan himpunan berbeda; `trips.status` 6; `maintenance_records.status` 6; `invoices.status` 5; `driver_payouts.status` 5 | `status_literals.json` |
| Q11 | Literal status yang ditulis | `bookings.status` 6 nilai (`draft` ada di 9 registri tetapi tak pernah ditulis); `invoices.status` 5; `trips.status` 4 literal + `on_trip` dinamis | `status_literals.json` |
| Q12 | Koleksi uang/legal dengan indeks unik **kunci bisnis** | **1/13** (`driver_fee_entries.trip_id`); dengan indeks unik apa pun (termasuk token/idempotensi teknis): 3/13 | `collections.json` |
| Q13 | Nomor dokumen bisnis/legal ber-indeks unik | **0/6** (`bookings.code`, `invoices.number`, `payments.receipt_no`, `quotations.number`, `subcharters.code`, `counters.id`) | E-12 |
| Q14 | Koleksi dengan indeks unik (selain `_id`) | 29/78; kelompok pemasaran/CMS/media (fase Agustus–September) **14/23 = 61%** vs koleksi lain **15/55 = 27%** | `collections.json`; menunjukkan pola baik datang belakangan dan tidak di-retrofit |
| Q15 | Field uang di skema input API | **37/37 bertipe `float`** (0 `int`, 0 `Decimal`) | `schema_types.out` |
| Q16 | Field tanggal/waktu di skema input API | **≈55/55 bertipe `str`** (0 `datetime`/`date`) | `schema_types.out` (62 cocok nama, 7 positif palsu: `assigned_to`, `period_type`) |
| Q17 | Pemotongan string ISO `[:10]`/`[:7]`/`[:4]` vs helper tanggal bisnis | **50** situs memotong vs `business_date`/`BUSINESS_TZ` dirujuk **19×** di luar `services/geo.py` | grep `routers/`, `services/` |
| Q18 | Jalur POST ERP pembuat catatan uang yang menerima kunci idempotensi | **1/11** (`/payments`); publik: submit booking & lead landing | `routes.json`; `schemas.py:292` |
| Q19 | `except Exception` di routers/services/server.py | **143**, ≥62 hanya `logger.warning`/`pass` (hitungan grep kasar) | efek samping fail-open |
| Q20 | Pemanggilan `emit` / `record` (audit) | 37 / 173 situs, semuanya di luar transaksi bisnis | `services/events.py:80-117`; `services/audit.py:62-87` |
| Q21 | Uji otomatis | 61 berkas uji; 12 berkas (termasuk skrip) memakai eksekusi paralel; **0** uji berbasis properti; **tidak ada CI** (`.github/` tidak ada; hanya `.emergent/emergent.yml`) | `ls`, grep |
| Q22 | Gerbang mutu | 46 baris di `memory/GATE_RECEIPT.md`; uji konkurensi gate = **1 kelas** (bayar-lebih) | `scripts/gate.sh:68-145`; `scripts/verify_concurrency.py` |
| Q23 | Keputusan arsitektur tertulis | 9 (AD-1…AD-9), **0** tentang transaksi, constraint, buku besar, tanggal bisnis, retensi | `docs/02_ARCHITECTURE.md:21-32` |
| Q24 | Riwayat git | 16 commit; seluruh kode (1.055 berkas, 201 `.py` backend) masuk di **d5775b9** (2026-10-16); 1 PR | `git ls-tree` per commit |

---

## 3. Arkeologi: kapan dan bagaimana tiap kelas masalah masuk

### 3.1 Garis waktu (direkonstruksi dari dokumen & git)

| Waktu | Peristiwa | Kelas yang masuk / dipertahankan | Bukti @ 9e4bb3d |
|---|---|---|---|
| ≤ Juni 2026 (Phase 0–7) | Fondasi: AD-1…AD-9. **AD-6** menyimpan waktu sebagai string ISO dengan alasan "hindari `datetime not JSON serializable`" — alasan serialisasi, bukan pemodelan domain. Mongo tanpa constraint; penomoran `max+1` | AM-1, AM-5, AM-7 | `docs/02_ARCHITECTURE.md:29`; `docs/AUDIT_REPORT_2026-06-28.md:103,156` |
| 2026-06-28 | Audit "Agent E2": usul counters atomik (A2/S6). Bukti penutupan: "8 booking + 5 invoice konkuren → semua nomor unik" — **tanpa indeks unik** | E-12 bertahan sejak awal | `docs/AUDIT_REPORT_2026-06-28.md:179,219`; `backend/services/counters.py:18-26` |
| 2026-06-30 | **E0–E5 tercatat "SELESAI & TERVERIFIKASI" pada tanggal yang sama** (event bus E1, CRM E2, dispatch E3, BI E4, finance automation E5). E1: `emit` "tak pernah raise", diproses sinkron. E5: P&L kas, sinkron status invoice | AM-6, AM-15; E-09, E-15, E-19 (kelas) | `docs/ERP_TRANSFORMATION_PLAN.md:181-245`; `backend/services/events.py:80-117` |
| Juni–Juli 2026 | Tesis rencana: sistem = "System of Record yang sangat rapi"; prioritas = growth; keputusan terkunci "Fokus sekarang = MARKETING … & OPERASIONAL". Analisis ERP: jurnal kas/bank = **LATER** | AM-16 (organisasi) | `docs/ERP_TRANSFORMATION_PLAN.md:11,289`; `docs/ERP_ANALYSIS.md:138` |
| Juli 2026 (putaran audit 1–5) | **B7**: 16 POST paralel → 13 booking ganda (pada uvicorn 1 worker). Perbaikan dipilih "lock-free, cocok untuk MongoDB standalone" — infrastruktur tidak dipertanyakan | AM-3 (transaksi tak pernah diputuskan), AM-12 | `docs/AUDIT_REPORT.md:190-226` |
| Juli 2026 (putaran 6) | PAY-RACE, DISP-RACE, CAMP-RACE ditemukan; CAMP-RACE "⏳ Belum" | E-37 masih terbuka di snapshot | `docs/AUDIT_REPORT_ROUND6.md:403-411` |
| Juli 2026 (putaran 11–12) | RC-MATRIX-A: kunci armada diseragamkan di 7 jalur; dimensi sopir & jalur non-router tidak; kesimpulan "verifikasi race memakai uji sekuensial … (uvicorn single-worker)"; ID-RACE → unik `customers.phone_normalized` | E-24; AM-11 (keyakinan single-worker) | `docs/AUDIT_REPORT_ROUND11.md:39,247,330`; `scripts/forensic_repro.py:149` |
| Juli 2026 (E16–E21, E26, E27) | Sub-charter (E16), reschedule (E17), hold/DP-gate + **penyapu** (E18), booking publik + **batal mandiri** (E19), rombongan (E20), **pembukuan pembatalan + refund sebagai payment negatif** (E21, hanya jalur admin; rincian di `memory/HANDOFF_E21_REFUND.md` — berkas tidak ada) | E-05, E-10, C-04; AM-6, AM-14 | `backend/schemas.py:143-144`; `docs/03_DATA_MODEL.md:53,59`; `backend/backend_test_e17_e18_e19.py` |
| Agustus 2026 (F1–F8, booking UI v2) | Outbox konversi idempoten (`conversion_events` unik `(provider, event_key)`, retry/backoff/dead), unik `landing_pages.slug`, `leads.lp_dedupe_key`, dsb. **Pola yang benar** — tetapi hanya di modul pemasaran | Q14: 61% vs 27% | `docs/03_DATA_MODEL.md:199`; `backend/services/conversions.py:310-366` |
| September 2026 | Sesi CMS/media; "sinkron ulang dari" repo lain; folder `memory/` tinggal `PRD.md` (INVARIANTS, BUG_REGISTRY, SESSION_HANDOFF, HANDOFF_E21 hilang) | AM-16 | `memory/PRD.md`; `memory/INVARIANTS.md:3-6` |
| 2026-10-16 | Impor ke repo ini: 1.055 berkas dalam satu commit (d5775b9); 0026fcb kosong | riwayat tidak dapat ditelusuri (R1-15) | `git ls-tree` |
| 2026-10-28 | 5 commit perbaikan "dari audit" (39–76 berkas per commit). Memperkenalkan `post_cancellation` (dipasang hanya di jalur admin), `fee_status` partial/sent (**E-08**), `SYNC_ADDED_RULES` (**E-20**), `business_date` (dipakai sebagian), unik fee per trip (blok try terpisah). Penyapu hold disentuh (bukti pending, kuota promo) **tanpa** menangani uang. "gate 47/47 hijau" | AM-12, AM-13 (R1-06) | `git log -S` (§3.2) |
| 2026-10-29 | Merge PR #1 → 9e4bb3d | — | `git log` |

### 3.2 Bukti `git log -S` (snapshot)

| String | Commit pertama yang memuat | Arti |
|---|---|---|
| `index opsional; jangan gagalkan boot` | d5775b9 (impor) | blok indeks tunggal "opsional" sudah ada sebelum impor (E-25) |
| `single-worker` | d5775b9 | keyakinan konkurensi sudah ada di alat verifikasi sebelum impor |
| `_status_from_paid` | d5775b9 | mesin sinkron yang menurunkan invoice lunas (E-09) berasal dari E5 |
| `def post_cancellation` | **72dbe07** (2026-10-28) | pembukuan batal dipusatkan dalam service, tetapi hanya dipanggil `cancel_booking` |
| `fee_status` | **72dbe07** | status invoice denda "jujur" tanpa jalur bayar → **E-08 diperkenalkan perbaikan** |
| `business_date` | **72dbe07** | helper SSOT tanggal WIB dibuat, tidak diterapkan ke laporan/penomoran/dispatch (E-26, E-27) |
| `driver_fee_entries.create_index` | **72dbe07** | penulis tahu masalah blok try (membuat try terpisah) tetapi tidak membenahi blok besar (E-25) |
| `SYNC_ADDED_RULES`, `def sync_system_rules`, `OPEN_STATUS` | **cdca053** (2026-10-28) | migrasi rule otomasi heuristik → **E-20 diperkenalkan perbaikan** |

Diff 72dbe07 pada `backend/services/notifications.py` menambah pengecualian `proof_status == "pending"` dan pelepasan
kuota promo pada penyapu hold, tetapi tidak menyentuh kasus "sudah bayar sebagian" → E-05 bertahan setelah jalur itu
diedit. Komentar `backend/services/booking_cancel.py:9` ("dulu hanya pembatalan pelanggan & hold hangus yang
melepasnya") menunjukkan penulis menyadari ketiga jalur pembatalan, tetapi menyelaraskan **kuota promo** saja, bukan uang.

### 3.3 Apa yang DIJAGA gate dan apa yang TIDAK

| Dijaga (`scripts/gate.sh:68-145`) | Tidak dijaga sama sekali |
|---|---|
| RBAC rute/endpoint & matriks (INV-RBAC-01…06), cakupan auth (INV-AUTH-01) | keberadaan **indeks unik** untuk kunci bisnis (kecuali `customers.phone_normalized`, INV-IDENT-01) |
| batas numerik `ge/gt` (INV-NUM-01), panjang string (INV-STR-01) | **tipe** uang/tanggal (float vs int; string vs Date) |
| kunci armada bila router memanggil pencari bentrok (INV-RACE-01) | CAS pada transisi status selain booking; pencari bentrok **di dalam** kunci (E-24); jalur di `services/` |
| bayar-lebih paralel (RC-01, satu kasus) | konkurensi kelas lain (konversi penawaran, sub-charter, kampanye, payroll PATCH, trip ganda) |
| harga & booking publik (INV-PRICE-01/02, INV-BOOK-02), FK/enum dari luar (INV-REF-01/02) | idempotensi jalur uang selain `/payments`; reuse kunci dengan payload berbeda |
| invarian data INV-1…26 **pada seed bersih** (`seed_reset.sh`) | invarian pada **data produksi**; rekonsiliasi harian |
| siklus hidup CMS, media, tema, iklan, konsentimen, rahasia | pengiriman event/otomasi (E-19 lolos), instalasi segar tanpa seed (E-20/E-21 lolos) |
| — | penghapusan dokumen keuangan, kunci periode, backup/restore, migrasi data, retensi |

---

## 4. Rantai sebab per akar (5-whys, teknis → desain → proses → organisasi)

### 4.0 Ringkasan Ishikawa

| Kategori | Sebab utama | AM |
|---|---|---|
| **Mesin** (infrastruktur/DB) | Mongo standalone (tanpa transaksi, retryable writes, oplog/backup PIT), log mongod dibuang, backup lokal | AM-3, AM-9 |
| **Material** (data & tipe) | uang `float` di API, tanggal `str`, status tanpa enum tunggal, salinan tanpa kebijakan | AM-5, AM-7, AM-8 |
| **Metode** (desain) | DB pasif tanpa constraint; tanpa lapisan agregat; efek samping fail-open; buku besar tidak ada | AM-1, AM-2, AM-6, AM-14, AM-15 |
| **Pengukuran** (verifikasi) | gate di atas seed yang dipoles; uji 1 kasus konkurensi; tanpa CI; tanpa rekonsiliasi produksi | AM-10, AM-13 |
| **Manusia/pengetahuan** | keyakinan "1 worker = serial"; perbaikan per gejala | AM-11, AM-12 |
| **Organisasi/lingkungan** | sesi agen AI bergantian, memori proyek hilang, fase ditutup cepat, prioritas growth, tanpa pemilik data & ADR | AM-4, AM-16 |

### 4.1 Akar lama, diperdalam

**AM-1 — Invarian tidak dijadikan constraint DB** (E-10, E-12, E-17, E-19, E-25, E-47, E-48, E-55, E-56, E-57, E-67, E-71)
- *Teknis:* 0 validator (Q3); 0/6 nomor dokumen unik (Q13); `counters` di-upsert tanpa unik `id` (`backend/services/counters.py:20-25`); seluruh `create_index` startup dalam satu `try` "opsional" (`backend/server.py:213-309`, komentar `:308`).
- *Desain:* invarian didefinisikan sebagai **pemeriksaan pasca-kejadian** — judul tabelnya sendiri "di-enforce `verify_data_integrity.py`" (`docs/03_DATA_MODEL.md:154`), termasuk INV-8 "unik" (`:164`) yang tidak punya indeks. Indeks diperlakukan sebagai alat performa (`docs/13_ARCHITECTURE_BEST_PRACTICES.md` §3 "Index pada field query panas"), bukan sebagai penegak aturan.
- *Proses:* tiap insiden menambah satu indeks (ID-RACE → `customers.phone_normalized`; B9 → `payments.idempotency_key`; 72dbe07 → `driver_fee_entries.trip_id`), tetapi kelasnya (semua kunci bisnis) tidak pernah diinventaris. Aturan pertumbuhan (`docs/07_ENGINEERING_GUARDRAILS.md` §7; `docs/03_DATA_MODEL.md` §4) mewajibkan menambah **pemeriksa**, bukan **constraint**.
- *Organisasi:* fase pemasaran (Agustus) memakai unik di 61% koleksinya, inti (Juni) 27% (Q14) — tidak ada pemilik arsitektur data yang menyeragamkan pola lintas fase.

**AM-2 — Transisi status cek-lalu-tulis tanpa CAS** (E-10, E-14, E-22, E-24, E-37, E-42, E-60) — **dikoreksi sebagian**
- *Koreksi:* untuk `bookings.status` semua 11 situs update **sudah ber-CAS** (Q8). Masalah booking bukan CAS, melainkan **kebijakan per jalur** (lihat AM-14). Kekurangan CAS nyata ada di sub-charter, perawatan, penawaran, sopir, bukti bayar (Q9) — modul di luar "jalur inti" yang dijaga gate.
- *Teknis:* 31,5% situs status ber-CAS (Q6); 0 kontrol versi (Q7).
- *Desain:* tidak ada fungsi transisi per agregat; status ditulis langsung dari router (Q1, Q8).
- *Proses:* CAS diterapkan setelah balapan **terbukti** di satu jalur (RC-01, B7, PAY-RACE); jalur lain dianggap aman karena "single-worker" (AM-11) dan tidak ada uji paralel generik (Q21).

**AM-3 — Tanpa transaksi & tanpa kompensasi** (E-06, E-25, E-64, C-04; R1-01, R1-09)
- *Teknis:* `mongo:7` standalone (`deploy/docker-compose.yml:3-5`); klien default (`backend/db.py:15`).
- *Desain:* operasi multi-dokumen berurutan (`$inc` → validasi → insert → audit → event) dengan kompensasi hanya untuk `DuplicateKeyError` (`backend/routers/payments.py:89-102`).
- *Proses:* keterbatasan standalone **sudah dikenali** di audit B7 ("MongoDB di sini standalone (tanpa transaksi)", `docs/AUDIT_REPORT.md:195`), tetapi responsnya adalah mengakali di aplikasi ("lock-free, cocok untuk MongoDB standalone", `:206`) — infrastruktur tidak pernah dijadikan keputusan.
- *Organisasi:* topologi diwarisi dari templat platform (`.emergent/emergent.yml`: image `fastapi_react_mongo_shadcn_base_image…`) dan diteruskan ke compose produksi; tidak ada ADR (Q23) dan tidak ada pertanyaan ke pemilik (K-13 baru muncul di putaran 1 audit ini).

**AM-4 — Otorisasi per-route ad hoc + penyimpanan serba guna** (E-01…E-04, E-16, E-17, E-30, E-63, E-70)
- *Teknis/Desain:* scope baris dipanggil per handler (5 handler, inventaris §1); Media Library menampung aset CMS sekaligus bukti keuangan.
- *Proses:* RBAC dijaga gate statik per router (INV-RBAC), tetapi router baru yang lahir di fase lain (trips/locations/dashboard) lolos; scope data tidak berada di lapisan data (lihat AM-14).
- *Organisasi:* fitur ditambahkan "aditif per fase" dengan menggunakan ulang komponen terdekat (Media Library) tanpa klasifikasi data (publik/internal/keuangan/PII). Detail keamanan = R3.

**AM-5 — Tanggal bisnis WIB tidak dimodelkan** (E-18, E-26, E-27, E-45, E-66; R1-10)
- *Teknis:* 50 situs memotong string ISO UTC (Q17); `parse_iso` menafsirkan tanggal-saja/naif sebagai UTC (`backend/services/geo.py:39-55`).
- *Desain:* AD-6 memilih string ISO demi kemudahan serialisasi (`docs/02_ARCHITECTURE.md:29`); tidak ada konsep "tanggal bisnis" terpisah dari "instan" (RFC 3339 §4 vs kebutuhan periode lokal).
- *Proses:* helper `business_date` baru dibuat 2026-10-28 (72dbe07) untuk harga/promo saja; tidak ada penjaga yang melarang `[:10]` pada field waktu.
- *Organisasi:* bisnis beroperasi di WIB, tetapi aturan "bulan/tahun buku = WIB" tidak pernah dirumuskan sebagai kebutuhan (tidak ada di PRD/ADR).

**AM-6 — Keuangan tanpa buku besar, periode, dan alur reversal** (E-05, E-07, E-08, E-09, E-13, E-15, E-38…E-41, E-43, E-44, E-46, E-54, E-68)
- *Contoh 5-whys (E-05, DP menggantung):* (1) penyapu hold membatalkan tanpa refund/denda → (2) pembukuan pembatalan hanya ada di `post_cancellation`, dipanggil jalur admin saja → (3) tidak ada satu fungsi transisi "batal"; 4 jalur menulis status sendiri → (4) fitur ditambahkan per fase (E18 penyapu, E19 batal publik, E21 pembukuan) dan fase belakangan tidak me-retrofit yang lebih dulu; perbaikan 72dbe07 menyentuh penyapu untuk gejala yang dilaporkan (bukti pending, promo) → (5) invarian domain "batal ⇒ uang diselesaikan" tidak pernah ditulis di `docs/03_DATA_MODEL.md` §3, dan kebijakan uang saat batal (K-01) tidak pernah diputuskan pemilik.
- *Teknis:* `paid_amount` = angka yang ditimpa banyak jalur (Q8); koreksi = hapus/ubah baris (E-13).
- *Desain:* "E21 Ledger" = refund sebagai payment negatif (`docs/03_DATA_MODEL.md:59`) — langkah awal buku besar, tetapi tanpa akun, tanpa pasangan debit/kredit, tanpa periode, dan bercampur dengan `paid_amount` `$inc`.
- *Proses/organisasi:* jurnal ditunda "LATER" (`docs/ERP_ANALYSIS.md:138`); target D6 adalah **laporan** (P&L komprehensif, cashflow, forecast — `docs/ERP_TRANSFORMATION_PLAN.md:98-102`), dibangun di atas data tanpa buku besar. Basis laba-rugi tidak pernah dikonsultasikan dengan akuntan.

**AM-7 — Validasi format/enum di tepi lemah** (E-06, E-07, E-19, E-23, E-28, E-29, E-45, E-50, E-58, E-59; R1-10, R1-12)
- *Teknis:* 37/37 uang `float`, ≈55/55 tanggal `str` (Q15, Q16); enum dikoersi diam-diam.
- *Desain:* Pydantic dipakai sebagai "penyaring batas" (INV-NUM-01 hanya `ge=`), bukan sebagai **model domain** yang juga menentukan bentuk dokumen DB (Q2: 2,4% dari model).
- *Proses:* gate memeriksa ada/tidaknya `ge=`/`max_length`, bukan tipe.

**AM-8 — Salinan/turunan tanpa kebijakan penyegaran** (E-11, E-31…E-34, E-49, E-51…E-53, C-12)
- *Desain:* tidak ada klasifikasi field: *snapshot legal* (beku), *cache* (diturunkan, boleh dibangun ulang), *sumber kebenaran*. `trips.revenue` ditulis 2× saat insert, 0× saat update (Q8).
- *Proses:* RC-6 "snapshot putus" di taksonomi (`docs/07_ENGINEERING_GUARDRAILS.md` §2) hanya mengenal snapshot **kosong**, bukan snapshot **basi**.

**AM-9 — Bawaan konfigurasi & deploy tidak aman/tidak lengkap** (E-20, E-21, E-35, E-36, E-61, E-65; R1-07, R1-08)
- *Diperdalam:* selain secret & seed, **lapisan pemulihan** juga bawaan templat: backup `mongodump --db` lokal 14 hari (`deploy/backup.sh:10,36-38`), log mongod ke `/dev/null` (`deploy/docker-compose.yml:5`), update lanjut walau backup gagal (`deploy/update.sh:21`), health check = `GET /api/` (`deploy/docker-compose.yml:45`).
- *Proses:* migrasi data berupa skrip manual yang tidak ikut image (`deploy/Dockerfile.backend:19-23`) atau heuristik di startup (`backend/server.py:310-328`) — tanpa catatan versi.

**AM-10 — Pemeriksa & dokumen tidak mengikuti kode** (E-62, E-69) — diperdalam di AM-13.

### 4.2 Akar baru

**AM-11 — Model mental konkurensi keliru: "backend 1 worker = request terserialisasi"** (E-10, E-22, E-24, E-37, E-42, E-55, E-56; R1-01, R1-04)
- *Teknis:* handler `async` berhenti di setiap `await` ke Mongo; event loop menjalankan request lain di sela itu. Demo murni `putaran2/r1/asyncio_interleave.py` (satu proses, satu loop): dua "konversi" cek-lalu-tulis → `['A: 200', 'B: 200']`, dua booking. Eksperimen B E5 membuktikan hal yang sama pada aplikasi nyata (konversi penawaran 200/200).
- *Desain:* karena dianggap serial, cek status di Python + `update_one({"id"})` dianggap cukup (Q5: 64,4% filter hanya `id`).
- *Proses:* keyakinan tertulis di alat verifikasi (`scripts/verify_concurrency.py:7`), alat forensik (`scripts/forensic_repro.py:149` "TIDAK TERBUKTI (single-worker serialize)") dan laporan audit (`docs/AUDIT_REPORT_ROUND11.md:330`). "Tidak terbukti" dibaca sebagai "aman".
- *Organisasi:* bukti sebaliknya **sudah ada** (B7: 13 dari 16 booking ganda, `docs/AUDIT_REPORT.md:200-204`) tetapi tidak menjadi pengetahuan tetap proyek (lihat AM-16).

**AM-12 — Perbaikan per instans, bukan per kelas** (E-05, E-08, E-20, E-24, E-26, E-27, E-37; R1-05, R1-06)
- *Teknis:* pola yang benar ada, tetapi lokal: CAS di `bookings.status` (11/11) vs sub-charter 0/3; unik di pemasaran 61% vs inti 27%; outbox di `conversions` saja; `business_date` dipakai 19× vs 50 potongan string; `post_cancellation` di 1 dari 4 jalur batal.
- *Desain:* tidak ada lapisan bersama tempat pola itu bisa dipasang sekali (AM-14), sehingga setiap perbaikan harus diulang per jalur.
- *Proses:* perbaikan diukur dengan "jalur yang dilaporkan lulus" + tes regresi untuk jalur itu; tidak ada langkah "cari semua situs sekelas" (contoh: `grep` situs `status` tanpa CAS). Register temuan tidak hidup: CAMP-RACE (Juli) masih terbuka; `memory/BUG_REGISTRY.md` dirujuk 11 berkas tetapi tidak ada.

**AM-13 — Verifikasi berbasis seed bersih & happy path, tanpa CI dan tanpa rekonsiliasi produksi** (E-06, E-12, E-19, E-20, E-59, E-69; R1-03, R1-06, R1-13)
- *Teknis:* `seed_reset.sh:20` menjalankan `migrate_money_to_int.py || true` **sebelum** `verify_data_integrity.py` (`:29`); INV-11 memeriksa pecahan, bukan tipe (`scripts/verify_data_integrity.py:137-141`); pemeriksa "WAJIB jalan di DB BERSIH" (`:5`); error di uji konkurensi = SKIP dengan rc 0 (`scripts/verify_concurrency.py:144-147`).
- *Desain:* Definition of Done = "Invarian valid pada seed bersih" (`docs/07_ENGINEERING_GUARDRAILS.md:112`); tes menegaskan perilaku perbaikan, bukan invarian ujung-ke-ujung (contoh `backend/tests/test_flow_fixes.py:197` mengunci invoice denda berstatus `sent` tanpa menguji bahwa ia bisa dilunasi → E-08).
- *Proses:* gate dijalankan manual oleh sesi agen dan dibuktikan dengan receipt yang ditulis gate sendiri; tidak ada CI (Q21). Postmortem proyek sendiri mencatat "Tes lama hanya menguji happy-path (coverage 46%)" (`docs/15_POSTMORTEM_AND_MITIGATION.md:41`).
- *Organisasi:* "~96% confidence" dinyatakan sendiri (`docs/15_POSTMORTEM_AND_MITIGATION.md` §0) tanpa pengukuran independen.

**AM-14 — Tidak ada lapisan domain/agregat & akses data terpusat** (E-05, E-09, E-11, E-32, E-41, E-54; R1-01, R1-11)
- *Teknis:* 372 situs tulis di 92 berkas, 58% di router (Q1); 95,7% dict tangan (Q2); `bookings.status` 16 penulis/7 berkas; `paid_amount` dua semantik (R1-01); 15 salinan himpunan status booking (Q10).
- *Desain:* AD-8 "router thin + service layer" tidak ditegakkan; tidak ada repository yang satu-satunya boleh menulis koleksi uang, tidak ada tabel transisi status tunggal.
- *Proses:* fitur "aditif per fase" menambah jalur tulis baru di router baru (E16–E21), dan karena tidak ada titik pusat, setiap fase memutuskan efek sampingnya sendiri.

**AM-15 — Efek samping fail-open tanpa jaminan pengiriman** (E-19, E-25, E-64; R1-02, R1-14)
- *Teknis:* `emit` "tak pernah raise", menulis `processed: False` lalu memprosesnya inline; tidak ada pembaca/pemulih event yang belum diproses (`backend/services/events.py:84-113`); otomasi menjalankan aksi (kirim WA) **sebelum** mencatat klaim idempotensi `automation_runs` (`backend/services/automation.py:206-232`); audit ditelan (`backend/services/audit.py:86-87`); indeks "opsional" (`backend/server.py:308`).
- *Desain:* prinsip "otomasi tidak boleh menggagalkan bisnis" benar, tetapi pasangannya (antrean tahan-ulang + alarm) tidak dibuat — padahal sudah ada di modul konversi iklan (outbox `conversion_events` dengan retry/dead).
- *Proses:* kegagalan hanya `logger.warning` (Q19) ke stdout tanpa pemantauan (R1-13).

**AM-16 — Proyek dikerjakan sesi agen AI bergantian dengan memori yang tidak tahan lama; keputusan non-fungsional tidak pernah diangkat ke pemilik** (akar organisasi untuk AM-1, AM-3, AM-6, AM-11, AM-12)
- *Bukti:* postmortem proyek menyebut akar sistemik #1 "Konteks hilang antar-sesi AI" (`docs/15_POSTMORTEM_AND_MITIGATION.md:35`). Mitigasinya bergantung pada berkas `memory/` — yang kemudian hilang sendiri: `INVARIANTS.md` "hilang dari repo saat sinkron ulang" dan dipulihkan 2026-10-28 (`memory/INVARIANTS.md:3-6`); `BUG_REGISTRY.md`, `SESSION_HANDOFF.md`, `HANDOFF_E21_REFUND.md` tetap tidak ada padahal Definition of Ready mewajibkan membacanya (`docs/16_DEV_LIFECYCLE_SOP.md:31`). Riwayat git diringkas ke satu commit (Q24). Enam fase ditutup pada tanggal yang sama (`docs/ERP_TRANSFORMATION_PLAN.md:181-247`). Sembilan ADR, nol tentang integritas data (Q23).
- *Organisasi:* prioritas eksplisit = growth (`docs/ERP_TRANSFORMATION_PLAN.md:289`); fondasi akuntansi ditunda. Tidak ada peran pemilik data (DAMA: *data owner/steward*) untuk keuangan; keputusan seperti transaksi DB, basis laba-rugi, retensi, kebijakan uang saat batal tidak pernah dibawa kepada pemilik sampai audit ini (K-01, K-03, K-05, K-13).
- *Dampak:* pengetahuan yang pernah benar (B7 membuktikan race; outbox konversi; unik di pemasaran) tidak terbawa ke sesi berikutnya; bukti sebaliknya ditimpa keyakinan lama.

---

## 5. Temuan baru R1

| ID | Temuan | Sev | Verifikasi | Terkait | Bukti @ 9e4bb3d |
|---|---|---|---|---|---|
| R1-01 | `bookings.paid_amount` punya **dua semantik penulis**: reservasi atomik `$inc` (anti bayar-lebih) dan **timpa-ulang** dari Σpayments tanpa CAS (`recompute_booking_payment`, dipanggil saat trip selesai, booking selesai, refund batal). Komentar kode sendiri mengakui bahaya ini di jalur bayar, tetapi mengizinkan "jalur lain". Interleaving: `$inc` (bayar) → agregasi Σ (recompute) → insert payment (bayar) → `$set` (recompute) ⇒ `paid_amount < Σpayments`, `payment_status` salah, dan penjaga bayar-lebih membaca angka rendah. Kompensasi `DuplicateKeyError` membaca lalu menulis `payment_status` non-atomik | Sedang | **dugaan** (jalur kode jelas; tidak dieksekusi paralel) | E-06 (kelas), C-05; AM-3, AM-11, AM-14 | `backend/routers/payments.py:58-69,95-100,103-106`; `backend/services/finance.py:41-52`; pemanggil `backend/services/trips.py:237`, `backend/routers/booking_lifecycle.py:173`, `backend/services/booking_cancel.py:50` |
| R1-02 | **Efek samping fail-open tanpa outbox**: event ditandai `processed: False` tetapi tak ada pemulih (crash di antara insert dan proses = otomasi hilang permanen); otomasi menjalankan aksi (WA) sebelum klaim `automation_runs.dedupe_key` (bila nanti ada retry, WA terkirim ganda; bila crash setelah kirim, tak ada catatan) | Sedang | terverifikasi (kode; grep pembaca `processed`: 0) | E-19, E-64, E-25; AM-15 | `backend/services/events.py:84-113`; `backend/services/automation.py:206-232` |
| R1-03 | **Gerbang integritas memeriksa data yang sudah dipoles dan hanya seed**: normalisasi uang dijalankan sebelum pemeriksaan (`|| true`); INV-11 meloloskan `double` bernilai bulat dan tak mencakup add-on, sub-charter, penawaran, pelunasan mitra, fee sopir; error uji konkurensi dihitung SKIP rc 0; gate runtime di-SKIP bila backend mati, receipt tetap bisa "HIJAU" | Sedang | terverifikasi | E-59, E-69; AM-10, AM-13 | `scripts/seed_reset.sh:20,29`; `scripts/verify_data_integrity.py:5,137-168`; `scripts/verify_concurrency.py:144-147`; `scripts/gate.sh:146-168,185-191` |
| R1-04 | **Keyakinan "single-worker = serial" tertulis di alat verifikasi & laporan audit** dan dipakai untuk menyimpulkan "race tidak terbukti"; dibantah B7 (2026-07), eksperimen B E5, dan demo `asyncio_interleave.py` | Sedang | terverifikasi (teks) + demo diulang | E-10, E-22, E-37, E-42, E-55, E-56; AM-11 | `scripts/verify_concurrency.py:7`; `scripts/forensic_repro.py:149`; `docs/AUDIT_REPORT_ROUND11.md:330`; pembanding `docs/AUDIT_REPORT.md:200-204` |
| R1-05 | **Temuan audit lama tanpa register hidup**: CAMP-RACE (putaran 6, "⏳ Belum") masih terbuka sebagai E-37; RC-MATRIX-A ditutup hanya untuk dimensi armada → E-24; `BUG_REGISTRY.md` dirujuk 11 berkas tetapi tidak ada | Sedang | terverifikasi | E-24, E-37, E-62; AM-12, AM-16 | `docs/AUDIT_REPORT_ROUND6.md:411`; `docs/AUDIT_REPORT_ROUND11.md:39,247`; `docs/16_DEV_LIFECYCLE_SOP.md:31` |
| R1-06 | **Perbaikan memasukkan/menyisakan temuan karena tes menegaskan perbaikan, bukan invarian**: cdca053 memperkenalkan E-20; 72dbe07 memperkenalkan E-08 dan tesnya mengunci perilaku itu; 72dbe07 mengedit penyapu hold tanpa kasus uang (E-05; tes `:319` hanya promo & bukti) | Sedang | terverifikasi (`git log -S`, `git show`) | E-05, E-08, E-20; AM-12, AM-13 | `backend/tests/test_flow_fixes.py:197,319`; §3.2 |
| R1-07 | **Migrasi data tak berversi & tak dikirim ke produksi**: 5 skrip `scripts/migrate_*.py` tidak disalin ke image; migrasi startup heuristik tanpa catatan versi (`sync_system_rules`, backfill fee); `migrate_site_pages_seed.py` dirujuk dokumen tetapi tidak ada | Sedang | terverifikasi | E-20, E-45, E-59; AM-9, AM-13 | `deploy/Dockerfile.backend:19-23`; `backend/server.py:310-328`; `docs/PLAN_ARCHIVE_BOOKING_UI_2026-08-13.md:404` |
| R1-08 | **Pemulihan data tidak memenuhi kebutuhan catatan wajib simpan**: `mongodump --db` tanpa `--oplog` (bukan snapshot satu titik waktu saat ada tulisan; standalone tak punya oplog), disimpan di disk VPS yang sama, retensi 14 hari, tanpa uji pulih terjadwal; `update.sh` lanjut walau backup gagal; log mongod dibuang. Kegagalan disk/VPS = seluruh catatan keuangan & bukti bayar hilang | **Tinggi** (bersyarat kejadian infrastruktur) | terverifikasi (skrip & compose) | E-13, E-61; AM-9, AM-16 | `deploy/backup.sh:9-10,36-38`; `deploy/update.sh:20-21`; `deploy/docker-compose.yml:5`; `deploy/install_vps.sh:127-129` |
| R1-09 | **Daya tahan tulis**: klien default pada standalone → konfirmasi `w:1` di memori (journal disinkron ±100 ms); crash keras bisa menghilangkan pembayaran yang sudah dikonfirmasi ke UI/WA; retryable writes tidak didukung standalone | Rendah | terverifikasi (dokumen MongoDB + `db.py`); dampak = teoretis | AM-3 | `backend/db.py:15`; `deploy/docker-compose.yml:24` |
| R1-10 | **Tipe domain tidak dimodelkan**: 37/37 uang `float` di API; ≈55/55 tanggal `str`; waktu disimpan string ISO (AD-6, alasan serialisasi) kecuali TTL sesi (`Date`) → dua representasi; `_agg_sum` mengembalikan `float`; 50 situs memotong string ISO vs 19 rujukan `business_date` | Sedang | terverifikasi (AST + grep) | E-18, E-26, E-27, E-45, E-59, E-66; AM-5, AM-7 | `docs/02_ARCHITECTURE.md:29`; `backend/services/finance.py:29-34`; `backend/services/geo.py:14-24`; `backend/server.py:217-218` |
| R1-11 | **Status tanpa SSOT**: himpunan status booking didefinisikan 15× (8 backend, 7 frontend), berbeda isi (`draft` di 9 registri, tak pernah ditulis; laporan tanpa `hold/pending`); tidak ada tabel transisi tunggal | Rendah | terverifikasi (inventaris) | E-33, E-50, E-62; AM-14 | `status_literals.json`; contoh `backend/services/reports.py:14`, `backend/services/availability.py:25`, `frontend/src/lib/statusLabels.js:6` |
| R1-12 | **Idempotensi parsial & tidak sesuai draf IETF**: kunci di body, opsional; hanya 1/11 jalur POST ERP pembuat catatan uang; lookup kunci **global** (tidak dibatasi booking) dan tanpa sidik payload → kunci yang dipakai ulang untuk booking/nominal lain mengembalikan pembayaran lain dengan 200 (draf menyarankan 422) | Rendah | terverifikasi (kode); pemicu = klien keliru | E-10, E-22; AM-1 | `backend/routers/payments.py:49-53`; `backend/schemas.py:292` |
| R1-13 | **Tidak ada pemantauan integritas di produksi**: pemeriksa invarian hanya untuk seed & tidak ada di image; tidak ada job rekonsiliasi (INV-2, nomor ganda, batal-dengan-uang, invoice terbuka pada booking batal); health check tak tahu indeks unik gagal dibuat. Modul pemasaran justru punya `health_summary` outbox | Sedang | terverifikasi | E-06, E-12, E-19, E-25 (latensi deteksi); AM-13, AM-15 | `scripts/verify_data_integrity.py:5`; `deploy/Dockerfile.backend:19-23`; `deploy/update.sh:41-47`; `backend/services/conversions.py:366` |
| R1-14 | **Jejak audit tidak atomik & tidak tahan-ubah**: ditulis setelah perubahan bisnis di operasi terpisah, kegagalan ditelan, snapshot dipotong 2.000 karakter, aksi scheduler tanpa aktor; DB tanpa autentikasi/peran terbatas sehingga kode mana pun dapat mengubah/menghapus `audit_logs` (aspek keamanan → R3) | Rendah | terverifikasi | E-13, E-64; AM-15 | `backend/services/audit.py:26,62-87`; `deploy/docker-compose.yml:2-7,24` |
| R1-15 | **Riwayat perubahan program keuangan tidak dapat ditelusuri** sebelum 2026-10-16 (satu commit impor 1.055 berkas); setelahnya commit besar 39–76 berkas lintas domain, 1 PR, tanpa review terpisah untuk modul uang | Rendah (proses) | terverifikasi (git) | AM-16 | `git show --stat d5775b9 72dbe07 227a0a7 cdca053` |
| R1-16 | **Mutex armada tanpa token pagar (fencing)**: kunci dianggap basi setelah 20 dtk dan boleh diambil alih, tetapi `release` menghapus berdasarkan `_id` saja → pemegang lama yang lambat menghapus kunci pemegang baru; eksklusi mutual rusak bila bagian kritis > 20 dtk | Rendah | **dugaan** (butuh bagian kritis lambat) | C-04, E-24; AM-3 | `backend/services/availability.py:28,39-44,53-56` |

---

## 6. Standar yang berlaku — ringkasan "bagaimana seharusnya" (sumber di §13)

**6.1 MongoDB (dokumentasi resmi, diverifikasi 2026-12-16)**
- *Transaksi* hanya didukung pada **replica set dan sharded cluster** [S1]. Commit dengan `w:1` "can be rolled back if there is a failover" [S1].
- *Produksi:* "A standalone instance isn't a good choice for a production deployment … Always use a replica set in production." Konversi: matikan standalone → `replication.replSetName` → `rs.initiate()` → ubah connection string [S12].
- *Retryable writes:* "A replica set or sharded cluster. Not supported on standalone instances." [S8]
- *Write concern:* pada standalone, `w:1` tanpa `j` dikonfirmasi "In memory"; `j:true` menunggu journal di disk [S9]. Journal disinkron "At every 100 milliseconds" dan "updates can be lost following a hard shutdown" [S10].
- *Validasi skema:* `$jsonSchema` dengan `validationLevel` `strict`/`moderate` dan `validationAction` `error`/`warn` (`errorAndLog` baru di 8.1 — **tidak tersedia di `mongo:7`**) [S2–S4]. `moderate` menegakkan aturan pada insert dan pada update dokumen yang sudah valid; dokumen lama yang tidak valid tetap bisa diubah → cocok untuk migrasi bertahap [S3].
- *Indeks unik:* gagal dibuat bila sudah ada duplikat; satu dokumen null/hilang per indeks unik non-parsial [S5]. *Partial* lebih disarankan daripada *sparse* ("Use partial indexes instead of sparse indexes…"); sparse tetap mengindeks nilai `null` eksplisit [S6, S7] — akar teknis E-19.
- *Change streams:* hanya replica set/sharded cluster, dapat dilanjutkan dengan *resume token* [S11].
- *Backup:* "Without `--oplog` … the dump will not reflect a single moment in time"; `--oplog` hanya pada node yang punya oplog dan tidak boleh dipadukan dengan `--db` [S13].
- *Uang:* `double` "unsuitable for monetary arithmetic"; disarankan `Decimal128` atau faktor skala integer [S14].

**6.2 Idempotensi & pengiriman pesan**
- *Draf IETF "The Idempotency-Key HTTP Header Field"* (draft-ietf-httpapi-idempotency-key-header-09, 21 Nov 2026, **Internet-Draft, belum RFC**): kunci "MUST be unique and MUST NOT be reused with another request with a different request payload"; sidik payload (MAY); pakai ulang dengan payload beda → **422** (SHOULD); permintaan bersamaan saat yang pertama masih diproses → **409** (SHOULD); kebijakan kedaluwarsa wajib didokumentasikan [S16].
- *Stripe:* menyimpan status & body respons pertama (termasuk error 500), membandingkan parameter pada pemakaian ulang, menghapus kunci setelah ≥24 jam, menyarankan UUID v4 [S17].
- *Transactional outbox:* simpan pesan "as part of the transaction that updates the business entities"; proses terpisah mengirimkannya; konsumen harus idempoten [S18].
- *Optimistic offline lock:* "detecting a conflict and rolling back the transaction" [S20]. *Lease/kunci terdistribusi* butuh **fencing token** yang naik monoton [S21].

**6.3 Akuntansi (perlu dikonfirmasi konsultan)**
- *Buku besar:* saldo akun = jumlah entri; koreksi dengan **reversal** (entri lawan) agar sejarah utuh; *Replacement Adjustment* (hapus & ganti) "loses history" [S22]; entri satu transaksi "must sum to zero" [S23]. *Penutupan periode* lazim diterapkan sebagai **lock date** yang mencegah perubahan entri sebelum tanggal tertentu [S24].
- *Pengakuan pendapatan:* IFRS 15 — "recognise revenue when a performance obligation is satisfied by transferring a promised good or service to a customer"; jasa umumnya dipenuhi **sepanjang waktu** [S25]. Di Indonesia, PSAK 72 kini bernomor **PSAK 115** "Pendapatan dari Kontrak dengan Pelanggan" (tabel penomoran IAI [S26]; tanggal efektif 1 Jan 2024 dari sumber sekunder). Uang muka sebelum jasa diberikan = **liabilitas kontrak** (IFRS 15 ¶106 — paragraf belum diverifikasi dari teks standar). Perusahaan privat kemungkinan memakai **SAK Entitas Privat** (berlaku 1 Jan 2025, menggantikan SAK ETAP) [S27] — **standar mana yang berlaku harus dipastikan konsultan**; prinsip "pendapatan saat jasa diserahkan, DP = kewajiban" sama arahnya.
- *Retensi:* UU KUP Pasal 28 ayat (11) — buku, catatan, dokumen dasar pembukuan (termasuk hasil pengolahan data elektronik) disimpan **10 tahun** [S28, kutipan sekunder]; UU Dokumen Perusahaan Pasal 11(1) 10 tahun sejak akhir tahun buku [S29, belum diverifikasi].
- *Bea Meterai:* UU 10/2020 Pasal 3 ayat (2) huruf g — dokumen yang menyatakan jumlah uang **> Rp5.000.000** (penerimaan uang/pelunasan utang); Pasal 5 tarif tetap **Rp10.000**; Pasal 14(1) meterai elektronik memiliki kode unik [S30].
- *UU PDP 27/2022:* Pasal 16(2) pemrosesan "akurat, lengkap, tidak menyesatkan, mutakhir, dan dapat dipertanggungjawabkan" dan data "dimusnahkan dan/atau dihapus setelah masa retensi berakhir"; Pasal 29(1) wajib memastikan "akurasi, kelengkapan, dan konsistensi"; Pasal 43–44 penghapusan & pemusnahan [S31].

**6.4 Waktu, uang, mutu data**
- *RFC 3339 / ISO 8601:* interoperabilitas terbaik dengan **UTC**; offset numerik; string hanya bisa diurutkan leksikal bila **zona & jumlah digit pecahan detik sama** [S32, S33]. Kebutuhan bisnis lokal (hari/bulan buku WIB) = **tanggal bisnis** terpisah (`YYYY-MM-DD`) yang dihitung sekali dengan zona eksplisit.
- *Uang:* ISO 4217 mencatat IDR dengan *minor unit* 2 (sen tidak beredar) [S34, belum diverifikasi primer]; praktik aman: integer rupiah (atau `Decimal128`) + kode mata uang + aturan pembulatan & alokasi sisa tertulis [S14, S35].
- *Mutu data:* ISO 8000-8 membedakan mutu sintaktis, semantik, pragmatis dan mewajibkan skala ukur dinyatakan [S36]; ISO/IEC 25012 membedakan karakteristik inheren (akurasi, kelengkapan, konsistensi, kredibilitas, kekinian) dan bergantung-sistem (ketersediaan, keterpulihan, dll.) [S37]; DAMA UK enam dimensi (completeness, uniqueness, timeliness, validity, accuracy, consistency) — aturan mutu harus **disepakati dulu**, lalu diukur [S38].

---

## 7. Matriks kesenjangan

| # | Standar (sumber) | Kondisi sekarang (bukti @ 9e4bb3d) | Gap | Risiko | E-xx / R1 | Target konkret di codebase ini |
|---|---|---|---|---|---|---|
| G-01 | Validasi skema `$jsonSchema` [S2–S4] | 0/78 validator (Q3); 95,7% dict tangan (Q2) | DB menerima tipe/enum/field apa pun | float, tanggal teks, enum liar, field hilang menetap & mengubah laporan | E-45, E-50, E-59; R1-10 | Validator untuk 13 koleksi uang/legal + `trips`, `vehicles`, `drivers`, `maintenance_records`, `journal_entries`: `bsonType` int/long untuk uang, `date` untuk instan, pola `^\d{4}-\d{2}-\d{2}$` untuk tanggal bisnis, `enum` dari modul SSOT. Mulai `moderate`+`warn` → `moderate`+`error` → `strict`+`error` (§10) |
| G-02 | Indeks unik + partial `$type` [S5–S7] | 0/6 nomor dokumen unik (Q13); `counters` tanpa unik; dedupe_key memakai sparse | nomor ganda & upsert ganda mungkin; null eksplisit menabrak | dokumen legal bernomor ganda; event hilang | E-12, E-19, E-55, E-56, E-67, E-71 | Unik parsial (`{$type:"string"}`): `bookings.code`, `invoices.number`, `payments.receipt_no`, `quotations.number`, `subcharters.code`, `counters.id`, `bookings.quotation_id`, `trips.booking_id` (parsial status aktif), `drivers.user_id`, `messages.wa_message_id`, `payments (booking_id,type=refund)`; ganti semua `sparse` unik → partial. Tiap indeks dalam `try` sendiri + flag kesehatan |
| G-03 | Transaksi multi-dokumen butuh replica set [S1, S12] | standalone (`deploy/docker-compose.yml:3-5`); 0 transaksi (Q4) | efek berurutan tanpa atomisitas | setengah jadi: `$inc` tanpa payment, batal tanpa refund, grup terpotong | E-06, E-64, C-04; R1-01 | Replica set 1 node (`--replSet rs0`, `rs.initiate()`), `?replicaSet=rs0`; transaksi untuk: catat bayar, batal (semua jalur), buat rombongan, konversi penawaran, confirm/settle sub-charter, approve/pay payroll, bayar pencairan |
| G-04 | Write concern & journal [S9, S10] | `w:1` di memori pada standalone (`backend/db.py:15`) | tulisan terkonfirmasi bisa hilang (≤±100 ms) | pembayaran "tercatat" lalu hilang setelah crash | R1-09 | `w:"majority"` + `journal=true` untuk koleksi uang (pada 1 node = journal di disk) |
| G-05 | Retryable writes [S8] | tidak didukung standalone | gangguan jaringan sesaat = error ke pengguna, tanpa retry aman | pengguna mengulang manual → duplikasi (bila tanpa idempotensi) | R1-09, R1-12 | Aktif otomatis setelah replica set (`retryWrites=true` bawaan driver) |
| G-06 | Idempotency-Key (draf IETF, Stripe) [S16, S17] | kunci di body, opsional, global, tanpa sidik; 1/11 jalur uang (Q18) | retry/klik ganda pada jalur uang lain tidak terlindungi; pemakaian ulang kunci salah dibalas 200 | biaya/invoice/pelunasan mitra ganda | E-10, E-22; R1-12 | Header `Idempotency-Key` wajib untuk POST uang; koleksi `idempotency_keys` (unik `(scope, key)`, `request_hash`, respons tersimpan, TTL 72 jam); beda payload → 422, sedang diproses → 409 |
| G-07 | Transactional outbox + konsumen idempoten [S18, S11] | `emit` inline fail-open; `processed` tak dibaca; aksi sebelum klaim (R1-02); outbox hanya untuk konversi iklan | event/WA/notifikasi hilang senyap atau (dengan retry) ganda | pelanggan tak menerima konfirmasi/tagihan; otomasi diam | E-19, E-60, E-64; R1-02 | `outbox_events` ditulis **dalam transaksi bisnis**; relay = scheduler yang sudah ada (klaim `pending→processing` dengan lease), konsumen klaim-dulu (`automation_runs` insert unik) lalu bertindak; status `dead` + alarm; generalisasi pola `services/conversions.py` |
| G-08 | Optimistic concurrency / CAS [S20]; fencing token [S21] | 31,5% transisi status ber-CAS (Q6); 0 versi (Q7); mutex tanpa fencing (R1-16) | balapan menghasilkan efek ganda | COGS/pelunasan ganda, 2 booking per penawaran, kampanye ganda | E-10, E-14, E-22, E-24, E-37, E-42; R1-16 | Field `version` (int) di agregat uang/operasional; repository menolak update tanpa `expected_version`/`expected_status` (409); kunci dengan token pemilik (`release` memfilter `acquired_at`/token) |
| G-09 | Buku besar append-only, entri seimbang, koreksi via reversal [S22, S23] | tidak ada jurnal; `paid_amount` ditimpa; refund = payment negatif; dokumen dihapus/diubah | tidak ada neraca, kas, jejak debit-kredit | uang salah catat tanpa terdeteksi; audit eksternal sulit | E-07, E-13, E-15, E-39, E-40, E-41, E-43, E-68; R1-01 | `journal_entries` (immutable; baris `{account, debit, credit}` int; Σdebit = Σkredit divalidasi di layanan + validator; `source {type,id}` unik untuk posting idempoten); bagan akun minimal (Kas/Bank, Piutang Usaha, Pendapatan Diterima di Muka, Pendapatan Jasa, Pendapatan Denda, Utang Refund, Utang Sopir, Utang Mitra, Beban…); `paid_amount` = cache dari jurnal dalam transaksi yang sama |
| G-10 | Penutupan periode / lock date [S24] | tidak ada; biaya/perawatan/invoice bisa diubah/hapus kapan saja (E-13) | laporan bulan lalu berubah | angka yang sudah dilaporkan ke bank/pajak berubah | E-13, E-15 | `fiscal_periods` (`YYYY-MM` WIB, `open/closed`, `closed_by`); repository menolak tulis bertanggal bisnis di periode tertutup; koreksi = reversal di periode berjalan; laporan periode tertutup disimpan sebagai snapshot |
| G-11 | Pengakuan pendapatan PSAK 115/IFRS 15; SAK EP (konsultan) [S25–S27] | pendapatan = kas masuk (`backend/services/finance.py:78-91`); DP bukan liabilitas | laba per bulan menyesatkan | keputusan bisnis & laporan ke pihak luar salah | E-15, E-43; K-03 | Posting: DP masuk → Dr Kas / Cr Pendapatan Diterima di Muka; trip selesai (per `end_at`, tanggal bisnis WIB) → Dr Pendapatan Diterima di Muka/Piutang / Cr Pendapatan Jasa; denda saat batal → Cr Pendapatan Denda; refund → Cr Kas/Utang Refund. Laporan "Penerimaan kas" dan "Pendapatan diakui" terpisah |
| G-12 | Retensi 10 tahun (UU KUP 28(11); UU 8/1997 11(1)) [S28, S29] | hapus permanen dokumen bernomor & biaya; backup 14 hari lokal | dokumen dasar pembukuan bisa lenyap | sanksi administrasi/pidana pajak (konsultan); sengketa pelanggan tanpa bukti | E-13, E-47, E-48; R1-08 | Dokumen bernomor & catatan uang: **void/reversal saja**, tanpa DELETE; arsip tahunan (ekspor + PDF dokumen + jurnal) ke penyimpanan offsite WORM/immutable ≥10 tahun |
| G-13 | Bea Meterai Pasal 3(2)g, 5, 14 [S30] | meterai = sakelar statis (`services/doc_layout.py:74`, E-46) | kwitansi > Rp5 jt tanpa penanda | kekurangan bea meterai (konsultan) | E-46, C-08; K-04 | Field `stamp_duty: {required, method: e-meterai/fisik, serial}` pada kwitansi/invoice; otomatis `required` bila nominal > ambang yang dikonfigurasi (Rp5 jt) |
| G-14 | UU PDP Pasal 16(2), 29(1), 43–44 [S31] | identitas pelanggan ganda/menempel (E-28/E-29); payload WA/event/IP tanpa retensi (E-61) | akurasi & retensi tidak dikelola | pelanggaran prinsip akurasi/retensi (konsultan) | E-28, E-29, E-61 | Kunci identitas ternormalisasi + unik; jadwal retensi per koleksi (`events.payload`, `messages`, `created_ip`) dengan TTL/anonimisasi; log pemusnahan |
| G-15 | RFC 3339 / ISO 8601 + tanggal bisnis [S32, S33] | instan = string ISO (AD-6); tanggal-saja = UTC; 50 potongan string (Q17) | hari/bulan/tahun buku salah di batas WIB; perawatan 1 hari tak memblok | laporan, payroll, penomoran, dispatch salah hari | E-18, E-26, E-27, E-45, E-66; R1-10 | Instan = BSON `Date` UTC (`*_at`); tanggal bisnis = `business_date` `YYYY-MM-DD` WIB disimpan saat tulis; API: `AwareDatetime` (tolak naif) & `date`; satu modul `timebiz` (period_bounds_wib, business_date); guardrail melarang `[:10]`/`[:7]` pada field waktu |
| G-16 | Uang bukan `double` [S14, S34, S35] | 37/37 `float` di API (Q15); `_agg_sum` float; seed dinormalisasi pasca-tulis | pembulatan tidak seragam; tipe campur | selisih rupiah, INV-11 hijau palsu | E-59; R1-03, R1-10 | Tipe `Money = Annotated[int, Field(ge=0, le=10**12)]` di semua skema; validator `bsonType: ["int","long"]`; agregasi tanpa `float()`; aturan alokasi sisa rupiah tertulis (largest remainder) |
| G-17 | Mutu data diukur (ISO 8000-8, ISO/IEC 25012, DAMA) [S36–S38] | aturan mutu hanya di seed; tidak ada ukuran produksi | mutu tidak diketahui | kesalahan ditemukan pelanggan | R1-03, R1-13 | Katalog aturan mutu (≈30 aturan: keunikan, validitas, konsistensi lintas koleksi) → job malam `data_quality_runs`; KPI per dimensi; alarm ke owner |
| G-18 | Backup point-in-time & uji pulih [S13, S12] | `mongodump --db` tanpa oplog, lokal, 14 hari (R1-08) | tidak konsisten saat ada tulisan; hilang bersama VPS | kehilangan total catatan keuangan | E-13; R1-08 | Setelah replica set: `mongodump --oplog` (dump penuh) + arsip offsite terenkripsi; retensi harian 35 hari + bulanan 12 bulan + tahunan 10 tahun; uji pulih bulanan ke DB sementara + jalankan pemeriksa mutu |
| G-19 | Manajemen perubahan & migrasi (praktik industri; tanpa sumber primer di laporan ini) | tanpa CI; migrasi manual/heuristik; 1 PR; riwayat diringkas | regresi lolos; data lama tak termigrasi seragam | E-08/E-20 terulang | R1-05, R1-06, R1-07, R1-15 | CI wajib (uji unit, guardrail, uji konkurensi di Mongo replica set efemeral); migrasi berversi (`schema_migrations`), dikirim di image, dijalankan sebelum app start; ADR di `docs/adr/`; register temuan tunggal; CODEOWNERS/review manusia untuk modul uang |

---

## 8. Kematangan per area (0–4)

Skala: **0** tidak ada · **1** ad hoc/sebagian di kode · **2** pola ada & dipakai di sebagian besar jalur kritis tetapi tidak ditegakkan mesin · **3** ditegakkan mesin (DB/CI) di semua jalur kritis + dipantau · **4** diukur, diaudit berkala, diperbaiki berkelanjutan.

| Area | Sekarang | Bukti singkat | Target 12 bulan | Syarat mencapai target |
|---|---|---|---|---|
| Skema | **1** | 0 validator; 2,4% tulisan dari model | **3** | G-01 + repository bertipe |
| Keunikan | **1** | 29/78 koleksi; 0/6 nomor legal | **3** | G-02 + flag kesehatan indeks |
| Idempotensi | **2** | `/payments`, submit publik, lead landing, outbox konversi, fee per trip | **3** | G-06 di semua POST uang |
| Konkurensi | **1** | 31,5% CAS status; 0 versi; mutex armada | **3** | G-08 + uji paralel di CI |
| Transaksi | **0** | standalone; 0 transaksi | **3** | G-03/G-04 |
| Buku besar & periode | **1** | refund sebagai payment negatif; P&L kas | **3** (subledger kas/piutang/DP; atau ekspor ke software akuntansi bila K-03(c)) | G-09/G-10/G-11 |
| Waktu | **1** | UTC benar; tanggal bisnis 19 vs 50 | **3** | G-15 |
| Uang | **2** | integer di sebagian besar penyimpanan; `money()` | **3** | G-16 |
| Isolasi peran/publik | **1** di snapshot (≈2 setelah perbaikan E-01…E-03, belum diuji ulang R1) | scope per handler | **3** | scope di repository + uji runtime per peran di CI (rinci R3) |
| Retensi | **0** | hapus permanen; backup 14 hari; tanpa kebijakan | **3** | G-12/G-14 + kebijakan tertulis (R1-K3, R1-K5) |
| Audit trail | **2** | 173 situs `record`; append-only konvensi | **3** | tulis dalam transaksi; ekspor harian tahan-ubah (hash berantai atau penyimpanan WORM) |
| Backup & pemulihan | **1** | harian lokal, tanpa uji pulih | **3** | G-18 + RPO/RTO (R1-K4) |
| Observabilitas | **1** | log stdout, mongod `/dev/null`, warning saja | **3** | log terstruktur, alarm (indeks, otomasi gagal, invarian), `/api/health/data` |
| Proses/CI | **1** | gate manual, receipt, tanpa CI/review | **3** | G-19 + R1-K6 |
| **Rata-rata** | **≈1,1** | | **3,0** | |

---

## 9. Arsitektur target lapisan data

```
┌ API (FastAPI) ─────────────────────────────────────────────────────────────────────────┐
│ Pydantic bertipe: Money(int) · AwareDatetime · date · Enum dari modul SSOT              │
│ Header Idempotency-Key (POST uang/publik) → koleksi idempotency_keys                   │
└──────────────┬──────────────────────────────────────────────────────────────────────────┘
               ▼
┌ Layanan domain per agregat ─────────────────────────────────────────────────────────────┐
│ BookingLifecycle.transition(id, to, reason, actor)  ← SATU pintu untuk batal/selesai/   │
│   (admin, publik, penyapu, tolak memakai kebijakan yang sama: K-01)                     │
│ Ledger.post(entries) — Σdebit=Σkredit, source unik, period terbuka                      │
│ DocumentNumbers.issue(series) — counter + indeks unik + retry DuplicateKey; void, bukan │
│   hapus                                                                                  │
│ TimeBiz.business_date / period_bounds_wib                                               │
└──────────────┬──────────────────────────────────────────────────────────────────────────┘
               ▼
┌ Repository (satu-satunya penulis koleksi) ──────────────────────────────────────────────┐
│ update wajib expected_status/expected_version → 409 bila matched_count=0                 │
│ semua tulisan multi-dokumen dalam session.start_transaction()                           │
│ outbox_events + audit_logs ditulis DI DALAM transaksi yang sama                         │
│ guardrail CI: dilarang db.<koleksi uang>.insert/update/delete di luar repository        │
└──────────────┬──────────────────────────────────────────────────────────────────────────┘
               ▼
┌ MongoDB 7 replica set 1 node (rs0) ─────────────────────────────────────────────────────┐
│ validator $jsonSchema · unik parsial · w:majority + journal · retryWrites · oplog        │
└──────┬───────────────────────────────────────────────┬──────────────────────────────────┘
       ▼                                               ▼
┌ Relay outbox (loop scheduler yang ada) ┐   ┌ Pekerja mutu data (malam) ───────────────────┐
│ klaim pending→processing (lease) →     │   │ INV-2 (paid = Σ jurnal), duplikat, batal-     │
│ automation/WA/notifikasi/konversi;     │   │ dengan-uang, invoice terbuka pada booking     │
│ konsumen klaim-dulu (unik) lalu kirim; │   │ batal, FK menggantung → data_quality_runs +   │
│ dead + alarm; (opsional: change stream)│   │ notifikasi owner                              │
└────────────────────────────────────────┘   └───────────────────────────────────────────────┘
       ▼
┌ Model baca & laporan ── laporan dari jurnal per tanggal bisnis WIB; periode tertutup = snapshot ┐
```

**Koleksi baru:** `journal_entries`, `accounts` (bagan akun), `fiscal_periods`, `outbox_events`, `idempotency_keys`,
`schema_migrations`, `data_quality_runs`. **Field baru:** `version` (agregat uang/operasional), `business_date`
(transaksi uang, trip, perawatan), instan `*_at` sebagai `Date`.

**Lima operasi yang wajib transaksi pertama kali** (berdasarkan dampak E-xx): (1) catat pembayaran
(payment + cache `paid_amount` + jurnal + outbox + audit); (2) pembatalan semua jalur (status + void invoice + refund
+ invoice denda + jurnal + outbox); (3) buat rombongan (N booking + induk); (4) konversi penawaran (penawaran
`converting→converted` + booking); (5) confirm/settle sub-charter & approve/pay payroll (status + biaya + jurnal).

**Pola yang dipertahankan** (sudah benar): harga SSOT server, guard bayar-lebih atomik level dokumen, idempotensi
`/payments`, outbox konversi (`services/conversions.py`), kunci armada (ditambah fencing), CAS `bookings.status`.

---

## 10. Strategi migrasi aman untuk data yang sudah ada

Prinsip: **amati → bersihkan → tegakkan**, satu langkah dapat dibatalkan, tidak menomori ulang dokumen legal (K-06).

| Langkah | Isi | Verifikasi selesai | Rollback |
|---|---|---|---|
| **M0 Pengaman** | backup penuh + salin offsite; **uji pulih** ke DB sementara; jalankan pemeriksa invarian & duplikat pada salinan produksi → laporan baseline | restore berhasil, jumlah dokumen sama; baseline tersimpan | — |
| **M1 Replica set 1 node** | jendela pemeliharaan (±15 menit, R1-K1): stop backend → mongo `--replSet rs0` → `rs.initiate()` → `MONGO_URL=…?replicaSet=rs0&w=majority&journal=true` → start; log mongod ke stdout. Uji dulu di staging dengan salinan produksi | `rs.status()` PRIMARY; aplikasi normal; `hello.setName=rs0` | start ulang mongod tanpa `--replSet` (berkas data sama); kembalikan `MONGO_URL` |
| **M2 Amati** | validator `validationLevel: moderate`, `validationAction: warn` (catatan: `errorAndLog` tidak ada di 7.x); skrip laporan pelanggaran per koleksi (`find({$nor:[{$jsonSchema: S}]})`); laporan duplikat per calon kunci unik (`$group` count>1); laporan invarian (INV-2, batal-dengan-uang, invoice terbuka pada booking batal, tanggal non-ISO) | angka pelanggaran per aturan diketahui; tidak ada perubahan perilaku | `collMod` hapus validator |
| **M3 Bersihkan & backfill** (migrasi berversi, idempoten, tercatat di `schema_migrations`) | uang `double`→`long` (termasuk `add_ons`, sub-charter, penawaran, pelunasan mitra); instan string→`Date` di field baru (`start_at`…) sambil menyimpan string lama (baca ganda); `business_date`; normalisasi enum; `$unset` `dedupe_key: null`; duplikat nomor: diputuskan manusia, ditandai `duplicate_of`, **tanpa** menomori ulang yang sudah terbit | laporan M2 turun ke 0 (atau daftar pengecualian beralasan) | setiap migrasi punya skrip kebalikan atau menyimpan nilai lama |
| **M4 Tegakkan constraint** | buat indeks unik parsial satu per satu (masing-masing `try` + flag kesehatan); validator `moderate`+`error` (tulisan baru ditegakkan, dokumen lama tetap bisa diubah) → setelah backfill tuntas `strict`+`error` | health `/api/health/data` hijau; tidak ada error validasi di log selama 2 minggu | `collMod` kembali ke `warn`; `dropIndex` |
| **M5 Tulis ganda buku besar & outbox** | kode baru menulis jurnal & outbox **di samping** field lama dalam transaksi; jurnal saldo awal per tanggal potong (kas, piutang per booking aktif, DP diterima di muka, utang sopir/mitra); rekonsiliasi harian `paid_amount` vs Σjurnal selama ≥4 minggu | selisih 0 (atau terjelaskan) 20 hari kerja berturut-turut | matikan penulisan jurnal (field lama tetap sumber kebenaran) |
| **M6 Alih baca** | laporan, AR, P&L dibaca dari jurnal; `paid_amount` jadi cache; jalur tulis lama dihapus; guardrail "hanya repository yang menulis" aktif di CI | laporan lama vs baru cocok untuk periode uji | baca dari field lama (masih ditulis sampai M7) |
| **M7 Periode & retensi** | `fiscal_periods` dikunci mulai bulan pertama setelah M6; endpoint DELETE dokumen bernomor diganti void; arsip tahunan offsite | tulis bertanggal periode tertutup → 409; tidak ada DELETE pada koleksi uang | buka periode (hanya owner, tercatat) |

Urutan terhadap peta jalan putaran 1: M0–M1 sebelum P1-2/fitur rombongan (prasyarat transaksi); M2–M4 menggantikan
P1-1; M5–M7 = P2-1.

---

## 11. Keputusan baru untuk pemilik

| ID | Pertanyaan | Opsi | Rekomendasi | Terkait |
|---|---|---|---|---|
| R1-K1 | Pindah ke **replica set 1 node** (membuka transaksi, retryable writes, backup point-in-time) | (a) tetap standalone + kompensasi di aplikasi; (b) replica set 1 node dengan jendela pemeliharaan ±15 menit; (c) replica set 3 node (biaya VPS bertambah) | **(b)** sekarang, (c) bila ketersediaan menjadi kebutuhan | K-13, G-03/G-04/G-18 |
| R1-K2 | Standar akuntansi acuan & basis laporan | (a) PSAK 115 (dulu 72); (b) SAK Entitas Privat; (c) SAK EMKM; + apakah sistem menjadi buku besar atau mengekspor ke software akuntansi | **Konsultasi akuntan**; arah teknis sama (DP = liabilitas, pendapatan saat jasa selesai) | K-03, G-09/G-11 |
| R1-K3 | Lokasi & masa simpan backup/arsip | (a) lokal 14 hari (sekarang); (b) offsite terenkripsi: harian 35 hari, bulanan 12 bulan, arsip tahunan 10 tahun | **(b)** — biaya penyimpanan objek kecil dibanding risiko | K-05, R1-08, G-12/G-18 |
| R1-K4 | Target pemulihan (RPO = data maksimum yang boleh hilang; RTO = lama sistem boleh mati) | contoh RPO 24 jam / 1 jam / 5 menit; RTO 1 hari / 4 jam | **RPO ≤1 jam, RTO ≤4 jam** (butuh oplog/PIT + prosedur pulih teruji) | R1-08 |
| R1-K5 | Kebijakan koreksi data keuangan | (a) boleh hapus/ubah (sekarang); (b) **void/reversal saja**, periode bulanan dikunci; hanya owner yang membuka periode, tercatat | **(b)** | K-05, E-13, G-10 |
| R1-K6 | Aturan rilis | (a) seperti sekarang (agen menjalankan gate lokal, merge besar); (b) CI wajib + review manusia untuk perubahan di modul uang/booking, commit kecil per masalah, register temuan tunggal | **(b)** | R1-05, R1-06, R1-15 |
| R1-K7 | Pemilik data per domain | keuangan, operasional, pelanggan/CRM | tetapkan nama orang: **owner** untuk keuangan (persetujuan aturan mutu & penutupan periode), ops untuk operasional | AM-16, G-17 |
| R1-K8 | Toleransi kegagalan pesan otomatis (WA/notifikasi) | (a) boleh hilang; (b) antre ulang + alarm bila gagal > N kali | **(b)** | E-19, G-07 |

---

## 12. Diperiksa dan ternyata baik / terbantah

- **CAS `bookings.status`:** 11/11 situs update sudah memfilter status (Q8). AM-2 dikoreksi: untuk booking, masalahnya
  kebijakan per jalur (AM-14), bukan CAS.
- **Guard bayar-lebih** (`$inc` dengan `$expr` dalam `find_one_and_update`, `backend/routers/payments.py:58-69`)
  sesuai jaminan atomisitas level dokumen MongoDB — pola benar, dipertahankan.
- **Upsert:** 20/27 upsert ditopang indeks unik aktual (`settings` 14, iklan/konten 6); 7 tidak (inventaris).
- **Idempotensi pembayaran** (unik parsial `$type: string` + kompensasi) sudah mengikuti arah Stripe/IETF; kurang
  sidik payload & cakupan (R1-12).
- **Outbox konversi iklan** (`conversion_events` unik `(provider, event_key)`, retry/backoff/dead, `health_summary`)
  sesuai pola transactional outbox kecuali tulis-dalam-transaksi — contoh yang tepat untuk digeneralisasi.
- **Penyimpanan instan** konsisten ISO UTC `+00:00` (B); sesuai RFC 3339 §5.1 selama formatnya seragam.
- **Bukti B7** (mutex armada) benar untuk satu dimensi; R1-16 hanya menambah kebutuhan fencing.
- **Klaim "mongo:7 standalone tidak bisa transaksi"** terkonfirmasi dokumentasi resmi [S1].
- **Klaim brief "Mongo 8 lokal vs 7 produksi":** relevan untuk validator — `errorAndLog` (8.1) tidak boleh dipakai
  dalam rencana migrasi produksi.

---

## 13. Daftar sumber

Status: **[v]** diverifikasi isi pada 2026-12-16 via WebFetch/penelusuran; **[s]** hanya sumber sekunder;
**[b]** URL belum diverifikasi isinya.

MongoDB (dokumentasi resmi)
- [S1] Transactions — https://www.mongodb.com/docs/manual/core/transactions/ [v]
- [S2] Schema Validation — https://www.mongodb.com/docs/manual/core/schema-validation/ [v]
- [S3] Specify Validation Level — https://www.mongodb.com/docs/manual/core/schema-validation/specify-validation-level/ [v]
- [S4] Handle Invalid Documents (validationAction; `errorAndLog` 8.1) — https://www.mongodb.com/docs/manual/core/schema-validation/handle-invalid-documents/ [v]
- [S5] Unique Indexes — https://www.mongodb.com/docs/manual/core/index-unique/ [v]
- [S6] Partial Indexes — https://www.mongodb.com/docs/manual/core/index-partial/ [v]
- [S7] Sparse Indexes — https://www.mongodb.com/docs/manual/core/index-sparse/ [v]
- [S8] Retryable Writes — https://www.mongodb.com/docs/manual/core/retryable-writes/ [v]
- [S9] Write Concern — https://www.mongodb.com/docs/manual/reference/write-concern/ [v]
- [S10] Journaling — https://www.mongodb.com/docs/manual/core/journaling/ [v]
- [S11] Change Streams — https://www.mongodb.com/docs/manual/changeStreams/ [v]
- [S12] Convert a Standalone to a Replica Set — https://www.mongodb.com/docs/manual/tutorial/convert-standalone-to-replica-set/ [v]
- [S13] mongodump (`--oplog`) — https://www.mongodb.com/docs/database-tools/mongodump/ [v]
- [S14] Model Monetary Data — https://www.mongodb.com/docs/manual/tutorial/model-monetary-data/ [v]
- [S15] Read Concern — https://www.mongodb.com/docs/manual/reference/read-concern/ [b]

Idempotensi, konkurensi, pesan
- [S16] IETF draft-ietf-httpapi-idempotency-key-header-09 (21 Nov 2026, Internet-Draft) — https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/ [v]
- [S17] Stripe — Idempotent requests — https://docs.stripe.com/api/idempotent_requests [v]
- [S18] Transactional Outbox — https://microservices.io/patterns/data/transactional-outbox.html [v]
- [S19] Idempotent Consumer — https://microservices.io/patterns/communication-style/idempotent-consumer.html [b]
- [S20] Optimistic Offline Lock (Fowler) — https://martinfowler.com/eaaCatalog/optimisticOfflineLock.html [v]
- [S21] M. Kleppmann, "How to do distributed locking" (fencing token) — https://martin.kleppmann.com/2016/02/08/how-to-do-distributed-locking.html [v]

Akuntansi
- [S22] Fowler, Accounting Narrative (Reversal/Difference/Replacement Adjustment) — https://martinfowler.com/eaaDev/AccountingNarrative.html [v]
- [S23] Fowler, Accounting Transaction ("entries must sum to zero") — https://martinfowler.com/eaaDev/AccountingTransaction.html [v]
- [S24] Odoo, Year-end closing (lock dates; contoh praktik) — https://www.odoo.com/documentation/17.0/applications/finance/accounting/reporting/year_end.html [v]
- [S25] IFRS 15 Revenue from Contracts with Customers — https://www.ifrs.org/issued-standards/list-of-standards/ifrs-15-revenue-from-contracts-with-customers/ [v ringkasan; ¶35/¶106 b]
- [S26] IAI, Komparasi Perubahan Penomoran PSAK/ISAK (baris "PSAK 72 PSAK 115 Pendapatan dari Kontrak dengan Pelanggan") — https://web.iaiglobal.or.id/assets/files/file_publikasi/Komparasi%20Perubahan%20Penomoran%20PSAK%20ISAK%20SAK%20Indonesia_FINAL.pdf [v; tanggal efektif s]
- [S27] SAK Entitas Privat (berlaku 1 Jan 2025) — IAI https://web.iaiglobal.or.id/assets/files/file_berita/Materi%20Presentasi_Sosialisasi%20SAK%20Entitas%20Privat.pdf [b]; ringkasan DDTC https://news.ddtc.co.id/literasi/kamus/1803456/apa-itu-standar-akuntansi-keuangan-entitas-privat-sak-ep [s]

Hukum (perlu dikonfirmasi konsultan)
- [S28] UU KUP Pasal 28 ayat (11) — primer JDIH Kemenkeu https://jdih.kemenkeu.go.id/dok/uu-28-tahun-2007/view [b]; kutipan DDTC https://news.ddtc.co.id/berita/nasional/1805429/alasan-dokumen-dasar-pembukuan-wajib-disimpan-selama-10-tahun [s]
- [S29] UU 8/1997 Dokumen Perusahaan Pasal 11(1) — https://fiskal.kemenkeu.go.id/files/peraturan/file/1997%20UU%208.pdf [b]
- [S30] UU 10/2020 Bea Meterai (Pasal 3(2)g, 5, 14(1)) — https://id.wikisource.org/wiki/Undang-Undang_Republik_Indonesia_Nomor_10_Tahun_2020 [v]; primer https://peraturan.bpk.go.id/Details/149748/uu-no-10-tahun-2020 [b]
- [S31] UU 27/2022 PDP (Pasal 16(2), 29(1), 43(1), 44(1)) — https://id.wikisource.org/wiki/Undang-Undang_Republik_Indonesia_Nomor_27_Tahun_2022 [v]; primer https://peraturan.bpk.go.id/Details/229798/uu-no-27-tahun-2022 [b]

Waktu, uang, mutu data
- [S32] RFC 3339 — https://www.rfc-editor.org/rfc/rfc3339 [v]
- [S33] ISO 8601 — https://www.iso.org/iso-8601-date-and-time-format.html [b]
- [S34] ISO 4217 — https://www.iso.org/iso-4217-currency-codes.html [b] (IDR minor unit 2: [s])
- [S35] Fowler, Money — https://martinfowler.com/eaaCatalog/money.html [v]; Python `decimal` — https://docs.python.org/3/library/decimal.html [b]
- [S36] ISO 8000-8:2015 — https://www.iso.org/standard/60805.html [v via penelusuran]
- [S37] ISO/IEC 25012 — https://iso25000.com/index.php/en/iso-25000-standards/iso-25012 [v sebagian: kategori inheren/sistem; daftar lengkap 15 karakteristik dari standar, b]
- [S38] DAMA UK, six primary dimensions (dirujuk UK Government Data Quality Framework) — https://www.gov.uk/government/publications/the-government-data-quality-framework/the-government-data-quality-framework [s]; DAMA-DMBOK — https://www.dama.org/cpages/body-of-knowledge [b]

Sumber internal (snapshot 9e4bb3d): `docs/02_ARCHITECTURE.md`, `docs/03_DATA_MODEL.md`, `docs/07_ENGINEERING_GUARDRAILS.md`,
`docs/13_ARCHITECTURE_BEST_PRACTICES.md`, `docs/15_POSTMORTEM_AND_MITIGATION.md`, `docs/16_DEV_LIFECYCLE_SOP.md`,
`docs/AUDIT_REPORT.md`, `docs/AUDIT_REPORT_2026-06-28.md`, `docs/AUDIT_REPORT_ROUND6.md`, `docs/AUDIT_REPORT_ROUND11.md`,
`docs/ERP_ANALYSIS.md`, `docs/ERP_TRANSFORMATION_PLAN.md`, `memory/INVARIANTS.md`, `memory/GATE_RECEIPT.md`, `memory/PRD.md`,
`scripts/gate.sh`, `scripts/seed_reset.sh`, `scripts/verify_*.py`, `deploy/*`, `.emergent/emergent.yml`.

---

## Lampiran A — Cara mengulang angka

```bash
cd <folder-kerja-audit>/putaran2/r1
python -I -B kuant.py -v      # Q1–Q2, Q5–Q9, CAS status
python -I -B schema_types.py -v  # Q15–Q16
python -I -B asyncio_interleave.py  # AM-11 / R1-04
cd ../../src && grep -rnE '\[:(10|7|4)\]' --include=*.py backend/routers backend/services | wc -l   # Q17
cd ../src && git log -S"def post_cancellation" --format='%h %ad %an' --date=short -- backend       # §3.2
```
