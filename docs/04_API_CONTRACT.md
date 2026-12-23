# 04 — API CONTRACT (Canonical)
## Travel & Fleet Management Ecosystem

> Kontrak yang **diverifikasi**, bukan diasumsikan. Bila kode ≠ dokumen → kode menang, perbaiki dokumen.

---

## 1. ATURAN UMUM
- Semua endpoint berprefiks **`/api`**.
- **Auth**: `POST /api/auth/login {email,password}` → `{"token":"sess_...","user":{...}}`. Field token = **`token`**. Header: `Authorization: Bearer sess_...`.
- **List endpoint** → **ARRAY langsung** `[...]`. **Detail/dashboard** → **objek langsung**. TANPA envelope `{success,data}`/`{items,total}`.
- **Serialisasi** lewat `safe_doc()` (tanpa `_id`, datetime→ISO string).
- **Error**: HTTP 4xx untuk validasi/izin (pesan jelas), 5xx HARUS 0 (gate sweep).
- **RBAC**: `require_role`/`require_permission`; matrix di `permissions_config.py`.

---

## 2. ENDPOINTS (per modul — target)

### Auth & Users
```
POST /api/auth/login            → {token,user}
GET  /api/auth/me               → user (objek)
POST /api/auth/logout
GET  /api/users                 → [user]            (owner)
POST /api/users                 → user              (owner)
PATCH/api/users/{id}            → user              (owner)
```
### Master Data
```
GET/POST /api/vehicles ; PATCH/DELETE /api/vehicles/{id} ; GET /api/vehicles/{id}
GET/POST /api/drivers  ; PATCH/DELETE /api/drivers/{id}
GET/POST /api/customers; PATCH /api/customers/{id} ; GET /api/customers/{id}  (Customer 360)
```
### Bookings & Trips
```
GET  /api/bookings                       → [booking]   (filter: status,date,vehicle)
POST /api/bookings                       → booking     (availability check → 400 bila overlap)
GET  /api/bookings/{id}                   → booking
PATCH/api/bookings/{id}
POST /api/bookings/{id}/confirm | /cancel | /complete
GET  /api/bookings/calendar?month=YYYY-MM → [booking ringkas: code, customer_name, vehicle_id,
                                            vehicle_name, driver_id, driver_name, start/end_datetime,
                                            status, payment_status, hold_expires_at, source,
                                            requested_vehicle_type, pax]
GET  /api/bookings/calendar/export?month=YYYY-MM|start&end[&group=vehicle]&format=pdf|excel
GET  /api/departures/attention?month=YYYY-MM            # E27 lapisan risiko kalender
GET  /api/departures/attention?start=YYYY-MM-DD&end=YYYY-MM-DD
     → {period:{start,end,label},
        summary:{total,high,medium,by_type:{<risk_type>:n}},
        meta:[{type,label,severity}],
        items:[{booking_id,code,status,payment_status,customer_name,vehicle_id,vehicle_name,
                driver_name,start_datetime,end_datetime,source,severity,risk_types[],
                risks:[{type,label,severity,message,related:[{id,code}]}]}]}
     # 8 kelas risiko: vehicle_conflict | driver_conflict | maintenance_conflict | hold_expired |
     #                 hold_expiring | no_driver | pending_request | unpaid_soon
     # Sumber tunggal (server-side) — FE TIDAK menghitung ulang bentrok.
GET  /api/bookings/availability?vehicle_id&start&end → {available:bool, conflicts:[]}
GET  /api/trips ; GET /api/trips/{id} ; POST /api/trips/{id}/status
```
### GPS / Locations
```
POST /api/locations                      ← driver kirim {trip_id,lat,lng,speed,heading}
GET  /api/locations/live                  → [posisi terbaru per vehicle/driver]
GET  /api/trips/{id}/track                → [locations] (polyline history)
GET  /api/trips/{id}/eta?dest_lat&dest_lng→ {eta_minutes, distance_km} (OSRM)
POST /api/driver/checkin | /checkout
```
### CRM
```
# IMPLEMENTED (Phase 4):
GET/POST /api/leads ; PATCH /api/leads/{id} ; POST /api/leads/{id}/assign ; POST /api/leads/{id}/stage
POST /api/leads/{id}/activities ; POST /api/leads/{id}/convert ; GET /api/leads/pipeline ; GET /api/leads/reminders ; GET /api/leads/agents
GET/POST /api/broadcasts ; POST /api/broadcasts/{id}/send        (WA = SIMULASI)
# TARGET (Inbox — BELUM diimplementasi; lihat plan.md §0.5-C):
GET  /api/conversations ; GET /api/conversations/{id}/messages ; POST /api/conversations/{id}/messages
GET  /api/conversations/agents  → [{id,name,role}] agen yang boleh di-assign (peran section 'inbox' dari
                                  permissions_config.SECTION_ACCESS; PATCH assigned_to divalidasi ke daftar ini)
GET/POST /api/notification-tasks
```
### Finance (IMPLEMENTED — Phase 5)
```
GET/POST /api/payments (per booking) ; GET/POST /api/expenses
GET/POST /api/invoices ; GET /api/invoices/{id} ; PATCH /api/invoices/{id} (status) ; GET /api/invoices/{id}/export?format=pdf|excel
GET /api/finance/profit-loss?period=YYYY-MM ; GET /api/finance/ar ; GET /api/finance/summary
GET /api/reports/summary?period= ; GET /api/reports/export?format=excel
# Rekap Payroll di Laporan (E12):
GET /api/reports/payroll?period=                   # rekap payroll periode (by_status, total_*, per_driver+ytd, sdm_vs_revenue)
GET /api/reports/payroll/export?format=pdf|excel&period=   # export rekap payroll (reportlab/openpyxl)
# Laporan Driver Leaderboard + Revenue-per-Trip (E13):
GET /api/reports/drivers?period=                   # {period, fleet{trips,completed,completion_rate,km,revenue,revenue_per_trip,avg_km_per_trip,active_drivers}, drivers[{rank,driver_id,driver_name,trips,completed,completion_rate,km,revenue,revenue_per_trip,avg_km_per_trip}]}
GET /api/reports/drivers/export?format=pdf|excel&period=   # export laporan driver (reportlab/openpyxl)
GET /api/reports/hold-expired?days=30              # laporan "hold hangus": {summary{count,potential_value,dp_value,with_proof,recovered,holds_started,expiry_rate,avg_hold_hours}, by_vehicle[], by_service[], daily[], rows[], insights[]}
GET /api/reports/hold-expired/export?days=30       # CSV (UTF-8 BOM, pemisah ';') untuk tindak lanjut ops
# Catatan: /api/reports/summary juga memuat key 'payroll' (E12) & 'drivers_report' (E13).
# Finance Automation (E5):
GET /api/finance/pl-full?period=YYYY-MM            # P&L komprehensif (revenue - opex - maintenance) total + per_unit (G4)
GET /api/finance/reconciliation                    # rekonsiliasi invoice↔pembayaran + summary (G5)
POST /api/finance/reconciliation/sync              # selaraskan invoices.status (paid/partial/sent), idempotent
GET /api/finance/cashflow?months=6&horizon=3       # arus kas bulanan + proyeksi moving-average
GET /api/finance/ar/overdue                        # AR jatuh tempo (age_days) kandidat reminder
POST /api/finance/ar/{booking_id}/remind           # reminder WA (emit invoice.overdue→automation→WA mock)
POST /api/finance/ar/remind-all                    # reminder massal untuk semua AR overdue
GET /api/finance/export?format=pdf|excel&period=   # laporan keuangan (reportlab/openpyxl)
```
### Finance
```
# Lihat blok "Finance (IMPLEMENTED — Phase 5)" di atas (§CRM) untuk daftar lengkap & terkini.
```
### Dashboard, Reports, Maintenance, Public, Settings
```
GET /api/dashboard                       → metrics (objek; role-aware)              [IMPLEMENTED]
GET /api/reports/summary ; /api/reports/export?format=excel                          [IMPLEMENTED Phase 5]
GET/POST /api/maintenance-records ; GET /api/maintenance/due                          [TARGET — Phase 6, belum]
GET /api/public/destinations ; /api/public/destinations/{slug}                        [IMPLEMENTED]
    → detail fields [P10/FASE 3]: intro, highlights[], itinerary[]({day,title,detail}),
      route_points[]({name,lat,lng,note}), faqs[]({q,a}), best_time, lat, lng, tour_scenes[]
GET /api/public/fleet ; /api/public/fleet/{id}                                        [IMPLEMENTED]
    → fields publik: id,code,name,type,capacity,features[],photos[],
      gallery[]({url,caption}), tour_scenes[]({id,label,panorama,thumbnail,links[]}),
      specs[]({key,label,value}), highlights[], year, color, price_from, status   [P10/FASE 2]
GET /api/public/articles ; /api/public/articles/{slug}                                [IMPLEMENTED]
    → list = published saja; fields [P10/FASE 4]: category, featured, read_minutes,
      author, excerpt, cover_image, tags[], published_at
GET /api/public/testimonials ; /api/public/company                                    [IMPLEMENTED]
GET /api/public/theme                    → {preset, mode}          [no auth]          [IMPLEMENTED P10/FASE 1]
GET /api/public/stats                    → {stats:[{key,label,value,suffix,decimals}]} [IMPLEMENTED P10/FASE 1]
POST/api/public/quotation                ← form lead (buat leads) + attribution+consent (E-ADS) [no auth] [IMPLEMENTED]
POST/api/public/lead-ads/{provider}      ← webhook Lead Ads meta|google|tiktok (mock) → lead ber-atribusi [shared secret: header X-Lead-Ads-Token / Bearer = env LEAD_ADS_WEBHOOK_SECRET; tanpa secret → 401] [IMPLEMENTED E-ADS]
POST/api/public/trip-estimate            → {breakdown, total}      [no auth]          [IMPLEMENTED]
GET/PUT /api/settings/{key}              (owner)                                       [TARGET — belum]
```

### Pricing Engine (IMPLEMENTED — Phase 9 / B1)
```
GET /api/settings ; PATCH /api/settings   (key `pricing_rules` ditambah; owner)        [IMPLEMENTED]
GET  /api/pricing/rules                   → aturan harga aktif (DB+default)  (auth)     [IMPLEMENTED]
POST /api/pricing/quote {vehicle_id|vehicle_type,days,distance_km,start_date}
     → {breakdown[],subtotal,surcharge_percent,total,dp_percent,dp_amount,days}  (auth) [IMPLEMENTED]
POST /api/public/trip-estimate            → rincian dari Pricing Engine (no auth)       [IMPLEMENTED]
# Booking auto-base: POST /api/bookings dgn base_price≤0 → harga dihitung dari pricing_rules.
```

