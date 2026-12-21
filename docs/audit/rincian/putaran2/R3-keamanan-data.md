# R3 — Audit Keamanan Lapisan Data RahazaTrans (Putaran 2)

| | |
|---|---|
| Tanggal | 2026-12-16 |
| Kode yang diaudit | snapshot baca-saja commit **9e4bb3d** (semua rujukan `berkas:baris` relatif root snapshot @ 9e4bb3d) |
| Sudut | R3 — keamanan data: isolasi peran & endpoint publik bertoken, otorisasi objek/properti, injeksi, rahasia & autentikasi, siklus hidup PII (UU PDP), jejak audit, batas penyalahgunaan |
| Metode | baca kode + boot in-process (`boot.py`) di DB lokal `audit_keamanan` dengan seed demo (DB **sudah di-drop**); koneksi keluar non-loopback **diblokir** di tingkat socket (0 percobaan tercatat); unggahan diarahkan ke folder kerja, bukan ke repo |
| Skrip & keluaran | `keamanan/s1_matrix_get.py`, `keamanan/s2_targeted.py`, `keamanan/s3_docs_media.py`, helper `keamanan/common_r3.py`; keluaran `keamanan/out/*.json` |
| Penomoran putaran 1 | memakai register laporan gabungan `putaran1/2026-12-16-audit-data.md`: **E-01** trips/locations, **E-02** bukti transfer di Media Library, **E-03** dasbor, **E-04** bukti pencairan & gambar dokumen (brief orkestrator menomori tiga yang pertama berbeda urutan; isinya sama) |

Severity memakai rubrik brief. Setiap temuan diberi vektor gaya **CVSS 3.1** sebagai alasan (perkiraan, bukan skor resmi).
Hal hukum ditandai **"perlu dikonfirmasi ke konsultan"**. Nilai rahasia (kata sandi demo, token, kunci) **tidak** ditulis; hanya lokasinya.

---

## 0. Ringkasan untuk pemilik

**Apa yang diperiksa.** Siapa bisa melihat/mengubah data apa (owner, admin operasional, admin marketing, sopir,
dan pengunjung tanpa login), seberapa kuat login dan sesi, apakah input bisa "menyelinap" ke database, di mana rahasia
disimpan, bagaimana data pribadi pelanggan & sopir disimpan/dibagikan/dihapus, dan apakah jejak audit bisa dipercaya.

**Kabar baik.** Pintu-pintu yang dideklarasikan memang dijaga sesuai deklarasinya (212 route GET × 5 peran diuji: tidak
ada satu pun yang lolos melebihi daftar izin di kode). Kata sandi di-hash bcrypt, hash tidak pernah ikut respons, logout
dan penonaktifan akun langsung berlaku, token tautan publik kuat (24 byte acak), isi HTML disaring, webhook Lead Ads Meta/
OpenWA/GPS menolak tanpa kunci, kredensial iklan dienkripsi.

**Yang paling perlu Anda ketahui (semua dibuktikan langsung, bukan dugaan):**
1. **Siapa pun di internet bisa membuka ringkasan pesanan yang dibuat admin di ERP** hanya dengan menebak kode booking
   (BK-0001, BK-0002, …): nama pelanggan, rute, jadwal, total & yang sudah dibayar — sekaligus menitipkan "bukti transfer"
   palsu ke antrean verifikasi tim. Penyebabnya: halaman unggah bukti menerima *token kosong* untuk pesanan yang memang
   tidak punya token (R3-01, **Kritis**).
2. **Sopir masih bisa melihat data di luar tugasnya** lewat menu Armada/GPS/Perawatan: nama pelanggan, rute dan pendapatan
   setiap perjalanan semua armada, posisi GPS seluruh armada, biaya bengkel. Perbaikan E-01 hanya menutup `/api/trips` &
   `/api/locations`; pintu samping ini belum (R3-02, **Kritis**).
3. **Notifikasi yang ditujukan ke satu agen terlihat oleh semua peran** (termasuk sopir), dan sopir bisa "menutupnya"
   sehingga agen tidak lagi melihat pengingat (R3-03).
4. **Formulir "Lead Ads" publik tanpa tanda tangan** bisa dipakai siapa pun untuk membuat nomor WhatsApp bisnis Anda
   mengirim pesan berisi teks pilihan penyerang ke nomor sembarang, dan mencatat "sudah setuju promosi" untuk orang
   yang tidak pernah setuju (R3-04).
5. **Login**: percobaan tebak sandi hanya dibatasi per (IP + email); mengganti sandi tidak memutus sesi lama (7 hari);
   sandi 1 huruf bisa dipasang saat reset (R3-05).
6. **Admin marketing bisa mengganti gambar tanda tangan/stempel dokumen**; berkas lama terhapus dan invoice/kwitansi
   tercetak tanpa TTD/cap tanpa peringatan (R3-06, membuktikan dugaan E-04).

**Angka.** 14 temuan: **Kritis 2 · Tinggi 4 · Sedang 6 · Rendah 2**. Rinciannya di §2.

**Yang diminta dari Anda:** 6 keputusan kecil (§8), terutama: apakah admin marketing boleh membuat promo hingga 100% dan
mengganti kredensial WhatsApp; berapa lama data pribadi (GPS, chat, lead) disimpan.

---

## 1. Cakupan, sampel & metode

| Bagian | Sampel (dari 467 route API inventaris + 1 mount) | Cara |
|---|---|---|
| Matriks peran dinamis | **212 route GET** (semua GET API kecuali 5 yang memicu panggilan luar/proses: `openwa/status`, `openwa/qr`, `trips/{id}/eta`, `public/track/{token}`, mount `uploads`) × **5 peran** (owner, ops_admin, marketing_admin, driver, anon) = **1.060 permintaan** | `s1_matrix_get.py`; path param diisi objek seed **milik sopir lain** (Driver Dua) untuk menguji BOLA sopir; ekspektasi dari `routes.json.roles_allowed`; tiap respons 200 dipindai untuk field sensitif |
| Uji terarah | **37 tes** (≈150 permintaan) atas **±30 route** mutasi/publik/autentikasi: bukti bayar publik, lookup, lead-ads, login, sesi, users, segmen, leads/inbox/audit (regex), promos, POD, webhook WA, CORS, ekspor, chat publik, doc-assets, media replace | `s2_targeted.py`, `s3_docs_media.py` |
| Baca kode | semua **53 route publik**, semua **23 route hanya-login**, semua **55 route terjangkau sopir**, daftar **179 route terjangkau marketing** (handler dibaca untuk ±40 yang mengembalikan data sensitif), semua **37 handler `dict` body**, semua **25 situs `$regex`**, semua **10 situs unggah**, **5 webhook**, `dependencies.py`, `auth.py`, `users.py`, `ratelimit.py`, `secrets_vault.py`, `audit.py`, `deploy/*` | manual |

Hasil matriks: 971 sesuai ekspektasi, 83 ditolak/discope (403/404, termasuk scope baris sopir yang benar), 6 "lain" (422
parameter wajib), **0 "lolos di luar izin yang dideklarasikan"**, **0 respons 5xx**. Artinya masalah R3 bukan "pagar
yang rusak" melainkan **pagar yang dipasang terlalu longgar** (izin section terlalu lebar, scope baris tidak dipanggil,
token opsional) — bukti di `keamanan/out/matrix_get_summary.json`.

**Batasan.** Tidak ada uji jaringan nyata (Caddy, TLS, IPv6) — perilaku Caddy terhadap `X-Forwarded-For` diambil dari
dokumentasi resmi (diverifikasi, §9). Tidak menjalankan test suite aplikasi. Repo kerja (perbaikan setelah snapshot)
**tidak** dibaca; status "sudah diperbaiki" mengikuti brief orkestrator.

