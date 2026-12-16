# Verifikasi adversarial: temuan Kritis & Tinggi R3 (keamanan data) dan R4 (jalur tidak bahagia)

| | |
|---|---|
| Tanggal | 2026-12-16 |
| Metodologi | Prompt 11. Tujuannya membantah temuan, bukan mengonfirmasinya |
| Lingkup | 21 temuan. **R3**: R3-01, R3-02 (Kritis); R3-03, R3-04, R3-05, R3-06 (Tinggi). **R4**: R4-01, R4-02, R4-04, R4-06 (Kritis); R4-03, R4-05, R4-07, R4-08, R4-10, R4-11, R4-12, R4-21, R4-24, R4-26, R4-28 (Tinggi) |
| Kode yang divonis | snapshot `audit/src` @ **9e4bb3d**. Semua rujukan `berkas:baris` relatif terhadap root snapshot @ 9e4bb3d, kecuali yang ditandai **@ 4a23ca7** |
| Kode setelah perbaikan | snapshot baca-saja `audit/src_fix` @ **4a23ca7**. Statusnya dibuktikan ulang dengan eksperimen yang sama |
| DB | `audit_verifikasi_v2` (9e4bb3d) dan `audit_verifikasi_v2b` (4a23ca7). Keduanya di-drop setiap kali skrip selesai; di akhir sudah diperiksa bahwa keduanya **tidak tersisa** |
| Skrip & keluaran mentah | `verifikasi/v2/` (rincian di Lampiran B) |
| Keselamatan | Repo dan snapshot hanya dibaca (setelah eksperimen dicek dengan `find -newer`: tidak ada berkas snapshot yang berubah). Unggahan uji ditulis ke `verifikasi/v2/*/run_*/uploads`. Koneksi keluar diblokir di tingkat socket untuk probe R3. Tidak ada pytest/gate dan tidak ada subagen. Keluaran sudah dipindai: tidak ada kata sandi demo, token sesi, atau token publik. Pengakuan: di awal saya sekali menjalankan `git -C src_fix log --oneline` (baca-saja). Worktree itu menunjuk ke gitdir di bawah /home/user/travelhost/.git, jadi perintah itu membaca riwayat commit dari sana. Setelah itu perbedaan kode hanya diambil dengan `diff -r src src_fix`, tanpa git |

---

## 0. Ringkasan

**Hasil vonis (21 temuan):**

| Vonis | Jumlah | ID |
|---|---|---|
| DIKONFIRMASI | **10** | R3-01, R3-03, R3-05¹, R4-02, R4-08, R4-11, R4-12, R4-24, R4-26, R4-28 |
| DIPERSEMPIT | **11** | R3-02, R3-04, R3-06, R4-01, R4-03, R4-04, R4-05, R4-06, R4-07, R4-10, R4-21 |
| DIBANTAH | **0** | — |
| TIDAK BISA DIVERIFIKASI | 0 temuan utuh | ¹ satu sub-klaim R3-05 (mode `PROXY_MODE=behind` di Caddy nyata) tidak bisa diuji in-process |

**Usulan perubahan severity (3):**
- **R4-04**: Kritis → **Tinggi**.
- **R4-06**: Kritis → **Tinggi**.
- **R4-01**: Kritis → **Tinggi**.

Ketiganya bersyarat. R4-01 dan R4-06 butuh dua permintaan yang tiba hampir bersamaan, dalam jendela **≤ 2–5 ms** (V01, V02). R4-04 butuh bukti kedua saat bukti pertama masih pending, **ditambah** ops yang memverifikasi keduanya. Rubrik menempatkan kasus "sama tetapi bersyarat" di Tinggi. Severity 18 temuan lain tetap.

**Status di 4a23ca7:**

| Status | Jumlah | ID |
|---|---|---|
| DIPERBAIKI | **14** | R3-01, R3-02, R3-03, R3-04, R4-01, R4-02, R4-03, R4-04, R4-06, R4-07, R4-10, R4-24, R4-26, R4-28 |
| SEBAGIAN | **5** | R3-05, R3-06, R4-05, R4-08, R4-21 |
| BELUM | **2** | R4-11, R4-12 (jendela crash) |

**Temuan penting dari verifikasi:**

1. **Semua eksperimen asli terulang di 9e4bb3d.**
   - Probe R3 menunjukkan 33 dari 37 celah, sama dengan R3.
   - Semua eksperimen R4 dalam lingkup memberi status yang sama.
   - Dua eksperimen R4 bahkan lebih buruk saat diulang:
     - **X09**: jalur HTTP invoice DP pada scope counter harian baru menghasilkan nomor kembar `DPX1-2026-0001` ×2. R4 sebelumnya menyebut jalur ini "terbantah".
     - **X10**: kembar terjadi di 3 dari 3 percobaan (R4: 1 dari 3).
2. **Jendela balapan sangat sempit, tetapi bisa melebar.** Klik kedua yang datang 2–20 ms kemudian sudah ditolak (V01–V04). Namun backend hanya punya 1 worker, dan `bcrypt.checkpw` berjalan sinkron di event loop saat login (`backend/routers/auth.py:45` → `backend/core_utils.py:76`, ±240 ms). Klik ganda berjarak 100 ms yang terjadi saat ada login berlangsung tetap menghasilkan **COGS sub-charter ganda di 4 dari 4 percobaan** (V07). Jadi temuan balapan tidak dibantah, hanya dipersempit: frekuensinya rendah, tetapi tidak nol.
3. **Sebagian FMEA R4 sudah usang setelah 4a23ca7**, karena 14 temuan sudah tertutup. Dua yang **belum** sama sekali adalah R4-11 dan R4-12: tidak ada transaksi atau langkah idempoten setelah crash. Keduanya terbukti ulang di 4a23ca7 dengan F02 dan F04.
4. **Tiga hasil "masih celah" di 4a23ca7 ternyata positif palsu dari probe lama.** Verifikasi ini memperbaikinya:
   - **T1b (GPS)**: sopir hanya melihat armadanya sendiri. Dicek dengan menyisipkan lokasi armada lain.
   - **T6b (batas per akun)**: batas baru di fix adalah 30 percobaan, sedangkan probe lama hanya mencoba 20 kali.
   - **B01 (nomor invoice WIB)**: probe lama menyuntik jam UTC langsung ke `_now`, sehingga perbaikan WIB terlewati.