### Quotation Lifecycle (IMPLEMENTED — Phase 9 / B2, section RBAC 'crm')
```
GET  /api/quotations[?status=&lead_id=&q=]   → daftar penawaran                         [IMPLEMENTED]
POST /api/quotations {lead_id?|customer*, vehicle_type,days,distance_km, items?, valid_days}
     → buat penawaran (items auto dari Pricing Engine bila kosong); status 'draft'       [IMPLEMENTED]
GET   /api/quotations/{id}                    → detail                                   [IMPLEMENTED]
PATCH /api/quotations/{id}                    → ubah (draft/sent)                        [IMPLEMENTED]
POST  /api/quotations/{id}/send               → status 'sent'                            [IMPLEMENTED]
POST  /api/quotations/{id}/accept             → status 'accepted'                        [IMPLEMENTED]
POST  /api/quotations/{id}/reject             → status 'rejected'                        [IMPLEMENTED]
POST  /api/quotations/{id}/convert {vehicle_id,driver_id?,start,end}
      → buat booking (base_price=total) + customer dedupe; lead→won; INV-19 anti-double  [IMPLEMENTED]
GET   /api/quotations/{id}/pdf                → unduh penawaran PDF (reportlab)          [IMPLEMENTED]
```

### Light CMS (IMPLEMENTED — Phase 9 / B3, section RBAC 'cms')
```
# Generik utk resource ∈ {destinations, packages, articles, testimonials, promos}
GET    /api/content/{resource}                → daftar semua item (admin)               [IMPLEMENTED]
POST   /api/content/{resource}                → buat (whitelist field, ko-ersi tipe)    [IMPLEMENTED]
PUT    /api/content/{resource}/{id}           → ubah                                     [IMPLEMENTED]
DELETE /api/content/{resource}/{id}           → hapus                                    [IMPLEMENTED]
# Read publik (active only utk packages/promos):
GET    /api/public/packages ; GET /api/public/promos                                     [IMPLEMENTED]
```

### Identity & Dedupe + Contact 360 (IMPLEMENTED — Phase 9 / B4)
```
# Normalisasi +62 (services.identity.normalize_phone) dipakai lintas modul.
POST /api/customers            → DEDUPE: 409 bila nomor/email sudah terdaftar; set phone_normalized [IMPLEMENTED]
GET  /api/customers/{id}       → Contact 360: profil + bookings + leads + quotations + conversations
                                  + timeline terpadu + stats (by id ATAU phone_normalized)            [IMPLEMENTED]
POST /api/leads                → auto-link ke customer existing (linked_customer_id) bila nomor cocok  [IMPLEMENTED]
POST /api/leads/{id}/convert   → ensure_customer (dedupe-or-create), set converted+linked_customer_id  [IMPLEMENTED]
POST /api/quotations/{id}/convert → konversi pakai ensure_customer (dedupe)                            [IMPLEMENTED]
```

### Event Bus · Automation Engine · WhatsApp Adapter (IMPLEMENTED — E1, section RBAC 'automation')
```
# Otomasi (owner/ops_admin). Event domain → rules (kondisi→aksi) idempotent + audit.
GET    /api/automation/event-types          → katalog event + jenis aksi (utk rule-builder)        [IMPLEMENTED]
GET    /api/automation/stats                 → KPI (rules_active, runs_today, wa_sent, wa_cost, ...)  [IMPLEMENTED]
GET    /api/automation/rules                  → list aturan (filter event_type/enabled)              [IMPLEMENTED]
POST   /api/automation/rules                  → buat aturan {name,event_type,conditions[],actions[]} [IMPLEMENTED]
GET    /api/automation/rules/{id}             → detail aturan                                         [IMPLEMENTED]
PATCH  /api/automation/rules/{id}             → ubah/enable-disable aturan                            [IMPLEMENTED]
DELETE /api/automation/rules/{id}             → hapus aturan                                          [IMPLEMENTED]
POST   /api/automation/rules/reset-defaults   → pasang ulang 8 aturan sistem (owner)                  [IMPLEMENTED]
GET    /api/automation/runs                   → log eksekusi (filter rule_id/status/event_type)       [IMPLEMENTED]
GET    /api/automation/events                 → event stream (filter type)                            [IMPLEMENTED]

# WhatsApp Adapter (provider-agnostic; mock aktif, meta_cloud stub E6). Webhook PUBLIK.
GET    /api/wa/config                          → konfigurasi WA (owner; rahasia di-mask)              [IMPLEMENTED]
PATCH  /api/wa/config                          → ubah provider/biaya/sesi/auto-reply/meta (owner)     [IMPLEMENTED]
GET    /api/wa/templates                        → daftar template                                     [IMPLEMENTED]
PUT    /api/wa/templates/{key}                  → upsert template (owner)                              [IMPLEMENTED]
DELETE /api/wa/templates/{key}                  → hapus template (owner)                               [IMPLEMENTED]
POST   /api/wa/simulate-inbound                 → simulasi pesan WA masuk (mock, owner/ops)            [IMPLEMENTED]
POST   /api/wa/test-send                         → kirim pesan tes via provider aktif (owner; E6 prep)  [IMPLEMENTED]
GET    /api/wa/webhook                           → verifikasi Meta (hub.challenge) — PUBLIK            [IMPLEMENTED]
POST   /api/wa/webhook                           → ingest pesan inbound (signature verify) — PUBLIK    [IMPLEMENTED]

# Inbox WA real-ready (extend section 'crm'):
POST   /api/conversations/{id}/messages         → kanal whatsapp → kirim via provider (cost/status); {template_key?} [IMPLEMENTED]
POST   /api/conversations/{id}/wa-optout|wa-optin → opt-out / opt-in WhatsApp                          [IMPLEMENTED]

### Dispatch & Komunikasi Operasi (IMPLEMENTED — E3, section RBAC 'dispatch')
# Ops Cockpit "Hari Ini" + assign+geocode + status driver→customer (WA via Event Bus) + POD lokal.
GET    /api/dispatch/today?date=YYYY-MM-DD       → {date, summary{...}, departures[]}                  [IMPLEMENTED]
POST   /api/dispatch/{booking_id}/assign         → {driver_id,vehicle_id} → trip standby + geocode tujuan + trip.assigned [IMPLEMENTED]
POST   /api/dispatch/{booking_id}/confirm-departure → booking.departure_confirmed (WA)                 [IMPLEMENTED]
POST   /api/dispatch/trips/{trip_id}/enroute     → trip to_pickup + trip.enroute (WA)                  [IMPLEMENTED]
POST   /api/dispatch/trips/{trip_id}/arrived     → trip arrived + trip.arrived (WA)                    [IMPLEMENTED]
POST   /api/dispatch/trips/{trip_id}/pod         → multipart(photo,recipient_name,note) → trip.pod (lokal /api/uploads) [IMPLEMENTED]

### BI & Management Cockpit (IMPLEMENTED — E4, section RBAC 'analytics')
# Read-only agregasi (services/analytics.py). Rentang via ?days=N atau ?start&end. Respons OBJEK/ARRAY telanjang.
GET    /api/analytics/summary    ?days|start&end → {range, metrics{revenue/profit/... :{value,prev,delta_pct}, outstanding_ar}} [IMPLEMENTED]
GET    /api/analytics/funnel                      → {range, stages[Lead/Kontak/Penawaran/Menang], overall_conversion} [IMPLEMENTED]
GET    /api/analytics/channels                    → {channels[{leads,won,revenue,spend,cpl,cac,roas}], totals} (ad-spend manual) [IMPLEMENTED]
GET    /api/analytics/fleet                       → {vehicles[{trips,revenue,expenses,profit,roi_pct}], active/idle} [IMPLEMENTED]
GET    /api/analytics/drivers                     → {drivers[{trips,completed,completion_rate,revenue,distance_km}]} [IMPLEMENTED]
GET    /api/analytics/ar-aging                    → {total_outstanding, buckets[belum/0-30/31-60/61-90/90+]} (Σ==outstanding) [IMPLEMENTED]
GET    /api/analytics/retention                   → {repeat_rate, returning/new/one_time, by_rfm[], by_lifecycle[]} [IMPLEMENTED]
GET    /api/analytics/forecast   ?metric=revenue  → {method:moving_average, history[], forecast[]}      [IMPLEMENTED]
GET    /api/analytics/ad-spend                     → {items[{channel,amount}], spend_map} (settings.marketing_spend) [IMPLEMENTED]
PUT    /api/analytics/ad-spend                     → {items[],note} upsert ad-spend per channel          [IMPLEMENTED]
GET    /api/analytics/export     ?format=pdf|excel → unduh cockpit (reportlab/openpyxl)                  [IMPLEMENTED]
```

---

## 3. CONTOH KONTRAK RESPONS
```jsonc
// GET /api/bookings  → ARRAY langsung
[{ "id":"bk_a1", "code":"BK-0001", "customer_name":"PT X", "vehicle_name":"Hiace Premio 01",
   "start_datetime":"2026-07-01T07:00:00Z", "total_amount":3500000, "paid_amount":1000000,
   "payment_status":"dp", "status":"confirmed" }]

// POST /api/auth/login → objek
{ "token":"sess_xxx", "user":{"id":"usr_1","name":"Owner","role":"owner"} }
```

> Tambah endpoint ⇒ update dokumen ini + `health_check.CRITICAL_ENDPOINTS` (bila kritis) + binding `verify_api_contract` (bila FE membaca field baru).

---

## 4. ENDPOINT MARKETING & ADS (FASE F3–F7)

Semua endpoint di bawah **tidak pernah 5xx saat kredensial kosong**; jawabannya
`{"status":"not_configured","reason":"<alasan Bahasa Indonesia>"}` (INV-5XX-01), dan semua
penulisan ke platform melewati `services/ads_safety.py` (INV-ADS-01).