---

## 2. Register temuan R3

| ID | Temuan | Sev | Bukti dinamis | Kaitan putaran 1 |
|---|---|---|---|---|
| R3-01 | Unggah bukti bayar publik menerima **token kosong** untuk booking tanpa `public_token` (semua booking ERP langsung): bocor PII + nominal, bukti palsu masuk antrean, kode berurutan dapat dienumerasi | **Kritis** | T4a–T4e | baru (beda dari E-30) |
| R3-02 | Sopir membaca trip/pelanggan/pendapatan **semua armada** (`/vehicles/{id}/trips`), biaya bengkel, GPS seluruh armada; bisa menulis master titik jemput | **Kritis** | T1a–T1d + matriks | sisa permukaan E-01 |
| R3-03 | Notifikasi bertarget-pengguna terlihat & dapat ditutup **semua peran** (`target_role: None` cocok untuk semua) | Tinggi | T2, T2b | baru (catatan putaran 1 §12.4) |
| R3-04 | `POST /api/public/lead-ads/{provider}` tanpa tanda tangan: lead palsu ber-`marketing_consent=True` + WA otomatis berisi teks penyerang ke nomor sembarang | Tinggi | T3a, T3b | baru (sejenis E-36) |
| R3-05 | Autentikasi & sesi: brute-force/spray tidak dibatasi per akun, IP dari `X-Forwarded-For`, enumerasi akun via waktu, sesi tak dicabut saat reset sandi, sandi 1 huruf, token sesi plaintext di DB, token di `localStorage` tanpa CSP, tanpa MFA | Tinggi | T6a–T6e, T7a–T7e | baru (kolom "R2" putaran 1) |
| R3-06 | Gambar dokumen (TTD/cap/logo) di Media Library: marketing melihat & **mengganti** → berkas lama dihapus → PDF tanpa TTD/cap; tersaji publik | Tinggi | S3a–S3c | membuktikan bagian "dugaan" E-04 |
| R3-07 | Injeksi: operator Mongo lewat `dict` body (`segment_id`, `criteria` segmen) & regex tanpa escape (leads, inbox, quotations, audit, segmen) → 500 dan potensi ReDoS | Sedang | T8a–T8f | perluasan E-45 (`period`) |
| R3-08 | Rahasia & data at-rest: token WA Meta **plaintext** di `settings` (melangkahi vault), kunci vault tidak diprovisikan di deploy, Mongo tanpa autentikasi sejaringan sidecar OpenWA, backup tak terenkripsi di host yang sama | Sedang | (kode/konfigurasi) | baru |
| R3-09 | UU PDP: persetujuan dipalsukan/diasumsikan, siaran WA tanpa saring persetujuan, tanpa retensi (GPS, chat, event, lead, bukti bayar, audit), tanpa alat hak subjek, transfer ke pihak ketiga (Nominatim/OSRM publik), tanpa deteksi & prosedur notifikasi 3×24 jam | Sedang | T3a (consent) | perluasan E-61 |
| R3-10 | Jejak audit tidak lengkap & tidak tahan rusak: create/patch booking ERP tanpa audit, ekspor/baca massal PII tak dicatat, IP audit dari header klien, gagal tulis ditelan, terhapus oleh seed | Sedang | T13, T6e | perluasan E-64, E-21 |
| R3-11 | `/api/uploads` statis tanpa autentikasi; nama foto POD = `trip_id`+detik → **dapat ditebak** | Sedang | T10 | eskalasi E-70 (Rendah→Sedang) |
| R3-12 | Wewenang marketing berlebih: promo diskon 100%, ganti kredensial/penyedia WA & reset sesi OpenWA, `chat_token` pelanggan dikirim ke admin → bisa menulis atas nama pelanggan | Sedang | T9, T14 | baru (butuh keputusan) |
| R3-13 | Konfigurasi bawaan: `verify_token` webhook WA bawaan di kode diterima, CORS `*`, token di query string (log), tanpa CSP/HSTS/X-Frame-Options | Rendah | T11, T12 | perluasan E-36 |
| R3-14 | Batas sumber daya: tanpa batas ukuran body (Caddy/uvicorn), unggahan dibaca penuh ke memori, limiter in-memory per-IP (reset saat restart, lemah terhadap IPv6) | Rendah | T4e, T5 (lapisan aplikasi) | baru |

**Jumlah: Kritis 2 · Tinggi 4 · Sedang 6 · Rendah 2 (14).**

---

## 3. Temuan rinci

### R3-01 — Token kosong membuka status & unggah bukti untuk booking ERP — **Kritis**

**Severity.** AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:L/A:N (≈8.2). Rubrik: *akses tanpa autentikasi ke data pribadi/keuangan* → Kritis.
Bergantung topologi: tidak (endpoint publik di domain utama).
**Standar.** OWASP API1:2023 BOLA, API2:2023 Broken Authentication; ASVS 5.0 bab V8 Authorization & V4 API; UU PDP Pasal 35,
39 (keamanan & cegah akses tidak sah — perlu dikonfirmasi ke konsultan).

**Bukti kode @ 9e4bb3d.**
- `backend/routers/booking_public.py:256-276` — `token: str = Form(default="")`; syarat `str(token or "").strip() != str(booking.get("public_token") or "")` (`:264`). Booking tanpa `public_token` → sisi kanan `""` → token kosong **lolos**.
- `public_token` hanya diberikan saat booking publik dibuat (`backend/services/booking_public.py:191,218`) atau saat `ensure_token` dipanggil (lookup `routers/booking_public.py:237`, tautan status di jalur ACC/hold `routers/booking_admin.py:61-63`). Booking ERP yang dibuat langsung (`routers/bookings.py:160`) **tidak pernah** punya token.
- Respons memuat `status_payload` (`services/booking_public.py:329-386`): `customer_name`, `origin/destination`, `pickup_address`, `start/end_datetime`, `total_amount`, `paid_amount`, daftar `payments`, `proofs[].media_url`.
- Efek tulis `services/booking_public.py:399-450`: aset Media Library `source=payment_proof`, dokumen `payment_proofs` `pending`, `bookings.proof_status=pending` (memblok batal-mandiri pelanggan, `:458-460`), event `booking.payment_proof_uploaded` (notifikasi ops "Bukti DP masuk").
- Kode berurutan `BK-0001…` (`services/counters.py:29-31`); batas laju 10/menit per IP (`routers/booking_public.py:261`), IP dari `X-Forwarded-For` (`services/ratelimit.py:65-70`).
- Pembanding yang benar: `GET /{code}` mensyaratkan token tak kosong (`:247-249`); `cancel` memakai skema `min_length=8` (`schemas_booking.py:90-92`) → 422 (T4f).

**Bukti dinamis** (`s2_targeted.py`, `out/targeted.json`):
- T4a: `POST /api/public/booking/BK-0002/proof` (booking ERP confirmed milik sopir lain) dengan `token=""` → **200**; field bocor: `customer_name, origin, destination, start_datetime, total_amount, paid_amount, payments`.
- T4b: `payment_proofs` bertambah 1, `proof_status=pending`.
- T4c: `media_url` dari respons dibuka **tanpa login** → 200 `image/png` (E-02 di snapshot).
- T4d: BK-0001…0012 dari satu IP → 6 kode langsung 200 (semua booking ERP yang bukan pending/cancelled), 429 baru muncul setelah 10.
- T4e: dengan `X-Forwarded-For` berganti → tidak ada 429 sama sekali (di produksi Caddy mengabaikan XFF klien, lihat R3-05/§9; tetapi IPv6/banyak IP tetap melewati batas per-IP).

