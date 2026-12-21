# B — Profil Empiris Data RahazaTrans (putaran 1, sudut B)

Snapshot kode: `9e4bb3d` (baca-saja, `git status` snapshot tetap bersih di akhir). DB audit: `audit_profil`
(alur API) dan `audit_profil2` (seed bersih) di MongoDB lokal 8.0.4 standalone — keduanya **sudah di-drop**.
Semua bukti `berkas:baris` relatif terhadap root snapshot @ 9e4bb3d. Skrip & keluaran mentah:
`<folder-kerja-audit>/profil/` (skrip) dan `.../profil/out/` (JSON/TXT).

---

## 0. Ringkasan untuk pemilik

1. **Pembayaran yang DITOLAK tetap menambah "sudah dibayar".** Bila jenis/metode bayar salah ketik lewat API,
   sistem menjawab "ditolak" tetapi angka terbayar booking sudah naik. Terbukti: booking Rp 2 jt dicatat
   **lunas** padahal uang masuk hanya Rp 500 rb; booking hilang dari daftar piutang; invoice tertulis lunas (B-01).
2. **Setiap pesan WhatsApp masuk setelah yang pertama tidak memicu otomasi** (penugasan agen + notifikasi).
   Data demo bahkan sudah "meracuni" sejak seed. Di DB akhir 22 dari 23 percakapan tanpa agen (B-02).
3. **Instalasi produksi baru (tanpa data demo) hanya memasang 4 dari 24 aturan otomasi** — konfirmasi booking,
   tanda terima bayar, pengingat invoice jatuh tempo, dll. tidak pernah ada dan tidak akan ditambahkan
   otomatis (B-03).
4. **Memasang data demo saat instalasi menghapus akun pemilik asli**; yang tersisa hanya akun demo dengan
   kata sandi yang tertulis di repo (B-04).
5. **Klik ganda "Konversi penawaran" membuat dua booking** untuk satu penawaran (terbukti paralel) (B-05).
6. Angka yang diketik bebas oleh sopir/admin langsung jadi uang/laporan: odometer awal sopir tidak dicek
   (uang jalan/km bisa digelembungkan, B-08); tanggal "31/12/2026" pada penyelesaian servis membuat biaya
   Rp 1,3 jt **hilang dari laba-rugi** (B-06); periode payroll format salah menghitung trip lintas tahun (B-07).
7. Kontak ganda: email beda huruf besar/kecil dan nomor "+62 0812…" menghasilkan pelanggan ganda; satu orang
   punya **4 percakapan WA** terpisah (B-09, B-10).
8. Yang sehat: migrasi startup idempoten, format tanggal booking seragam UTC, idempotensi pembayaran/bukti DP/
   kwitansi/refund berjalan, fee sopir tidak dobel, payroll mengecualikan trip ber-fee, impor konten idempoten.

Jumlah temuan: **1 Kritis (konfirmasi A1-01), 7 Tinggi, 10 Sedang, 7 Rendah.**

---

## 1. Metode

| Langkah | Skrip | Keluaran |
|---|---|---|
| Boot nyata + idempotensi (3 fase: `install` = urutan `deploy/install_vps.sh` (startup di DB kosong → create_owner disimulasikan → seed saat app hidup), `restart` = startup ulang, `reseed` = seed + startup) | `profil/s1_boot.py` | `out/boot_install.json`, `boot_restart.json`, `boot_reseed.json` |
| Alur API in-process per peran (owner, ops@, marketing@, driver@, publik anonim) — 101 panggilan | `profil/s2_flows.py` | `out/flows_log.json`, `flows_ids.json`, `flows_warnings.json` |
| Profiler skema per koleksi (path, % hadir, tipe BSON, multi-tipe, null/"", format tanggal, uang int/double, `id`, nomor bisnis vs `index_information()`, referensi `*_id` + polimorfik) | `profil/profile_db.py` | `out/profile_{flows,final,clean,after_import}.{json,txt}` |
| Cek domain lintas koleksi (INV-1/2/3/5, alokasi invoice, trip↔booking, fee↔expense↔pencairan, payroll, denormalisasi, identitas, enum, duplikasi bisnis, event bus, counter) | `profil/checks_db.py` | `out/checks_{flows,final,clean,after_import}.json` |
| Validator bawaan aplikasi (read-only): `scripts/verify_data_integrity.py`, `scripts/verify_schema.py`; endpoint `/api/finance/reconciliation`, `/ar`, `/pl-full`, `/cashflow` | subprocess / via E1, E3 | `out/validator_*_{final,clean}.txt` |
| Eksperimen pembukti akibat (6) | `profil/s3_experiments.py` (E1–E5), `s1_boot.py install` (E6) | `out/experiments.json` |
| Seed ulang bersih tanpa API + impor konten 2× (round-trip impor) | `profil/s4_clean_seed.py` | `out/clean_seed_counts.json`, `import_content_idempotency.json` |
| Instalasi produksi tanpa seed (rule otomasi) | `profil/s5_fresh_install_rules.py` | `out/fresh_install_rules.json` |
| Probe peran sampingan (marketing → trip) | `profil/s6_probe_mkt_trip.py` | `out/probe_marketing_trip.json` |

Pengaman: `common.py` mengarahkan unggahan ke `profil/uploads` (bukan snapshot), geocoder/OSRM ke
`127.0.0.1:9` (tanpa request internet), WA provider = mock, stdout seed (berisi kata sandi demo) dibuang.