---

## 1. Tabel vonis

Keterangan kolom:
- **Sev** = severity asal → usulan.
- **Bukti** = kode @ 9e4bb3d ditambah eksperimen ulang/variasi saya (ID eksperimen di Lampiran B).
- **Status 4a23ca7** = status perbaikan beserta berkas:barisnya @ 4a23ca7.

| ID | Sev | Vonis | Bukti (9e4bb3d + eksperimen verifikasi) | Syarat | Status di 4a23ca7 |
|---|---|---|---|---|---|
| **R3-01** token kosong di unggah bukti | Kritis → **Kritis** | **DIKONFIRMASI** | `backend/routers/booking_public.py:264` membandingkan `"" != str(public_token or "")`, sehingga token kosong lolos. Token hanya dibuat di `routers/booking_public.py:237` (lookup) dan `routers/booking_admin.py:63` (verifikasi/ACC). Caddy meneruskan semua `/api/*` (`deploy/render_caddyfile.sh:35-37,67-69`), jadi tidak ada penahan di lapisan lain. Ulang T4a/T4b/T4d: 200, PII bocor, bukti pending +1, 6 dari 12 kode langsung 200 | Booking tanpa `public_token` yang tidak berstatus pending/cancelled. Ini **sebagian besar booking ERP**, termasuk yang sudah selesai | **DIPERBAIKI**. `routers/booking_public.py:243-252` @ 4a23ca7 (token wajib, `hmac.compare_digest`) dipakai di `:259`, `:273`, `:294`. Ulang T4a → 404, T4d 0 dari 12. Sisa: batas laju per kode belum ada; T4e (XFF) masih lolos di lapisan aplikasi |
| **R3-02** sopir membaca data seluruh armada | Kritis → **Kritis** | **DIPERSEMPIT** | `permissions_config.py:20,40,41`; `routers/vehicles.py:111-118` → `services/trips.py:41-85` tanpa `rbac_scope`; `services/gps.py:206-…` tanpa filter. Ulang T1a: trip sopir lain lengkap dengan `customer_name`/`revenue`. Variasi s4 (lokasi armada lain disisipkan): sopir melihat **armada lain** di `/gps/live` dan `/gps/devices`. `POST /pickup-points` → 200 (SSOT masterdata ❌ untuk sopir) | Inti terbukti: trip, pelanggan, dan pendapatan semua armada; GPS seluruh armada; tulis master. **Bagian biaya perawatan lebih lemah**: SSOT `docs/05_NAVIGATION_MAP.md:203` memberi sopir "👁️ read" Maintenance, jadi melihat `cost` perlu keputusan K-R3-4, bukan jelas pelanggaran | **DIPERBAIKI**. `routers/vehicles.py:118-125,144-147`; `routers/gps.py:62-80` (`_driver_only_own`); `routers/maintenance.py:104-105,124,213`; `routers/pickup_points.py:31-33,57` @ 4a23ca7. Ulang: T1a hanya trip sendiri tanpa revenue, T1c tanpa `cost`, T1d 403, GPS armada lain tidak terlihat (s4). `/gps/summary` masih terbuka tetapi hanya berisi angka hitungan |
| **R3-03** notifikasi bertarget terlihat & dapat ditutup semua peran | Tinggi → **Tinggi** | **DIKONFIRMASI** | `services/notifications.py:26-33` (`{"target_role": None}` untuk semua peran); pembuat menulis `target_role=None` saat `target_user_id` diisi (`services/automation.py:119,156`; `services/notifications.py:111-112`). Ulang T2/T2b. Variasi s4 (notifikasi untuk ops dibuat langsung): terlihat oleh **driver, marketing, ops, owner**; marketing dismiss → 200 | — | **DIPERBAIKI**. `services/notifications.py:31-35` @ 4a23ca7. Variasi s4: hanya ops yang melihat; dismiss oleh marketing → 404 |
| **R3-04** lead-ads publik tanpa tanda tangan | Tinggi → **Tinggi** | **DIPERSEMPIT** | `routers/public.py:370-381` tanpa autentikasi; `services/ads.py:107` (`marketing_consent: True`). Ulang T3a/T3b (seed demo): lead ber-consent dan WA "Halo {nama}…" ke nomor uji. **Variasi tanpa seed** (s5, instalasi baru, `SEED_DEMO` bawaan false di `deploy/install_vps.sh:122`): hanya 4 rule `SYNC_ADDED_RULES` (`services/automation.py:349,365-366`) yang terpasang, tidak ada "Auto-ack lead baru", dan **WA keluar = 0**. Lead ber-consent **tetap** dibuat | Relay WA hanya terjadi bila rule auto-ack aktif (seed demo, tombol owner `POST /automation/rules/reset-defaults` `routers/automation.py:82-91`, atau dibuat manual) **dan** penyedia WA nyata terpasang. Lead palsu ber-consent selalu tercipta. Ini tetap Tinggi: korupsi data lead/atribusi plus persetujuan PDP palsu | **DIPERBAIKI**. `routers/public.py:379-386` @ 4a23ca7 mewajibkan shared secret `LEAD_ADS_WEBHOOK_SECRET` (fail-closed). Ulang T3a → 401, tidak ada lead/WA |
| **R3-05** autentikasi & sesi | Tinggi → **Tinggi** | **DIKONFIRMASI** (sub-klaim mode *behind*: TIDAK BISA DIVERIFIKASI) | `routers/auth.py:35,38,45` (kunci `login:{ip}:{email}`, bcrypt hanya bila email ada); `services/ratelimit.py:65-70` (XFF hop pertama); `routers/users.py:101-104` (reset tanpa cabut sesi); `schemas.py:40,50`; `routers/auth.py:65-71` (token plaintext); `frontend/src/context/AuthContext.js:42`. Ulang T6b/T6c/T6d/T6e/T7a/T7d/T7e: semua celah terulang (selisih waktu 239 vs 5 ms). Variasi s4: 8 sandi salah dari "IP bersama" → login owner yang benar dari IP itu **429**; dari IP lain 200. Ini menunjukkan, di lapisan aplikasi, akibat yang diklaim untuk mode `behind` | Pengambilalihan akun butuh sandi lemah/bocor **dan** banyak IP sumber. Di mode `own`, Caddy mengganti XFF klien dengan IP nyata (dok. resmi). Mode `behind` (`deploy/render_caddyfile.sh:15-17`) tidak bisa diuji tanpa Caddy nyata | **SEBAGIAN**. @ 4a23ca7: batas per akun 30/15 menit (`routers/auth.py:24-28,43-56`; s4: 429 mulai percobaan ke-31), hash dummy untuk waktu (`:28,52`; T6d 237 vs 240 ms), cabut sesi saat reset/nonaktif (`routers/users.py:112`; T7a 401), sandi minimal 8 (`users.py:15,106`; T7e 400). **Belum**: token sesi plaintext (T7d), IP dari XFF di audit/limiter (T6e), spray lintas email dari satu IP (T6c), CSP/`localStorage`, MFA |
| **R3-06** gambar dokumen diganti marketing & tersaji publik | Tinggi → **Tinggi** | **DIPERSEMPIT** | `routers/documents.py:290-306`; `services/media_lib.py:273-297` (tanpa saring source), `:390-418` (`replace_file` menghapus berkas lama); `services/doc_layout.py:185-211`. Ulang S3a/S3b/S3c: terlihat, publik 200, replace → berkas lama hilang dan PDF tanpa TTD. **Variasi s4**: marketing `DELETE /api/media/{id}` hanya soft-delete; berkas tetap ada dan TTD tetap terbaca PDF | Yang berbahaya hanya **replace**: berkas lama terhapus, dan berkas pengganti **tidak** ikut ke PDF, jadi tidak bisa dipakai memalsukan TTD; hanya menghilangkannya. "Tersaji publik" butuh `media_id` = `med_` + 16 hex acak (`core_utils.py:28-29`) yang hanya terlihat oleh pengguna login, jadi tidak bisa dienumerasi anonim. Aksi tercatat audit (`actor_role=marketing_admin`) | **SEBAGIAN**. `services/media_lib.py:49-54` (`LIBRARY_HIDDEN_SOURCES` + `documents`) dipakai di `asset_or_404`/`list_assets`/replace @ 4a23ca7. Ulang S3a: tidak terlihat; S3c: replace 404, berkas aman. **Belum**: `GET /api/public/media/{id}` tetap menyajikan aset `documents` tanpa login (S3b 200; `routers/public.py:640-669` hanya mengubah cache untuk `payment_proof`/`withdrawal`) |
| **R4-01** bayar ∥ batal admin | Kritis → **Tinggi** | **DIPERSEMPIT** | `routers/bookings.py:536-544` (validasi `paid` dari snapshot), `:562-563` (CAS tanpa `paid_amount`); jalur bayar `routers/payments.py:57-68` ber-guard status. Ulang X20: **1 dari 8** (R4: 2–4 dari 8). Variasi V01 (batal owner, bayar ops menyusul d ms): 0 ms → 2–4 dari 6; **2/5/20/100 ms → 0 dari 6**. Waktu proses `/cancel` ±22 ms, tetapi jendela bahaya hanya antara `find_one` dan CAS (1 await `pending_proof`) | Dua staf berbeda bertindak pada booking yang sama dengan selisih kedatangan **< 2 ms**, atau saat event loop tersendat (lihat V07). Akibatnya tetap uang tanpa refund/denda dan tidak terdeteksi, tetapi bersyarat, sehingga Tinggi | **DIPERBAIKI**. `routers/bookings.py:581-590` @ 4a23ca7 (CAS memuat `paid_amount` → 409); tolak: `routers/booking_lifecycle.py:140`. Ulang X20 dan V01: 0 batal-dengan-uang |
| **R4-02** hold kedaluwarsa / batal pelanggan setelah bayar sebagian | Kritis → **Kritis** | **DIKONFIRMASI** | Penyapu `services/notifications.py:238-286` (CAS tanpa `paid_amount`); `services/booking_public.py:452-474` (`cancel_public` tanpa cek uang); status page `services/booking_public.py:374` (`can_cancel` tetap true setelah bukti sebagian diverifikasi). Ulang R01/R02/S01: `cancelled` dengan Rp250 rb / Rp200 rb / Rp100 rb, audit 0, bayar lanjutan 400, tidak ada jalur refund (cancel ulang = idempoten tanpa refund `routers/bookings.py:524-525`). Laporan hold hangus hanya menampilkan DP, bukan terbayar; templat WA-nya bahkan berbunyi "DP belum masuk" (`frontend/src/components/app/HoldExpiredReport.jsx:78,187`) | Alur bisnis biasa (DP sebagian lalu lewat batas, atau pelanggan batal sendiri), bukan balapan. Tidak ada argumen yang membantah | **DIPERBAIKI**. `services/notifications.py:279-292` (hold ber-DP sebagian tidak dibatalkan; ops diberi tugas) dan `:293-297` (CAS `paid_amount`); `services/booking_public.py:462,478-486` @ 4a23ca7. Ulang R01: tetap `hold`, masuk piutang. R02: batal 400 |
| **R4-03** bayar ∥ checkout (recompute menimpa paid) | Tinggi → **Tinggi** | **DIPERSEMPIT** | `services/trips.py:232-237` → `services/finance.py` `recompute_booking_payment`; `routers/payments.py:103-106` mengakui risiko itu. Ulang X22 (PauseDB, deterministik): paid 0, Σ Rp1,6 jt > total. **V08 tanpa interleaving paksa**: 1 dari 30 (hanya pada jeda 8 ms) | Recompute trip harus jatuh di antara `$inc` dan `insert` pembayaran (1 await). Jarang, tetapi terjadi alami. INV-2 menangkapnya bila dijalankan | **DIPERBAIKI**. `services/trips.py:245` → `services/finance.py:57` (`refresh_payment_status`, tanpa menimpa paid); `services/booking_cancel.py:86-89`; `routers/booking_lifecycle.py:182` @ 4a23ca7. Ulang X22: paid tetap Rp600 rb, bayar lebih → 400 |
| **R4-04** bukti transfer 2× → DP 2× | Kritis → **Tinggi** | **DIPERSEMPIT** | `routers/booking_public.py:255-279` dan `services/booking_public.py:399-449` tanpa cek bukti pending; `routers/booking_admin.py:104` (kunci `proof:{id}`). Ulang X23: 2 pembayaran, Rp1,35 jt untuk transfer Rp675 rb. **Variasi V05**: bukti kedua 300 ms **kemudian** (bukan paralel) tetap 200, jadi yang menahan hanya UI. UI publik memang menahan: tombol `disabled={busy}` (`frontend/src/components/public/booking/PaymentInstructions.jsx:230`) dan form disembunyikan setelah unggah (`can_upload_proof=false`, `services/booking_public.py:372`) | Butuh (a) bukti kedua saat bukti pertama pending (tab/perangkat lain, halaman basi, atau panggilan API langsung/sengaja) **dan** (b) ops memverifikasi **kedua baris** antrean (`frontend/src/components/app/PaymentProofsPanel.jsx`) tanpa mencocokkan mutasi bank. Bersyarat dan bisa terdeteksi lewat rekonsiliasi bank, sehingga Tinggi | **DIPERBAIKI**. `services/booking_public.py:418-422` (tolak bila ada pending) dan `:442-446`; indeks unik parsial `server.py:344-346` @ 4a23ca7. Ulang X23: unggah kedua 400, 1 pembayaran. V05: 400 |
| **R4-05** idempotensi pembayaran lemah | Tinggi → **Tinggi** | **DIPERSEMPIT** | `routers/payments.py:49-53` (kunci global dari body saja). Ulang X01/X03/X04/W05: semua terulang | **X01/X03/X04 butuh klien yang tidak ada di repo.** UI selalu mengirim `idempotency_key` di body, acak per buka dialog (`frontend/src/components/app/PaymentDialog.jsx:39,53-54`), tidak pernah lewat header, dan tidak pernah dipakai ulang lintas booking. Satu-satunya jalur nyata adalah **W05**: dialog ditutup lalu dibuka ulang setelah kegagalan ambigu. Itu pun dialog menampilkan riwayat pembayaran booking (`PaymentDialog.jsx:97-99`), dan guard overpay membatasi Σ ≤ total. Kemungkinan rendah, dampak uang ganda tetap, jadi Tinggi | **SEBAGIAN**. `routers/payments.py:68-79` @ 4a23ca7: header diterima; kunci sama untuk booking/nominal lain → 409 (X03 1 pembayaran, X04 409). **Belum**: tanpa kunci → 10 catatan (X01), dialog dibuka ulang → 2 pembayaran (W05) |
| **R4-06** sub-charter confirm/settle ganda; confirm ∥ cancel | Kritis → **Tinggi** | **DIPERSEMPIT** | `routers/subcharters.py:178-196,199-223,240-256` (cek status di Python lalu `update_one({"id"})`); `services/subcharter.py:89-108`. Tombol ikon tanpa `busy`/konfirmasi (`frontend/src/features/app/Partners.jsx:69-82,143,145`). Ulang X12: 5 COGS, 5 pelunasan (Rp12,5 jt), *lost update* batal. **V02**: klik kedua 2 ms kemudian → confirm masih ganda 0–1 kali, settle aman; **≥ 5 ms → aman**. **V07**: klik ganda berjarak 100 ms **bersamaan dengan login** (bcrypt sinkron) → COGS ganda **4 dari 4** | Dua permintaan tiba < 2–5 ms, **atau** klik ganda biasa saat event loop tersendat (login/bcrypt, pekerjaan CPU sinkron lain). Penyebabnya: 1 worker. Bersyarat, sehingga Tinggi. Ada efek kas keluar ke mitra bila ops benar-benar mentransfer berdasarkan catatan ganda | **DIPERBAIKI**. `routers/subcharters.py:192-200` (CAS `requested→confirmed`) dan `:222-224` (CAS settle); indeks unik `server.py:336-343` @ 4a23ca7. Ulang X12, V02, V07: 1 COGS, 1 pelunasan; confirm ∥ cancel → 409 + `cancelled` |
| **R4-07** payroll generate ganda | Tinggi → **Tinggi** | **DIPERSEMPIT** | `routers/payroll.py:79-91` (cek tumpang-tindih lalu `build_accrual` lalu insert). Ulang X14: 5 payout, 5 expense Rp15 jt setelah tiap payout disetujui. **V03** (owner lalu ops menyusul): 0–2 ms → ganda; **≥ 5 ms → 400** | Generate kedua harus tiba ≤ 2–5 ms (atau saat event loop tersendat); generate berurutan ditolak. Payout ganda **terlihat** di daftar, dan uang ganda baru terjadi bila ops menyetujui setiap baris kembar | **DIPERBAIKI**. `routers/payroll.py:89-91` (`named_lock` per sopir) + `services/payroll.py:191-204` (bulk) @ 4a23ca7. Ulang X14 dan V03: 1 payout. Catatan: tanpa indeks unik (driver, periode); penjagaan hanya lewat lock |
| **R4-08** nomor dokumen kembar | Tinggi → **Tinggi** | **DIKONFIRMASI** (lebih kuat) | `services/counters.py:18-26` (upsert tanpa indeks unik; tidak ada `create_index` untuk `counters`/`invoices.number`/`receipt_no` di 9e4bb3d: grep kosong); `services/numbering.py:207-212` (`start` cek-lalu-set). Ulang: X07b 11 dari 30 scope ganda, kwitansi KWX kembar 1; X10 kembar di **3 dari 3** percobaan (9 nomor); **X09 jalur HTTP invoice DP: `DPX1-2026-0001` ×2**, membantah klaim R4 bahwa jalur ini terbantah. Scope DP bahkan reset **harian** (`invoice_dp:20261216`), sehingga jendela "scope baru" muncul setiap hari | Permintaan paralel pada scope counter yang baru dibuat (setiap periode reset; harian untuk DP), atau aturan ber-`start` | **SEBAGIAN**. Indeks unik `counters.id`, `invoices.number`, `payments.receipt_no` di `server.py:322-329` @ 4a23ca7. X07b: 0 ganda; X09: 0 kembar. **Belum**: `start` masih non-atomik (`services/numbering.py:213-215` @ 4a23ca7). X10b masih menghasilkan 6 nomor kembar dari `generate`, dan lewat HTTP yang kalah kini gagal **HTTP 500** (X10 percobaan 2: 4 dari 8) |
| **R4-10** konversi penawaran ganda | Tinggi → **Tinggi** | **DIPERSEMPIT** | `routers/quotations.py:263-265,311-328` (cek `booking_id`, insert di kunci **armada**, `converted` tanpa CAS). Ulang X16: 4 armada → 4 booking; armada sama → 1. **V04**: konversi kedua (armada lain) 0–2 ms → 2 booking; **≥ 5 ms → 400** | Butuh dua konversi **dengan armada berbeda** dalam ±5 ms. Klik ganda dari satu dialog mengirim armada yang sama, sehingga diserialkan. Praktis hanya terjadi bila dua admin mengonversi bersamaan | **DIPERBAIKI**. `routers/quotations.py:258-264` (`named_lock` per penawaran) + `server.py:332-335` (unik `bookings.quotation_id`) @ 4a23ca7. Ulang X16 dan V04: 1 booking |
| **R4-11** crash setelah refund → tanpa invoice denda, armada macet | Tinggi → **Tinggi** | **DIKONFIRMASI** | `services/booking_cancel.py:17-83` berurutan; retry keluar awal di `routers/bookings.py:524-525`; pelepasan dan audit setelah pembukuan `:571-575`. Ulang F02: 500, `cancelled`, invoice denda 0, trip `standby`, retry 200 tanpa melengkapi. Pemicu produksi nyata: restart `deploy/update.sh`, atau error di langkah berikut | Proses mati/exception di tengah `post_cancellation` | **BELUM**. F02 terulang identik di 4a23ca7: `routers/bookings.py:535-536` masih keluar awal bila `cancelled`; `post_cancellation` belum melanjutkan langkah yang hilang |
| **R4-12** crash checkout → fee sopir hilang permanen | Tinggi → **Tinggi** | **DIKONFIRMASI** | `services/trips.py:198-199` (keluar awal bila `completed`), fee hanya di `:268-290`; tidak ada backfill yang membuat `driver_fee_entries` untuk trip selesai yang tidak punya entri (insert hanya di `services/trips.py:285`); `routers/booking_lifecycle.py:167-169`. Ulang F04: booking `ongoing`, fee 0, retry 200 tanpa efek, "Selesaikan booking" tetap tanpa fee | Proses mati/exception setelah CAS trip `completed` | **BELUM**. F04 terulang identik; `services/trips.py` @ 4a23ca7 masih keluar awal di `:201-202` |
| **R4-21** tanggal bisnis UTC | Tinggi → **Tinggi** | **DIPERSEMPIT** | `services/numbering.py:92-93,197` (`_now()` UTC); `services/finance.py:83-85` (awalan string `paid_at`); `services/payroll.py:55-61` (`str(stamp)[:10]`). Ulang B01/B02/B03 dan V06: invoice 1 Jan 00:30 WIB → `INV-2026-…`; Rp2 jt 1 Des 00:30 WIB → November; trip 1 Mei 00:30 WIB → payroll April | Hanya transaksi/penerbitan pada **00:00–06:59 WIB di hari pertama periode** (tahun untuk nomor; bulan untuk laba-rugi/payroll). Pembayaran umumnya dicatat ops di jam kerja, jadi frekuensi rendah. Checkout sopir dini hari lebih mungkin. Dampaknya tetap mengubah laporan, sehingga Tinggi | **SEBAGIAN**. Nomor: `services/numbering.py:93-96` @ 4a23ca7 (WIB; V06 → `INV-2027-0001`). Laba-rugi: `services/finance.py:12,100` @ 4a23ca7 (B02 benar). **Belum**: payroll `services/payroll.py:55-61` @ 4a23ca7 masih memotong string UTC (B03: trip 1 Mei 00:30 WIB tetap masuk April) |
| **R4-24** batal saat trip berjalan | Tinggi → **Tinggi** | **DIKONFIRMASI** | `routers/bookings.py:522-523` hanya melarang `completed`; `services/trips.py:476-493` membatalkan trip berjalan dan melepas armada. Ulang R03: trip `cancelled`, armada `available`, checkout 400, fee 0 | Admin membatalkan saat `on_trip` (aksi sah tetapi jarang) | **DIPERBAIKI**. `routers/bookings.py:537-544` @ 4a23ca7 (tolak bila `ongoing`/`to_pickup`/`on_trip`). Ulang R03: 400, trip tetap jalan, fee 1 |
| **R4-26** refund → "Selaraskan" → invoice DP hidup lagi → WA tagihan | Tinggi → **Tinggi** | **DIKONFIRMASI** | `services/finance_automation.py:144-149` (`_status_from_paid` menurunkan `paid`→`sent`), `:193-212`; `routers/invoices.py:257-269`. Ulang R06: `paid→sent`, WA invoice untuk booking batal 200. Tambahan: setelah turun ke `sent`, penyapu lewat tempo (`services/notifications.py:179-202`) juga bisa mengirim `invoice.overdue` ke pelanggan yang sudah di-refund, tanpa klik "Kirim WA" | Ada yang menekan "Selaraskan" (manual, `routers/finance.py:48`) setelah refund penuh | **DIPERBAIKI**. `services/finance_automation.py:146-151` (paid tidak diturunkan), `:206-212` (lewati booking batal); `routers/invoices.py:259-268`; `services/notifications.py:191-196` @ 4a23ca7. Ulang R06: tetap `paid`, kirim WA 404 |
| **R4-28** `trips.revenue` basi setelah jadwal ulang | Tinggi → **Tinggi** | **DIKONFIRMASI** | `routers/dispatch.py:255` (salin saat assign); `routers/bookings.py:659-663` (jadwal ulang tanpa sinkron). Dampak nyata dicek: **komisi % payroll** default dari `trips.revenue` (`services/payroll.py:81-82`), laba trip (`services/finance.py:66-75`), statistik armada/Fleet ROI (`services/trips.py:54,68`; `services/analytics.py:200`). Laba-rugi kas **tidak** terdampak (`finance.py:85` memakai `payments`). Ulang R08: total Rp2,25 jt → Rp8,1 jt, revenue trip tetap Rp2,25 jt | Harga berubah setelah trip dibuat (jadwal ulang/PATCH total) | **DIPERBAIKI**. `services/trips.py:504-518` (`sync_trip_revenue`), dipanggil `routers/bookings.py:445-447,706-707` @ 4a23ca7. Ulang R08: revenue trip mengikuti Rp8,1 jt |