**Akibat.** Daftar pelanggan korporat & keluarga beserta rute, jadwal keberangkatan (indikasi rumah kosong), nilai
transaksi dan status bayar dapat dipanen oleh pesaing/penipu; penipu dapat menelepon pelanggan menyamar sebagai
RahazaTrans dengan detail akurat ("DP Anda kurang Rp…, transfer ke rekening ini"). Antrean verifikasi ops dibanjiri bukti
palsu (rekayasa sosial: ops memverifikasi bukti palsu → pembayaran tercatat tanpa uang masuk).

**Akar.** Teknis: perbandingan "token == token tersimpan" memperlakukan *tidak ada token* sebagai token sah bernilai kosong.
Desain: satu koleksi `bookings` melayani dua kanal (ERP & publik) dan token publik **opsional** per baris; tidak ada
penanda "booking ini boleh diakses publik". Proses: tes negatif hanya untuk "token salah", tidak untuk "booking tanpa token"
(putaran 1 E-30 menyorot lookup, bukan cabang ini).

**Kontrol ideal.** Token wajib dan berkekuatan penuh untuk *setiap* akses publik; pembanding waktu-konstan; kegagalan
seragam 404; batas laju per kode booking (bukan hanya per IP); tautan status kedaluwarsa.

**Perbaikan konkret.**
1. Satu helper `bp.verify_public_token(booking, token)` yang **gagal bila salah satu kosong**, pakai `secrets.compare_digest`; panggil di `GET /{code}`, `/proof`, `/cancel`.
2. Ubah `token: str = Form(default="")` menjadi `Form(..., min_length=16)`.
3. Tambah batas laju per `code` (mis. 20 percobaan/jam) di samping per IP.
4. Pertimbangkan `public_token_expires_at` (mis. 30 hari setelah `end_datetime`).
5. Data lama: cari `payment_proofs` dari aktor `publik:BK-…` pada booking yang saat unggah tak punya token → tinjau manual.

**Tes regresi.** `POST /api/public/booking/{kode ERP}/proof` dengan `token=""` → **404**, `payment_proofs` tak bertambah;
`token` <16 karakter → 422.

---

### R3-02 — Sopir membaca data seluruh armada lewat section Armada/GPS/Perawatan — **Kritis**

**Severity.** AV:N/AC:L/PR:L/UI:N/S:U/C:H/I:L/A:N (≈7.1). Rubrik: *sopir ke data di luar haknya* → Kritis (konsisten dengan E-01).
**Standar.** OWASP API1:2023 BOLA, API3:2023 BOPLA (field berlebih), API5:2023 BFLA; ASVS 5.0 V8; UU PDP Pasal 16(2) (prinsip terbatas & spesifik), 39 — perlu dikonfirmasi ke konsultan.

**Bukti kode.**
- `backend/permissions_config.py:20,40,41` — section `vehicles`, `gps`, `maintenance` menyertakan `driver`. SSOT `docs/05_NAVIGATION_MAP.md:190,202-203`: sopir hanya "👁️ read" Armada, GPS = "kirim lokasi/check-in", Booking = "trip miliknya" (`:186`).
- `backend/routers/vehicles.py:111-118` → `services/trips.py:80-85` + `_recent` `:41-58`: untuk armada **mana pun** mengembalikan `code`, `customer_name`, `origin`, `destination`, `revenue`, `driver_name` 25 trip terakhir + total pendapatan. Tidak ada `rbac_scope`.
- `backend/routers/vehicles.py:121-136` dan `routers/maintenance.py:87-99` — biaya perawatan (`cost`, `total_cost`) untuk sopir.
- `backend/routers/gps.py:61-63` → `services/gps.py:206-…` posisi live seluruh armada.
- `backend/routers/pickup_points.py:52-66` — `POST /pickup-points` dijaga section `bookings` (termasuk sopir): sopir dapat membuat titik jemput master dan **mengaktifkan ulang** titik yang dinonaktifkan admin (`:58-60`).

**Bukti dinamis.** T1a: sopir `GET /api/vehicles/{armada trip sopir lain}/trips` → 200, 1 trip sopir lain lengkap dengan
`customer_name`, `origin`, `destination`, `revenue`; total pendapatan armada terlihat Rp11.100.000. T1b: `GET /api/gps/live`
→ 200 (semua armada ber-lokasi). T1c: `GET /api/maintenance` → 200 dengan `cost`. T1d: `POST /api/pickup-points` → 200.
Matriks: `GET /vehicles/{id}/maintenance` 200 dengan `cost` untuk sopir.

**Akibat.** Sopir mengetahui pelanggan, rute dan nilai order semua armada (risiko "membawa lari" pelanggan korporat,
negosiasi fee berbasis pendapatan), memantau posisi rekan/armada lain secara real time.

**Akar.** Teknis: scope baris hanya dipanggil di 5 handler (inventaris), tidak di `vehicle_stats`/`gps`/`maintenance`.
Desain: izin *section* (pintu modul) dipakai sebagai izin *data*; endpoint turunan (statistik per armada) mewarisi pintu
"Armada" padahal isinya data Booking/Keuangan. Proses: perbaikan E-01 ditambal per router (trips, locations) tanpa daftar
"semua jalur yang membaca `trips`/`locations`/`maintenance_records`".

**Kontrol ideal.** Otorisasi berbasis *objek data* (trip/booking/keuangan) di lapisan service, bukan per halaman; daftar
proyeksi per peran (sopir tidak pernah menerima `revenue`, `cost`, `customer_name` di luar tripnya).

**Perbaikan konkret.** (1) `vehicle_trips`, `vehicle_maintenance`, `gps/live|devices|summary` → `require_role("owner","ops_admin")`
atau, untuk sopir, filter `driver_id == own_driver_id` dan buang `revenue`/`cost`; (2) `maintenance` list/detail untuk
sopir: proyeksi tanpa `cost`, `workshop` biaya; (3) `POST /pickup-points` → `MANAGER`; (4) guardrail: setiap `find` atas
`trips`, `locations`, `maintenance_records`, `bookings` di handler yang terjangkau `driver` wajib melewati `rbac_scope`
(perluas anchor INV-RBAC-02/05). **Periksa di repo kerja** apakah commit d5fd87e/95f5edc menyentuh `vehicles.py`, `gps.py`,
`maintenance.py` — dari brief, perbaikan E-01 hanya `trips.py` & `locations.py`.

**Tes regresi.** Sebagai sopir: `GET /vehicles/{armada lain}/trips` → 403 (atau hanya trip miliknya, tanpa `revenue`);
`GET /gps/live` → 403; `GET /maintenance` tanpa `cost`; `POST /pickup-points` → 403.

---

### R3-03 — Notifikasi bertarget-pengguna terlihat & dapat ditutup semua peran — **Tinggi**

**Severity.** AV:N/AC:L/PR:L/UI:N/S:U/C:L/I:L/A:N (≈5.4). Kelas rubrik "sopir/marketing ke data di luar hak" (Kritis),
**diturunkan ke Tinggi** karena field terbatas (nama lead, tujuan, tahap; tanpa telepon/nominal) — penggabung boleh menaikkan.
**Standar.** OWASP API1:2023; ASVS 5.0 V8.

**Bukti kode.** `backend/services/notifications.py:26-33` — `visibility_query` memasukkan `{"target_role": None}` untuk
semua peran. Pembuat notifikasi menulis `target_role=None` justru saat notifikasi ditujukan ke pengguna tertentu:
`services/automation.py:110-120` (`"target_role": None if target_user else …`), `:156`, `services/notifications.py:111`.
`POST /notifications/{id}/read|dismiss` memakai visibilitas yang sama (`routers/notifications.py:48-70`).

