# Inventaris data RahazaTrans — ringkasan (snapshot `9e4bb3d`)

Dihasilkan skrip (bukan baca manual): `scan_static.py` (AST Python atas backend/, scripts/, deploy/ + regex frontend), `scan_runtime.py` (boot in-process + seed di DB `audit_inventaris`, lalu di-drop), `merge.py`. Semua bukti berkas:baris relatif root snapshot @ 9e4bb3d. Berkas mesin-terbaca: `collections.json`, `write_sites.json`, `status_literals.json`, `routes.json`, `jobs.json`.

## 1. Angka kunci

| Ukuran | Nilai |
|---|---|
| Koleksi disebut kode aplikasi (backend non-tes) | **78** |
| Koleksi ada di DB uji setelah seed + startup | 67 |
| Koleksi disebut kode tapi kosong/tak ada di DB uji | 11 (addons, doc_assets, document_layouts, document_templates, driver_withdrawals, ga4_identities, geocode_cache, numbering_rules, partner_settlements, site_pages, user_onboarding) |
| Koleksi di DB uji tapi tak disebut kode aplikasi | 0 (-) |
| Koleksi dengan validator `$jsonSchema`/validator apa pun | **0** |
| Situs tulis (aplikasi) | **372** (update_one 200, insert_one 96, delete_one 35, update_many 18, find_one_and_update 12, delete_many 10, insert_many 1) |
| Situs tulis di skrip CLI/migrasi/guardrail (di luar hitungan aplikasi) | 174 |
| Situs tulis upsert (aplikasi) | 27; kunci filter TIDAK ditopang indeks unik aktual: **7** (counters:id, ga4_identities:identity_key, geocode_cache:q, numbering_rules:key, user_onboarding:user_id) |
| Situs tulis non-insert (update/replace/fau/delete) | 275 |
| …dengan compare-and-set (filter memuat status/versi/guard nilai) | **74 = 26.9%** (update saja: 72/230 = 31.3%) |
| …filter hanya `id` | 177 = 64.4% |
| …filter perlu baca manual | 0 |
| Sumber dokumen (insert/update, n=327) | dict tangan: 296 (90.5%); dict tangan (sebagian perlu baca manual): 17 (5.2%); model Pydantic (model_dump): 8 (2.4%); campuran (model + dict tangan): 5 (1.5%); perlu baca manual: 1 (0.3%) |
| Route API (metode×path, runtime) | **467** (+5 bawaan/mount) |
| Route publik tanpa login (API) | **53** (mutasi: 22); total termasuk docs/mount: 58 |
| Route by-id (punya path param) | 214 |
| Route hanya `get_current_user` (semua peran termasuk driver/marketing) | 23 (mutasi: 9) |
| Route terjangkau per peran (total / mutasi) | owner: 414 / 229; ops_admin: 348 / 182; marketing_admin: 179 / 102; driver: 55 / 16 |
| Handler yang memanggil rbac_scope (isolasi baris sopir) di badannya | 5 |
| Field status (koleksi×field) yang ditulis | 45; dengan >1 penulis: **33** |
| Koleksi aplikasi tanpa indeks unik selain `_id` | **49** dari 78 |
| Indeks dideklarasikan tapi tidak aktual | 1 |
| Indeks aktual tapi tidak dideklarasikan kode aplikasi | 0 |
| Indeks dengan opsi berbeda (deklarasi vs aktual) | 0 |

Definisi CAS: filter update/delete memuat field status (`status`/`stage`/`*_status`…), field versi, atau guard nilai (operator `$ne/$in/$gte/...` pada field non-id, atau kesetaraan pada field yang sama-sama ditulis). Insert tidak dihitung (perlindungannya = indeks unik). Heuristik AST; lihat `write_sites.json` per situs.

## 2. Koleksi uang/legal — indeks unik bisnis