| Method | Path | RBAC | Fungsi |
|--------|------|------|--------|
| GET | `/api/ads/overview` | section `ads` (owner/ops_admin/marketing_admin) | Ringkasan dashboard: performa per entitas (biaya platform ⨯ booking ERP), seri harian, kesiapan, riwayat tarikan, biaya manual |
| GET | `/api/ads/entities` | section `ads` | Daftar kampanye/adset/iklan hasil sinkron |
| GET | `/api/ads/accounts` | section `ads` | Metadata akun iklan (currency/timezone) + kesiapan |
| POST | `/api/ads/sync` | owner/marketing_admin | Tarik metrik Meta Insights + Google GAQL (idempoten per hari) |
| PUT | `/api/ads/manual-spend` | owner/marketing_admin | Biaya iklan manual per channel (sumber cadangan) |
| GET | `/api/ads/platform-leads` | section `ads` | Lead mentah dari platform + status pengambilan isi form |
| POST | `/api/ads/platform-leads/simulate` | owner/marketing_admin | Simulasi webhook Lead Ads bertanda tangan (uji tanpa kredensial) |
| POST | `/api/ads/platform-leads/backfill` | owner/marketing_admin | Ambil ulang lead per `form_id` (jaring pengaman webhook) |
| GET | `/api/public/webhooks/meta/leads` | **PUBLIK** (allowlist) | Verifikasi langganan webhook (`hub.challenge`) |
| POST | `/api/public/webhooks/meta/leads` | **PUBLIK** (allowlist) | Callback Lead Ads — wajib lolos HMAC `X-Hub-Signature-256`, dedup `leadgen_id` |
| GET | `/api/ads/audiences` | section `ads` | Daftar segmen CRM + riwayat sinkron audiens |
| POST | `/api/ads/audiences/preview` | section `ads` | Hitung anggota: layak kirim vs tersaring consent |
| POST | `/api/ads/audiences/sync` | owner/marketing_admin | Segmen → Custom Audience (Meta) / Customer Match (Google); mode `validate`/`publish` |
| POST | `/api/ads/audiences/lookalike` | owner/marketing_admin | Lookalike Audience dari audiens sumber (min. 100 kontak) |
| POST | `/api/ads/campaigns/validate` | owner/marketing_admin | Langkah 1: platform memvalidasi payload (`validate_only`) — tanpa objek & tanpa biaya |
| POST | `/api/ads/campaigns/publish` | owner/marketing_admin | Langkah 2: buat objek NYATA status **PAUSED**; wajib `confirm_name` = nama kampanye |
| POST | `/api/ads/campaigns/status` | owner/marketing_admin | Jeda / aktifkan; `ACTIVE` wajib `confirm_name` |
| POST | `/api/ads/campaigns/budget` | owner/marketing_admin | Ubah budget harian; wajib `confirm_name` + di bawah plafon ERP |
| POST | `/api/tracking/dispatch` | owner/marketing_admin | Jalankan pekerja outbox konversi sekarang (normalnya otomatis tiap 2 menit) |
| GET | `/api/tracking/health?status=&provider=` | section `tracking` | Ringkasan + daftar percobaan konversi (bisa difilter) + status pekerja |

### Landing Page Builder + Media Library (IMPLEMENTED — Fase F8, section RBAC 'landing' = owner + marketing_admin)
```
# ---- Editor (butuh login; ops_admin & driver -> 403) ----
GET    /api/landing/templates                     → 8 template + block_types + theme_presets
                                                    + conversion_blocks + ab_override_fields      [IMPLEMENTED]
GET    /api/landing/pages?segment=&status=&q=      → daftar + stats{views,cta_clicks,leads}
                                                    + ab_enabled (tanpa blocks, ringan)           [IMPLEMENTED]
POST   /api/landing/pages {template,title?,slug?}  → buat dari template (slug dibuat unik otomatis)[IMPLEMENTED]
GET    /api/landing/pages/{id}                     → detail + media terpakai + publish_errors
                                                    + ab + public_url                             [IMPLEMENTED]
PATCH  /api/landing/pages/{id}                     → title/slug/segment/theme/seo/tracking/
                                                    blocks/ab → {page,warnings,publish_errors}    [IMPLEMENTED]
POST   /api/landing/pages/{id}/publish {unpublish?} → terbit / tarik. 400 + alasan bila belum
                                                    layak (INV-LP-01)                             [IMPLEMENTED]
POST   /api/landing/pages/{id}/duplicate {title?}   → DRAF baru, slug unik, statistik TIDAK dibawa [IMPLEMENTED]
GET    /api/landing/pages/{id}/ab?since=            → laporan A/B per varian + winner +
                                                    winner_reason + uplift_percent + enough_data  [IMPLEMENTED]
GET    /api/landing/pages/{id}/leads                → lead yang masuk dari halaman ini            [IMPLEMENTED]
DELETE /api/landing/pages/{id}                      → hapus halaman + statistiknya                [IMPLEMENTED]

# ---- Media Library (INV-MEDIA-01/02) ----
GET    /api/landing/media?q=&kind=image|video       → aset + counts + storage{backend,ready,
                                                    reason,max_image_mb,max_video_mb,used_mb}     [IMPLEMENTED]
POST   /api/landing/media  (multipart: file, alt?)  → unggah. 400 berALASAN bila MIME/ukuran
                                                    salah atau penyimpanan belum siap            [IMPLEMENTED]
PATCH  /api/landing/media/{id} {alt}                → ubah teks alternatif (SEO/aksesibilitas)    [IMPLEMENTED]
DELETE /api/landing/media/{id}                      → soft-delete + used_by_pages (peringatan)    [IMPLEMENTED]

# ---- Publik (TANPA auth — halaman iklan tidak login) ----
GET    /api/public/landing/{slug}?vid=&variant=      → hanya status=published (draf -> 404);
                                                    blok hidden tidak dikirim; varian A/B dipilih
                                                    DETERMINISTIK dari vid; `variant` memaksa
                                                    versi tertentu untuk pratinjau                [IMPLEMENTED]
POST   /api/public/landing/{slug}/lead              → lead CRM ber-atribusi + emit lead.created
                                                    (memicu outbox konversi). Idempoten per
                                                    (halaman+telepon+hari) via unique index.
                                                    400 tanpa consent / nomor tak valid;
                                                    honeypot `hp` -> 200 tanpa tulis DB;
                                                    rate limit 30/menit/IP (CGNAT-aware)          [IMPLEMENTED]
POST   /api/public/landing/{slug}/track             → {type:view|cta_click, variant_id} ->
                                                    agregat harian; type lain -> 400              [IMPLEMENTED]
GET    /api/public/media/{id}?thumb=1               → sajikan berkas (read-only, cache 1 hari);
                                                    aset soft-deleted -> 404                      [IMPLEMENTED]
```

---

## 5. ENDPOINT PEMESANAN ONLINE V1 (2026-08-12)

**Aturan yang berlaku untuk SELURUH permukaan ini** (ditegakkan guardrail, bukan konvensi):
harga **selalu** dihitung server — tak satu pun skema permintaan punya field harga
(**INV-BOOK-02**); nominal = integer rupiah; input rusak → **4xx berALASAN** (Bahasa
Indonesia), **tidak pernah 5xx** (INV-5XX-01); teks berbatas panjang (INV-STR-01); endpoint
publik ber-rate-limit per IP dengan ambang yang memperhitungkan CGNAT operator seluler
Indonesia (pengunjung berbagi IP — ambang terlalu ketat menolak pelanggan SAH).

### 5.1 Publik (tanpa login)

| Method | Path | Fungsi |
|--------|------|--------|
| GET | `/api/public/booking/config` | Layanan aktif, tipe unit + harga mulai, rute antar-jemput, `dp_percent`, `mode`, `hold_hours`, kebijakan & ketentuan |
| POST | `/api/public/booking/search` | Cari unit **yang benar-benar bebas** pada rentang waktu → `options[]{vehicle, quote}` + `unavailable[]{…, reason}`. Bentrok = booking aktif atau jendela perawatan |
| POST | `/api/public/booking/quote` | Rincian harga satu unit (langkah tinjau) + validasi `promo_code` |
| POST | `/api/public/booking/promos` | **Daftar promo aktif + kelayakannya** untuk konteks pesanan (`service`, `vehicle_id`, tanggal, `route_id`). Subtotal DIHITUNG ULANG server — klien tidak boleh mengirim angka harga. Respons: `promos[]{code,title,terms[],eligible,discount,reason}` + `eligible_count` |
| POST | `/api/public/booking/submit` | **Buat pesanan** → `{code, token, status, total_amount, dp_amount, hold_expires_at, message}`. `idempotency_key` → klik ganda = 1 pesanan |
| GET | `/api/public/booking/{code}?token=` | Status pesanan + rincian harga + instruksi DP + `countdown_seconds` + riwayat bukti |
| POST | `/api/public/booking/lookup` | Cari pesanan dengan **kode + nomor WhatsApp** (tanpa token) |
| POST | `/api/public/booking/{code}/proof` | **multipart** — unggah bukti transfer (`image`, `token`, `amount`, `sender_name`, `bank`) → masuk Media Library + antrean verifikasi |
| POST | `/api/public/booking/{code}/cancel` | Batalkan pesanan yang belum dikonfirmasi (butuh `token`) |
| POST | `/api/public/booking` | (lama, tetap) permintaan penawaran tanpa unit → booking `pending` + lead CRM |

### 5.2 ERP — verifikasi DP & persetujuan

| Method | Path | RBAC | Fungsi |
|--------|------|------|--------|
| GET | `/api/bookings/payment-proofs?status=` | section `finance` (owner/ops_admin) | Antrean bukti transfer + ringkasan booking terkait |
| POST | `/api/bookings/{id}/proofs/{proof_id}/verify` | section `finance` | Sahkan bukti → `payments` lewat jalur resmi (idempoten `proof:{id}`) → DP cukup ⇒ `hold` **otomatis** `confirmed`. Nominal > sisa tagihan → 400 |
| POST | `/api/bookings/{id}/proofs/{proof_id}/reject` | section `finance` | Tolak + alasan (tampil di halaman status tamu, tamu boleh unggah ulang) |
| POST | `/api/bookings/{id}/approve-hold` | owner/ops_admin | Mode `ops_approval`: setujui permintaan web → `pending` → `hold` + DP diminta (harga dihitung ulang, di dalam mutex + cek bentrok) |

### 5.3 ERP — rute antar-jemput (master data tarif flat)