Variasi input yang sengaja dimasukkan: tanggal tanpa zona (`2027-01-10T08:00`), `Z`, `+07:00`, date-only,
`31/12/2026`, `2027/01/20`; telepon `0812 3456 7890`, `+62 812-3456-7890`, `62812…`, `+62 0812-…`, kosong;
email huruf besar; nominal desimal (`3500000.5`, `250000.75`, `150000.5`, `0.4`); enum salah (`DP`, `Tunai`,
`BBM`, `hot`, `Instagram`, `Rusak Ringan`).

## 2. Cakupan data

- DB akhir `audit_profil`: **53 koleksi berisi, 692 dokumen**; 15 koleksi ada tetapi kosong (`ad_touches`,
  `ads_*`(4), `audience_syncs`, `booking_locks`, `content_previews/redirects/stats/trash`, `landing_stats`,
  `login_failures`, `platform_leads`, `sequence_enrollments`). Dari 78 koleksi yang ditulis kode aplikasi,
  **25 tidak pernah terisi** di uji ini (antara lain `partner_settlements`, `numbering_rules`, `document_layouts`,
  `doc_assets`, `geocode_cache`, `site_pages`, `user_onboarding`, `addons`, `ga4_identities`) → hanya bisa
  dinilai dari kode (tidak dinilai di laporan ini).
- Inti: bookings 29 (58 field tingkat atas, 38 di antaranya hanya hadir sebagian → skema lebar & bergantung
  jalur), payments 12, invoices 9, trips 6, expenses 11, customers 12, leads 15, quotations 4,
  conversations 23, messages 69, events 57, driver_fee_entries 1, driver_withdrawals 2, driver_payouts 4,
  maintenance 4, audit_logs 85.
- Alur API: 101 panggilan (ops 41, owner 33, driver 10, marketing 9, publik 8) → 89 sukses, 11 ditolak 4xx
  **sesuai rancangan uji** (format/enum salah, bentrok, sudah dikonversi), 1 HTTP 500 tak tertangani (B-20).
  Eksperimen: 30 panggilan tambahan.
- Seed bersih `audit_profil2`: 47 koleksi berisi, 216 dokumen.

---

## 3. Temuan

Format: **Severity** · bukti (kode @ 9e4bb3d dan/atau keluaran skrip) · akibat · perbaikan.
"Dugaan" = belum dibuktikan penuh oleh data.

### B-01 — Pembayaran yang ditolak validasi tetap menaikkan `paid_amount` · **Tinggi**
- **Bukti kode:** `backend/routers/payments.py:58-67` melakukan `$inc paid_amount` atomik **sebelum**
  validasi kamus `must_be_choice(body.type …)` / `(body.method …)` di `:82-85` yang melempar HTTP 400; tidak ada
  kompensasi (`$inc -amount`) kecuali untuk `DuplicateKeyError` (`:91-101`).
- **Bukti data (E1):** booking Rp 2.000.000 + invoice penuh. `POST /api/payments` `{amount:1500000,type:"DP"}`
  → **400** "Jenis pembayaran 'DP' tidak dikenal", tetapi `paid_amount=1.500.000`, 0 dokumen payment. Lalu bayar
  sah Rp 500.000 → booking **`lunas`**, invoice **`paid`**, Σ payments = 500.000. Pembayaran berikutnya ditolak
  "melebihi sisa tagihan (sisa Rp 1.500.000)" (pesan kontradiktif). Booking **tidak muncul di AR**
  (`/api/finance/ar` memakai `paid_amount`, `services/finance.py:132-156`). Hanya rekonsiliasi invoice
  (`recon_status=sebagian, diff −1.500.000`) dan gate `verify_data_integrity` (INV-2 FAIL BK-0026) yang menangkap.
- **Efek berantai (alur s2):** di BK-0011, pembayaran `type:"DP"` ditolak (+Rp 100.000 bocor) lalu booking
  dibatalkan: validasi denda memakai `paid_amount` yang menggelembung, sehingga **invoice denda Rp 925.000
  berstatus `paid` padahal uang yang ditahan hanya Rp 825.000**; setelah `recompute` saat batal, INV-2 terlihat
  sehat lagi — kebocoran "tercuci" ke dokumen denda.
- **Syarat:** UI resmi hanya mengirim nilai sah (`frontend/src/components/app/PaymentDialog.jsx:15-16`), jadi
  pemicu = klien API/integrasi/FE lama, atau verifikasi bukti dengan `method` teks bebas
  (`schemas_booking.py:109-113` → `routers/booking_admin.py:99-105`). Penyelesaian trip
  (`services/trips.py:237`) diam-diam menghitung ulang `paid_amount` sehingga status bisa berbalik lunas→dp.
- **Catatan:** A2-27 menyebut celah ini sebagai "jendela crash" (Rendah); data menunjukkan pemicunya
  **deterministik lewat HTTP 400 biasa**, jadi dinaikkan ke Tinggi (uang salah catat, bersyarat, terdeteksi
  rekonsiliasi hanya bila ada invoice).
- **Perbaikan:** validasi `type/method` (Literal Pydantic atau `must_be_choice`) **sebelum** `$inc`; bungkus
  semua langkah sesudah `$inc` dalam try/except yang mengompensasi; job rekonsiliasi INV-2 harian yang
  menandai `paid_amount ≠ Σ payments`; AR sebaiknya dari Σ payments.