---

## 2. Argumen bantahan yang diuji, per temuan

### R3-01 (dikonfirmasi)
Argumen bantahan yang dicoba, dan hasilnya:
- **"Caddy atau middleware menahan."** Tidak: semua `/api/*` diteruskan apa adanya.
- **"Booking ERP juga diberi token."** Hanya saat ada verifikasi/tolak bukti, ACC permintaan web, atau lookup (`routers/booking_admin.py:63`, `routers/booking_public.py:237`). Booking yang dibuat langsung di ERP lalu dikonfirmasi tidak pernah punya token.
- **"Batas laju menahan enumerasi."** Batasnya 10/menit/IP. Di mode Caddy `own`, IP-nya memang IP nyata, tetapi itu tetap ±14.400 percobaan per hari per IP terhadap kode berurutan `BK-0001…` (`services/counters.py:29-31`).
- **"Status completed menolak unggah."** Tidak ada cek seperti itu di router 9e4bb3d (`:266-269` hanya menolak `cancelled`/`pending`), jadi riwayat booking selesai juga terbuka. Ini dari baca kode; seed tidak berisi booking `completed` tanpa token.

Kesimpulan: rubrik "akses tanpa autentikasi ke data pribadi/keuangan" terpenuhi penuh. **Kritis tetap.**