**Bukti dinamis.** T2: lead masuk (di-assign otomatis ke ops_admin) → sopir `GET /api/notifications` melihat
"Lead baru: <nama>" (`target_role: null`). T2b: sopir `POST /notifications/{id}/dismiss` → 200 (notifikasi agen hilang).

**Akibat.** Kebocoran nama calon pelanggan & tujuan ke sopir/marketing; pengingat SLA lead milik agen dapat ditutup orang
lain (lead terbengkalai).

**Akar.** Teknis: `None` dipakai sekaligus sebagai "tidak ditujukan ke peran" dan "untuk semua". Desain: model audiens
notifikasi tanpa nilai eksplisit (`audience: user|role|all`). Proses: tidak ada tes "pengguna A tidak melihat notifikasi B".

**Perbaikan.** Hapus `{"target_role": None}` dari `visibility_query`; gunakan `"all"` secara eksplisit untuk siaran;
migrasi data: `target_user_id` terisi → biarkan; `target_role` & `target_user_id` kosong → set `"manager"`. Tes: sopir tidak
melihat notifikasi ber-`target_user_id` orang lain; dismiss → 404.

---

### R3-04 — Webhook Lead Ads publik tanpa tanda tangan: relay WA & persetujuan palsu — **Tinggi**

**Severity.** AV:N/AC:L/PR:N/UI:N/S:C/C:N/I:L/A:L (≈7.2, *scope changed*: korban adalah pihak ketiga & reputasi nomor WA).
Bersyarat: aturan otomasi "Auto-ack lead baru" aktif (seed demo: aktif; instalasi baru tanpa seed: tidak, lihat E-20) dan
penyedia WA nyata (OpenWA/Meta). Lead palsu ber-consent **selalu** tercipta.
**Standar.** OWASP API6:2023 (Unrestricted Access to Sensitive Business Flows), API8:2023; UU PDP Pasal 20-22 (persetujuan
eksplisit & terekam) — perlu dikonfirmasi ke konsultan.

**Bukti kode.** `backend/routers/public.py:370-381` (hanya rate-limit 60/menit/IP, "MOCK-FIRST"); `schemas.py:309-311`
(`extra: allow`); `services/ads.py:64-127` (lead `marketing_consent: True, consent_at` `:107`, `emit lead.created` `:123`);
aturan `services/automation.py:266-270` mengirim WA "Halo {customer_name}! …" ke telepon lead. Pembanding yang benar:
`routers/ads_manage.py:141-149` (webhook Meta resmi wajib HMAC, fail-closed).

**Bukti dinamis.** T3a: `POST /api/public/lead-ads/meta` tanpa tanda tangan → lead dibuat, `marketing_consent=true`,
`consent_at` terisi. T3b: pesan keluar `sender=agent`, `status=sent` (penyedia mock) ke nomor yang dipilih penguji,
teks dimulai "Halo Calon Uji R3! Terima kasih telah menghubungi RahazaTran…" — nama (≤120 karakter) dikendalikan penyerang.

**Akibat.** Nomor WhatsApp bisnis dipakai mengirim pesan berisi teks/tautan penyerang ke ribuan nomor → laporan spam →
nomor diblokir WhatsApp (operasional lumpuh); basis data lead tercemar orang yang "seolah-olah setuju promosi" → siaran
promosi ke orang tanpa persetujuan (risiko PDP); konversi palsu ke Meta/Google bila CAPI aktif (anggaran iklan salah arah).

**Akar.** Teknis: endpoint simulasi/mock dibiarkan publik di produksi. Desain: "persetujuan" diturunkan dari kanal, bukan
dari bukti persetujuan; templat WA menyisipkan input publik apa adanya. Proses: tidak ada daftar "endpoint mock yang harus
mati di produksi".

**Perbaikan.** Hapus/nonaktifkan `/api/public/lead-ads/{provider}` di produksi (lead Meta resmi lewat
`/api/public/webhooks/meta/leads` ber-HMAC; Google lewat kunci webhook `google_key`); bila dipertahankan: wajib HMAC per
provider + `marketing_consent` hanya bila payload platform membawa bukti consent; batasi `customer_name` di templat WA
(huruf/angka/spasi, ≤40). Tes: tanpa tanda tangan → 401/403, tidak ada lead/WA.

---

### R3-05 — Autentikasi & sesi — **Tinggi**

**Severity.** AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:N (≈7.4): pengambilalihan akun (termasuk owner) bersyarat sandi lemah /
banyak IP. Rubrik: eskalasi hak → Tinggi. **Topologi:** satu VPS di belakang Caddy; mode `PROXY_MODE=behind` memperburuk (lihat butir 2).
**Standar.** OWASP API2:2023; ASVS 5.0 V6 Authentication, V7 Session Management; OWASP Logging Cheat Sheet (jangan simpan token sesi apa adanya).

**Bukti kode & dinamis.**
1. **Batas percobaan per (IP+email) saja** — `routers/auth.py:21-23,34-49`; kunci `login:{ip}:{email}`. T6a: 8 gagal → 429 (baik).
   T6b: 20 gagal dengan IP berganti → semua 401, login benar sesudahnya 200 (tak ada penguncian per akun). T6c: *password spray*
   4 email dari 1 IP → tidak dibatasi.
2. **IP dari header klien** — `services/ratelimit.py:65-70` mengambil hop pertama `X-Forwarded-For`; uvicorn `--forwarded-allow-ips *`
   (`deploy/Dockerfile.backend:30`). Di produksi Caddy **mengabaikan** XFF dari klien tak tepercaya (dok. resmi, §9) → pemalsuan XFF
   tertutup pada mode `own`. Namun pada mode `PROXY_MODE=behind` (`deploy/render_caddyfile.sh:15-17`) Caddy kita tidak mengenal proxy
   luar sebagai *trusted* → semua pengunjung tampak ber-IP sama → penyerang dapat **mengunci akun siapa pun** 5 menit dengan 8 sandi
   salah, dan batas publik menjadi global (dugaan berbasis dokumentasi; tidak diuji dengan Caddy nyata). T6e: audit login menyimpan
   IP palsu dari XFF (lapisan aplikasi).
3. **Enumerasi akun via waktu** — bcrypt hanya dijalankan bila email ada (`auth.py:44-45`). T6d: median 241 ms (ada) vs 5,5 ms (tidak ada).
4. **Sesi tidak dicabut saat sandi direset** — `routers/users.py:101-104` hanya menimpa `password_hash`. T7a: token lama tetap 200.
   (Baik: nonaktif → 401 T7b; logout → 401 T7c; perubahan peran langsung berlaku karena user dibaca ulang tiap permintaan `dependencies.py:39-42`.)
5. **Sandi lemah** — `schemas.py:40` min 6 saat buat; `schemas.py:50` reset tanpa minimum. T7e: sandi 1 karakter diterima.
6. **Token sesi plaintext di DB** — `routers/auth.py:68-71`, `dependencies.py:33`. T7d. Siapa pun yang memegang backup/DB (R3-08) memegang sesi aktif 7 hari.
7. **Token di `localStorage`** — `frontend/src/context/AuthContext.js:42`; header Caddy tanpa CSP (`deploy/render_caddyfile.sh:20-26`) → satu XSS = curi token 7 hari.
8. **Tanpa MFA / tanpa ganti-sandi mandiri** — tidak ada endpoint; owner bergantung pada sandi saja. Kata sandi demo tertulis di repo (`scripts/seed_data.py:97`, `deploy/install_vps.sh:11`; lihat E-21).