### B-02 — Event `wa.inbound` kedua dan seterusnya selalu gagal disimpan · **Tinggi**
- **Bukti kode:** indeks `events.dedupe_key` **unik + sparse** (`backend/server.py:253`); `emit` selalu menulis
  field `"dedupe_key": None` bila tidak diberi (`backend/services/events.py:89-95`). Indeks sparse tetap
  memuat nilai **null eksplisit**, jadi hanya satu dokumen null yang boleh ada. Satu-satunya pemanggil tanpa
  dedupe_key adalah `wa.inbound` (`backend/services/whatsapp.py:647-651`; dipindai AST seluruh `emit`). Seed
  sudah membuat event null pertama lewat `handle_inbound` (`scripts/seed_data.py:980-987`).
- **Bukti data (E2):** 3 pesan WA masuk dari nomor baru → pesan tersimpan (+3), tetapi event `wa.inbound`,
  run rule "Routing WA masuk", dan notifikasi "WA masuk" **tetap 1/1/1**; log: `emit event wa.inbound gagal:
  E11000 … dup key: { dedupe_key: null }` (3×). Di alur s2 keempat pesan masuk juga gagal. DB akhir:
  `conversations.assigned_to` null 95,7% (22/23).
- **Akibat:** di instalasi demo **semua** WA masuk sejak seed, di instalasi produksi semua WA masuk setelah
  yang pertama: tidak ditugaskan ke agen, tidak ada notifikasi, hook konversi iklan tidak dipanggil, log
  event & statistik otomasi (`routers/automation.py:32-55`) salah — senyap (hanya warning log).
- **Perbaikan:** jangan simpan `dedupe_key` bila None (hapus key) atau ganti indeks ke
  `partialFilterExpression {dedupe_key: {$type: "string"}}` (pola yang sudah dipakai `payments.idempotency_key`,
  `server.py:232-234`); beri `wa.inbound` kunci `wa:in:{provider_msg_id|msg_id}`; migrasi `$unset` null.
  Cek pola yang sama di indeks unik-sparse lain (data: `automation_runs`, `notification_tasks`, `bookings.public_token`,
  `leads.lp_dedupe_key` tidak punya null eksplisit; `transfer_routes.code` bermasalah dengan `""`, B-20).

### B-03 — Instalasi produksi baru hanya mendapat 4 dari 24 aturan otomasi · **Tinggi**
- **Bukti kode:** `sync_system_rules` (`backend/services/automation.py:353-392`): bila penanda
  `settings.automation_system_rules` belum ada, semua rule bawaan **kecuali** 4 di `SYNC_ADDED_RULES`
  (`:349`) dianggap "sudah terpasang lalu dihapus admin" (`:365-366`) sehingga tidak dipasang, dan penanda
  menyimpan ke-24 nama. Rule bawaan lengkap hanya dipasang oleh seed demo atau tombol reset
  (`routers/automation.py:82-91`). `deploy/install_vps.sh:121-125` hanya menjalankan seed bila `SEED_DEMO=true`.
- **Bukti data:** startup di DB kosong → `automation_rules=4` (`out/boot_install.json` `after_startup_empty`);
  `out/fresh_install_rules.json`: terpasang hanya hold_expired/hold_created/proof_uploaded/proof_rejected;
  **19 event tanpa rule**: `booking.confirmed`, `booking.cancelled`, `booking.rescheduled`, `booking.requested`,
  `payment.recorded`, `invoice.overdue`, `trip.assigned/enroute/arrived/completed`, `lead.created`,
  `wa.inbound`, `quotation.sent`, dll.; `marker_installed_count=24` → restart berikutnya tidak menambah.
- **Akibat:** di produksi nyata tidak ada WA konfirmasi booking, tanda terima pembayaran, pengingat invoice
  lewat tempo (penagihan), notifikasi lead baru — senyap.
- **Perbaikan:** pada DB tanpa penanda **dan** tanpa rule sama sekali, pasang semua default; atau jalankan
  `default_rules()` di `create_owner.py`/onboarding; tampilkan peringatan di halaman Otomasi bila rule sistem < default.

### B-04 — Seed demo saat instalasi menghapus akun owner asli & pengaturan · **Tinggi**
- **Bukti kode:** urutan `deploy/install_vps.sh:121-125`: `create_owner.py` lalu `seed_data.py`; seed menghapus
  seluruh koleksi dalam daftar `COLLECTIONS` termasuk `users` & `settings` (`scripts/seed_data.py:59-95`) lalu
  membuat 4 akun demo dengan kata sandi yang tertulis di repo (`scripts/seed_data.py:97`, lokasi saja).
- **Bukti data (E6):** fase `install`: akun owner simulasi (`pemilik.asli@example.test`) → `owner_after_seed=0`;
  user tersisa hanya 4 akun `@demo.local`.
- **Akibat:** pemilik terkunci; instans yang dibuka ke internet dengan `SEED_DEMO=true` hanya bisa dimasuki
  lewat akun owner demo berkata sandi publik (bersyarat → Tinggi; jika diekspos tanpa sadar setara Kritis).
- **Perbaikan:** seed menolak jalan bila DB sudah punya user non-demo/booking; jalankan seed **sebelum**
  `create_owner`; jangan hapus `users`, hanya upsert akun demo; paksa ganti sandi demo.

### B-05 — Konversi penawaran paralel membuat 2 booking untuk 1 penawaran · **Tinggi**
- **Bukti kode:** `backend/routers/quotations.py:263` cek `booking_id` → insert booking `:325` (dikunci per
  **armada**, bukan per penawaran) → set `converted` `:327` — cek-lalu-tulis tanpa CAS.