### R3-02 (dipersempit)
- **Penahan di SSOT?** SSOT memberi sopir "👁️ read" Armada dan Maintenance (`docs/05_NAVIGATION_MAP.md:190,203`). Karena itu melihat catatan perawatan **termasuk biaya** belum tentu melanggar SSOT; perlu keputusan K-R3-4.
- **Yang tetap pelanggaran jelas:**
  - trip, pelanggan, dan pendapatan armada lain (SSOT Booking = "trip miliknya", `:186`);
  - GPS seluruh armada (SSOT GPS sopir = "kirim lokasi/check-in", `:202`);
  - tulis master titik jemput (SSOT masterdata ❌, `:193`).
- **Kelemahan pembuktian GPS asli:** probe R3 T1b hanya melihat 1 armada ber-lokasi, sehingga belum membuktikan "armada lain". Variasi s4 menutup celah bukti ini: lokasi disisipkan untuk armada yang bukan milik sopir, dan armada itu terlihat oleh sopir.
- **Peran lain:** marketing ditolak 403 di `/gps/live`, sesuai deklarasi.

Kesimpulan: **Kritis tetap**, karena rubrik eksplisit menyebut "sopir … ke data di luar haknya".

### R3-03 (dikonfirmasi)
- Probe asli bergantung pada lead-ads. Di 4a23ca7 jalur itu kini 401, sehingga T2 di 4a23ca7 menjadi "aman" secara semu.
- Variasi s4 membuat notifikasi bertarget langsung lewat `services.notifications.create_task`, dengan bentuk dokumen yang sama dengan `_do_notification`. Hasilnya membuktikan celah di 9e4bb3d dan perbaikannya di 4a23ca7 secara independen dari lead-ads.