**Akar.** Teknis: limiter berbasis IP sebagai satu-satunya kontrol; token opak disimpan apa adanya. Desain: tidak ada konsep
"versi kredensial" (password_changed_at) untuk mencabut sesi. Proses: keamanan auth hanya diuji jalur bahagia (G7 rate-limit).

**Perbaikan.** (a) Tambah penghitung **per akun** (mis. 10 gagal/15 menit → kunci progresif + notifikasi owner) dan per IP lintas
email; (b) `client_ip` dari `request.client.host` (uvicorn sudah memproses proxy headers) dan konfigurasikan `trusted_proxies`
Caddy saat mode behind; (c) jalankan `bcrypt.checkpw` terhadap hash dummy bila email tidak ada; (d) reset sandi/hapus user →
`db.sessions.delete_many({"user_id": …})`; (e) minimum 10 karakter + tolak sandi bocor umum; (f) simpan `sha256(token)` di
`sessions`; (g) CSP ketat + `X-Frame-Options DENY` di Caddy; (h) TOTP untuk owner. Tes regresi: T6b → 429; T6d selisih <20 ms;
T7a → 401; T7e → 422.

---

### R3-06 — Gambar dokumen legal (TTD/cap/logo) dapat diganti marketing & tersaji publik — **Tinggi**

**Severity.** AV:N/AC:L/PR:L/UI:N/S:U/C:L/I:H/A:N (≈7.1). Tinggi (bukan Kritis): aksi orang dalam, **tercatat di audit**
(`actor_role=marketing_admin`), nominal dokumen tidak berubah. E-04 tetap **Kritis** karena bagian bukti pencairan (rekening sopir).
**Standar.** OWASP API5:2023 BFLA; ASVS 5.0 V8, V5 File Handling.

**Bukti kode.** `routers/documents.py:281-306` mendaftarkan gambar dokumen ke Media Library `source="documents"`;
`services/media_lib.py:273-297` daftar tanpa saring `source`; `:390-418` `replace_file` menghapus berkas lama; PDF membaca
`doc_assets.storage_path` lama dan **melewati diam-diam** yang hilang (`services/doc_layout.py:185-211`, hanya `logger.warning`).

**Bukti dinamis** (`s3_docs_media.py`). S3a: aset TTD unggahan owner terlihat di `GET /api/media` marketing. S3b:
`GET /api/public/media/{id}` tanpa login → 200. S3c: marketing `POST /api/media/{id}/replace` → 200; berkas lama: ada → **hilang**;
`doc_layout.images()` tidak lagi memuat gambar TTD.

**Akibat.** Invoice/kwitansi/penawaran tercetak tanpa tanda tangan & stempel (dokumen tampak tidak sah, dapat ditolak
pelanggan korporat/pajak); gambar TTD/cap tersedia publik untuk dipalsukan.

**Akar & perbaikan.** Sama dengan E-04/AM-4: penyimpanan serba guna. Perbaikan: keluarkan `source in ("documents",
"payment_proof", "withdrawal")` dari semua `/api/media*` & `/api/public/media`; sajikan gambar dokumen hanya ke perender PDF;
`replace` atas aset non-CMS → 403. Brief menyatakan perbaikan repo kerja baru menyembunyikan `payment_proof`/`withdrawal` —
**`documents` belum**. Tes: S3a–S3c → tidak terlihat, 404, 403.

---

### R3-07 — Injeksi operator Mongo & regex tanpa escape — **Sedang**

**Severity.** AV:N/AC:L/PR:L/UI:N/S:U/C:L/I:N/A:L (≈5.4). Pelaku harus login (marketing/ops/owner); data yang terjangkau
sudah dalam hak perannya → dampak utama = 500/DoS dan validasi lemah.
**Standar.** OWASP WSTG-INPV-05.6 Testing for NoSQL Injection; OWASP ReDoS; ASVS 5.0 V1 Encoding & Sanitization, V2 Validation.

**Bukti kode.** Operator dari `dict` body: `routers/ads_manage.py:184,206` (`segment_id` langsung ke filter); `criteria: Optional[dict]`
(`schemas.py:641-652`) dirangkai `services/segments.py:12-48` (nilai `source/stage/type/lifecycle/...` dipakai apa adanya).
Regex tanpa `re.escape`: `routers/leads.py:56-58`, `routers/inbox.py:55-57`, `routers/quotations.py:62-64`,
`routers/audit_logs.py:32`, `services/segments.py:17,37` (versus yang benar: `content.py:268`, `landing.py:106`, `media_lib.py:282`).

**Bukti dinamis.** T8a: `{"segment_id": {"$ne": null}}` → 200 memilih segmen "Semua Pelanggan" (id salah → 404). T8b/T8e/T8f:
`q="("` di `/leads`, `/audit-logs`, `/conversations` → exception `OperationFailure` tak tertangani (**HTTP 500**). T8c: `q=".*"`
→ 8 lead (semua). T8d: segmen tersimpan dengan `{"source": {"$ne": "zzz"}}` → preview 8 anggota (operator diterima & disimpan;
dipakai ulang oleh kampanye WA).

**Akibat.** Pola regex berat (`(a+)+$`) dapat menahan Mongo (tanpa `maxTimeMS`) → seluruh aplikasi melambat (satu VPS, satu
proses). Kriteria segmen dengan operator bisa memperluas penerima siaran WA di luar maksud UI.

**Perbaikan.** `re.escape` di semua situs + `maxTimeMS` 2000 ms pada query pencarian; `segment_id: str` lewat model Pydantic;
`criteria` sebagai model tertipe (nilai skalar/daftar string, tolak kunci berawalan `$`); handler global `OperationFailure` → 400.
Tes: T8a → 404/422; T8b/e/f → 200; T8c → 0 hasil; T8d → 422.

---

### R3-08 — Rahasia & data at-rest — **Sedang**

**Severity.** AV:L/AC:L/PR:H/UI:N/S:C/C:H/I:H/A:N (≈6.x). Butuh akses host/kontainer/backup terlebih dulu; dampak penuh.
**Topologi:** satu VPS memegang DB, backup, uploads, dan sidecar OpenWA → kompromi satu komponen = semua data.
**Standar.** OWASP API8:2023; ASVS 5.0 V11 Cryptography, V13 Configuration, V14 Data Protection; UU PDP Pasal 35, 39.

**Bukti.**
- Token akses & `app_secret` Meta WhatsApp disimpan **plaintext** di `settings.wa_config` (`routers/whatsapp.py:49-62`; `services/whatsapp.py:308-316`) — melangkahi `services/secrets_vault.py` (INV-SEC-01, "plaintext tidak pernah ditulis ke MongoDB"). Respons di-*mask* dengan benar (`routers/whatsapp.py:28-41`).
- Kunci vault `SETTINGS_ENCRYPTION_KEY_B64` tidak ada di `deploy/docker-compose.yml` (blok `environment` backend) maupun `deploy/install_vps.sh`, sementara `Dockerfile.backend` menghapus `backend/.env` → di produksi `vault_ready()=False` dan kredensial Meta/Google Ads **tidak dapat disimpan** (fail-closed; fungsional rusak, mendorong solusi darurat).
- MongoDB `mongo:7` **tanpa autentikasi** (`deploy/docker-compose.yml`, tanpa `MONGO_INITDB_ROOT_*`) di jaringan Docker yang sama dengan sidecar **OpenWA** (Chromium tanpa kepala memproses pesan/media dari internet) → kompromi sidecar = baca/tulis seluruh DB.
- Backup `deploy/backup.sh` (`mongodump` + tar uploads) **tidak terenkripsi**, di `deploy/backups/` pada host yang sama, retensi 14 hari; berisi token sesi plaintext (R3-05), token WA plaintext, bukti transfer, KTP/SIM bila diunggah.