- **Bukti data (E5):** dua `POST /quotations/{id}/convert` serentak (armada V-01 dan V-02) → **200 & 200**,
  booking `BK-0028` dan `BK-0029` sama-sama ber-`quotation_id` itu; `quotation.booking_id` hanya menunjuk satu.
- **Akibat:** pendapatan/AR ganda dan dua unit tertahan untuk satu kesepakatan; tidak ada pemeriksa yang
  menangkapnya. Konfirmasi empiris A1-23 (statis, Sedang) → dinaikkan ke Tinggi (uang ganda, bersyarat).
- **Perbaikan:** klaim atomik `find_one_and_update({id, status:"accepted", booking_id:null}, {$set:{status:"converting"}})`
  sebelum insert; indeks unik parsial `bookings.quotation_id`.

### B-06 — Tanggal bisnis teks bebas merusak laporan (maintenance → laba-rugi & armada) · **Sedang**
- **Bukti kode:** `MaintenanceComplete.completed_at: Optional[str]` tanpa format (`backend/schemas_ops.py:90-94`);
  disimpan apa adanya (`backend/routers/maintenance.py:250`) dan **disalin** ke `vehicles.last_service_date`
  (`:267`). P&L/arus kas mengelompokkan dengan `completed_at[:7]` (`backend/services/finance_automation.py:24-30, 79-87, 243-247`).
- **Bukti data (E3):** servis Rp 1.300.000 diselesaikan dengan `completed_at:"31/12/2026"` → `pl-full` Desember
  2026 `maintenance_cost=2.600.000` (hanya servis lain); biaya Rp 1,3 jt **tidak masuk bulan mana pun**
  (P&L & `cashflow`). `vehicles.last_service_date="31/12/2026"` → modul preventif `date: null`.
  Profil: `leads.trip_date` 4 format (ISO, `dd/mm/yyyy`, date-only, `yyyy/mm/dd`), `quotations.trip_date` 2 format.
- **Syarat:** UI tidak mengirim `completed_at` (default sekarang) dan memakai `<input type=date>` untuk lead
  (`LeadFormDialog.jsx:74`); pemicu = API/integrasi/form publik. Melengkapi A2-26 dengan akibat terukur.
- **Perbaikan:** tipe `date`/`datetime` Pydantic untuk semua field tanggal input; normalisasi ke ISO UTC;
  migrasi yang menandai string non-ISO.

### B-07 — Periode payroll non-ISO diterima: trip lintas tahun masuk & periode benar terblokir · **Sedang**
- **Bukti kode:** `PayoutGenerate.period_start/end` hanya `min_length=8` (`backend/schemas.py:777-781`);
  overlap & periode dibandingkan sebagai **string** (`backend/routers/payroll.py:69-87`,
  `backend/services/payroll.py:55-61`).
- **Bukti data (E4):** sopir uji (komisi Rp 75.000/trip) menyelesaikan 1 trip hari ini (Des 2026). Payout
  `01/01/2025–31/01/2025` → **200**, `trips_count=1`, total Rp 75.000 (trip Des 2026 masuk Jan 2025). Payout
  benar `2026-12-01–2026-12-28` → **400** "tumpang-tindih dengan (01/01/2025—31/01/2025)".
- **Syarat:** UI memakai input tanggal ISO (`PayoutBulkDialog.jsx:28-38`); pemicu = API.
- **Perbaikan:** validasi `date` + bandingkan sebagai tanggal; batasi panjang periode sesuai `period_type`.

### B-08 — Odometer awal dari sopir tidak dicek terhadap odometer armada → uang jalan/km bisa digelembungkan · **Tinggi**
- **Bukti kode:** check-in menyimpan `odometer_start` mentah (`backend/routers/driver.py:120`, bisa diulang
  selama trip belum selesai via `apply_trip_status` extra, `services/trips.py:333-334`); penyelesaian hanya
  memakai `odometer_start` sebagai batas bawah (`services/trips.py:200-212`); jarak = akhir − awal tanpa batas
  atas (`:16-33`); payroll `allowance_km = allowance_per_km × Σ distance_km` (`services/payroll.py:117,123`).
- **Bukti data (alur s2):** armada VP-01 ber-odometer 96.000 km; sopir check-in `odometer_start=42000.5`,
  checkout `42250` → diterima, `distance_km=249.5`, odometer armada tetap 96.000 (`$max`). Tidak ada
  peringatan.
- **Akibat (dugaan kuat, jalur kode langsung):** sopir dengan uang jalan/km aktif (seed: Driver Satu Rp 500/km)
  dapat mengisi awal kecil → mis. 0 → 42.250 km = Rp 21 jt di payroll; tidak terdeteksi rekonsiliasi.
  Trip ber-fee dikecualikan dari komponen km (sehat), jadi syaratnya trip tanpa fee.
- **Perbaikan:** `odometer_start ≥ vehicles.odometer` (toleransi kecil) dan sekali tulis; batas jarak wajar per
  jam/hari; bandingkan dengan `est_distance_km`; persetujuan ops untuk deviasi.

### B-09 — Normalisasi identitas lemah: email & format "+62 0…" menghasilkan kontak ganda · **Sedang**
- **Bukti kode:** `normalize_phone` tidak membuang `0` setelah `62` (`backend/services/identity.py:20-34`);
  pencarian email persis (case-sensitive, `:47-52`); customer menyimpan email mentah
  (`backend/routers/customers.py:35-43`); lead `source` teks bebas (`routers/leads.py:154`).