| Koleksi | Dok. (seed) | Situs tulis | Non-insert ber-CAS | Upsert | Indeks unik aktual (selain _id) | Kandidat kunci bisnis yang ditulis tanpa indeks unik |
|---|---|---|---|---|---|---|
| bookings | 10 | 36 | 19/31 | 0 | public_token (sparse); public_idempotency_key (parsial) | code, promo_code |
| payments | 4 | 3 | 1/1 | 0 | idempotency_key (parsial) | receipt_no |
| invoices | 2 | 8 | 3/6 | 0 | **tidak ada** | booking_code, number |
| expenses | 7 | 9 | 1/5 | 0 | **tidak ada** | booking_code, trip_id |
| driver_fee_entries | 0 | 3 | 0/2 | 0 | trip_id (parsial) | booking_code |
| driver_withdrawals | 0 (belum ada) | 3 | 2/2 | 0 | **tidak ada** | account_number |
| driver_payouts | 2 | 7 | 2/5 | 0 | **tidak ada** | - |
| quotations | 1 | 8 | 3/7 | 0 | **tidak ada** | number |
| counters | 4 | 2 | 0/2 | 1 | **tidak ada** | - |
| payment_proofs (tambahan) | 1 | 3 | 0/2 | 0 | **tidak ada** | booking_code |
| partner_settlements (tambahan) | 0 (belum ada) | 2 | 0/0 | 0 | **tidak ada** | - |
| subcharters (tambahan) | 1 | 8 | 0/6 | 0 | **tidak ada** | booking_code, code |
| numbering_rules (tambahan) | 0 (belum ada) | 2 | 1/2 | 1 | **tidak ada** | key |

Catatan: kolom terakhir = kunci yang ditulis kode dan namanya cocok pola nomor/kode/periode/kunci (`code`, `number`, `*_no`, `period`, `key`, `trip_id`…) tetapi tidak dilindungi indeks unik aktual — kandidat untuk diperiksa penggabung (bukan otomatis temuan).

## 3. Field status dengan lebih dari satu penulis (aplikasi)

