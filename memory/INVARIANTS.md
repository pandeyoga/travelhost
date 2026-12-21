# INVARIANTS — SSOT invariant guardrail (Layer 3 / VERIFY)

> **Dipulihkan 2026-10-28.** Berkas ini hilang dari repo saat sinkron ulang (folder `memory/`
> hanya berisi `PRD.md`), padahal `scripts/guardrails/verify_guardrail_registry.py` (INV-META-01)
> mewajibkannya → gate MERAH. Isi tabel di bawah **diturunkan langsung** dari deklarasi
> `Guard("INV-…", "…")` di tiap penjaga — bukan ditulis ulang dari ingatan. Rincian kelas bug,
> riwayat, dan cara uji ada di docstring masing-masing berkas penjaga.
>
> Invariant DOMAIN data (INV-1 … INV-27: total booking, status bayar, anti double-booking,
> share token, relasi, armada↔trip, invoice booking batal, dll.) ber-SSOT di `docs/03_DATA_MODEL.md`
> §Invariants dan diperiksa `scripts/verify_data_integrity.py` — ringkasannya ada di bagian
> "Invarian domain data" di bawah (diselaraskan 2026-12-16, audit L-76: dulu hanya menyebut INV-1…23).

## Aturan
1. Penjaga baru (`scripts/guardrails/verify_*.py`) WAJIB: mendeklarasikan `Guard("INV-XXX-NN", …)`,
   ter-wire di `scripts/gate.sh`, dan punya baris di tabel ini (dipaksa INV-META-01).
2. Self-test (`selftest_*.py`) membuktikan penjaga MERAH saat bug disuntikkan; wajib ter-wire juga.
3. Menghapus/melemahkan penjaga = keputusan eksplisit Owner, dicatat di commit — bukan diam-diam.