- **Bukti data (`out/checks_final.json` → `identity`):** customer ganda untuk `<email uji rekaan eksperimen>`
  (dua id, beda kapitalisasi); `phone_normalized="+62081299990001"` (salah) berdampingan dengan
  `+6281299990001`; 2 customer tanpa kontak sama sekali (nama identik, tak bisa didedupe); 2 lead untuk
  `+6281234567890` dan 1 lead tak tertaut ke customer bernomor sama; 4 customer & 3 lead email tak lowercase;
  `bookings.contact_phone` publik tersimpan mentah (5 format).
- **Sehat:** `0812 3456 7890` vs `+62 812-3456-7890` dikenali sama (409), indeks unik parsial
  `customers.phone_normalized` ada.
- **Perbaikan:** normalisasi `+620…→+62…`, lowercase+trim email sebelum simpan/cari, indeks unik parsial
  email (lower), simpan `contact_phone` ter-normalisasi.

### B-10 — Percakapan WA terfragmentasi per format nomor · **Sedang**
- **Bukti kode:** percakapan baru menyimpan `contact_phone` **mentah** (`backend/services/whatsapp.py:380`);
  pencocokan memakai `phone_variants` yang hanya menambah bentuk `+62…/62…/0…` tanpa spasi/strip (`:342-354`).
- **Bukti data:** `conversations_per_person`: `+6281234567890` punya **4 percakapan** (`0812 3456 7890`,
  `6281234567890`, `+62 812 3456 7890`, `+62 812-3456-7890`); 3 nomor lain masing-masing 2. Percakapan keluar
  untuk booking pelanggan terdaftar tidak terisi `customer_id`.
- **Akibat:** riwayat pelanggan terpecah, agen membalas di utas berbeda, statistik Inbox salah.
- **Perbaikan:** simpan & cari `contact_phone_normalized`; migrasi gabung percakapan per nomor ter-normalisasi.

### B-11 — Hapus customer meninggalkan rujukan menggantung di lead & penawaran · **Sedang**
- **Bukti kode:** `DELETE /customers/{id}` hanya memeriksa booking (`backend/routers/customers.py:159-170`).
- **Bukti data:** lead ter-auto-link + penawaran untuk customer C5, lalu C5 dihapus (200) →
  `leads.linked_customer_id` dan `quotations.customer_id` menunjuk dokumen tak ada (profiler + gate
  `verify_schema` FAIL 2 rujukan). `audit_logs` customer ikut menggantung (wajar untuk jejak audit).
- **Perbaikan:** tolak/arsipkan (soft delete) bila dirujuk lead/quotation/conversation/invoice; atau kosongkan rujukan.

### B-12 — Invoice denda pembatalan yang belum dibayar tidak bisa dilunasi · **Tinggi**
- **Bukti kode:** denda > uang ditahan → invoice `cancellation_fee` berstatus `sent/partial`
  (`backend/services/booking_cancel.py:55-61, 65`), tetapi pembayaran ke booking batal ditolak
  (`backend/routers/payments.py:41-42`); AR mengecualikan booking batal (`services/finance.py:136`).
- **Bukti data:** BK-0013 dibatalkan dengan denda Rp 500.000 tanpa pembayaran → `INV-2026-0004 sent`;
  `POST /payments {type:"penalty"}` → 400 "Booking dibatalkan — pembayaran ditolak".
- **Akibat:** bila pelanggan membayar denda, uangnya tidak bisa dicatat; tagihan terbuka selamanya dan tidak
  terlihat di AR (hanya rekonsiliasi "belum"). Konfirmasi empiris A2-08.
- **Perbaikan:** izinkan `type=penalty` ke booking batal terbatas pada sisa invoice denda; atau tagih denda
  sebagai dokumen piutang terpisah.

### B-13 — Tidak ada indeks unik pada `id` maupun nomor bisnis · **Sedang**
- **Bukti data (`index_information()`):** dari 53 koleksi berisi, **tidak satu pun** punya indeks unik pada `id`;
  tidak ada indeks unik pada `bookings.code`, `invoices.number`, `payments.receipt_no`, `quotations.number`,
  `subcharters.code` (yang unik hanya `public_token`, `phone_normalized`, `users.email`, token share).
  Data uji: 0 duplikat (`id` dan nomor) — keunikan saat ini hanya dijaga counter `$inc` + cek `find_one`
  (`backend/services/numbering.py:194-220`).
- **Tambahan:** invoice draft yang dihapus meninggalkan **nomor bolong** (`INV-2026-0005` terbit lalu dihapus;
  `routers/invoices.py:319-329`). Tiga deret invoice berjalan bersamaan (`INV-`, `INV-DP-`, `INV-PL-`), denda
  pembatalan berbagi deret `INV-` (`booking_cancel.py:65`). Kesesuaian dengan aturan faktur/pajak **perlu
  dikonfirmasi ke konsultan**. Konfirmasi empiris A1-12/A2-05.
- **Perbaikan:** indeks unik (parsial string) untuk `id` di semua koleksi & nomor bisnis; void alih-alih hapus.