| Koleksi.field | Penulis | Nilai literal ditulis | Tulisan dinamis | Registri lengkap terkait (nilai yang ditulis tapi tak ada di registri) |
|---|---|---|---|---|
| bookings.status | 16 | cancelled, completed, confirmed, hold, ongoing, pending | 0 | STATUS_ID@backend/services/calendar_export.py:24; BOOKING_STATUSES@backend/services/reports.py:14 (kurang: hold,pending); BOOKING_STATUS@frontend/src/lib/statusLabels.js:6 |
| bookings.payment_status | 10 | belum_bayar | 5 | PAYMENT_STATUS@frontend/src/lib/statusLabels.js:39 |
| leads.stage | 9 | new, quoted, won | 1 | LEAD_STAGES@backend/services/crm.py:11; LEAD_STAGE_SET@backend/services/crm.py:12; STAGE_LABEL@backend/services/crm.py:14; STAGES@frontend/src/components/app/CrmBroadcast.jsx:14; STAGES@frontend/src/components/app/CrmKanban.jsx:5; STAGES@frontend/src/components/app/LeadDetailDrawer.jsx:17 |
| invoices.status | 7 | draft, paid, partial, sent, void | 2 | VALID_STATUS@backend/routers/invoices.py:27; STATUS_LABEL@backend/services/documents.py:235; STATUS_LABEL@backend/services/exporter.py:28; INV_STATUS@frontend/src/features/app/Finance.jsx:39 |
| vehicles.status | 7 | available, maintenance, on_trip | 3 | VEHICLE_STATUSES@backend/services/refs.py:39 |
| articles.status | 6 | draft, published | 6 | STATUSES@backend/services/content_publish.py:37; STATUS_PILL@frontend/src/components/app/ContentFormDialog.jsx:26; STATUSES@frontend/src/components/cms/PublishControls.jsx:21; STATUS_FILTERS@frontend/src/features/app/ContentManager.jsx:50 |
| destinations.status | 6 | draft, published | 6 | STATUSES@backend/services/content_publish.py:37; STATUS_PILL@frontend/src/components/app/ContentFormDialog.jsx:26; STATUSES@frontend/src/components/cms/PublishControls.jsx:21 |
| drivers.status | 6 | offline, online | 3 | DRIVER_STATUSES@backend/services/refs.py:41 |
| maintenance_records.status | 6 | done, scheduled | 2 | MAINT_STATUSES@backend/services/maintenance.py:18; MAINTENANCE_STATUSES@backend/services/refs.py:45; STATUSES@frontend/src/components/app/MaintenanceFormDialog.jsx:17; MT_STATUS_LABEL@frontend/src/components/app/VehicleDetailDrawer.jsx:21; STATUS_LABEL@frontend/src/features/app/Maintenance.jsx:26 |
| messages.status | 6 | delivered, failed, read, sent | 2 | — |
| packages.status | 6 | draft, published | 6 | STATUSES@backend/services/content_publish.py:37; STATUS_PILL@frontend/src/components/app/ContentFormDialog.jsx:26; STATUSES@frontend/src/components/cms/PublishControls.jsx:21 |
| trips.status | 6 | cancelled, completed, standby, to_pickup | 1 | TRIP_STATUSES@backend/routers/trips.py:22 (kurang: cancelled); TRIP_LABEL@backend/services/trips.py:95; TRIP_STATUS@frontend/src/lib/statusLabels.js:17 |
| broadcasts.status | 5 | draft, failed, sending, sent | 0 | — |
| conversations.status | 5 | open | 1 | CONV_STATUS@backend/routers/inbox.py:22; STATUS_LABEL@frontend/src/features/app/Inbox.jsx:21 |
| conversion_events.status | 5 | dead, failed, pending, skipped, success | 0 | STATUS_META@frontend/src/features/app/TrackingHealth.jsx:16 |
| promos.status | 5 | draft, published | 6 | STATUSES@backend/services/content_publish.py:37; STATUS_PILL@frontend/src/components/app/ContentFormDialog.jsx:26; STATUSES@frontend/src/components/cms/PublishControls.jsx:21 |
| sequence_enrollments.status | 5 | active, completed, stopped | 0 | — |
| subcharters.status | 5 | cancelled, confirmed, requested, settled | 0 | — |
| testimonials.status | 5 | draft, published | 6 | STATUSES@backend/services/content_publish.py:37; STATUS_PILL@frontend/src/components/app/ContentFormDialog.jsx:26; STATUSES@frontend/src/components/cms/PublishControls.jsx:21 |
| campaigns.status | 4 | draft, scheduled, sending, sent | 0 | — |
| driver_payouts.status | 4 | approved, draft, paid | 0 | STATUS_LABEL@backend/services/payroll_export.py:17; STATUS_LABEL@backend/services/payroll_report.py:21; PAYOUT_STATUS@frontend/src/components/app/DriverDetailDrawer.jsx:23; STATUS@frontend/src/components/app/PayoutDetailDialog.jsx:12; STATUS@frontend/src/components/app/PayrollManager.jsx:13 |
| landing_pages.status | 4 | draft, published | 0 | STATUSES@frontend/src/components/app/landing/LandingPagesHome.jsx:18 |
| notification_tasks.status | 4 | dismissed, pending, read | 0 | — |
| review_requests.status | 4 | expired, sent, submitted | 0 | STATUS_SENT@backend/services/reviews.py:28 (kurang: expired,submitted); STATUS_SUBMITTED@backend/services/reviews.py:29 (kurang: expired,sent); STATUS_EXPIRED@backend/services/reviews.py:30 (kurang: sent,submitted) |
| bookings.proof_status | 3 | pending, rejected, verified | 0 | — |
| conversion_events.http_status | 3 | — | 3 | — |
| driver_withdrawals.status | 3 | paid, rejected, requested | 0 | WD_STATUS@frontend/src/components/app/DriverFeeCard.jsx:11; WD_STATUS@frontend/src/components/app/DriverWithdrawalsPanel.jsx:13 |
| payment_proofs.status | 3 | pending, rejected, verified | 0 | — |
| quotations.status | 3 | accepted, converted, draft, rejected, sent | 0 | QUO_STATUS_LABEL@backend/services/exporter.py:29; QUO_STATUS@backend/services/quotations.py:15; QUO_STATUS_LABEL@backend/services/quotations.py:16 |
| users.status | 3 | active | 1 | — |
| automation_runs.status | 2 | failed, skipped, success | 0 | — |
| leads.sla_status | 2 | — | 2 | — |
| partners.status | 2 | active | 2 | — |