### R3-04 (dipersempit)
- Severity R3 sudah menyebut syarat rule aktif, tetapi tabel register R3 menulis WA relay seolah selalu terjadi.
- Uji instalasi tanpa seed membuktikan rule auto-ack **tidak** terpasang otomatis di 9e4bb3d. `sync_system_rules` menandai rule lama sebagai "sudah terpasang" tanpa menyisipkannya (`services/automation.py:365-374`).
- Lead ber-consent palsu tetap terjadi pada semua instalasi.

### R3-05 (dikonfirmasi; satu sub-klaim tidak bisa diverifikasi)
- Severity Tinggi wajar sebagai eskalasi hak bersyarat.
- Penahan nyata di produksi: XFF palsu ditimpa Caddy di mode `own`.
- Pengamatan tambahan: setiap percobaan login menahan event loop ±240 ms (bcrypt sinkron). Brute-force terdistribusi karenanya juga memperlambat seluruh aplikasi (lihat temuan sampingan TS-1).

### R3-06 (dipersempit)
- Penghapusan oleh marketing **tidak** merusak PDF, karena hanya soft-delete.
- Penggantian merusak PDF, tetapi tidak bisa dipakai memalsukan TTD.
- Akses publik butuh id acak 64-bit.
- Tetap **Tinggi** sebagai BFLA: marketing mengubah aset dokumen legal milik menu Dokumen (owner).