## Registri penjaga (28 penjaga)
| INV-ID | Invariant | Penjaga | Self-test |
|---|---|---|---|
| **INV-ADS-01** | Penulisan iklan wajib lewat pengaman (validate_only + PAUSED + konfirmasi) | `scripts/guardrails/verify_ads_write_safety.py` | — |
| **INV-5XX-01** | Tidak ada 5xx pada input adversarial (harus 2xx/4xx) | `scripts/guardrails/verify_adversarial_5xx.py` | — |
| **INV-AUD-01** | Sinkron audiens wajib menyaring consent + identitas ter-hash | `scripts/guardrails/verify_audience_consent.py` | — |
| **INV-AUTH-01** | Tiap endpoint router menegakkan auth (kecuali PUBLIC allowlist) | `scripts/guardrails/verify_auth_coverage.py` | — |
| **INV-BOOK-02** | Pemesanan online: hitung ulang server + ketersediaan + mutex, tanpa total klien | `scripts/guardrails/verify_booking_public.py` | `selftest_booking_guards.py` |
| **INV-CMS-01** | Siklus hidup konten CMS aman & pulih (versi · tempat sampah · pengalihan) | `scripts/guardrails/verify_content_lifecycle.py` | `selftest_content_lifecycle.py` |
| **INV-CONV-01** | Event bisnis bernilai terhubung ke outbox konversi + pekerja retry | `scripts/guardrails/verify_conversion_hooks.py` | — |
| **INV-QUALITY-01** | Kualitas kerja minimal AI (anti low-effort) | `scripts/guardrails/verify_effort_quality.py` | — |
| **INV-META-01** | Integritas registri guardrail (semua penjaga ter-wire + terdaftar) | `scripts/guardrails/verify_guardrail_registry.py` | — |
| **INV-IDENT-01** | Pembuatan identity aman-balapan (no duplicate, no 5xx) | `scripts/guardrails/verify_identity_race.py` | — |
| **INV-LP-02** | Template landing page selaras skema blok (tak ada props hilang senyap) | `scripts/guardrails/verify_landing_contract.py` | — |
| **INV-MEDIA-04** | Perilaku Media Library (RBAC, anti-5xx, folder, cache, legacy) runtime | `scripts/guardrails/verify_media_runtime.py` | `selftest_media_runtime.py` |
| **INV-MEDIA-02** | Penyimpanan media aman + URL baca media benar (tak ada gambar 404) | `scripts/guardrails/verify_media_safety.py` | — |
| **INV-MEDIA-03** | Media Library tetap SATU (unified) + folder & cache tidak merusak aset | `scripts/guardrails/verify_media_unified.py` | `selftest_media_unified.py` |
| **INV-CLEAN-01** | Data uji penjaga/smoke wajib dibersihkan total (tak boleh bocor ke ERP) | `scripts/guardrails/verify_no_test_pollution.py` | `selftest_no_test_pollution.py` |
| **INV-NUM-01** | Field numerik uang/kuantitas wajib ber-bound (ge=/gt=) | `scripts/guardrails/verify_numeric_bounds.py` | — |
| **INV-PRICE-02** | Master Harga tunggal — tak ada pintu tulis harga kedua | `scripts/guardrails/verify_price_master.py` | — |
| **INV-PRICE-01** | Harga: tanpa komponen jarak, DP satu sumber, tampil == tersimpan | `scripts/guardrails/verify_pricing_integrity.py` | `selftest_booking_guards.py` |
| **INV-RBAC-01/02/03/04/05** | RBAC berlapis: route FE + endpoint BE + sinkron matrix 2-arah + cakupan data | `scripts/guardrails/verify_rbac_guards.py` | — |
| **INV-RBAC-06** | RBAC runtime: pintu modul + cakupan data per peran | `scripts/guardrails/verify_rbac_runtime.py` | — |
| **INV-REF-01** | Referensi (FK) & pilihan (enum) dari luar wajib divalidasi server | `scripts/guardrails/verify_reference_integrity.py` | — |
| **INV-RACE-01** | Reservasi armada/sopir wajib di-serial (vehicle_lock/driver_lock) | `scripts/guardrails/verify_reservation_locks.py` | — |
| **INV-GROUP-01** | Penulis tunggal data multi-unit: koleksi grup hanya ditulis modul grup; penanda baris grup hanya `payments_core.post_group_line` | `scripts/guardrails/verify_group_writers.py` | self-test sintetis di dalam berkas |
| **INV-SEC-02** | Rahasia integrasi & PII tidak bocor (respons, log, hardcode) | `scripts/guardrails/verify_secret_exposure.py` | — |
| **INV-SET-01** | Tarif pricing/settings tervalidasi (tolak negatif/absurd/non-numerik) | `scripts/guardrails/verify_settings_bounds.py` | — |
| **INV-REF-02** | Destinasi booking = relasi ke master destinations (bukan teks bebas) | `scripts/guardrails/verify_ssot_relations.py` | — |
| **INV-STR-01** | Field teks dari luar wajib berbatas panjang (max_length) | `scripts/guardrails/verify_string_bounds.py` | `selftest_booking_guards.py` |
| **INV-THEME-01** | Kontras & pewarisan tema (glass, portal, offset mengapung) | `scripts/guardrails/verify_theme_contrast.py` | `selftest_theme_contrast.py` |

## Invarian domain data (diperiksa `scripts/verify_data_integrity.py`)
Pemeriksa kini BACA-SAJA dan bisa diarahkan ke DB mana pun (seed, produksi, salinan uji pulih):
`python scripts/verify_data_integrity.py --mongo-url … --db … --production [--json out.json]`
(audit L-75). Invarian uang bertanda ★ juga dipantau terjadwal DI PRODUKSI oleh
`backend/services/integrity_monitor.py` (scheduler, default tiap 60 mnt, hasil di koleksi
`integrity_runs`, notifikasi ops `integrity_alert`, ringkasan owner `GET /api/integrity/summary`;
TIDAK memperbaiki otomatis — audit L-80).