**Perbaikan.** Pindahkan kredensial WA ke vault (`*_enc`) + migrasi sekali; generate `SETTINGS_ENCRYPTION_KEY_B64` di
`install_vps.sh` dan teruskan lewat compose; aktifkan autentikasi Mongo + user aplikasi least-privilege, pisahkan jaringan
OpenWA (OpenWA hanya bicara ke backend); enkripsi backup (`age`/`gpg`) + salinan off-site; simpan hash token sesi.

---

### R3-09 — Siklus hidup data pribadi (UU PDP) — **Sedang** *(perlu dikonfirmasi ke konsultan)*

**Standar.** UU 27/2022 — dasar pemrosesan & persetujuan (Pasal 20-22), prinsip terbatas/spesifik/retensi (Pasal 16(2)),
data spesifik termasuk data keuangan pribadi (Pasal 4(2)), hak subjek (Pasal 5-13), penghapusan/pemusnahan (Pasal 43-44),
notifikasi kegagalan pelindungan ≤3×24 jam (Pasal 46), transfer ke luar wilayah (Pasal 56). Nomor pasal dari pembacaan
auditor — perlu dikonfirmasi ke konsultan.

**Bukti.**
- *Persetujuan diasumsikan:* lead-ads publik (`services/ads.py:107`, T3a), lead dari klik iklan WA (`services/whatsapp.py:592`), konversi booking/pembayaran tanpa lead dianggap setuju (`services/conversion_hooks.py:130,144` `marketing_consent` default `True`).
- *Siaran tanpa saring persetujuan:* broadcast (`routers/broadcasts.py:107-118`) & kampanye (`services/campaigns.py:25-60`) hanya melewati opt-out, tidak mensyaratkan `marketing_consent` (bandingkan audiens iklan yang benar: `services/audiences.py:36-40`).
- *Tanpa retensi:* TTL hanya `sessions`, `login_failures`, `booking_locks` (`server.py:218-228`). Jejak GPS sopir (`locations`), `messages`, `events.payload`, `conversion_events` (identitas mentah), `leads` kalah, `payment_proofs` + gambar, `audit_logs` (snapshot PII) disimpan selamanya.
- *Hak subjek:* tidak ada fungsi ekspor/akses/koreksi/penghapusan per subjek; `DELETE /customers` hanya bila tanpa booking (`routers/customers.py:159-170`) dan meninggalkan lead/percakapan.
- *Pihak ketiga:* teks asal/tujuan ke Nominatim publik (`services/geocode.py:16`, dipanggil `routers/dispatch.py:185-189`), koordinat armada/tujuan ke server demo OSRM publik (`services/osrm.py:16`); Meta/Google menerima email/telepon ter-hash (`services/conversions.py:113-123`, baik) + IP klien.
- *Deteksi & notifikasi kebocoran:* tidak ada alarm atas `login_blocked`, akses massal, ekspor; tidak ada catatan akses baca (R3-10) → kebocoran seperti R3-01 tidak akan terdeteksi untuk memenuhi tenggat 3×24 jam.

**Perbaikan.** Kebijakan retensi per koleksi (mis. GPS 90 hari, chat 2 tahun, lead kalah 1 tahun, bukti bayar sesuai
kebutuhan pembukuan — UU KUP 10 tahun untuk catatan keuangan, perlu dikonfirmasi) sebagai job scheduler; `marketing_consent`
hanya dari centang eksplisit + simpan bukti (teks, waktu, sumber); kampanye/broadcast wajib `marketing_consent=True`;
endpoint owner "ekspor/hapus data subjek"; OSRM/Nominatim self-host atau penyedia ber-DPA; prosedur insiden tertulis + alarm.

---

### R3-10 — Jejak audit tidak lengkap & tidak tahan rusak — **Sedang**

**Standar.** OWASP Logging Cheat Sheet (tamper detection, jangan catat token/PII); ASVS 5.0 V16 Security Logging & Error Handling.

**Bukti.**
- Append-only hanya di tingkat API (`routers/audit_logs.py:1-38`, tanpa endpoint tulis — baik); tidak ada hash berantai/WORM; DB tanpa auth (R3-08).
- `scripts/seed_data.py:59-91` mengosongkan `audit_logs` (dan `payments`, `invoices`, …) tanpa penjaga dan **ikut di image produksi** (`deploy/Dockerfile.backend` menyalin `seed_data.py`) — lihat E-21.
- Gagal tulis audit ditelan (`services/audit.py:86-87`, E-64).
- Cakupan bolong (dibaca manual): `POST /api/bookings` ERP (`routers/bookings.py:160-253`) dan `PATCH /api/bookings/{id}` (ganti sopir → fee; `:394-445`) **tanpa** `record()`; `PATCH /payroll/payouts/{id}` (`routers/payroll.py:120`, E-42); `DELETE /numbering/{key}` (`routers/documents.py:358-363`); sinkron rekonsiliasi (E-64). Heuristik: 92 dari 251 handler mutasi tidak memanggil `record()` di badannya (sebagian lewat helper).
- Baca massal PII & ekspor tidak dicatat: T13 (`GET /customers`, `/finance/export`, `/reports/export` → 0 entri audit).
- IP di audit login dari XFF klien (T6e) → bisa dipalsukan pada lapisan aplikasi.
- Snapshot `before/after` memuat PII (pelanggan, rekening pencairan) tanpa retensi/masking.

**Perbaikan.** Audit wajib di service uang/legal (booking create/patch, payout, numbering, sync) + tes "setiap route mutasi
uang menulis audit"; catat ekspor & baca massal; hash berantai (`prev_hash`) + ekspor harian ke penyimpanan append-only
off-host; `seed_data.py` menolak jalan bila ada data non-demo (mis. `bookings` tanpa penanda seed) kecuali `--force`.

---

### R3-11 — Berkas `/api/uploads` tanpa autentikasi, nama POD dapat ditebak — **Sedang**

**Severity.** AV:N/AC:H/PR:N/UI:N/S:U/C:L/I:N/A:N (≈3.7) dinaikkan ke Sedang karena isi = foto penumpang/penerima (data pribadi).
**Bukti.** Mount `backend/server.py:186-191`; nama POD `f"{trip_id}_{int(timestamp)}{ext}"` (`routers/driver.py:264-266`,
`routers/dispatch.py:345`). `trip_id` (64 bit acak) terlihat oleh sopir lewat `/vehicles/{id}/trips` (R3-02) dan oleh marketing
lewat `/trips` (E-01, snapshot). T10: POD diunggah sopir, lalu ditebak **tanpa login** dengan mencoba detik di sekitar waktu
unggah → 200. Media lain di mount yang sama memakai uuid4 (E-70, tidak dapat ditebak).
**Perbaikan.** Nama berkas `uuid4().hex`; sajikan POD/bukti lewat endpoint ber-auth (`no-store`), bukan mount statis; atau
batasi mount ke `cms/` publik saja.

---

### R3-12 — Wewenang marketing_admin berlebih — **Sedang** *(butuh keputusan pemilik)*