## 4. Indeks: deklarasi vs aktual

**Dideklarasikan di kode aplikasi tapi tidak ada setelah boot:**

- `ga4_identities` (('identity_key', 1),) {'unique': True} — backend/services/ga4.py:43

**Aktual tapi tidak dideklarasikan kode aplikasi (selain `_id_`):**

- (tidak ada)

**Opsi berbeda:**

- (tidak ada)

## 5. Route publik (tanpa login)

| Metode | Path | Jenis pengaman | Menulis koleksi (transitif) | Handler |
|---|---|---|---|---|
| GET | `/api/` | terbuka | — | backend/server.py:120 |
| POST | `/api/auth/login` | menyebut-token-di-handler, rate-limit | audit_logs, login_failures, sessions, users | backend/routers/auth.py:31 |
| POST | `/api/auth/logout` | menyebut-token-di-handler | audit_logs, sessions | backend/routers/auth.py:84 |
| POST | `/api/gps/webhook` | token-di-query, webhook, header:x_gps_token, cek-kunci/tanda-tangan-di-handler(secret) | automation_rules, automation_runs, bookings, driver_fee_entries, drivers, events, locations, notification_tasks, trips, vehicles | backend/routers/gps.py:42 |
| GET | `/api/public/articles` | terbuka | — | backend/routers/public.py:142 |
| GET | `/api/public/articles/{slug}` | menyebut-token-di-handler | — | backend/routers/public.py:152 |
| POST | `/api/public/booking` | menyebut-token-di-handler, rate-limit, anti-bot | automation_rules, automation_runs, booking_locks, bookings, conversion_events, counters, customers, events, promos | backend/routers/public.py:340 |
| GET | `/api/public/booking/config` | terbuka | — | backend/routers/booking_public.py:73 |
| POST | `/api/public/booking/lookup` | menyebut-token-di-handler | bookings | backend/routers/booking_public.py:229 |
| POST | `/api/public/booking/promos` | terbuka | — | backend/routers/booking_public.py:176 |
| POST | `/api/public/booking/quote` | terbuka | — | backend/routers/booking_public.py:146 |
| POST | `/api/public/booking/search` | terbuka | — | backend/routers/booking_public.py:110 |
| POST | `/api/public/booking/submit` | menyebut-token-di-handler, anti-bot, idempotensi | automation_rules, automation_runs, booking_locks, bookings, conversion_events, counters, customers, events, promos | backend/routers/booking_public.py:204 |
| GET | `/api/public/booking/{code}` | token-di-query | — | backend/routers/booking_public.py:243 |
| POST | `/api/public/booking/{code}/cancel` | menyebut-token-di-handler | automation_rules, automation_runs, bookings, conversion_events, events, promos | backend/routers/booking_public.py:283 |
| POST | `/api/public/booking/{code}/proof` | menyebut-token-di-handler | automation_rules, automation_runs, bookings, conversion_events, events, media_assets, media_folders, payment_proofs | backend/routers/booking_public.py:256 |
| POST | `/api/public/chat` | cek-kunci/tanda-tangan-di-handler(secret), rate-limit, anti-bot | conversations, messages | backend/routers/public.py:421 |
| GET | `/api/public/chat/{token}` | token-di-path | — | backend/routers/public.py:456 |
| GET | `/api/public/company` | terbuka | — | backend/routers/public.py:256 |
| POST | `/api/public/content-view` | rate-limit | content_stats | backend/routers/public.py:752 |
| GET | `/api/public/destination-options` | terbuka | — | backend/routers/public.py:102 |
| GET | `/api/public/destinations` | terbuka | — | backend/routers/public.py:113 |
| GET | `/api/public/destinations/{slug}` | menyebut-token-di-handler | — | backend/routers/public.py:123 |
| GET | `/api/public/fleet` | terbuka | — | backend/routers/public.py:66 |
| GET | `/api/public/fleet/{vehicle_id}` | terbuka | — | backend/routers/public.py:88 |
| GET | `/api/public/landing/{slug}` | terbuka | — | backend/routers/public.py:499 |
| POST | `/api/public/landing/{slug}/lead` | rate-limit, anti-bot, idempotensi | automation_rules, automation_runs, conversion_events, events, landing_stats, lead_activities, leads | backend/routers/public.py:537 |
| POST | `/api/public/landing/{slug}/track` | rate-limit | landing_stats | backend/routers/public.py:522 |
| POST | `/api/public/lead-ads/{provider}` | rate-limit | automation_rules, automation_runs, conversion_events, events, lead_activities, leads | backend/routers/public.py:371 |
| GET | `/api/public/media/{media_id}` | terbuka | — | backend/routers/public.py:630 |
| GET | `/api/public/packages` | terbuka | — | backend/routers/public.py:191 |
| GET | `/api/public/packages/{slug}` | terbuka | — | backend/routers/public.py:200 |
| GET | `/api/public/pages/{slug}` | terbuka | site_pages | backend/routers/site_pages.py:102 |
| GET | `/api/public/promos` | terbuka | — | backend/routers/public.py:224 |
| POST | `/api/public/quotation` | rate-limit, anti-bot | automation_rules, automation_runs, conversion_events, events, lead_activities, leads | backend/routers/public.py:299 |
| GET | `/api/public/redirect` | rate-limit | content_redirects | backend/routers/public.py:734 |
| GET | `/api/public/reviews/{token}` | token-di-path, rate-limit | review_requests | backend/routers/public.py:773 |
| POST | `/api/public/reviews/{token}` | token-di-path, rate-limit | review_requests, testimonials | backend/routers/public.py:783 |
| GET | `/api/public/schedule/{token}` | token-di-path | schedule_shares, trip_shares | backend/routers/shares.py:188 |
| GET | `/api/public/stats` | terbuka | — | backend/routers/public.py:280 |
| GET | `/api/public/testimonials` | terbuka | — | backend/routers/public.py:176 |
| GET | `/api/public/testimonials/summary` | terbuka | — | backend/routers/public.py:185 |
| GET | `/api/public/theme` | terbuka | — | backend/routers/public.py:270 |
| GET | `/api/public/track/{token}` | token-di-path | schedule_shares, trip_shares | backend/routers/shares.py:82 |
| GET | `/api/public/tracking-config` | cek-kunci/tanda-tangan-di-handler(secret) | — | backend/routers/marketing.py:136 |
| POST | `/api/public/trip-estimate` | rate-limit | — | backend/routers/public.py:389 |
| GET | `/api/public/webhooks/meta/leads` | webhook, cek-kunci/tanda-tangan-di-handler(secret) | — | backend/routers/ads_manage.py:132 |
| POST | `/api/public/webhooks/meta/leads` | webhook, cek-kunci/tanda-tangan-di-handler(hmac,secret,signature,verify_signature) | ad_touches, automation_rules, automation_runs, events, lead_activities, leads, platform_leads | backend/routers/ads_manage.py:142 |
| GET | `/api/robots.txt` | terbuka | — | backend/routers/seo.py:191 |
| GET | `/api/sitemap.xml` | terbuka | — | backend/routers/seo.py:98 |
| GET | `/api/uploads/{path}` | file-statis-tanpa-auth (direktori backend/uploads) | — | backend/server.py (app.mount StaticFiles) |
| POST | `/api/wa/openwa-webhook` | webhook, cek-kunci/tanda-tangan-di-handler(api_key) | ad_touches, automation_rules, automation_runs, conversations, conversion_events, events, lead_activities, leads, messages | backend/routers/whatsapp.py:196 |
| GET | `/api/wa/webhook` | webhook, menyebut-token-di-handler | — | backend/routers/whatsapp.py:125 |
| POST | `/api/wa/webhook` | webhook, cek-kunci/tanda-tangan-di-handler(secret,signature,verify_signature) | ad_touches, automation_rules, automation_runs, conversations, conversion_events, events, lead_activities, leads, messages | backend/routers/whatsapp.py:136 |
| GET,HEAD | `/docs` | bawaan-FastAPI (dokumentasi/skema OpenAPI) | — | fastapi.applications.FastAPI.setup.<locals>.swagger_ui_html |
| GET,HEAD | `/docs/oauth2-redirect` | bawaan-FastAPI (dokumentasi/skema OpenAPI) | — | fastapi.applications.FastAPI.setup.<locals>.swagger_ui_redirect |
| GET,HEAD | `/openapi.json` | bawaan-FastAPI (dokumentasi/skema OpenAPI) | — | fastapi.applications.FastAPI.setup.<locals>.openapi |
| GET,HEAD | `/redoc` | bawaan-FastAPI (dokumentasi/skema OpenAPI) | — | fastapi.applications.FastAPI.setup.<locals>.redoc_html |