| ID | Invarian | Catatan |
|---|---|---|
| INV-1 | `total_amount == base_price + Σ add_ons` | |
| INV-2 ★ | `paid_amount == Σ payments.amount` atas baris yang SUDAH berlaku (`apply_state ≠ pending`, L-72; refund = pembayaran negatif); `paid ≤ total` **kecuali booking batal** | dulu booking batal dengan uang tertahan dianggap pelanggaran; baris `pending` = ditulis sebelum `$inc`, diselesaikan replay/penyapu |
| INV-3 | `payment_status` turunan paid/total | |
| INV-4 | tak ada booking aktif tumpang-tindih per armada | uji paralel nyata: `scripts/verify_concurrency.py` C2 |
| INV-5 | `trip.profit == revenue − Σ expenses(trip)` | |
| INV-6 | lokasi GPS monoton + lat/lng sah | |
| INV-7 | `lead.stage` ∈ himpunan sah | |
| INV-8 ★ | nomor unik: `bookings.code`, `invoices.number`, `payments.receipt_no`, `quotations.number`, `subcharters.code` | juga indeks unik DB; uji paralel C3; L-29: indeks unik WAJIB diperiksa pemantau (`integrity_monitor.REQUIRED_UNIQUE` → `missing_indexes`) |
| INV-10 | snapshot nama terisi untuk booking ≥ confirmed | |
| INV-11 | uang bilangan bulat rupiah | |
| INV-21 | jendela perawatan tak tumpang-tindih booking aktif | |
| INV-22 | token share sah & unik lintas jenis | |
| INV-23 | pesan merujuk percakapan yang ada | |
| INV-24 | payroll akrual/kas sinkron dgn keuangan | |
| INV-25 | relasi (FK) sesuai **registri relasi tunggal** `backend/services/relations.py` | kebijakan `restrict` / `restrict_active` + snapshot; sama dgn penjaga hapus (tes `test_fix_infra.py`) dan `scripts/verify_schema.py` S2 |
| INV-26 | armada `on_trip` ⇒ ada trip aktif; trip DIMULAI (to_pickup/on_trip) ⇒ armada `on_trip` (kecuali perawatan/nonaktif/terjual) | trip `standby` TIDAK menuntut `on_trip` (dulu positif palsu) |
| INV-27 ★ | tak ada invoice terbuka (draft/sent/partial, bukan denda, tidak diarsip) untuk booking batal | |
| INV-G1..G16 ★ | booking MULTI-UNIT (grup GRP-xxxx): anak = `unit_count`, `(group_id, group_index)` unik, Σ baris + titipan (+ dikembalikan + dibalik) = nominal, pembalik L-18 berpasangan, realokasi Σ=0, hold seragam, gerbang DP serentak, invoice grup eksklusif, kas grup, paket, operasi macet + kepatuhan validator `$jsonSchema` | SSOT `backend/services/group_integrity.py` (spek `docs/audit/perbaikan/grup-spek.md` §6); validator koleksi bawaan `moderate`/`warn` (naikkan: `GROUP_VALIDATION_ACTION=error`, lihat `docs/audit/perbaikan/grup2.md`) |

## Migrasi data & proses
- Migrasi data **berversi** di `backend/services/migrations.py`, dijalankan otomatis saat startup (fase
  `pre` sebelum indeks, `post` sesudahnya) dan tercatat di koleksi `schema_migrations` (`_id` = nama).
  Dilarang menambah blok perbaikan data heuristik langsung di `server.py::_startup` (audit L-79).
- Konkurensi: satu worker uvicorn TIDAK berarti request berurutan — asyncio menyelang request di tiap
  `await`. Invarian dijaga operasi atomik/kunci/indeks unik dan dibuktikan uji paralel nyata (L-78).
- Gate CI: `.github/workflows/backend.yml` (flake8 F/E9, guardrail statis, Mongo efemeral + pemeriksa
  integritas + uji konkurensi); review manusia modul uang lewat `.github/CODEOWNERS` (L-81).
- Register temuan hidup: `memory/BUG_REGISTRY.md` → register gabungan audit.

## Catatan per fitur
- **INV-22 (domain) — share token sah**, kini mencakup DUA jenis tautan publik: `trip_shares`
  (tracking) dan `schedule_shares` (jadwal keberangkatan read-only). Token unik lintas jenis;
  aturan 404/403/410 + pencatatan akses ada di SATU tempat: `backend/services/share_links.py`.
  `schedule_shares.expires_at` boleh kosong (= tanpa batas waktu, tetap bisa di-revoke).
  Payload publik jadwal = allowlist `services/schedule_share.public_departure` (tanpa nominal,
  kontak pelanggan, ID internal) — diuji `backend/tests/test_schedule_share.py`; endpoint
  publiknya terdaftar di allowlist INV-AUTH-01 (`verify_auth_coverage.PUBLIC_ENDPOINTS`).