| Method | Path | RBAC | Fungsi |
|--------|------|------|--------|
| GET | `/api/transfer-routes` | login | Daftar rute (publik hanya yang `active`) |
| POST | `/api/transfer-routes` | owner/ops_admin | Tambah rute + `rates{vehicle_type: rupiah}` |
| PATCH | `/api/transfer-routes/{id}` | owner/ops_admin | Ubah rute/tarif/status aktif |
| DELETE | `/api/transfer-routes/{id}` | owner/ops_admin | Hapus rute (ditolak bila masih dipakai booking aktif) |

### 5.4 Contoh kontrak respons `POST /api/public/booking/search`

```json
{
  "count": 2, "checked": 3,
  "options": [{
    "vehicle": {"id":"veh_…","code":"V-02","name":"Hiace Premio 02","type":"hiace_premio",
                "type_label":"Hiace Premio","capacity":14,"photos":["…"],
                "day_rate":1650000,"price_from":1650000,"rate_basis":"unit"},
    "quote": {"breakdown":[{"label":"Sewa unit (2 hari)","amount":3300000},
                            {"label":"Jasa driver (2 hari)","amount":500000},
                            {"label":"Tol & parkir (estimasi)","amount":400000}],
              "subtotal":4200000,"surcharge_percent":0,"discount":0,
              "total":4200000,"dp_percent":30,"dp_amount":1260000,"days":2},
    "available": true
  }],
  "unavailable": [{"code":"V-01","name":"Hiace Premio 01","reason":"Sudah dipesan pada tanggal itu"}]
}
```

---

## 6. ENDPOINT CMS-CW2 (CMS-05…CMS-09 + defect A1–A3) — 2026-08-17

### Admin — siklus terbit, dua bahasa, analitik (section RBAC `cms`)
```
GET    /api/content/{resource}?status=draft|scheduled|published|all&q=&limit=&offset=
                                              → daftar + `status` & `effective_status` per item
                                                (X-Total-Count/X-Limit/X-Offset)          [IMPLEMENTED]
POST   /api/content/{resource}                → body menerima `status`, `publish_at`,
                                                `translations{en:{…}}`                     [IMPLEMENTED]
PUT    /api/content/{resource}/{id}           → idem (status 'scheduled' TANPA publish_at → 400) [IMPLEMENTED]
POST   /api/content/{resource}/{id}/duplicate → salinan SELALU mulai sebagai draft        [IMPLEMENTED]
POST   /api/content/{resource}/{id}/preview-token
                                              → {token, url, path, expires_at, status}
                                                token 24 jam, hanya membuka 1 dokumen      [IMPLEMENTED]
POST   /api/content/{resource}/translate      → SARAN terjemahan (tidak menyimpan).
                                                AI OFF (keputusan pemilik) → 503 berpesan
                                                "isi manual tetap bisa"                    [IMPLEMENTED]
GET    /api/content/meta/i18n                 → {langs[], default, translatable{}, ai_available} [IMPLEMENTED]
GET    /api/content/meta/promo-options        → {vehicle_types[], services[]} (SSOT: pricing +
                                                booking_flow — FE tidak hardcode enum)     [IMPLEMENTED]
GET    /api/content/analytics/top?limit=      → {overview{tracked,views,leads,bookings,revenue},
                                                rows[{kind,kind_label,slug,title,path,views,
                                                leads,lead_rate,bookings,revenue,last_view_at}],
                                                kinds[]}                                   [IMPLEMENTED]
```

### Admin — funnel ulasan (CMS-07, section RBAC `cms`)
```
GET  /api/reviews/summary            → {count, average, total_published, pending, requests,
                                        submitted, waiting, response_rate, channel}        [IMPLEMENTED]
GET  /api/reviews/requests?status=&limit=&offset=  → daftar permintaan (X-Total-Count)      [IMPLEMENTED]
GET  /api/reviews/eligible-bookings?limit=        → pesanan `completed` yang belum diminta  [IMPLEMENTED]
POST /api/reviews/requests           → {booking_id} → buat/kirim ulang tautan (WA MOCK)     [IMPLEMENTED]
GET  /api/reviews/pending?limit=     → testimoni `approved=false` (antrean moderasi)        [IMPLEMENTED]
POST /api/reviews/{testimonial_id}/moderate → {action: approve|reject, note?}               [IMPLEMENTED]
```

### Publik (tanpa auth)
```
GET  /api/public/packages?lang=id|en&limit=            → hanya yang TAYANG                  [IMPLEMENTED]
GET  /api/public/packages/{slug}?lang=&preview=<token> → 404 bila draft tanpa token;
                                                          `preview:true` + `status` bila token sah [IMPLEMENTED]
GET  /api/public/destinations[/{slug}]?lang=&preview=  → idem                                [IMPLEMENTED]
GET  /api/public/articles[/{slug}]?lang=&preview=      → idem (body HTML sudah tersanitasi)  [IMPLEMENTED]
GET  /api/public/promos?lang=                          → promo aktif + `terms[]` (syarat
                                                         dirangkai dari DATA) + `quota_left`,
                                                         `sold_out`; `used_count`/`id` TIDAK dibocorkan [IMPLEMENTED]
GET  /api/public/testimonials ; GET /api/public/testimonials/summary → agregat rating         [IMPLEMENTED]
POST /api/public/content-view        → {kind, slug, title, path} hitung tampilan
                                       (dedupe 1 IP / 30 menit; IP tidak disimpan)          [IMPLEMENTED]
GET  /api/public/reviews/{token}     → konteks pesanan untuk halaman ulasan                  [IMPLEMENTED]
POST /api/public/reviews/{token}     → {rating 1–5, quote ≥10 char, name?, role?, consent}
                                       → testimoni `approved=false`; token sekali pakai      [IMPLEMENTED]
GET  /api/sitemap.xml                → memuat /packages & /promo + `xhtml:link` hreflang
                                       (id / en / x-default) untuk konten berterjemahan      [IMPLEMENTED]
```

### Catatan kontrak
- `?lang=` dikirim OTOMATIS oleh `services/apiClient` (interceptor) untuk SEMUA GET `/public/*`
  saat pengunjung memilih English → tidak ada halaman publik yang lupa dilokalkan.
- Bahasa tak dikenal (mis. `?lang=xx`) **jatuh ke Indonesia tanpa error**.
- Terjemahan kosong = fallback Indonesia (bukan string kosong).


---

## 7. ENDPOINT CMS-CW3 (CMS-10…CMS-13) — 2026-08-18

### Admin — riwayat versi & pemulihan (section RBAC `cms`)
```
GET    /api/content/{resource}/{id}/versions                  → {rows[], max_versions, total}
                                                                (metadata + changed_fields, TANPA snapshot penuh)
GET    /api/content/{resource}/{id}/versions/{version_id}      → {version{...snapshot}, changed_vs_current[]}
POST   /api/content/{resource}/{id}/versions/{version_id}/restore
                                                              → {ok, restored_from, fields[], item}
                                                                status terbit TIDAK ikut dipulihkan
```

### Admin — Tempat Sampah (retensi 30 hari)
```
DELETE /api/content/{resource}/{id}      → {ok, trashed:true, trash_id, expires_at, retention_days}
GET    /api/content/trash?resource=&limit= → {rows[], stats{total, expired, retention_days}}
POST   /api/content/trash/{id}/restore[?rename=true]
                                          → 200 {ok, item, notes[]} · 409 bentrok slug / sudah dipulihkan
DELETE /api/content/trash/{id}            → buang permanen (beserta riwayat versinya)
```

### Admin — pengalihan URL (301)
```
GET    /api/content/redirects?resource=&limit= → {rows[], stats{total, hits}, prefixes{}}
POST   /api/content/redirects                  → {from_path, to_path} · 400 lingkaran/self/beranda
DELETE /api/content/redirects/{id}             → {ok}
```
Pengalihan `kind:"auto"` DIBUAT SENDIRI oleh `PUT /api/content/{resource}/{id}` saat slug berubah
(respons memuat `redirect_created{from_path,to_path}`).

### Admin — aksi massal
```
POST   /api/content/{resource}/bulk  → {action: publish|unpublish|delete, ids[≤200]}
                                       → 200 {ok, action, done, items[], failed[{id,reason}]}
                                       400 aksi tak dikenal / tanpa item / melebihi batas
```
`publish`/`unpublish` = status terbit (destinations/packages/articles), `approved` (testimonials),
atau `active` (promos). `delete` = pindah ke Tempat Sampah.

### Publik (tanpa auth)
```
GET /api/public/redirect?path=/blog/slug-lama → 200 {from_path, to_path, status:301, resource, kind}
                                                404 bila tidak ada pengalihan
```

### Catatan kontrak
- Path dinormalkan: query & fragment dibuang, garis miring akhir dibuang, huruf besar/kecil slug
  DIPERTAHANKAN (slug case-sensitive di MongoDB).
- Rantai pengalihan diratakan saat pencatatan; `resolve` tetap membawa pengaman `MAX_HOPS` + set
  kunjungan yang sudah dilihat → mustahil berputar.
- SPA tidak bisa mengirim 301 sungguhan: `status: 301` adalah NIAT semantik dan pengalihan
  dijalankan halaman detail publik lewat `useSlugRedirect` (`navigate(..., {replace:true})`).

---

## 8. SHARE-LINK JADWAL KEBERANGKATAN (2026-10-28)
Kelola dari Kalender Keberangkatan (tombol **Bagikan**). Siklus hidup token bersama tracking trip:
`services/share_links.py`; aturan cakupan & allowlist field: `services/schedule_share.py`.

### Admin (section RBAC `calendar` = owner/ops_admin)
```
GET    /api/schedule-shares?active=&limit=&skip=   → [share + {expired, is_active, period_label, departure_count}]
POST   /api/schedule-shares                         ← {label?, scope: upcoming|month|range|all,
                                                        days? (upcoming; 0 = tanpa batas akhir),
                                                        month? (YYYY-MM), start?/end? (YYYY-MM-DD, ≤366 hari),
                                                        vehicle_ids?[], statuses?[],
                                                        visibility?{customer,driver,driver_phone,payment,notes},
                                                        hours? (masa berlaku; 0 = tanpa batas waktu, maks 8760)}
                                                    → share (400: cakupan/armada tak valid · 422: skema)
POST   /api/schedule-shares/{id}/revoke             → share (revoked=true)
DELETE /api/schedule-shares/{id}                    → {deleted:true, id}
```
### Publik (tanpa auth, rate-limit 120/menit/IP, `Cache-Control: no-store`, `X-Robots-Tag: noindex`)
```
GET    /api/public/schedule/{token}  → {label, scope, period_label, period{start,end}, statuses,
                                        visibility, expires_at, generated_at, total, truncated,
                                        items:[{ref(kode booking), start_datetime, end_datetime, origin,
                                        destination, status, pax, vehicle_name, plate_number, capacity,
                                        vehicle_type_label, customer_name?, driver_name?, driver_phone?,
                                        payment_status?, notes?}]}
                                     404 token tak dikenal · 403 dinonaktifkan · 410 kedaluwarsa
```
Field bertanda `?` hanya muncul bila diizinkan `visibility`. Nominal uang, kontak pelanggan, dan ID
internal TIDAK PERNAH dikirim. Halaman FE: `/schedule/:token` (`features/public/PublicSchedule.jsx`).