## 6. Job / proses latar

Menurut deploy/Dockerfile.backend & docker-compose.yml: SEMUA job di bawah berjalan di DALAM proses backend tunggal (uvicorn --workers 1) — scheduler = asyncio task dari startup; tidak ada worker/cron aplikasi terpisah. Pengecualian: backup harian (cron host 02:00 deploy/backup.sh) & skrip CLI manual (docker compose exec). Sidecar openwa memanggil balik webhook backend.

- Startup (`backend/server.py:_startup`): 46 `create_index` inline + 13 `ensure_indexes` modul (blok try per baris: L213: 45 create_index + 13 ensure_indexes; L324: 1 create_index + 0 ensure_indexes — dalam satu blok, kegagalan satu indeks melewati sisa blok), lalu: sync_system_rules, backfill, _scheduler_loop, autostart, reap_stale_sending.
- Scheduler (`backend/server.py:_scheduler_loop`, jeda awal 8 dtk, tiap 120 dtk): scan, scan_sla, scan_rfm, process_due, process_scheduled, publish_due, retry_failed, scan_due, purge_expired, dispatch_pending.
- Efek empiris putaran pertama di DB uji (jumlah dok. sebelum→sesudah): audit_logs 2→3, automation_runs 4→6, events 4→12, messages 12→14, notification_tasks 6→19, sessions 0→1, settings 11→12.
- Task latar dari request: 4 situs `create_task`. Event bus: 38 situs `emit` untuk 30 tipe event (diproses inline).
- Skrip CLI/migrasi/verifikasi: 83 berkas; yang ikut image Docker: deploy/create_owner.py, scripts/import_content.py, scripts/seed_data.py.