**Severity.** AV:N/AC:L/PR:H/UI:N/S:U/C:L/I:H/A:N (≈5.5). Orang dalam; sebagian tercatat audit.
**Standar.** OWASP API5:2023 BFLA, API6:2023; ASVS 5.0 V8 (pemisahan tugas).
**Bukti.**
- Promo: section `cms` (marketing) mengelola `promos` (`routers/content.py:79-89`, `permissions_config.py:48`); diskon persen dibatasi **100%** (`services/promos.py:103`). T9: marketing membuat promo 100% → 200.
- WA: `PATCH /api/wa/config` & `POST /wa/openwa/restart?fresh=true` = owner|marketing (`routers/whatsapp.py:49-68,181-194`) — marketing dapat mengalihkan semua WA keluar (berisi tautan status ber-token, nominal invoice) ke akun Meta lain atau memasangkan ulang sesi OpenWA ke ponselnya.
- `chat_token` pelanggan web dikirim ke admin (`GET /conversations/{id}`, `GET /customers/{id}`; matriks: field `chat_token`) dan berfungsi sebagai kredensial pelanggan: T14 → `POST /api/public/chat` dengan token itu → 200 (pesan tampil sebagai *pelanggan*).
**Perbaikan.** Keputusan K-R3-1/2 (§8). Teknis: promo >X% butuh persetujuan owner; ganti penyedia/kredensial WA = owner saja;
buang `chat_token` dari semua respons admin (`safe_doc` daftar field sensitif).

---

### R3-13 — Konfigurasi bawaan — **Rendah**

- `verify_token` webhook WA bawaan berupa konstanta di kode (`services/whatsapp.py:39`) diterima selama pemilik belum menggantinya (`routers/whatsapp.py:125-133`). T11: verifikasi dengan nilai bawaan → 200 + gema `hub.challenge` (teks polos; tanpa dampak data). Webhook POST tanpa `app_secret` = E-36.
- CORS: bawaan `*` (`deploy/docker-compose.yml` `CORS_ORIGINS:-*`; `install_vps.sh:65-68` mode IP), T12: preflight origin asing → `ACAO: *`. Karena autentikasi via header Bearer (bukan cookie), dampak rendah.
- Token di URL: status booking `?token=` (`services/booking_public.py:503`), GPS `?token=` (`routers/gps.py:42-49`) → tercatat di log akses Caddy (`render_caddyfile.sh` blok `log`) dan log uvicorn.
- Header keamanan: hanya `nosniff` & `Referrer-Policy` (`render_caddyfile.sh:20-26`); tanpa CSP, HSTS, `X-Frame-Options`.
- `/docs`, `/openapi.json` publik di aplikasi, **tetapi** Caddy hanya meneruskan `/api/*` ke backend → tidak terpapar di produksi (terbantah untuk topologi ini).

### R3-14 — Batas sumber daya — **Rendah** (sebagian dugaan)

- Tanpa batas ukuran body di Caddy (`request_body max_size` tidak ada) maupun aplikasi; form multipart di-*spool* ke disk sebelum handler (sebelum cek token/rate-limit) lalu dibaca penuh ke memori (`routers/booking_public.py:270`, `routers/media.py:184`, dst.) — dugaan dampak disk/memori, tidak diuji.
- Limiter publik in-memory per IP (`services/ratelimit.py:13-32`): hilang saat restart, satu alamat IPv6 = satu kunci (rotasi /64 murah). T4e/T5 menunjukkan batas hanya per-IP.
- Baik: parameter `limit` dibatasi (`le=500/1000`) di semua daftar yang diperiksa; `tracking/health` di-*clamp* 100.

---

## 4. Matriks isolasi peran (ringkasan dinamis)

Sel = hasil `s1_matrix_get.py` (GET) + `s2_targeted.py`. ✅ sesuai SSOT · ⚠️ terbuka melebihi SSOT · — ditolak (401/403/404).

| Permukaan data | owner | ops | marketing | driver | anon |
|---|---|---|---|---|---|
| Booking daftar/detail | ✅ | ✅ | — | ✅ hanya miliknya (detail booking sopir lain 403) | — |
| Trip `/api/trips*` | ✅ | ✅ | ⚠️ semua + `revenue/profit` (E-01, snapshot) | ✅ detail trip sopir lain 404 | — |
| Trip via `/vehicles/{id}/trips` | ✅ | ✅ | — | ⚠️ **R3-02** | — |
| GPS `/locations/live`, `/gps/live` | ✅ | ✅ | ⚠️ `/locations/live` (E-01) | ⚠️ keduanya (E-01, **R3-02**) | — |
| Perawatan + biaya | ✅ | ✅ | — | ⚠️ `cost` (**R3-02**) | — |
| Dasbor `recent` | ✅ | ✅ | ⚠️ `total_amount` (E-03) | ⚠️ `total_amount` (E-03) | — |
| Pelanggan/lead/percakapan | ✅ | ✅ | ✅ (CRM) + ⚠️ `chat_token` (**R3-12**) | — | — |
| Notifikasi bertarget | ✅ | ✅ | ⚠️ **R3-03** | ⚠️ **R3-03** | — |
| Media Library (aset dokumen) | ✅ | ✅ | ⚠️ lihat & ganti (**R3-06**) | — | ⚠️ `/public/media` |
| Status booking publik | — | — | — | — | ✅ token wajib (GET); ⚠️ `/proof` token kosong (**R3-01**) |
| Share jadwal/tracking, ulasan, chat | — | — | — | — | ✅ token 18–24 byte, revoke/expiry (jadwal & ulasan), allowlist field |
| Users/settings/audit/dokumen | ✅ | — | — | — | — |

---

## 5. Diperiksa & ternyata baik / terbantah

- **Deklarasi pagar = perilaku**: 0 dari 1.060 permintaan GET lolos melebihi `roles_allowed` inventaris; 0 respons 5xx pada matriks.
- **Hash sandi tak pernah keluar**: tidak ada `password_hash` di respons mana pun (matriks); `safe_doc` membuangnya (`core_utils.py:24,102-110`); bcrypt + migrasi SHA256 lama (`core_utils.py:61-85`).
- **Penonaktifan & logout** langsung memutus sesi (T7b, T7c); perubahan peran langsung berlaku.
- **Scope sopir yang sudah ada bekerja**: detail booking/driver/performa sopir lain → 403; detail trip sopir lain → 404; ruang kerja sopir memakai `_owned_trip`.
- **Token publik kuat**: share jadwal/tracking `token_urlsafe(24)` + revoke/expiry (`services/share_links.py:22,39-68`), ulasan 18 byte + TTL (`services/reviews.py:71-83,126,145`), chat 18 byte; `GET /public/booking/{code}` mensyaratkan token tak kosong; batal publik `min_length=8` (T4f 422).
- **Mass assignment**: semua handler `dict` body yang dibaca (landing, media, content, reviews, marketing) memakai allowlist field + koersi `str()`; model Pydantic default mengabaikan field asing. Pengecualian hanya R3-07 (`criteria`, `segment_id`) dan `wa_config.meta` (kunci bebas, dampak kecil).
- **XSS tersimpan**: sanitasi HTML server untuk artikel & blok landing (`services/landing_blocks.py:31-105`, `services/richtext.py`); unggahan dibatasi MIME raster/video, nama diganti UUID, path traversal dipagari (`services/media_store.py:187-197`); Caddy `nosniff`.
- **Webhook**: Lead Ads Meta resmi HMAC fail-closed; OpenWA & GPS fail-closed tanpa kunci; WA Meta hanya bila provider `meta_cloud`.
- **Kredensial iklan**: AES-256-GCM + masking (`services/secrets_vault.py`); `/public/tracking-config` hanya ID publik.
- **Ekspor keuangan/laporan** dibatasi owner/ops; **manajemen pengguna** owner-only dengan penjaga owner terakhir.
- **Pemalsuan `X-Forwarded-For` via Caddy**: terbantah untuk mode `own` (Caddy mengabaikan XFF klien tak tepercaya, §9); tetap berlaku pada lapisan aplikasi dan mode `behind`.
- **`/docs`/`/openapi.json`**: tidak dirutekan Caddy (hanya `/api/*`).
- **Log aplikasi**: tidak ditemukan pencatatan telepon/email/token di `logger.*` (grep atas routers/services).