## 9. PERBAIKAN AUDIT FLOW PEMBELIAN · HARGA · ARMADA · KEUANGAN (2026-10-28)
```
# Input angka: SEMUA model request (schemas.APIModel) menolak Infinity/NaN & |angka| > 10 triliun
#   → 422 (dulu 500 OverflowError). PATCH /settings pricing_* menolak non-finite → 400.
POST /api/bookings/{id}/reschedule   + body `reprice` (bool, default true): harga dihitung ULANG utk
                                     tanggal/armada baru (add-on & promo dipertahankan; promo gugur →
                                     kuota dikembalikan); false = harga lama. Total baru < terbayar → 400.
POST /api/bookings/{id}/confirm      hanya dari pending|hold (confirmed → 200 idempotent; lainnya 400);
                                     wajib armada + total > 0 (permintaan web → pakai /approve) — R2-02
POST /api/bookings/{id}/cancel       CAS: cancel paralel → refund/denda diposting SEKALI; invoice
                                     terbuka (draft|sent|partial) booking → void; invoice denda berstatus
                                     jujur (paid hanya bila terbayar − refund ≥ denda)
GET  /api/invoices                   + `next_status[]` per invoice = transisi manual sah
PATCH /api/invoices/{id}             status manual: draft→sent|void · sent→draft|void · partial→void ·
                                     void→draft (booking tidak batal). paid/partial TIDAK manual (ikut
                                     pembayaran); invoice lunas terkunci. amount ≤ subtotal − paid_before.
POST /api/invoices                   amount (override) ≤ sisa tagihan; DP pakai booking.dp_percent (0 sah)
GET  /api/reports/summary?period=YYYY-MM  KPI pemasukan/pengeluaran/laba, kategori biaya, status booking
                                     & utilisasi DIFILTER periode; tren 6 bulan berakhir di periode itu.
GET  /api/finance/reconciliation     pembayaran dialokasikan per invoice ([paid_before, +amount]); void
                                     dilewati. POST …/sync tidak lagi menghidupkan invoice void.
POST /api/dispatch/{id}/assign       tolak armada inactive/sold & jadwal perawatan; simpan origin_lat/lng
POST /api/dispatch/trips/{id}/enroute · /driver/checkin · …/pod · /trips/{id}/status
                                     trip/booking selesai/batal → 400 (trip completed tak bisa mundur)
PATCH /api/vehicles/{id}             odometer turun → 400 (koreksi hanya owner)
POST /api/maintenance/{id}/complete  odometer servis < odometer armada → 400
POST /api/payroll/payouts/{id}/approve|pay · /payroll/withdrawals/{id}/reject   CAS → 409/400 bila
                                     sudah diproses; POST /driver/fees/withdraw serial per sopir
```

## 10. AUDIT RONDE 2 — ALUR SOPIR · FEE → KEUANGAN · ATURAN BOOKING (2026-10-28)
```
# Router baru routers/booking_lifecycle.py (path API tetap):
POST /api/bookings/{id}/approve          pending → confirmed. base_price kosong = harga dihitung ulang dari
                                         tarif unit terpilih (add-on & promo tetap); isi = harga nego (promo gugur)
POST /api/bookings/{id}/reject           body {reason?}; pending|hold → cancelled; alasan tampil ke pelanggan;
                                         kuota promo kembali; 400 bila sudah ada pembayaran / bukti DP pending
POST /api/bookings/{id}/complete         hanya confirmed|ongoing & jadwal mulai sudah lewat (trip standby
                                         ditutup sbg override ops)
GET  /api/bookings/{id}/reprice-preview?start&end&vehicle_id  → {available,old_total,new_total,difference,
                                         breakdown,promo_dropped,paid_amount} (tanpa menyimpan)
GET  /api/bookings                       + has_invoice per item
POST /api/bookings/{id}/cancel           + aturan: (terbayar − refund) ≤ denda; 400 bila bukti DP pending;
                                         400 bila booking ongoing / trip to_pickup|on_trip (selesaikan dulu) — R2-07
# Audit putaran 2 (2026-12-16): SEMUA jalur batal (admin, tolak, batal pelanggan, hold hangus) memanggil
# services.booking_cancel.apply_cancel_effects → invoice terbuka non-denda void, sub-charter `requested`
# batal (confirmed/settled → tugas tinjau ops), tautan lacak trip dicabut. Pemindai lewat tempo tidak
# mengingatkan invoice booking batal (kecuali denda).
POST /api/bookings/{id}/approve · /approve-hold   total baru < terbayar → 400; armada sold/inactive → 400 (R2-03/06)
POST /api/bookings (+rombongan) · reschedule (unit baru) · quotations/{id}/convert   armada sold/inactive → 400
POST /api/bookings/{id}/proofs/{pid}/verify   bukti `rejected` → 400 (hanya pending→verified)
POST /api/bookings/{id}/proofs/{pid}/reject   CAS pending→rejected; rejected lagi → 200 {already:true}
# booking.proof_status = cermin; tetap 'pending' selama masih ada bukti lain yang menunggu (R2-04).
GET|POST /api/public/booking/{code}[/proof|/cancel]   token WAJIB tidak kosong & cocok (R3-01)
GET /api/vehicles/{id}/trips (driver)    hanya trip miliknya, tanpa revenue (R3-02)
GET /api/vehicles/{id}/maintenance · /maintenance[/{id}|/summary] (driver)   tanpa biaya (R3-02)
GET /api/gps/live · /gps/devices (driver)   hanya armada trip aktifnya (R3-02)
POST /api/pickup-points                  owner|ops_admin saja (dulu section bookings → driver) (R3-02)
POST /api/subcharters                    booking cancelled|completed → 400; confirm saat booking batal → 400 (R2-05)
PATCH /api/maintenance/{id}              status done|cancelled terminal → 400; CAS status (R2-13)
POST /api/users · PATCH /api/users/{id}  sandi minimal 8; reset sandi / nonaktif → semua sesi user dicabut (R3-05)
POST /api/auth/login                     + per AKUN (≥30 gagal/15 mnt, lintas IP) = PERLAMBATAN 2–10 dtk, bukan
                                         blokir (blokir bisa dipakai mengunci owner); per (IP+email) tetap 429;
                                         waktu respons email tak terdaftar disamakan (hash dummy) (R3-05)
DP 0% (pricing_rules.dp_percent=0)       tidak dibaca 30%. Tidak ada hold tanpa DP: pesanan web mode hold_dp →
                                         `pending` (ACC ops); POST /bookings & /booking-groups require_dp →
                                         langsung confirmed; hold lama ber-DP 0 tidak dibatalkan penyapu (E-35)
POST /api/subcharters/{id}/settle        mencatat SISA (biaya − Σ pelunasan parsial); unik `settle_of`
GET  /api/public/media/{id}              aset PRIVAT (source payment_proof|withdrawal) hanya dgn ?exp=&sig=
                                         (HMAC, 6 jam) — URL ditandatangani saat dibaca oleh pihak berhak:
                                         GET /bookings/payment-proofs (finance), status pesanan publik (token),
                                         unggah bukti, /driver/fees & /payroll/withdrawals. Tanpa/sig salah → 404 (S-04)
POST /api/bookings/{id}/cancel (ulang)   bila batal sebelumnya terputus setelah status `cancelled` (ada
                                         `paid_at_cancel`, belum `cancel_posted_at`) → pembukuan dilanjutkan
                                         idempoten (refund + `refund_posted`, invoice denda, void, lepas armada, WA) (L-14)
POST /api/driver/checkout · trips/{id}/status=completed (ulang)  trip sudah `completed` tetapi booking masih
                                         ongoing / fee belum terkredit → diperbaiki idempoten (L-15)
# Audit putaran 2 — R4 (jalur tidak bahagia):
POST /api/bookings/{id}/cancel · /reject CAS juga pada paid_amount; pembayaran masuk di sela validasi → 409 (R4-01)
paid_amount HANYA digerakkan $inc atomik (pembayaran & refund batal); selesai-trip/booking hanya
                                         menurunkan payment_status (services.finance.refresh_payment_status) (R4-03)
POST /api/payments                       + header `Idempotency-Key` (setara body idempotency_key); kunci sama utk
                                         booking/nominal BERBEDA → 409 (R4-05)
POST /api/public/booking/{code}/proof    satu bukti `pending` per booking (400; unik parsial payment_proofs) (R4-04)
POST /api/payroll/payouts/generate[-bulk]   serial per sopir (named_lock); periode wajib tanggal sah (R4-07/22)
POST /api/driver/checkout                odometer akhir melonjak > 10.000 km dari awal → 400 (R4-22)
POST /api/crm/campaigns/{id}/send        klaim atomik draft/scheduled → sending (kirim paralel → 400) (R4-20)
DELETE /api/drivers/{id}                 400 bila saldo fee / pengajuan pencairan / payout approved belum selesai (R4-27)
POST /api/bookings/{id}/reschedule       trips.revenue (non-batal) ikut total baru + profit dihitung ulang (R4-28)
Semua ekspor .xlsx: sel formula dinetralkan jadi teks; CSV hold-hangus: awalan = + - @ diberi apostrof (R4-30)
PATCH /api/bookings/{id} driver_id       trip yang belum jalan IKUT pindah ke sopir baru (on_trip → 400)
# Status trip (SSOT services/trips): standby → to_pickup → on_trip → completed; maju saja.
POST /api/driver/checkout · /trips/{id}/status=completed  trip standby → 400; trip selesai = idempoten
                                         (km/odometer tidak ditimpa); odometer akhir < awal/armada → 400
POST …/arrived (dispatch & driver)       hanya on_trip
POST …/pod (dispatch & driver)           hanya on_trip|completed; POD TIDAK lagi menyelesaikan trip
POST /api/dispatch/{id}/assign · confirm-departure   hanya booking confirmed|ongoing; assign tidak lagi
                                         membuat armada on_trip (on_trip saat sopir berangkat)
GET  /api/dispatch/today                 + driver_ack_at, enroute_at, trip_started_at, arrived_at, can_dispatch
GET  /api/trips?active=true              trip standby/to_pickup/on_trip + booking_code/origin/destination
GET  /api/trips · /trips/{id} · /track · /eta   sopir hanya trip miliknya, tanpa revenue/profit
# Keuangan fee sopir (services/driver_fee_ledger):
#   trip selesai → expense gaji_driver akrual (source=driver_fee, trip/booking/vehicle, paid=false)
#   POST /api/payroll/withdrawals/{id}/pay → TIDAK membuat expense; melunasi akrual FIFO
#   GET /api/finance/cashflow → kas keluar basis kas (akrual belum dibayar tak dihitung; pencairan masuk)
#   GET /api/finance/summary → expenses/profit = pl-full (incl. perawatan selesai)
#   PATCH/DELETE /api/expenses/{id} → 400 utk expense otomatis (payroll/fee/pencairan lama/sewa mitra)
#   POST /api/payroll/payouts/generate → trip ber-fee tidak diberi komisi/trip, %revenue, uang jalan
#   GET /api/reports/payroll → per_driver.fee & total_sdm, total_fee
# Publik GET /api/public/booking/{code}?token= → + dp_required, cancel_blocked_reason, cancellation_reason;
#   can_upload_proof false saat pending; unggah bukti saat pending → 400
```