### B-14 — Nama denormalisasi basi setelah master diubah, tanpa kebijakan snapshot vs cache · **Sedang**
- **Bukti data:** setelah rename customer/armada/sopir lewat API: 8 `bookings.customer_name`,
  11 `vehicle_name`, 4 `driver_name`, 4 `invoices.customer_name`, 2 `maintenance.vehicle_name`, serta
  `driver_fee_entries/withdrawals/payouts.driver_name`, `conversations.contact_name` tetap nama lama.
- **Bukti kode:** PATCH master tidak meng-cascade (`backend/routers/customers.py:132-156`, `routers/vehicles.py:139`,
  `routers/drivers.py:134`), padahal master kota/destinasi/titik jemput **meng-cascade** (`routers/pickup_points.py:98,216,362`).
- **Akibat:** pencarian/kalender/laporan per nama tak konsisten. Untuk dokumen legal (invoice/kwitansi)
  snapshot memang benar; untuk tampilan operasional tidak.
- **Perbaikan:** putuskan per field: "snapshot legal" (beku) vs "cache tampilan" (di-cascade atau di-join).

### B-15 — Seed ulang tidak membersihkan data aktivitas → yatim · **Rendah**
- **Bukti:** seed mengosongkan daftar tetap (`scripts/seed_data.py:59-95`) yang tidak memuat
  `driver_fee_entries`, `driver_withdrawals`, `media_assets` (sengaja), dll. Setelah alur API lalu `reseed`:
  1 fee entry menunjuk trip, booking **dan** sopir yang sudah tidak ada (expense akrualnya terhapus), 2 pencairan
  milik sopir tak ada, 1 aset bukti bayar menunjuk booking tak ada (`out/reseed_after_flows_leftovers.json`).
- **Akibat:** hanya di instans demo/`seed_reset.sh`; saldo fee "hantu" (`/payroll/fee-balances` menampilkan
  "(sopir terhapus)").
- **Perbaikan:** seed menghapus semua koleksi turunan transaksi, atau menolak jalan di DB berisi transaksi.

### B-16 — Uang campur int/double & add-on pecahan melanggar INV-1 · **Rendah**
- **Bukti data:** `bookings.add_ons[].amount` tersimpan `250000.75` dan `99999.5` sementara `total_amount`
  dibulatkan → INV-1 selisih 0,25 / 0,5 (BK-0011, BK-0016; gate `verify_data_integrity` INV-1 FAIL, padahal gate
  INV-11 "money integral" PASS karena tidak memeriksa add-on). `base/total/paid` float dari konversi penawaran
  (`routers/quotations.py:299`); float dari seed di `invoices.amount`, `expenses.amount`, `trips.revenue`,
  `customers.lifetime_value`, `leads.value`.
- **Bukti kode:** add-on tidak dilewatkan `money()` (`backend/routers/bookings.py:42-56`, grup `:138-149`).
- **Perbaikan:** normalisasi semua uang ke int saat tulis (termasuk add-on); migrasi tipe. (Selaras A2-25.)

### B-17 — Kamus enum: koersi diam-diam, nilai liar, dan tiga bentuk invoice · **Sedang**
- **Bukti data:** lead `stage:"hot"` → diam-diam `new` (`routers/leads.py:140`); expense `category:"BBM"` →
  diam-diam `other` (`routers/expenses.py:47`) sehingga biaya BBM tercatat "lain-lain" di P&L per kategori;
  `leads.source="Instagram"` tersimpan bebas; `payments.method="refund"` ditulis jalur batal
  (`services/booking_cancel.py:43`) di luar `PAYMENT_METHODS` (`services/refs.py:44`).
  `invoices` punya 3 bentuk: legacy seed (tanpa `kind`/`type`/`paid_before`), normal (`kind=dp|settlement|full`),
  denda (`type=cancellation_fee`) — pembeda berbeda field.
- **Bukti kode tambahan (dugaan efek laporan):** `services/reports.py:14` `BOOKING_STATUSES` tanpa `pending`/`hold`
  → booking menunggu persetujuan/DP tidak dihitung di "booking per status" (`:85-89`).
- **Sehat:** status armada & tipe/metode pembayaran ditolak bila liar (400).
- **Perbaikan:** tolak (400) alih-alih koersi; satu kamus enum SSOT; satu field pembeda invoice + migrasi.

### B-18 — Semua waktu tersimpan UTC, tetapi bucket bulan/tahun memakai prefix string UTC · **Sedang**
- **Bukti data:** profil final: seluruh `start/end_datetime`, `paid_at`, `created_at`, `hold_expires_at`
  berformat `…+00:00` (input `Z`/`+07:00` dinormalisasi — sehat).
- **Bukti kode:** P&L `{"paid_at": {"$regex": "^YYYY-MM"}}` (`backend/services/finance.py:85`,
  `services/finance_automation.py:51-58`), arus kas `$substrBytes 0..7` (`:219, 230, 238`), payroll `str[:10]`
  (`services/payroll.py:57-61`), tahun nomor dokumen UTC (`services/numbering.py:92-103`) — sementara kalender
  booking sudah memakai batas WIB (`routers/bookings.py:85-98`).
- **Akibat (dugaan kuat, tidak direproduksi dengan manipulasi jam):** transaksi 00.00–06.59 WIB tanggal 1 masuk
  bulan/tahun sebelumnya. Selaras A2-11/A1-13/A2-05.
- **Perbaikan:** satu helper "periode bisnis WIB" untuk semua agregasi & penomoran.