## 7. Batas metode (baca sebelum memakai angka)

- Resolusi koleksi: AST + konstanta modul/impor + alias lokal + argumen call-site (≤3 tingkat). `db[resource]` CMS dipetakan heuristik ke kunci `routers/content.py RESOURCES`; `share_links.*` ke `trip_shares`/`schedule_shares` lewat call-site. Sisa referensi dinamis tercatat di `collections.json → dynamic_refs_unresolved` (semuanya baca).
- Kunci tulis diambil dari literal dict/`$set`/`$inc`/… dan variabel lokal yang dibangun dari literal + `x["k"]=` + `.update()` + helper yang me-return dict; `model_dump()` → field model. Situs yang tak tuntas ditandai `perlu baca manual`/`unresolved`.
- CAS adalah heuristik sintaktis (tidak menilai apakah hasil `matched_count` diperiksa).
- Route by-id = punya path param apa pun; isolasi baris (rbac_scope) dideteksi dari panggilan di badan handler saja (bukan helper yang dipanggil).
- Registri status dipetakan ke (koleksi, field) secara heuristik nama/modul; registri `subset` (ACTIVE_/BLOCKING_/…) tidak dipakai sebagai acuan lengkap.

## 8. MATRIKS CAKUPAN (kosong — diisi penggabung)

Kolom fakta inventaris hanya pengingat angka; kolom audit dikosongkan.