## 11. AUDIT RONDE 3 — DOKUMEN · CETAK · OTOMASI WHATSAPP/OpenWA (2026-10-28)
```
# WhatsApp (services/whatsapp.py)
POST /api/wa/webhook                     HANYA provider meta_cloud (selain itu 403); signature X-Hub dicek bila
                                         app_secret diisi. OpenWA masuk lewat /api/wa/openwa-webhook?key= (ber-key),
                                         simulasi mock lewat /api/wa/simulate-inbound (login)
pesan masuk                              didedupe per wa_message_id (retry webhook → {"status":"duplicate"});
                                         0812…/62812…/+62812… = satu percakapan & satu kontak
balasan otomatis                         sekali per auto_reply_cooldown_hours (bawaan 12) per percakapan;
                                         jam kerja dibaca dalam WIB
pesan otomasi/sistem gagal               dicoba ulang otomatis 5 → 30 → 120 mnt (scheduler, retry_failed)
POST /api/conversations/{cid}/messages/{mid}/retry   kirim ulang pesan TEKS keluar yang gagal (bukan lampiran);
                                         400 bila bukan pesan gagal / masih gagal
# Otomasi (rule sistem baru, dipasang otomatis saat startup — sync_system_rules)
booking.hold_created → WA nominal DP + batas waktu + tautan status   booking.hold_expired → WA ke pelanggan
booking.payment_proof_uploaded → notifikasi ops                      booking.payment_proof_rejected → WA alasan
booking.confirmed WA: jadwal WIB + payment_note (lunas / sudah dibayar Rp X sisa Rp Y / mohon DP N%)
payment.recorded WA: {type_label} (DP/pelunasan/denda/pengembalian) + {outstanding_note}
invoice.overdue WA ke pelanggan: hari ke-1, 3, 7, 14 lalu tiap 14 hari (notifikasi internal tetap harian);
booking.departure_due sekali per jadwal keberangkatan
quotation.sent: dedupe per isi penawaran (revisi terkirim lagi; klik ganda tidak); valid_until "4 November 2026"
# Dokumen
POST /api/invoices                       409 bila booking masih punya invoice terbuka yang belum dibayar (tagihan
                                         tak boleh tumpang-tindih); mutex per booking (permintaan paralel)
POST /api/invoices/{id}/send-wa          400 utk invoice void; PDF terkirim berstatus "Terkirim" (bukan Draft);
                                         caption: sudah dibayar/sisa atau LUNAS; nama tidak lagi dirusak (koma)
POST /api/bookings/{id}/send-invoice-wa  booking batal: hanya tagihan terbuka (404 "tidak punya tagihan terbuka")
GET  /api/bookings                       has_invoice booking batal = ada tagihan terbuka
GET  /api/invoices                       + kind_label (invoice denda: "Denda Pembatalan")
GET  /api/invoices/{id}/export?format=excel   judul per jenis, rincian item, nominal NUMERIK, terbayar/sisa
GET  /api/receipts                       tanpa refund; POST …/receipt utk refund/nominal ≤ 0 → 400
POST /api/payments/{id}/receipt/send-wa  nomor kwitansi baru terbit SETELAH nomor WA pelanggan ada
PUT  /api/doc-layouts/{code}             table.grid ∈ full|horizontal|none, table.alignment ∈ left|center|right,
                                         table.grid_color hex, sections[].key harus dikenal → selain itu 422
GET  /api/bookings/calendar(?month) · /calendar/export   bulan/rentang menurut hari WIB; jam cetak WIB;
                                         nama perusahaan dari pengaturan; teks pengguna di-escape
GET  /api/quotations/{id}/pdf            nama perusahaan dari pengaturan, tanggal Indonesia, tanpa status "Draft"
POST/PATCH /api/quotations               item boleh negatif (diskon) asal total > 0 (400)
POST /api/quotations/{id}/convert        item penawaran → booking.price_breakdown (invoice per item)
# Semua tanggal dokumen (invoice/kwitansi/kalender/CSV hold) = WIB; penanda tangan = penerbit dokumen.
```

## 12. KALENDER MULTI-HARI (2026-12-16, permintaan klien)
```
GET /api/bookings/calendar?month=YYYY-MM     booking yang MEMAKAI unit di bulan itu (beririsan: mulai < akhir
GET /api/bookings/calendar/export ...         bulan WIB DAN selesai > awal bulan WIB), bukan hanya yang berangkat
GET /api/public/schedule/{token}             di bulan itu. SSOT filter: services/schedule_share.overlap_filter
                                             (booking tanpa jam selesai dinilai dari jam mulai). Sewa 28 Nov–3 Des
                                             tampil di kalender/ekspor/share-link Desember; "jadwal mendatang"
                                             memuat trip yang masih berjalan.
Frontend: calendarCore.spanDayKeys/bucketByDay — chip di setiap tanggal (pos single|start|middle|end);
selesai tepat 00.00 tidak menghitung hari itu; batas 62 hari per booking.
```

## 13. BOOKING MULTI-UNIT SATU TRANSAKSI (2026-12-16, permintaan klien; desain audit R5)
```
POST /api/booking-groups                {customer_id, require_dp, note, idempotency_key, units[2..30]:
                                         {vehicle_id, driver_id?, origin, destination, start_datetime,
                                          end_datetime, base_price? (0 = tarif otomatis), add_ons?}}
                                        → grup GRP-xxxx + N booking anak (hold bila require_dp; SATU
                                          hold_expires_at). Saga semua-atau-tidak di bawah kunci armada lalu
                                          sopir. Kunci sama → replay (200, grup yang sama); isi beda → 409.
                                          Armada/sopir sama beririsan di dalam grup → 400. Satu WA per grup.
POST /api/booking-groups/availability   {start_datetime, end_datetime} → {days, dp_percent, vehicles[]:
                                          {vehicle_id, name, available, conflicts[], maintenance[], est_price, est_dp}}
GET  /api/booking-groups?q&status       daftar + summary turunan
GET  /api/booking-groups/{id}           grup + summary {status, total_amount, paid_amount, outstanding,
                                          dp_required, dp_outstanding, …} + bookings[] + payments[]
POST /api/booking-groups/{id}/payments/preview  {amount} → {lines[], unplaced}
POST /api/booking-groups/{id}/payments  {amount, method, note, idempotency_key} → rencana DISIMPAN lalu
                                          diterapkan (DP unit hold dulu, lalu unit berangkat paling awal);
                                          melebihi sisa → 400; kunci sama → replay; gerbang DP GRUP:
                                          semua unit hold dikonfirmasi serentak saat DP tiap unit terpenuhi.
POST /api/booking-groups/{id}/cancel    {reason} → batal seluruh unit — hanya bila belum ada uang masuk
                                          (grup berbayar: batal per unit dgn denda/refund)
POST /api/bookings/group                (kompatibel E20) → memanggil create_group; + group_code
POST /api/payments                      booking anak ber-group_code (belum batal) → 409 (bayar di grup)
Akses: owner/ops_admin (marketing & sopir 403). Penyapu hold: grup yang sudah menerima uang dipertahankan
utuh (tugas ops); grup tanpa uang dibatalkan seluruhnya dengan satu notifikasi/WA.
```

## 14. PERBAIKAN AUDIT MENYELURUH (2026-12-16) — ringkasan perubahan per domain

Sumber rinci & status per ID: `docs/audit/perbaikan/<domain>.md`; spesifikasi multi-unit: `docs/audit/perbaikan/grup-spek.md` §3. Bagian di bawah disalin dari catatan domain.


### 14.1 Keuangan

Baru: `GET/PUT /api/finance/controls`, `GET/PUT /api/finance/cash-opening`, `POST/DELETE /api/finance/ar/{booking_id}/write-off`,
`GET /api/finance/refunds`, `POST /api/finance/refunds/{payment_id}/pay` (multipart `proof`, `bank_name`, `account_number`,
`account_name`, `note`), `POST /api/finance/payments/{payment_id}/reverse`, `POST /api/finance/bookings/{booking_id}/adjustments`,
`PUT /api/drivers/{driver_id}/bank-account`.