### B-19 — Waktu tanpa zona diterima dan ditafsirkan UTC · **Rendah**
- **Bukti:** `backend/services/geo.py:53-54` (`tzinfo None → UTC`). `"2027-01-10T08:00"` tersimpan
  `08:00+00:00` (= 15.00 WIB); date-only `2027-02-01` → 07.00 WIB; permintaan publik `"2027-01-15"` diterima.
  Frontend resmi mengirim ISO UTC (`BookingFormDialog.jsx:16-19`, `BookingWizard.jsx:92`), jadi hanya klien
  API/integrasi yang terdampak. `31/12/2026` ditolak (sehat).
- **Perbaikan:** tolak waktu tanpa zona di API, atau tafsirkan sebagai WIB secara eksplisit dan terdokumentasi.

### B-20 — Rute antar-jemput kedua tanpa kode → HTTP 500 · **Rendah**
- **Bukti:** indeks unik sparse `transfer_routes.code` (`backend/services/booking_public.py:67`) + kode kosong
  disimpan `""` (`backend/routers/transfer_routes.py:70-75`) → rute kedua tanpa kode: `DuplicateKeyError`
  tak tertangani (alur s2, satu-satunya 500).
- **Perbaikan:** jangan simpan `code` kosong (unset) atau indeks parsial `$type:string` + `$gt:""`.

### B-21 — Servis selesai tidak memperbarui `last_service_odometer` → preventif langsung "overdue" · **Sedang**
- **Bukti kode:** `routers/maintenance.py:264-270` memperbarui `last_service_date` & `odometer` saja.
- **Bukti data (E3):** V-02 setelah servis di 50.000 km: `last_service_odometer` tetap 33.000 → preventif
  `due_at_km 43.000, remaining_km −7.000, status overdue` sesaat setelah diservis.
- **Perbaikan:** set `last_service_odometer` (dan jenis servis) saat menyelesaikan servis.

### B-22 — Pencairan fee parsial tidak menandai biaya akrual lunas · **Rendah**
- **Bukti:** `settle` FIFO hanya menandai entri utuh (`services/driver_fee_ledger.py:52-70`). Data: fee
  Rp 150.000, pencairan dibayar Rp 100.000 → expense fee tetap `paid=False` (utang ke sopir terbaca 150.000).
  `unpaid_accrued` belum dipakai laporan mana pun, jadi dampak kecil.
- **Perbaikan:** catat pelunasan parsial (field `paid_amount` per expense) atau ledger pencairan↔fee.

### B-23 — Anomali bawaan seed (terlihat di DB seed bersih tanpa API) · **Rendah**
- Trip selesai untuk BK-0002 padahal booking `confirmed`, sopir trip ≠ sopir booking, `revenue` 2,5 jt ≠ total
  4,35 jt (`scripts/seed_data.py:335-340`); invoice seed tanpa `paid_before` dengan status tak sesuai bayar
  (`INV-…-0001` `sent` padahal DP 1 jt; `…-0002` `draft` padahal DP 1,5 jt; `:484-495`); percakapan demo tertaut
  ke customer yang salah ("Rina (Web)" → PT Maju Jaya, "PT Maju Jaya" → Keluarga Andi; `:920-933`); event
  `wa.inbound` null (pemicu B-02); `audit_logs.entity_id="(seed)"`.
- **Penting:** gate `verify_data_integrity` PASS 36/36 dan `verify_schema` PASS 87/87 pada seed ini — gate
  tidak memeriksa trip↔booking, status invoice vs alokasi, atau kecocokan percakapan, padahal seed adalah
  "data emas" acuan gate.
- **Perbaikan:** perbaiki seed; tambah cek trip↔booking & invoice-allocation ke gate.

### B-24 — Marketing membaca semua trip (pendapatan/laba) dan bisa mengubah status trip · **Kritis** (sampingan; konfirmasi A1-01)
- **Bukti kode:** `backend/routers/trips.py:55-58, 123-140` hanya `get_current_user`; `_driver_scope` mengembalikan
  None untuk peran selain sopir (`:28-35`). `marketing_admin` tidak punya section `gps`/dispatch
  (`backend/permissions_config.py:10-50`).
- **Bukti data (`out/probe_marketing_trip.json`):** marketing@ `GET /api/trips` → 200, 6 trip dengan
  `revenue`/`profit`; `POST /api/trips/{id}/status {"status":"to_pickup"}` → **200**, trip berubah (memicu
  efek "trip mulai": booking `ongoing`, WA ke pelanggan).
- Di luar sudut B — diteruskan ke putaran keamanan/RBAC.

### B-25 — Rujukan aktor & entitas tidak seragam · **Rendah**
- **Bukti data:** `landing_pages.created_by` = email, `media_folders.created_by` = `"sistem"`/email impor,
  `bookings.approved_by`/`payment_proofs.verified_by` = email, field lain = user id; `audit_logs` rombongan
  memakai `entity_type=booking` dengan `entity_id=grp_…` (bukan booking); `ref_type="payroll"` di events/
  notification_tasks tanpa koleksi padanan; `audit_logs.entity_type=auth` menyimpan email sebagai id.
- **Perbaikan:** aktor selalu `user_id` (+ nama snapshot); `entity_type=booking_group` untuk grup.

---

## 4. Hasil eksperimen (maks 6)