| Baris | Fakta inventaris | model-vs-tulis | baca-vs-tulis | relasi | isolasi peran/publik | keamanan | non-happy |
|---|---|---|---|---|---|---|---|
| koleksi `bookings` | tulis 36, CAS 19/31, unik 2, dok 10 | | | | | | |
| koleksi `payments` | tulis 3, CAS 1/1, unik 1, dok 4 | | | | | | |
| koleksi `invoices` | tulis 8, CAS 3/6, unik 0, dok 2 | | | | | | |
| koleksi `expenses` | tulis 9, CAS 1/5, unik 0, dok 7 | | | | | | |
| koleksi `driver_fee_entries` | tulis 3, CAS 0/2, unik 1, dok 0 | | | | | | |
| koleksi `driver_withdrawals` | tulis 3, CAS 2/2, unik 0, dok 0 | | | | | | |
| koleksi `driver_payouts` | tulis 7, CAS 2/5, unik 0, dok 2 | | | | | | |
| koleksi `quotations` | tulis 8, CAS 3/7, unik 0, dok 1 | | | | | | |
| koleksi `counters` | tulis 2, CAS 0/2, unik 0, dok 4 | | | | | | |
| koleksi `payment_proofs` | tulis 3, CAS 0/2, unik 0, dok 1 | | | | | | |
| koleksi `partner_settlements` | tulis 2, CAS 0/0, unik 0, dok 0 | | | | | | |
| koleksi `subcharters` | tulis 8, CAS 0/6, unik 0, dok 1 | | | | | | |
| koleksi `trips` | tulis 14, CAS 6/12, unik 0, dok 4 | | | | | | |
| koleksi `customers` | tulis 7, CAS 1/5, unik 1, dok 4 | | | | | | |
| koleksi `leads` | tulis 21, CAS 4/16, unik 1, dok 7 | | | | | | |
| koleksi `vehicles` | tulis 14, CAS 2/13, unik 0, dok 4 | | | | | | |
| koleksi `drivers` | tulis 8, CAS 0/7, unik 0, dok 2 | | | | | | |
| koleksi `maintenance_records` | tulis 7, CAS 0/4, unik 0, dok 3 | | | | | | |
| koleksi `users` | tulis 5, CAS 0/3, unik 1, dok 4 | | | | | | |
| koleksi `sessions` | tulis 3, CAS 0/2, unik 1, dok 0 | | | | | | |
| koleksi `settings` | tulis 14, CAS 12/14, unik 1, dok 11 | | | | | | |
| koleksi `numbering_rules` | tulis 2, CAS 1/2, unik 0, dok 0 | | | | | | |
| koleksi `conversations` | tulis 14, CAS 1/11, unik 0, dok 7 | | | | | | |
| koleksi `messages` | tulis 8, CAS 2/4, unik 0, dok 12 | | | | | | |
| koleksi `notification_tasks` | tulis 4, CAS 1/3, unik 1, dok 6 | | | | | | |
| koleksi `events` | tulis 2, CAS 0/1, unik 1, dok 4 | | | | | | |
| koleksi `automation_rules` | tulis 8, CAS 0/5, unik 0, dok 24 | | | | | | |
| koleksi `schedule_shares` | tulis 4, CAS 0/3, unik 1, dok 1 | | | | | | |
| koleksi `trip_shares` | tulis 4, CAS 0/3, unik 1, dok 1 | | | | | | |
| koleksi `review_requests` | tulis 5, CAS 0/4, unik 1, dok 0 | | | | | | |
| koleksi `locations` | tulis 2, CAS 0/0, unik 0, dok 5 | | | | | | |
| koleksi `media_assets` | tulis 8, CAS 2/7, unik 1, dok 0 | | | | | | |
| koleksi `landing_pages` | tulis 6, CAS 0/4, unik 1, dok 1 | | | | | | |
| route `addons` | 4 route, publik 0, mutasi 3 | | | | | | |
| route `ads` | 5 route, publik 0, mutasi 2 | | | | | | |
| route `ads_manage` | 13 route, publik 2, mutasi 10 | | | | | | |
| route `analytics` | 11 route, publik 0, mutasi 1 | | | | | | |
| route `audit_logs` | 1 route, publik 0, mutasi 0 | | | | | | |
| route `auth` | 3 route, publik 2, mutasi 2 | | | | | | |
| route `automation` | 10 route, publik 0, mutasi 4 | | | | | | |
| route `booking_admin` | 4 route, publik 0, mutasi 3 | | | | | | |
| route `booking_lifecycle` | 4 route, publik 0, mutasi 3 | | | | | | |
| route `booking_public` | 9 route, publik 9, mutasi 7 | | | | | | |
| route `bookings` | 12 route, publik 0, mutasi 6 | | | | | | |
| route `broadcasts` | 5 route, publik 0, mutasi 4 | | | | | | |
| route `campaigns` | 13 route, publik 0, mutasi 9 | | | | | | |
| route `content` | 21 route, publik 0, mutasi 13 | | | | | | |
| route `customers` | 5 route, publik 0, mutasi 3 | | | | | | |
| route `dashboard` | 1 route, publik 0, mutasi 0 | | | | | | |
| route `departures` | 1 route, publik 0, mutasi 0 | | | | | | |
| route `dispatch` | 7 route, publik 0, mutasi 5 | | | | | | |
| route `documents` | 16 route, publik 0, mutasi 10 | | | | | | |
| route `driver` | 8 route, publik 0, mutasi 5 | | | | | | |
| route `driver_fees` | 6 route, publik 0, mutasi 3 | | | | | | |
| route `drivers` | 7 route, publik 0, mutasi 3 | | | | | | |
| route `expenses` | 4 route, publik 0, mutasi 3 | | | | | | |
| route `finance` | 11 route, publik 0, mutasi 3 | | | | | | |
| route `framework` | 4 route, publik 4, mutasi 0 | | | | | | |
| route `gps` | 6 route, publik 1, mutasi 3 | | | | | | |
| route `growth` | 11 route, publik 0, mutasi 5 | | | | | | |
| route `inbox` | 11 route, publik 0, mutasi 8 | | | | | | |
| route `invoices` | 14 route, publik 0, mutasi 7 | | | | | | |
| route `landing` | 16 route, publik 0, mutasi 8 | | | | | | |
| route `leads` | 14 route, publik 0, mutasi 8 | | | | | | |
| route `locations` | 3 route, publik 0, mutasi 1 | | | | | | |
| route `maintenance` | 10 route, publik 0, mutasi 5 | | | | | | |
| route `marketing` | 9 route, publik 1, mutasi 6 | | | | | | |
| route `media` | 17 route, publik 0, mutasi 11 | | | | | | |
| route `notifications` | 6 route, publik 0, mutasi 4 | | | | | | |
| route `onboarding` | 4 route, publik 0, mutasi 3 | | | | | | |
| route `partners` | 7 route, publik 0, mutasi 4 | | | | | | |
| route `payments` | 2 route, publik 0, mutasi 1 | | | | | | |
| route `payroll` | 12 route, publik 0, mutasi 7 | | | | | | |
| route `pickup_points` | 15 route, publik 0, mutasi 9 | | | | | | |
| route `pricing` | 4 route, publik 0, mutasi 2 | | | | | | |
| route `public` | 29 route, publik 29, mutasi 9 | | | | | | |
| route `quotations` | 10 route, publik 0, mutasi 7 | | | | | | |
| route `reports` | 8 route, publik 0, mutasi 0 | | | | | | |
| route `reviews` | 6 route, publik 0, mutasi 2 | | | | | | |
| route `seo` | 2 route, publik 2, mutasi 0 | | | | | | |
| route `server` | 1 route, publik 1, mutasi 0 | | | | | | |
| route `service_types` | 4 route, publik 0, mutasi 3 | | | | | | |
| route `settings` | 2 route, publik 0, mutasi 1 | | | | | | |
| route `shares` | 10 route, publik 2, mutasi 6 | | | | | | |
| route `site_pages` | 6 route, publik 1, mutasi 2 | | | | | | |
| route `static-mount` | 1 route, publik 1, mutasi 0 | | | | | | |
| route `subcharters` | 9 route, publik 0, mutasi 6 | | | | | | |
| route `transfer_routes` | 4 route, publik 0, mutasi 3 | | | | | | |
| route `trips` | 5 route, publik 0, mutasi 1 | | | | | | |
| route `users` | 5 route, publik 0, mutasi 3 | | | | | | |
| route `vehicles` | 7 route, publik 0, mutasi 3 | | | | | | |
| route `whatsapp` | 13 route, publik 3, mutasi 8 | | | | | | |
| route `workshops` | 4 route, publik 0, mutasi 3 | | | | | | |