---

## 6. Status temuan putaran 1 yang bersinggungan (bukti historis di snapshot)

| E | Di snapshot (dinamis) | Catatan R3 |
|---|---|---|
| E-01 trips/locations | marketing `/trips` 200 + `revenue/profit`; sopir & marketing `/locations/live` 200 | brief: diperbaiki di repo kerja. **Sisa**: R3-02 (`/vehicles/{id}/trips`, `/gps/*`, `/maintenance`) |
| E-02 bukti transfer | `/api/public/media/{bukti}` tanpa login 200 (T4c) | brief: `payment_proof` & `withdrawal` disembunyikan |
| E-03 dasbor | `total_amount` di dasbor sopir & marketing | brief: diperbaiki |
| E-04 dokumen/pencairan | **bagian `documents` terbukti** (S3a–S3c) | `documents` belum diperbaiki menurut brief → R3-06 |
| E-30 lookup/token | lookup tanpa batas per kode; rate-limit per IP | R3-01 adalah cabang lain (token kosong) yang lebih parah |
| E-36 WA webhook | — | R3-13 (verify_token bawaan) |
| E-61 retensi | — | diperluas di R3-09 |
| E-64 celah audit | — | diperluas di R3-10 |
| E-70 `/api/uploads` | POD tebak berhasil (T10) | dinaikkan → R3-11 |

---

## 7. Tes regresi siap pakai (dari probe)

Skrip ditulis berbentuk `{ekspektasi_aman, observasi, lulus_aman}`; mengubah tiap baris menjadi `assert` memberi tes:

| Tes | Permintaan | Ekspektasi setelah perbaikan |
|---|---|---|
| T4a/T4b | `POST /api/public/booking/{kode ERP}/proof` `token=""` | 404; `payment_proofs` tidak bertambah |
| T1a–T1d | sopir: `/vehicles/{lain}/trips`, `/gps/live`, `/maintenance`, `POST /pickup-points` | 403 / tanpa `revenue`,`cost`,`customer_name` |
| T2/T2b | sopir: `/notifications` & dismiss notifikasi agen | tidak terlihat; 404 |
| T3a/T3b | `POST /api/public/lead-ads/meta` tanpa HMAC | 401/403; tak ada lead/WA |
| T6b/T6c/T6d | 20 gagal IP berganti; spray; waktu respons | 429; 429; selisih <20 ms |
| T7a/T7e | token lama setelah reset sandi; sandi 1 huruf | 401; 422 |
| T8a–T8f | `segment_id` operator; `q="("`; `q=".*"`; `criteria` ber-`$` | 404/422; 200; 0 hasil; 422 |
| T9 | marketing promo 100% | 403 atau butuh persetujuan |
| T10 | POD ditebak tanpa login | 401/404 |
| T11/T12 | verify_token bawaan; CORS origin asing | 403; origin tak diizinkan |
| T13 | ekspor/baca massal | entri audit bertambah |
| T14 | `chat_token` di respons admin | tidak ada |
| S3a–S3c | aset `documents` di media marketing/publik/replace | tidak terlihat; 404; 403 |
| Matriks | 212 GET × 5 peran | tetap 0 `unexpected_allow`, dan baris R3-02 berubah menjadi 403 |

---

## 8. Keputusan pemilik (usulan KP)

| ID | Pertanyaan | Opsi | Rekomendasi |
|---|---|---|---|
| K-R3-1 | Bolehkah admin marketing membuat promo tanpa batas (hingga 100%)? | (a) bebas; (b) batas mis. 20%, di atasnya butuh owner; (c) promo hanya owner/ops | **(b)** |
| K-R3-2 | Siapa boleh mengganti penyedia/kredensial WhatsApp & memasangkan ulang sesi? | (a) owner+marketing; (b) owner saja | **(b)** — semua WA pelanggan melewati jalur ini |
| K-R3-3 | Retensi data pribadi | GPS / chat / lead kalah / bukti bayar / audit | usulan 90 hari / 2 th / 1 th / sesuai kewajiban pembukuan / 10 th (perlu dikonfirmasi ke konsultan) |
| K-R3-4 | Sopir dan data armada | (a) seperti sekarang; (b) sopir hanya armada & trip miliknya, tanpa nominal | **(b)** sesuai SSOT |
| K-R3-5 | MFA untuk owner | (a) tidak; (b) TOTP wajib owner; (c) TOTP semua admin | **(b)** |
| K-R3-6 | Endpoint `lead-ads` mock di produksi | (a) pertahankan; (b) matikan, pakai webhook resmi ber-HMAC | **(b)** |

---

## 9. Sumber & rujukan

- OWASP API Security Top 10 2023 — https://owasp.org/API-Security/editions/2023/en/0x11-t10/ (diverifikasi; dialihkan ke `api-security.owasp.org`): API1 BOLA, API2 Broken Authentication, API3 BOPLA, API4 Unrestricted Resource Consumption, API5 BFLA, API6 Unrestricted Access to Sensitive Business Flows, API8 Security Misconfiguration, API9 Improper Inventory Management.
- OWASP ASVS 5.0.0 (rilis 30 Mei 2025) — https://asvs.owasp.org/ (diverifikasi). Dirujuk per bab (V1, V2, V4, V5, V6, V7, V8, V11, V13, V14, V16); nomor butir belum diverifikasi.
- OWASP Logging Cheat Sheet — https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html (diverifikasi: token sesi & PII jangan dicatat apa adanya; deteksi perubahan/penghapusan log).
- OWASP WSTG — Testing for NoSQL Injection (WSTG-INPV-05.6) — https://owasp.org/www-project-web-security-testing-guide/latest/4-Web_Application_Security_Testing/07-Input_Validation_Testing/05.6-Testing_for_NoSQL_Injection (URL dialihkan; isi halaman belum diverifikasi).
- OWASP ReDoS — https://owasp.org/www-community/attacks/Regular_expression_Denial_of_Service_-_ReDoS (URL belum diverifikasi).
- Caddy `reverse_proxy` — https://caddyserver.com/docs/caddyfile/directives/reverse_proxy (diverifikasi: "the proxy will ignore their values from incoming requests, to prevent spoofing", kecuali `trusted_proxies`).
- UU No. 27 Tahun 2022 tentang Pelindungan Data Pribadi — https://peraturan.bpk.go.id/Details/229798/uu-no-27-tahun-2022 (ditemukan; LN 2022/196, TLN 6820; ada Putusan MK 151/PUU-XXII/2024 terkait Pasal 53). Nomor pasal di laporan ini **perlu dikonfirmasi ke konsultan**.
- Bukti internal: `putaran1/2026-12-16-audit-data.md` (E-xx), `inventaris/routes.json`, `inventaris/ringkasan.md`.

## 10. Lampiran

- `keamanan/common_r3.py` — boot, blok socket keluar, penyamaran token, daftar field sensitif.
- `keamanan/s1_matrix_get.py` → `keamanan/out/matrix_get.json` (1.060 baris), `keamanan/out/matrix_get_summary.json`.
- `keamanan/s2_targeted.py` → `keamanan/out/targeted.json` (37 tes, 33 celah terbukti; tes informasi tidak dihitung sebagai temuan tersendiri).
- `keamanan/s3_docs_media.py` → `keamanan/out/docs_media.json`.
- Cara ulang: `python -I -B keamanan/<skrip>.py` (DB `audit_keamanan` dibuat & di-drop otomatis; unggahan ke `keamanan/uploads/`).