### R4-01, R4-06, R4-07, R4-10, R4-03 (dipersempit: balapan)
- **Asumsi R4 yang benar:** "motor menjalankan operasi di thread pool sehingga in-process mewakili produksi."
- **Yang belum diukur R4:** lebar jendela. Variasi jeda V01–V04 dan V08 mengukurnya:
  - R4-01 dan settle sub-charter: < 2 ms;
  - confirm sub-charter dan payroll: 2–5 ms;
  - konversi penawaran: 5–20 ms;
  - R4-03: kejadian alami 1 dari 30.
- **Sebaliknya**, 1 worker plus bcrypt sinkron membuat klik ganda manusia (100 ms) tetap bisa jatuh di jendela itu saat ada login (V07: 4 dari 4). Karena itu tidak ada yang **dibantah**.
- **Usulan:**
  - O (kemungkinan) pada FMEA diturunkan.
  - Untuk R4-01 dan R4-06, severity diturunkan Kritis → Tinggi karena bersyarat.
  - R4-07 dan R4-10 tetap Tinggi, tetapi syaratnya dipertegas: R4-07 butuh ops menyetujui baris kembar; R4-10 butuh dua konversi dengan armada **berbeda**.

### R4-02 (dikonfirmasi, Kritis)
- **Argumen bantahan:** "uang tidak hilang, tetap tercatat sebagai pembayaran." Ditolak. Booking berstatus batal, tidak ada jalur in-app untuk mencatat refund (bayar ditolak 400, batal ulang idempoten tanpa refund), dan laporan hold hangus menyarankan WA "DP belum masuk" kepada pelanggan yang sudah membayar.
- **Pemicunya alur bisnis normal**, bukan balapan, jadi tidak ada syarat yang menurunkan severity.