Berubah: `POST /api/payments` (`type` + `pph23`, `withholding_ref`; `penalty` hanya booking batal; 422 sidik beda; 428 bila
kunci diwajibkan); `GET /api/finance/pl-full?basis=cash|accrual` (+`basis`; `period` divalidasi); `GET /api/finance/ar`
(definisi baru + `kind`, `due_at`, `status`, `truncated`, `awaiting_dp`); `GET /api/finance/cashflow` (+`opening_balance`,
`balance_basis`, `pending_refunds`; komponen kas keluar berubah); `POST /api/driver/fees/withdraw` (rekening opsional, dari
master; + `account_source`, `requested_by_name`); `GET /api/driver/fees` (+`bank_account`); `DELETE /api/expenses/{id}`
(`?reason=`, mengarsipkan, +`archived`); `GET /api/expenses?archived=true`; `DELETE /api/maintenance/{id}` (mengarsipkan);
`PATCH /api/invoices/{id}` (409 buka ulang tumpang-tindih); `POST /api/payroll/payouts/*` (403 pemisahan tugas; PATCH 409);
`POST /api/partners/{id}/settlements` (400 melebihi sisa AP).


### 14.2 Operasional

- `POST /api/quotations`, `PATCH /api/quotations/{id}`: field baru `origin` (master titik jemput) & `units` (1–30).
  PATCH kini juga untuk status `expired`; `valid_until` tanggal-saja = akhir hari WIB; tanggal non-ISO → 400.
- `POST /api/quotations/{id}/send|accept`: penawaran lewat masa berlaku → 400. Transisi status ber-CAS (409).
- `POST /api/quotations/{id}/convert`: `vehicle_id` opsional bila `vehicle_ids` (rombongan) diisi; `origin`
  WAJIB bila penawaran tak punya titik jemput; `destination` opsional (override, divalidasi master);
  `driver_ids` opsional. Respons + `bookings` (list) & `group` (null utk 1 unit). Klaim paralel → 409.
- Status penawaran baru: `converting` (sementara), `booking_cancelled`.
- `PATCH /api/bookings/{id}`: booking `completed/cancelled` → ganti sopir/rute 400; kosongkan sopir pada trip
  berjalan 400. `POST /bookings/{id}/reschedule` pada `ongoing`: hanya tanggal selesai.
- `POST /api/bookings/{id}/cancel`: tak lagi bisa membatalkan booking yang baru saja `ongoing` (400).
- `POST /api/dispatch/{id}/assign`: ganti armada pada trip berjalan / sopir pada trip `on_trip` → 400; trip
  booking sudah `completed` → 400.
- Booking: field baru `cancelled_by_name`, `cancel_kind`, `approved_by_name`; `approved_by` kini user id.
- `PATCH /api/vehicles/{id}`: `status=available` diabaikan saat unit `on_trip/maintenance`; `inactive/sold`
  ditolak bila ada pesanan aktif. `POST /api/vehicles` kini menyimpan konfigurasi servis preventif.
- Lead: `assigned_to` hanya agen CRM aktif (bukan sopir) → 400; `max_length` (nama 120, teks aktivitas 4000).
- Waktu input tanpa zona = WIB (bukan UTC) di semua endpoint booking/penawaran/grup/publik.
- Tanggal bisnis non-ISO → 400 (perawatan, armada, lead, penawaran).
- Indeks baru: `trips.booking_id_active_trip_unique` (unik parsial status aktif).
- Kunci baru di `booking_locks`: `booking:<id>` (urutan booking → armada → sopir); sewa kunci diperpanjang.


### 14.3 Keamanan

**Endpoint baru**
- `GET /api/uploads/pod/{nama}` — login wajib (pengganti mount statis untuk POD).
- `GET /api/privacy/customers/{id}/export` (owner) · `POST /api/privacy/customers/{id}/anonymize` (owner, body `{"confirm":"ANONIMKAN"}`).
- `GET|PUT /api/privacy/retention` (owner) · `POST /api/privacy/retention/run` (owner, `{"dry_run": bool}`).
- `GET /api/governance/promo-policy` (section cms) · `PUT` (owner, `{"max_percent_non_owner": 0..100}`).

**Endpoint berubah**
- `POST /api/doc-assets`: field form `role` (logo|letterhead|watermark|signature|stamp; lain = other). Respons/daftar `url` bertanda tangan untuk peran non-logo; record berisi `role`.
- `GET /api/public/media/{id}`: aset `source=documents` dengan `doc_role` ≠ logo butuh `exp`+`sig` (tanpa → 404).
- `PATCH /api/wa/config`, `POST /api/wa/openwa/restart`: owner saja (dulu + marketing). `GET /api/wa/config` + `vault_ready`, `can_edit`. Tanpa kunci vault, kirim token → 400.
- `GET|POST /api/wa/webhook`: verify token kosong/bawaan ditolak; POST tanpa App Secret → 403.
- `POST /api/public/booking/lookup`: 429 per kode; 404 bila masa akses habis. `GET /api/public/booking/{code}`, `/proof`, `/cancel`: 404 bila token kedaluwarsa (30 hari setelah `end_datetime`).
- `POST /api/auth/login`: 429 untuk password spray per IP.
- `POST|PUT /api/content/promos…`: 403 bila persen > batas & bukan owner.
- `POST /api/customers`, `PATCH /api/customers/{id}`, `POST /api/leads`, `PATCH /api/leads/{id}`: field `marketing_consent` (+ server mengisi `consent_at`, `consent_source`).
- Semua respons: `chat_token`, `token_hash` tidak pernah dikirim (safe_doc). Header keamanan di semua respons API. 413 untuk body kebesaran.

**Data**
- `sessions`: `token` → `token_hash` (sha256); indeks unik parsial `token_hash`, `token` (sisa lama).
- `doc_assets.role`, `media_assets.doc_role` (backfill otomatis).
- `settings.wa_config.value.meta.{access_token_enc, app_secret_enc}` (plaintext dihapus saat migrasi bila kunci vault ada).
- `settings.privacy_retention`, `settings.promo_policy` (baru).
- `customers|leads.{marketing_consent, consent_at, consent_source}`; `*.anonymized_at|anonymized_by` setelah anonimisasi; `events.payload_purged_at`.
- `audit_logs.ip` (baru); aksi audit baru: `export`, `bulk_read`, `anonymize`, `purge`.
- `login_failures`: kunci baru `login-ip:{ip}` (+`email`), `lookup-code:{kode}`.

**Env baru** (semua opsional): `SETTINGS_ENCRYPTION_KEY_B64` (kini diprovisi deploy), `TRUSTED_PROXY`, `MAX_BODY_BYTES`, `MAX_UPLOAD_BODY_BYTES`, `CORS_ALLOW_ANY`, `MONGO_URL` (override compose), `MONGO_ROOT_USER`/`MONGO_ROOT_PASSWORD`, `MONGO_AUTH` (install).


### 14.4 Multi-unit (grup)

Baru (owner/ops_admin): `POST /api/booking-groups/quote`, `POST /{id}/unapplied/apply`, `POST /{id}/unapplied/refund`,
`PUT /{id}/payments/{gpid}/withholding`, `POST /{id}/payments/{gpid}/receipt` (+ `GET …/pdf`, `POST …/send-wa`),
`POST /{id}/invoices`, `POST /{id}/cancel-units/preview`, `POST /{id}/cancel-units`, `POST /{id}/reschedule/preview`,
`POST /{id}/reschedule`, `GET /{id}/public-link`, `POST /{id}/public-link/rotate`, `POST /{id}/proofs/{pid}/verify|reject`.
Publik: `POST /api/public/booking/group/lookup`, `GET /api/public/booking/group/{code}?token=`, `POST /api/public/booking/group/{code}/proof`.

Perilaku berubah: `POST /booking-groups` & `/availability` menolak waktu tanpa zona (400); `POST /booking-groups/{id}/payments`
menerima `accept_unapplied`, `paid_at`, `bank_ref`, `withholding`; `POST /bookings/{id}/cancel|reschedule|confirm` untuk anak
grup (bukan rombongan lama) → 409; `POST /invoices` anak grup → 409; `POST /payments/{id}/receipt` baris grup → 409;
`GET /invoices?group_id=`; `GET /receipts` tanpa baris non-kas; antrean `GET /bookings/payment-proofs` memuat bukti grup.

Frontend: `GroupBookingDialog.jsx` (mode paket + pratinjau `/quote`, waktu `+07:00`), `BookingGroupDetail.jsx` (titipan,
PPh 23, kwitansi, invoice grup, batal unit dengan pratinjau, jadwal ulang, bukti transfer grup, tautan status, riwayat
operasi), baru `features/public/GroupStatus.jsx` (rute `/booking/group`), `services/bookingApi.js` (+3 fungsi), `App.js` (1 rute).


### 14.5 Infrastruktur & integritas

- **03**: koleksi baru `schema_migrations` (`_id`=nama migrasi; `status` running|done|failed, `phase`,
  `repeatable`, `attempts`, `runs`, `started_at`, `finished_at`, `lock_until`, `result`, `error`) dan
  `integrity_runs` (`id` prefiks `irn_`, `created_at`, `finished_at`, `source`, `counts{paid_mismatch,overpaid,
  open_invoice_cancelled,duplicate_numbers}`, `samples`, `bookings_checked`, `ok`; 500 terakhir). Indeks:
  `media_folders (parent_id,name)` **UNIK**; `media_assets.import_key` unik-parsial (`import_key` string &
  `deleted:false`, nama `import_key_active_unique`); field baru `media_assets.import_key_duplicate_of`.
  Settings key `integrity_monitor_state`. Notifikasi `type=integrity_alert`.
  §3 Invarian: INV-2 "paid ≤ total **kecuali booking batal**"; INV-8 + `payments.receipt_no`, `quotations.number`;
  INV-25 = registri `backend/services/relations.py` (kebijakan restrict/restrict_active+snapshot); INV-26 definisi
  baru (lihat `memory/INVARIANTS.md`); INV-27 baru. Drift lama E-62 yang belum disentuh: `trips.status` tanpa
  `cancelled` di registri, `payment_status=selesai`, `invoices.type`, rujukan `memory/HANDOFF_E21_REFUND.md`
  (tidak ada), `snooze_until` tanpa pembaca.
- **04**: `GET /api/integrity/summary?history=1..100` (owner; `{last_run, ok, interval_minutes, labels, history[]}`),
  `POST /api/integrity/run` (owner; dokumen run). Media folder: buat/ubah nama bentrok paralel → 400 (bukan 500);
  hapus folder dgn subfolder bentrok nama di induk → 400.
- **10**: modul baru `services/migrations.py`, `services/relations.py`, `services/integrity_monitor.py`,
  `routers/integrity.py`; skrip `deploy/restore_test.sh`, `deploy/enable_replset.sh`; `.github/` (CI + CODEOWNERS).