| # | Hipotesis | Langkah | Hasil | Membuktikan |
|---|---|---|---|---|
| E1 | Pembayaran ditolak menaikkan `paid_amount` | bayar 1,5 jt `type:"DP"` (400) lalu 500 rb sah | paid 2 jt / Σ 500 rb; `lunas`; invoice `paid`; hilang dari AR; rekonsiliasi `sebagian −1,5 jt`; bayar lanjut ditolak | **Ya** (B-01) |
| E2 | `wa.inbound` kedua dst. hilang | 3 WA masuk nomor baru | event/run/notif 1→1, pesan 5→8, log E11000 null | **Ya** (B-02) |
| E3 | Tanggal non-ISO membuang biaya dari laporan | servis Rp 1,3 jt `completed_at:"31/12/2026"` | P&L Des = 2,6 jt (tanpa 1,3 jt), preventif `date:null`, overdue palsu | **Ya** (B-06, B-21) |
| E4 | Periode payroll non-ISO | payout `01/01/2025–31/01/2025` lalu Des 2026 ISO | 200 berisi trip Des 2026; payout ISO 400 tumpang-tindih | **Ya** (B-07) |
| E5 | Konversi penawaran tidak atomik | 2 convert serentak | 200/200, 2 booking ber-`quotation_id` sama | **Ya** (B-05) |
| E6 | Seed saat install menghapus owner | urutan `install_vps.sh` | `owner_after_seed=0` | **Ya** (B-04) |

Tambahan non-eksperimen: `s5_fresh_install_rules.py` (B-03), `s6_probe_mkt_trip.py` (B-24), reseed setelah
aktivitas (B-15).

## 5. Validator bawaan aplikasi & impor

- `verify_data_integrity.py` (DB akhir): **FAIL** INV-1 (BK-0011, BK-0016) dan INV-2 (BK-0026 = E1); 34 PASS.
  Seed bersih: 36 PASS. Catatan: INV-11 "money integral" PASS padahal add-on pecahan ada (tidak memeriksa
  `add_ons`); INV-25 "no dangling FK" PASS sementara `verify_schema` menemukan 2 rujukan menggantung (cakupan berbeda).
- `verify_schema.py` (DB akhir): **FAIL** `leads.linked_customer_id`, `quotations.customer_id` (B-11); seed bersih 87 PASS.
- `/api/finance/reconciliation` menangkap E1 (`sebagian`) dan denda tercuci BK-0011; `POST
  /finance/reconciliation/sync` **tidak dijalankan** (menulis).
- **Round-trip ekspor → impor:** tidak ada fitur impor data bisnis (hanya ekspor Excel/PDF: master, kalender,
  invoice, laporan). Impor konten `scripts/import_content.py` dijalankan 2× di `audit_profil2`: run-2 **tanpa
  perubahan jumlah dokumen** (47 media dipakai ulang, testimoni di-update) → idempoten.

## 6. Hal yang sehat / terbantah

- Migrasi startup idempoten: `restart` hanya +1 dokumen `settings` (`conversion_worker_state` dari scheduler);
  `reseed+startup` identik; 0 duplikat `id`, `automation_rules(event_type,name)`, `settings.key`, counter,
  expense per fee entry. Backfill fee idempoten (tidak membuat expense ganda pada restart berulang).
- `id` ada & unik di semua koleksi ber-`id`; prefix konsisten per koleksi.
- Semua tanggal booking/pembayaran tersimpan ISO UTC `+00:00` seragam; `Z` & `+07:00` dinormalisasi;
  `31/12/2026` ditolak di booking ERP & publik.
- Idempotensi: retry pembayaran dengan `idempotency_key` sama → 1 pembayaran; verifikasi bukti DP 2× → 1
  pembayaran; kwitansi klik ganda → 1 nomor; refund 1 per booking; batal diulang aman; submit publik dengan
  key sama → booking sama; DP-gate hold→confirmed setelah verifikasi bukti.
- Anti-overpay & anti invoice terbuka ganda bekerja (400/409).
- Fee sopir: 1 entri ↔ 1 expense akrual (nominal sama), pencairan tidak membuat expense; payroll regenerasi
  mengecualikan trip ber-fee (`fee_trips_count=1`, komponen km hanya dari trip tanpa fee); INV-5 laba trip konsisten.
- Rujukan polimorfik `events`/`notification_tasks` (ref_type booking/lead/vehicle/trip/conversation): 0 menggantung.
  Tidak ada payment/invoice/expense/fee/proof yatim pada alur normal.
- Dedupe telepon format umum (spasi/strip/+62/62/0) bekerja; email user dinormalisasi & unik.

## 7. Batasan

- Satu putaran, data kecil (29 booking). Hasil "sehat" pada jalur normal **tidak** membantah masalah
  konkurensi atau jalur langka; hanya satu balapan diuji (E5). Pembayaran/assign/batal paralel tidak diuji di sini.
- 15 koleksi kosong + 25 koleksi yang ditulis kode tetapi tak terisi (iklan, statistik konten, tempat sampah,
  `partner_settlements`, `numbering_rules`, layout dokumen, dll.) hanya bisa dinilai dari kode.
- Integrasi eksternal di-stub (geocode/OSRM gagal cepat, WA mock, tanpa Meta/Google); scheduler hanya hidup
  beberapa detik per boot (hold kedaluwarsa, SLA, sequence, ulasan tidak teruji waktu-nyata).
- Isu batas WIB/UTC (B-18) disimpulkan dari kode + format data, tidak direproduksi dengan memanipulasi jam.
- Mongo lokal 8.0.4 vs produksi `mongo:7` (keduanya standalone; semantik unik/sparse sama).
- B-15 dicatat dari keluaran konsol ke `out/reseed_after_flows_leftovers.json` (DB sudah di-drop).