### R4-04 (dipersempit → Tinggi)
- **Ke arah lebih luas:** V05 menunjukkan server menerima bukti kedua kapan pun selama yang pertama pending, jadi pemicunya bukan hanya klik ganda.
- **Ke arah lebih sempit:**
  - UI publik menahan klik ganda dan menyembunyikan form.
  - Dampak uang baru terjadi bila ops memverifikasi dua baris antrean untuk satu booking. Langkah verifikasi itu menurut desain adalah tempat mencocokkan mutasi bank.

### R4-05 (dipersempit)
- Tiga dari empat sub-mekanisme butuh klien yang tidak ada (lihat tabel).
- Jalur nyata (dialog dibuka ulang) diperkecil oleh riwayat pembayaran yang tampil di dialog.

### R4-08 (dikonfirmasi, lebih kuat)
- Ulangan saya menemukan kembar juga di jalur HTTP X09 yang sebelumnya dinyatakan aman.
- Scope DP harian membuat jendela "scope baru" muncul setiap hari.

### R4-11, R4-12 (dikonfirmasi)
- Argumen bantahan "crash jarang" hanya menurunkan O, bukan severity. Temuan ini memang dirumuskan bersyarat.
- Tidak ada pemulih: tidak ada backfill fee dan tidak ada kelanjutan `post_cancellation`.

### R4-21 (dipersempit)
- Dampaknya nyata, tetapi hanya terjadi pada 7 jam di awal setiap periode.
- Penomoran hanya terdampak di batas reset (tahunan untuk invoice).

### R4-24, R4-26, R4-28 (dikonfirmasi)
- R4-26 justru sedikit lebih luas: WA lewat-tempo otomatis juga bisa terkirim.
- R4-28: dampak ke payroll komisi % diverifikasi dari kode. Laba-rugi kas tidak terdampak.

---

## 3. Catatan eksperimen

- **Probe R3 asli** (`s2_targeted.py`, `s3_docs_media.py`) disalin ke `v2/r3/`. Perubahannya hanya nama DB, folder keluaran/unggahan, dan root kode via env `AUDIT_REPO`. Hasilnya:
  - 9e4bb3d: 33 dari 37 celah, plus S3a–S3c celah. Identik dengan R3.
  - 4a23ca7: 14 dari 35 celah, plus S3b. Untuk temuan dalam lingkup, T1b dan T6b adalah positif palsu probe (lihat §0 butir 4). T2 tercatat "aman" secara semu, karena lead-ads kini 401 sehingga tidak ada notifikasi yang diuji; status R3-03 dibuktikan ulang dengan s4.
- **Harness R4 asli** (`exp_money/retry/crash/sched/bound/reversal/detect`) disalin ke `v2/nh/`. Ulangan 9e4bb3d memberi status yang sama dengan R4, kecuali X09 (kini terbukti) dan rentang X20 (1 dari 8).
- **Variasi baru:**
  - `v2/nh/exp_var.py`: V01–V08 (jeda, peran berbeda, urutan dibalik, unggah berurutan, jam WIB, penguat event loop, bayar ∥ checkout tanpa PauseDB);
  - `v2/r3/s4_variasi.py`: GPS armada lain, notifikasi bertarget langsung, booking completed, kunci akun IP bersama, batas per akun 35×, hapus aset dokumen;
  - `v2/r3/s5_r304_tanpa_seed.py`: instalasi tanpa seed.