### 14.6 Keuangan — putaran 2 (rinci `docs/audit/perbaikan/keuangan2.md`)

Baru:
- `POST /api/booking-groups/{id}/payments/{gpid}/reverse` (owner) `{reason ≥3}` → detail grup. Pembalik penerimaan
  grup salah catat: baris negatif per unit + titipan dibalik, kwitansi lama ditandai batal (nomor tetap), invoice grup
  disinkron. 409 bila titipan sudah dikembalikan / unit sudah batal / terbayar unit < alokasi. Idempoten.
- `GET /api/finance/customer-credits?customer_id=&open=` (finance) · `POST …/{credit_id}/apply` `{booking_id, amount?,
  idempotency_key?}` (booking lain pelanggan SAMA) · `POST …/{credit_id}/refund` `{amount?, method, note,
  idempotency_key?}` (pemisahan tugas S-11).
- `POST /api/driver/fees/adjustments` (owner) `{driver_id, amount ≠ 0, reason, allow_negative?}`;
  `POST /api/driver/fees/entries/{entry_id}/reverse` (owner) `{reason, allow_settled?}`.
- `POST /api/bookings/{id}/driver-correction` (owner; booking **selesai**) `{driver_id, reason, allow_settled?}` →
  `{booking_id, from_driver_ids, to_driver_id, moved[], booking}`; 409 bila fee sudah dicairkan / trip sudah payroll.

Berubah:
- `POST /api/payments`: + `accept_overpay` (kelebihan → kredit pelanggan; respons + `received_amount`, `credit_amount`,
  `apply_state`). Baris ditulis dulu `apply_state=pending`, lalu `$inc` sekali (penanda `bookings.applied_payments`);
  baris `pending` tidak dihitung di Σ terbayar, laporan, kwitansi (`POST /payments/{id}/receipt` → 409).
- `POST /api/finance/payments/{id}/reverse`: 409 untuk pembayaran ber-kredit; ulang setelah crash melanjutkan.
- `PATCH /api/invoices/{id}` & kirim WA invoice: `sent` = benar-benar terkirim (`sent_at`, `sent_via`, `last_sent_at`);
  terbit = `draft` + `issued_at`. Invoice denda pembatalan lahir `draft`.
- `POST/PATCH /api/subcharters`: 400 bila unit dipakai booking aktif lain; `POST /api/subcharters/{id}/settle` di bawah
  kunci utang mitra (bisa 409). Semua penulis booking + cek ketersediaan: bentrok juga dengan sub-charter aktif unit itu.
- Respons uang laporan keuangan/laporan/analitik = rupiah **integer**.

### 14.7 Multi-unit — putaran 2 (rinci `docs/audit/perbaikan/grup2.md`)

- Baru `POST /api/booking-groups/{id}/extend-hold` (owner/ops) `{hours?: 1–168, hold_expires_at?: ISO ber-zona, reason?,
  idempotency_key?}` → detail grup (`hold_extensions[]`); semua unit hold serentak, satu WA.
- `POST /api/booking-groups/{id}/payments/preview` menerima `paid_at?` → `possible_duplicates[]`; `POST …/payments`
  → `possible_duplicate {of[], at, reason} | null` (peringatan, tidak memblokir).
- `GET /api/reports/summary` → `transactions_vs_units {…}`; `GET /api/reports/export` + sheet "Transaksi vs Unit".
- `POST /api/integrity/run` & `GET /api/integrity/summary` → + `group_counts`, `group_samples`, `groups_checked`,
  `group_labels` (INV-G1..G16 + `schema`); `counts` inti tidak berubah.

### 14.8 Keamanan — putaran 2 (rinci `docs/audit/perbaikan/keamanan2.md`)

- Baru `GET /api/bookings/{id}/public-link` (owner/ops, beraudit `share_link`) → `{code, token, path, url, expires_at,
  expired}`; `POST …/public-link/rotate` (tautan lama langsung 404). Semua respons `safe_doc` tidak lagi memuat
  `public_token` (juga `mfa_*`).
- Baru `GET /api/audit-logs/verify?from_seq=&limit=` (owner) → `{ok, breaks[], unchained_after_start, legacy_unchained,
  head{seq,hash}, …}`; entri audit baru memuat `seq`, `prev_hash`, `hash` (`chain_error` bila ditulis tanpa rantai).
- MFA owner (opsional, **bawaan nonaktif**): `GET /api/auth/mfa`, `POST /api/auth/mfa/setup` `{password}`,
  `POST /api/auth/mfa/enable` `{code}` → 10 kode cadangan, `POST /api/auth/mfa/disable` `{password, code}`,
  `POST /api/auth/mfa/backup-codes` `{code}`. `POST /api/auth/login` + `otp?` → 401 `{detail:{code:"mfa_required"|
  "mfa_invalid"}}`, 429 bila kode salah berulang.
- `GET /api/public/booking/{code}` & `/api/public/booking/group/{code}`: token lewat header `X-Status-Token` (query
  `token` tetap diterima). Batas laju endpoint publik sensitif kini persisten (koleksi `rate_limits`) — 429 tahan restart.

### 14.9 Penggabungan & sisa (orkestrator, 2026-12-16)

- **Pemasukan satu definisi (SSOT):** `GET /api/reports/summary` (`revenue_total`, `revenue_by_month`), forecast analitik
  metrik `revenue`, dan rasio payroll kini memakai definisi KAS yang sama dgn Keuangan → Laba-Rugi
  (`services.finance.cash_payments_match` / `CASH_PAYMENTS_BASE` + `CASH_DATE_EXPR`): tanpa non-kas (PPh 23,
  realokasi), refund dihitung saat ditransfer, tanpa baris `pending`. Dulu Σ semua baris → angka Ringkasan ≠ Laba-Rugi.
- **L-18 (sisa):** `POST /api/finance/bookings/{id}/adjustments` kini menerima **anak grup** (dulu 409): dijalankan di
  bawah lease grup, total grup (turunan) ikut berubah, invoice grup TERBUKA di-void & terbit ulang (respons +
  `group_invoices_voided[]`). Unit `hold` → 409 (DP grup dihitung dari total unit). Rombongan lama = jalur per unit.
- **L-29 (sisa):** `POST /api/integrity/run` / `GET /api/integrity/summary` → + `missing_indexes[]` (indeks unik wajib
  yang tidak terpasang; ikut menentukan `ok` & notifikasi `integrity_alert`). `duplicate_numbers` + `subcharters.code`.

### 14.10 Uji end-to-end grup → keuangan (2026-12-20; rinci `docs/audit/perbaikan/e2e.md`)

- `POST /api/booking-groups/{id}/unapplied/refund`: kini **keputusan** pengembalian (`refund_status=pending`; titipan
  langsung berkurang). 403 bila pemanggil = pencatat penerimaannya (kecuali owner, S-11). Kas keluar saat
  `POST /api/finance/refunds/{id}/pay` (bukti wajib, pentransfer ≠ pemutus).
- `GET /api/finance/refunds`: + baris pengembalian titipan grup (`scope="group_titipan"`, `booking_code` = kode grup,
  `booking_id` null); baris lama `scope="booking"`. `POST /api/finance/refunds/{id}/pay` menerima id keduanya.
- Refund batal unit grup (`cancel-units` tanpa realokasi) kini `refund_status=pending` → antrean Refund (dulu langsung terkirim).
- `GET /api/receipts`: baris per unit penerimaan grup TIDAK lagi tampil; + baris penerimaan grup
  `{id: <group_payment_id>, scope: "group", group_id, group_code, booking_code, customer_name, amount, method, paid_at,
  receipt_no, receipt_voided_at, reversed}`; baris tunggal + `scope="booking"`, `reversed`.
- `GET /api/finance/ar`: baris + `group_id`, `group_code` (anak grup mode grup; null selain itu); `due_at` anak grup ikut
  invoice grup terbuka.
- Cakupan invoice (status & Rekonsiliasi): refund pembatalan tidak mengurangi cakupan (invoice lunas tetap lunas);
  pembalik salah catat tetap mengurangi. Pembalik penerimaan grup: invoice grup terbuka yang basi di-void & terbit ulang.
- Rencana alokasi penerimaan grup: baris `dp` hanya sebesar kekurangan DP; sisa pada unit yang sama baris `settlement`.
- Notifikasi baru `dp_short_after_reversal` (target manager) saat pembalik meninggalkan booking confirmed/ongoing < DP.

## Keuangan 2026-12-23: aturan pendapatan, tanggal, dan kunci bulan

Audit: `docs/audit/2026-12-23-audit-keuangan.md`.

- `basis` = `settled` (saat lunas) | `cash` | `accrual`; kosong = aturan utama. Berlaku di `GET /api/finance/summary`,
  `/pl-full`, `/pl-detail`, `/yearly`, `/export`. Nilai lain → 400.
- `GET /api/finance/pl-detail?period=&basis=` → `{revenue[], costs[], held[], held_costs[]}` per booking.
- `GET /api/finance/yearly?year=&basis=` → 12 bulan `{month, revenue, expenses, profit, cash_received, held}` + `total`.
- `GET /api/finance/pl-full` + `main_basis`, `basis_note`, `unassigned`, `cash_received` (= kas masuk Arus Kas), dan untuk
  `settled`: `bridge {opening, received, from_credit, withheld_tax, refunds, recognized, closing}`, `held_costs_total`.
- `PUT /api/finance/controls` + `revenue_basis`, `revenue_month_rule`, `cost_follows_booking`; 409 selama ada bulan terkunci.
- `PUT /api/finance/period-lock` `{closed_through}` (owner; kosong = buka). Perubahan bertanggal di bulan terkunci → 409.
- `PATCH /api/finance/payments/{id}/date` `{paid_at, reason}` (owner; id pembayaran atau penerimaan grup).
- `POST /api/payments`, `POST …/proofs/{id}/verify` (tunggal dan grup) + `paid_at`; `POST/PATCH /api/expenses` +
  `expense_date`. Tanggal di masa depan atau lebih dari 400 hari lalu → 400.
- `GET /api/expenses|invoices|receipts?period=YYYY-MM`. Kategori biaya baru: `gaji_staf`, `sewa_kantor`,
  `listrik_internet`, `iklan`, `pajak`.
- `GET /api/dashboard`: `revenue_month` mengikuti aturan utama; + `revenue_basis`, `revenue_note`, `cash_month`,
  `held_month`; `total_revenue` dihapus.