- **Peran yang dipakai di variasi:**
  - V01: batal owner, bayar ops.
  - V02: confirm ops, settle owner.
  - V03: generate owner lalu ops.
  - s4: driver, marketing, ops, owner, dan anonim.
  - "Tenant kedua" tidak relevan (single-tenant). Sebagai gantinya dipakai sopir lain/armada lain.
- **Batasan:**
  - Tanpa latensi jaringan dan tanpa Caddy nyata.
  - Mode `PROXY_MODE=behind` tidak diuji.
  - Frekuensi produksi tetap taksiran; V01–V08 hanya mengukur lebar jendela in-process.

---

## Lampiran A — Temuan sampingan (tanpa severity)

- **TS-1. bcrypt sinkron di event loop.** `routers/auth.py:45` memanggil `core_utils.verify_password` → `bcrypt.checkpw` (`core_utils.py:76`) langsung di handler `async`. Akibatnya setiap login menahan satu-satunya worker ±240 ms (T6d). Ini memperlebar jendela balapan (V07) dan membuat banjir percobaan login juga memperlambat seluruh aplikasi. Hal yang sama berlaku di 4a23ca7, yang kini juga menjalankan bcrypt untuk email tak terdaftar (hash dummy).
- **TS-2 (4a23ca7). Batas per akun bisa dipakai mengunci akun orang lain.** Batas 30 kegagalan per 15 menit lintas IP (`routers/auth.py:24-28,43-46` @ 4a23ca7) memungkinkan siapa pun mengunci akun mana pun, termasuk owner. Dalam s4: setelah 30 sandi salah dari IP berganti, login **benar** pemilik akun dijawab 429. Ini kompromi desain yang perlu disadari, misalnya dengan menyediakan jalur pemulihan owner.
- **TS-3 (4a23ca7). Balapan `start` penomoran kini menjadi HTTP 500.** Karena indeks unik `invoices.number`, permintaan yang kalah dijawab 500 (X10 di 4a23ca7: 4 dari 8 pada satu percobaan). Error yang sama (`DuplicateKeyError`) bisa muncul di langkah invoice denda pada `post_cancellation`. Itu tepat titik crash R4-11, jadi menjadi pemicu crash nyata.
- **TS-4 (4a23ca7). Aset privat masih tersaji tanpa login.** `GET /api/public/media/{id}` masih menyajikan aset `documents`, `payment_proof`, dan `withdrawal` tanpa login bila id diketahui (`routers/public.py:640-669` @ 4a23ca7 hanya mengubah `Cache-Control`). Id-nya acak 64-bit.
- **TS-5. Templat WA laporan "Hold Hangus" menyesatkan.** Templatnya menyatakan "batal otomatis karena DP belum masuk" (`frontend/src/components/app/HoldExpiredReport.jsx:78`), walaupun booking itu mungkin sudah menerima DP sebagian (lihat R4-02).

## Lampiran B — Skrip, keluaran mentah, cara mengulang

Semua jalur di bawah relatif terhadap `<folder-kerja-audit>/verifikasi/v2/`.

| Berkas | Isi |
|---|---|
| `boot.py` | salinan `audit/boot.py`; root kode dari env `AUDIT_REPO`; hanya DB `audit_verifikasi_v2`/`audit_verifikasi_v2b` yang diizinkan |
| `r3/common_r3.py`, `r3/s2_targeted.py`, `r3/s3_docs_media.py` | probe R3 asli, diadaptasi |
| `r3/s4_variasi.py`, `r3/s5_r304_tanpa_seed.py` | variasi verifikasi |
| `r3/run_src/out/{targeted,docs_media,variasi,r304_tanpa_seed}.json` | keluaran @ 9e4bb3d |
| `r3/run_fix/out/{targeted,docs_media,variasi}.json` | keluaran @ 4a23ca7 |
| `nh/*.py` (+ `nh/exp_var.py`) | harness R4 asli, diadaptasi, ditambah variasi V01–V08 |
| `nh/run_src/out/results_full_rerun.json`, `results_var.json`, `results_var8.json` | keluaran @ 9e4bb3d (ulangan penuh, V01–V07, V08) |
| `nh/run_fix/out/results_full_rerun.json`, `results_var.json` | keluaran @ 4a23ca7 |
| `nh/run_src_1.log`, `nh/run_fix_1.log`, `nh/run_src_var.log`, `nh/run_fix_var.log`, `nh/run_src_var8.log` | stdout ringkas |

Cara mengulang (venv audit):

```bash
cd <folder-kerja-audit>/verifikasi/v2
# 9e4bb3d
(cd r3 && AUDIT_TAG=src AUDIT_DB=audit_verifikasi_v2 ../../../../venv/bin/python -I -B s2_targeted.py)
(cd nh && AUDIT_TAG=src AUDIT_DB=audit_verifikasi_v2 ../../../../venv/bin/python -I -B run_all.py exp_money exp_retry exp_crash exp_sched exp_bound exp_reversal exp_detect)
(cd nh && AUDIT_TAG=src AUDIT_DB=audit_verifikasi_v2 ../../../../venv/bin/python -I -B run_all.py exp_var)
# 4a23ca7: tambahkan AUDIT_REPO=<folder-kerja-audit>/src_fix AUDIT_TAG=fix AUDIT_DB=audit_verifikasi_v2b
```

Setiap skrip men-drop DB-nya di akhir. Daftar DB setelah verifikasi selesai: `admin, config, local, travel_check`, artinya tidak ada DB `audit_verifikasi_*` yang tersisa.
