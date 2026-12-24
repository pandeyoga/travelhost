# 10 — CODEBASE MAP (Living Reference)
## Travel & Fleet Management Ecosystem

> Cek di sini SEBELUM membuat file/fungsi/komponen — cegah duplikat. Update tiap ada file/endpoint/komponen baru.

**Batas ukuran file (NON-NEGOTIABLE):** Router `.py` ≤ 800 · Komponen `.jsx`/`.js` ≤ 500 · Util/hook/config `.js` ≤ 300 · `.css` ≤ 400.

---

## 🐍 BACKEND (status: Phase 5 — Keuangan & Laporan COMPLETED)
| File | Fungsi | Status |
|------|--------|--------|
| `server.py` | app factory, startup index, router registration, CORS | ✅ |
| `db.py` | Motor client + `get_db()` + `close()` | ✅ |
| `core_utils.py` | `now_iso()`, `new_id(prefix)`, `safe_doc()`, `hash_password()` | ✅ |
| `dependencies.py` | `get_current_user()`, `require_role()`, `require_permission()`, `require_section()` | ✅ |
| `permissions_config.py` | matrix RBAC + `SECTION_ACCESS` (owner/ops_admin/driver) | ✅ |
| `schemas.py` | Pydantic: Login/User, Booking(Create/Update), Location, Vehicle/Driver/Customer (Create/Update), PaymentCreate | ✅ |
| `routers/auth.py` | login, me, logout | ✅ |
| `routers/users.py` | CRUD user (owner) | ✅ |
| `routers/dashboard.py` | metrik role-aware + reminders due-soon + recent + AR/revenue (INV-9) | ✅ |
| `routers/vehicles.py` | CRUD armada + guard DELETE (FK booking) | ✅ |
| `routers/drivers.py` | CRUD driver + guard DELETE (booking aktif) | ✅ |
| `routers/customers.py` | CRUD customer + **Customer 360** (bookings+stats) | ✅ |
| `routers/bookings.py` | list/calendar/availability/create/{id}/PATCH/confirm/cancel/complete (INV-1/4/10) | ✅ |
| `routers/payments.py` | GET/POST payments (INV-2/INV-3) | ✅ |
| `routers/leads.py` | CRM leads: list/pipeline/detail/stage/assign/activities/convert/reminders/agents (INV-7) | ✅ (Phase 4) |
| `routers/broadcasts.py` | CRM broadcast list/create/send (WA SIMULASI) | ✅ (Phase 4) |
| `routers/public.py` | situs publik (fleet/destinations/articles/testimonials/company/trip-estimate/quotation→lead) | ✅ (Phase 3) |
| `routers/expenses.py` | pengeluaran CRUD + FK guard (recompute trip.profit, INV-5) | ✅ (Phase 5) |
| `routers/invoices.py` | invoice dari booking + nomor unik (INV-8) + export PDF/Excel + status | ✅ (Phase 5) |
| `routers/finance.py` | laba-rugi periodik/per-trip + piutang(AR) + summary | ✅ (Phase 5) |
| `routers/reports.py` | laporan agregat (tren/kategori/status/top-customer/utilisasi) + export Excel | ✅ (Phase 5) |
| `routers/locations.py` `routers/trips.py` `routers/driver.py` | GPS ingest/live, trips+ETA+track, driver checkin | ✅ (Phase 1) |
| `services/crm.py` | auto-assign round-robin, log_activity, pipeline stats | ✅ (Phase 4) |
| `services/finance.py` | INV-2/INV-3 + profit_loss/accounts_receivable (nomor invoice → `services/numbering.generate`, INV-8) | ✅ (Phase 2/5) |
| `services/reports.py` | agregasi laporan (read-only) | ✅ (Phase 5) |
| `services/exporter.py` | invoice PDF (reportlab) + invoice/laporan Excel (openpyxl) | ✅ (Phase 5) |
| `services/availability.py` | `overlaps()`, `find_conflicts()` (INV-4) | ✅ |
| `services/finance.py` | `derive_payment_status()` (INV-3), `recompute_booking_payment()` (INV-2) | ✅ |
| `services/geo.py` `services/osrm.py` | parse_iso/haversine/valid_coord, route ETA (adapter) | ✅ (Phase 1) |
| `routers/inbox.py` | Inbox conversations/messages; **E1**: kanal whatsapp kirim via provider (cost/status) + opt-in/out + template | ✅ (Phase 7 / E1) |
| `routers/automation.py` | **E1** Automation API: rules CRUD + runs/events log + stats + event-types + reset-defaults (section 'automation') | ✅ (E1) |
| `routers/whatsapp.py` | **E1** WA Adapter API: config/templates (owner) + simulate-inbound + webhook publik (verify+ingest) | ✅ (E1) |
| `services/events.py` | **E1** Event Bus: `emit()` (idempotent, defensif) + `render_template()`; koleksi `events` | ✅ (E1) |
| `services/automation.py` | **E1** Automation Engine: match kondisi → aksi (send_wa/notif/task/assign/followup) + `default_rules()`; koleksi `automation_rules`/`automation_runs` | ✅ (E1) |
| `services/whatsapp.py` | **E1** provider-agnostic (MockProvider aktif, MetaCloudProvider stub E6) + `send_wa`/`handle_inbound`/session-window/cost | ✅ (E1) |
| `services/notifications.py` | scheduler scan; **E1**: emit `booking.departure_due`/`invoice.overdue`/`doc.expiring` | ✅ (Phase 7 / E1) |
| `routers/growth.py` | **E2** Growth API: scoreboard/aging/rfm/recompute + growth-config + segments CRUD + preview | ✅ (E2) |
| `routers/campaigns.py` | **E2** Sequences (CRUD + enroll + enrollments + stop) + Campaigns (CRUD + send broadcast WA tersegmentasi) | ✅ (E2) |
| `services/growth.py` `services/segments.py` `services/sequences.py` `services/campaigns.py` | **E2** lead scoring/SLA + RFM/LTV; segment builder (criteria→query, preview reachable); sequence nurturing+enroll; campaign send (WA MOCK + cost/stats + recipients) | ✅ (E2) |
| `routers/dispatch.py` | **E3** Dispatch Ops Cockpit: `/dispatch/today` + `/{booking_id}/assign` (+geocode tujuan) + `/{booking_id}/confirm-departure` + `/trips/{id}/enroute|arrived|pod` (section 'dispatch'; WA via Event Bus E1) | ✅ (E3) |
| `services/geocode.py` | **E3** geocoding tujuan via OSM Nominatim (gratis, adapter) + cache `geocode_cache` (perbaiki gap G1) | ✅ (E3) |
| `routers/analytics.py` | **E4** BI & Management Cockpit (read-only): `/analytics/summary` `/funnel` `/channels` `/fleet` `/drivers` `/ar-aging` `/retention` `/forecast` `/ad-spend`(GET+PUT) `/export`(pdf/excel). Section 'analytics' (owner/ops_admin) | ✅ (E4) |
| `services/analytics.py` `services/analytics_export.py` | **E4** agregasi read-only (KPI+delta, funnel cohort, channel ROAS/CPL/CAC pakai `settings.marketing_spend`, fleet ROI, driver perf, AR aging, retensi, forecast moving-average) + export PDF (reportlab) & Excel (openpyxl) | ✅ (E4) |
| `routers/finance.py (E5)` | **E5** extend: `/finance/pl-full` `/reconciliation` `/reconciliation/sync` `/cashflow` `/ar/overdue` `/ar/{id}/remind` `/ar/remind-all` `/export`(pdf/excel). Section 'finance' (owner/ops_admin) | ✅ (E5) |
| `services/finance_automation.py` | **E5** Finance Automation: `pl_full` (G4 maintenance→P&L total+per-unit), `reconciliation`+`sync_invoice_statuses` (G5 idempotent), `cashflow`+proyeksi MA, `ar_overdue`/`send_ar_reminder`/`send_bulk_ar_reminders` (emit `invoice.overdue`→automation→WA mock), `assemble_finance_report` | ✅ (E5) |
| `services/finance_export.py` | **E5** laporan keuangan: `finance_report_pdf` (reportlab) + `finance_report_xlsx` (openpyxl) | ✅ (E5) |
| `services/attribution.py` `services/ads.py` | **E-ADS** atribusi: `derive_channel` (UTM/gclid/fbclid/ttclid→channel kanonik), `build_attribution` (first+last touch), `channel_label`; `ads.create_ad_lead` (Lead Ads mock → lead ber-atribusi + parse envelope Meta `field_data`). Dipakai `public.py` (quotation+webhook) & `analytics.channels_roi` | ✅ (E-ADS) |
| `routers/public.py (E-ADS)` `services/whatsapp.py (E6)` | **E-ADS** `POST /public/lead-ads/{provider}` + quotation simpan attribution/consent/channel; `analytics.channels_roi` group-by `channel`; `segments` kriteria `channel`/`marketing_consent`. **E6** `MetaCloudProvider` kirim NYATA Graph API (httpx, graceful) + `send_template(body=)`; `routers/whatsapp.py` `POST /wa/test-send` | ✅ (E-ADS/E6) |

## ⚛️ FRONTEND (status: Phase 5 — Keuangan & Laporan COMPLETED)
| File | Fungsi | Status |
|------|--------|--------|
| `App.js` | routing publik `/` + ERP `/app/*` (ProtectedRoute+AppShell) | ✅ |
| `services/apiClient.js` | axios instance + `setAuthToken` + interceptor | ✅ |
| `hooks/useResource.js` | fetch list/detail + loading/error/reload | ✅ |
| `config/navigationConfig.js` | nav + role allowlist + section | ✅ |
| `utils/formatters.js` | formatCurrency/formatQty/formatDate/formatDateTime | ✅ |
| `context/AuthContext.js` | user/token state + login/logout | ✅ |
| `components/shared/*` | `DataTable`, `DataStates` (Loading/Empty/Error), `StatusPill`/`PaymentPill`, `ConfirmDialog` | ✅ |
| `components/app/*` | `AppShell`, `ProtectedRoute`, `LiveMap`, `BookingFormDialog`, `BookingEditDialog`, `VehicleFormDialog`, `DriverFormDialog`, `CustomerFormDialog`, `CustomerDetailDialog`, `PaymentDialog` | ✅ |
| `features/app/*` | `Login`, `Dashboard`, `Bookings`, `Vehicles`, `Drivers`, `Customers`, `Users`, `GpsTracking`, `DriverCheckin`, `Crm`(Phase4), `Finance`(Phase5), `Reports`(Phase5), `PlaceholderPage`(maintenance/settings) | ✅ |
| `components/app/* (Phase4/5)` | `CrmKanban`, `LeadDetailDrawer`, `CrmReminders`, `LeadFormDialog`, `ExpenseFormDialog`, `InvoiceFormDialog` | ✅ |
| `components/app/* (E2 CRM Growth)` | `CrmScoreboard` (skor+SLA), `CrmRfm` (RFM/LTV), `CrmSegments` (segment builder+preview), `CrmSequences` (nurturing+enroll), `CrmCampaigns` (broadcast WA tersegmentasi) — dirender sbg tab di `Crm.jsx`. `CrmBroadcast.jsx` lama TIDAK lagi dirender di CRM (digantikan tab Campaign). | ✅ (E2) |
| `features/app/Dispatch.jsx` + `components/app/* (E3 Dispatch)` | **E3** Ops Cockpit "Hari Ini" (KPI + tabel keberangkatan + pemilih tanggal + aksi assign/konfirmasi/berangkat/tiba/POD). `AssignTripDialog` (driver+unit→geocode), `PodDialog` (Bukti Layanan lokal: foto+penerima+catatan). Menu `nav-dispatch` di grup Operasional (owner/ops_admin). | ✅ (E3) |
| `features/app/Dashboard.jsx` + `components/app/* (E4 BI)` | **E4** Beranda jadi tab [Ringkasan | BI Cockpit]. `BiCockpit` (range picker 30/90/365/kustom + KPI eksekutif +delta + export PDF/Excel), `BiCharts` (funnel/channel/forecast Recharts), `BiTables` (fleet ROI/driver/AR aging/retensi), `AdSpendDialog` (atur belanja iklan per channel). Tab BI hanya owner/ops_admin. | ✅ (E4) |
| `features/app/Finance.jsx` + `components/app/* (E5)` | **E5** Keuangan jadi 6 tab (Laba-Rugi · Pengeluaran · Invoice · Piutang · **Rekonsiliasi** · **Arus Kas**). Laba-Rugi pakai `pl-full` (Biaya Perawatan + tabel per-unit), tombol Export PDF/Excel (per periode), Piutang + tombol Ingatkan Semua/Ingatkan (WA mock) + badge usia, status invoice 'Sebagian'. `FinanceReconciliation.jsx` (tabel rekonsiliasi + chips + Sinkronkan Status), `FinanceCashflow.jsx` (KPI kas + chart Recharts arus kas+proyeksi + tabel). | ✅ (E5) |
| `utils/attribution.js` + `features/public/Quotation.jsx` + `components/public/PublicLayout.jsx` | **E-ADS** capture UTM/gclid/fbclid/ttclid (first+last touch di localStorage, dipanggil tiap route di PublicLayout); form Quotation kirim `attribution` + checkbox **consent** marketing. | ✅ (E-ADS) |
| `components/app/LeadDetailDrawer.jsx` + `components/app/BiCharts.jsx` | **E-ADS** LeadDetailDrawer: panel **Atribusi Akuisisi** (channel, kampanye, first-touch, badge consent). BiCharts `ChannelsCard`: pakai label channel backend + kolom **Menang** & **CAC** (CPL/CAC/ROAS per channel) di BI Cockpit. | ✅ (E-ADS) |
| `components/app/WhatsAppSettings.jsx (E6)` | **E6 prep** field **API Version** + badge **'Siap kirim'** + blok **Test Kirim** (POST `/wa/test-send`, kirim nyata via provider aktif; mock→sukses, meta_cloud tanpa kredensial→gagal rapi). | ✅ (E6) |
| `features/public/*` | 12 halaman publik (Home/Fleet/FleetDetail/Destinations/DestinationDetail/TripCalculator/Quotation/ThankYou/Blog/BlogDetail/About/Contact) | ✅ (Phase 3) |
| `features/app/Automation.jsx` | **E1** menu Otomasi: KPI + tab Aturan (toggle) · Riwayat Eksekusi · Event Stream | ✅ (E1) |
| `features/app/Inbox.jsx` | **E1** upgrade: WA session-window pill + cost + opt-in/out + kirim template + tombol simulasi WA masuk | ✅ (E1) |
| `components/app/AutomationSettings.jsx` `components/app/WhatsAppSettings.jsx` | **E1** konfigurasi rules (CRUD + reset) & WA provider/templates di Pengaturan | ✅ (E1) |

## 🔑 UTILITY — JANGAN RE-IMPLEMENT
```
Backend core_utils: now_iso(), new_id(prefix), safe_doc(doc), hash_password(pw)
Backend dependencies: get_current_user(), require_role(*roles), require_permission(), require_section(name)
Backend services.finance: derive_payment_status(paid,total,status), recompute_booking_payment(db,booking_id)
Backend services.availability: find_conflicts(db,vehicle_id,start,end,exclude_id)
Frontend formatters: formatCurrency(v)→"Rp 185.000", formatQty(v), formatDate(v), formatDateTime(v)
Frontend apiClient: default export (axios), setAuthToken(token)
Frontend hooks: useResource(path) → {data,loading,error,reload}
Frontend shared: DataTable, LoadingState/EmptyState/ErrorState, StatusPill/PaymentPill, ConfirmDialog
```

## 📡 ENDPOINT INDEX
Lihat `04_API_CONTRACT.md` (sinkron dgn kode). Endpoint kritis terdaftar di `scripts/health_check.py`.

**Versi:** 5.0 (Phase 5 — Keuangan & Laporan) · **Update wajib:** tiap file/endpoint/komponen baru. · **Gap & konsolidasi:** lihat `plan.md` §0.5.

---

## 🧩 CMS-CW2 — berkas yang lahir/berubah (2026-08-17)

**Backend (sudah ada dari sesi sebelumnya, dilengkapi sesi ini)**
```
services/content_publish.py   siklus terbit (draft|scheduled|published), visibility_filter (SSOT
                              daftar+detail+sitemap), publish_due (penjadwal), mint/resolve preview token
services/i18n.py              translations.en + whitelist TRANSLATABLE + localize/fallback
services/richtext.py          sanitasi HTML allowlist; blok script/style/iframe dibuang BESERTA isinya
                              (dependency WAJIB: bleach — dipin di requirements.txt)
services/reviews.py           token ulasan per pesanan, submit → testimoni approved=false, summary
services/content_stats.py     record_view (dedupe 1 IP/30 mnt, IP tidak disimpan), top_content, overview
services/promos.py            evaluate/terms_text/public_view/consume (kuota atomik)
routers/content.py            + status filter, preview-token, translate, meta/i18n, meta/promo-options,
                              analytics/top
routers/reviews.py            summary, requests, eligible-bookings, pending, moderate
routers/public.py             + packages, packages/{slug}, promos, content-view, reviews/{token}
routers/seo.py                sitemap + hreflang alternates (id/en/x-default), /packages & /promo
```

**Frontend baru sesi ini**
```
components/cms/RichTextEditor.jsx        CMS-09 editor (toolbar + mode HTML + konversi teks lama)
components/cms/PublishControls.jsx       CMS-05 status + jadwal + tautan pratinjau (24 jam)
components/cms/TranslationFields.jsx     CMS-06 field English MANUAL (daftar field dari server)
components/app/ReviewModerationPanel.jsx CMS-07 moderasi ulasan + kirim tautan (WA MOCK)
components/app/ContentAnalyticsPanel.jsx CMS-08 KPI + peringkat konten + ekspor CSV
components/public/ArticleBody.jsx        render HTML tersanitasi / fallback teks polos lama
```

**Frontend yang diubah**
```
App.js                       route /packages, /packages/:slug, /promo, /review/:token
components/public/PublicLayout.jsx  menu "Paket", utilitas "Promo", LanguageSwitch (bar + drawer),
                             syncLangFromUrl tiap navigasi, <html lang>, footer Paket/Promo
components/public/LanguageSwitch.jsx  varian `compact` (bar pengumuman tetap 1 baris)
components/public/PromoStrip.jsx / PackageStrip.jsx  tautan ke /promo & /packages/:slug
features/public/PackageDetail.jsx   empty-state "Termasuk" (ux_audit E2)
features/public/BlogDetail.jsx      memakai ArticleBody
features/app/ContentManager.jsx     filter status, badge status/EN, tautan pratinjau bertoken,
                             publicPath BENAR (/destinations/, /packages/, /blog/), tab Ulasan & Analitik
components/app/ContentFormDialog.jsx  tab Indonesia/English/Terbit, richtext, field multi & readonly
hooks/useSEO.js              hreflang alternates + og:locale (+ opsi i18n:false utk /lp/:slug)
index.css                    `.article-prose` & `.rte-surface` (tipografi artikel, token tema)
```

**Guardrail/skrip yang diubah**
```
scripts/guardrails/_common.py   BUG-0128: purge memakai `_id` untuk koleksi tanpa field `id`
scripts/verify_contract.py      + content_previews, review_requests, content_stats
scripts/validate_compliance.py  idem
scripts/verify_schema.py        prefix cpv_/rvq_ + content_stats masuk NO_PREFIX
scripts/test_core_cms_cw2.py    POC 87/87 (AI OFF diperlakukan sebagai degradasi mulus)
```


## 🧩 CMS-CW3 — berkas yang lahir/berubah (2026-08-18)

**Backend baru**
```
services/content_versions.py  riwayat versi (snapshot per mutasi), diff_fields, prune (MAX_VERSIONS=20),
                              restorable (whitelist field saat pemulihan), drop_for
services/content_trash.py     move_to_trash / list / restore (SELALU draft, anti-bentrok slug) /
                              purge / purge_expired (retensi 30 hari) / stats
services/content_redirects.py PUBLIC_PATHS (SSOT bentuk URL publik), normalize_path, path_for,
                              record_slug_change (ratakan rantai + buang lingkaran), resolve (+hits),
                              create_manual / delete_redirect / drop_for_item / stats
```

**Backend yang diubah**
```
routers/content.py            delete → Tempat Sampah; update → catat pengalihan + versi; create/duplicate
                              → versi; endpoint baru: trash (list/restore/purge), redirects (list/add/del),
                              versions (list/detail/restore), bulk (publish|unpublish|delete)
routers/public.py             + GET /public/redirect (pengalihan untuk pengunjung tautan lama)
services/content_publish.py   preview_url memakai SSOT content_redirects.PUBLIC_PATHS
server.py                     ensure_indexes 3 koleksi baru + penjadwal content_trash.purge_expired
```

**Frontend baru**
```
components/cms/VersionHistoryDialog.jsx  riwayat versi + buka isi versi + pulihkan (non-destruktif)
components/cms/TrashDialog.jsx           Tempat Sampah (lingkup tab / semua jenis) + pulihkan + buang
components/cms/RedirectManagerPanel.jsx  tab "Pengalihan": KPI, tambah manual, daftar + kunjungan
hooks/useSlugRedirect.js                 halaman detail publik mengikuti pengalihan (replace, bukan push)
```

**Frontend yang diubah**
```
features/app/ContentManager.jsx   checkbox + bar aksi massal, tombol Tempat Sampah, ikon Riwayat per
                                  baris, tab "Pengalihan", toast hapus dengan tombol "Batalkan"
features/public/BlogDetail.jsx / DestinationDetail.jsx / PackageDetail.jsx
                                  memanggil useSlugRedirect + state "mengalihkan…"
```

**Guardrail/skrip yang diubah**
```
scripts/guardrails/verify_content_lifecycle.py  INV-CMS-01 (statik 56 cek + runtime end-to-end)
scripts/guardrails/selftest_content_lifecycle.py 11 mutasi MERAH↔HIJAU (menunggu hot-reload backend)
scripts/guardrails/_common.py   + 3 koleksi di PURGE_COLLECTIONS & cascade item_id
scripts/verify_contract.py · validate_compliance.py · verify_schema.py (prefix cvr_/ctr_/crd_)
scripts/seed_data.py            reset 3 koleksi + riwayat versi awal untuk konten demo
scripts/test_core_cms_cw3.py    POC 100/100
scripts/gate.sh                 + guard:content_lifecycle & selftest:content_lifecycle
```

---

## 🧩 SHARE-LINK JADWAL KEBERANGKATAN + perbaikan SSOT — berkas yang lahir/berubah (2026-10-28)

**Backend**
```
services/share_links.py      BARU — SSOT siklus hidup tautan publik bertoken (token, expiry, revoke,
                             delete, resolve publik 404/403/410 + catat akses). Dipakai trip_shares
                             (/track) DAN schedule_shares (/schedule) — dulu logika ini ada di 2 router.
services/schedule_share.py   BARU — cakupan (upcoming|month|range|all, batas hari WIB), query bookings,
                             allowlist field publik `public_departure`, `build_public_schedule`.
routers/shares.py            + /schedule-shares (GET/POST, /{id}/revoke, DELETE; section 'calendar')
                             + GET /public/schedule/{token} (publik, rate-limit, no-store, noindex)
routers/shares.py (lanjutan)  GET /public/track/{token} DIPINDAH dari routers/public.py (path API sama)
                             & memakai share_links.resolve_public_share — dua endpoint publik
                             share-link kini satu router; public.py turun 855 → 795 baris.
routers/public.py            lead quotation & landing kini menyimpan `phone_normalized` (Customer 360)
schemas_ops.py               + ScheduleShareCreate / ScheduleShareVisibility
services/trips.py            + apply_trip_status() — SSOT transisi status trip (POST /trips/{id}/status
                             & geofence pickup). + mark_trip_arrived() — SSOT "tiba di tujuan"
                             (arrived_at sekali + WA trip.arrived, dedupe per booking) dipakai tombol
                             Dispatch, tombol Ruang Kerja Driver & geofence. + apply_geofence() —
                             satu evaluasi geofence utk HP driver (locations.py) & device (gps.py).
                             Keputusan: geofence tujuan = DITANDAI TIBA, bukan selesai (KM nyata
                             tetap dari check-out odometer / POD).
routers/documents.py         POST /doc-assets lewat media_store + terdaftar di Media Library
                             (INV-MEDIA-03); services/doc_layout.images membaca via media_store
                             (aset lama di uploads/docs tetap terbaca).
routers/quotations.py        WA booking.confirmed dari konversi penawaran memakai get_dp_percent()
server.py                    + index schedule_shares.token (unik) & created_at
tests/test_schedule_share.py BARU — 11 test (RBAC, privasi allowlist, cakupan/WIB, filter, siklus hidup,
                             regresi /public/track)
```

**Frontend**
```
components/app/calendar/ScheduleShareDialog.jsx  BARU — dialog "Bagikan Jadwal" (daftar tautan: salin,
                                                 buka, nonaktifkan, hapus + ConfirmDialog)
components/app/calendar/ScheduleShareForm.jsx    BARU — form cakupan/armada/status/visibilitas/masa berlaku
components/app/calendar/DetailField.jsx          BARU — baris detail bersama (dulu lokal di DepartureDetailPanel)
components/app/calendar/calendarCore.js          + STATUS_SHORT_EN, statusLabel(), SHARE_STATUSES/DEFAULT
components/app/calendar/CalendarMonthGrid.jsx    + prop riskHint (dipakai ulang di halaman publik)
features/app/DepartureCalendar.jsx               + tombol `dc-share-open` (owner/ops)
features/public/PublicSchedule.jsx               BARU — halaman /schedule/:token (Daftar | Kalender)
components/public/schedule/ScheduleTable.jsx     BARU — tabel keberangkatan (kolom ikut visibility) +
                                                 kartu untuk layar < 640px; di bawah kalender
components/public/schedule/ScheduleDetailDialog.jsx BARU — detail read-only (tanpa aksi)
components/cms/SiteSettingsPanel.jsx             logo dipilih via MediaPickerDialog (INV-MEDIA-03)
App.js                                           + route publik /schedule/:token
```

**Guardrail/skrip**
```
memory/INVARIANTS.md         DIPULIHKAN (hilang saat sinkron) — diturunkan dari Guard(...) tiap penjaga
scripts/verify_state_machine.py  + SM5 geofence tiba tujuan = ditandai tiba 1× (bukan selesai)
scripts/guardrails/verify_auth_coverage.py  + allowlist GET /public/schedule/{token} (beralasan)
scripts/guardrails/verify_rbac_runtime.py   + SECTION_PROBES 'documents' (None + alasan)
scripts/guardrails/_common.py · verify_contract.py · validate_compliance.py · verify_schema.py ·
verify_data_integrity.py (INV-22 lintas jenis) · seed_data.py — registrasi koleksi schedule_shares
```

**Ronde 2 (2026-10-28) — keputusan sesuai rekomendasi**
```
routers/inbox.py · services/crm.inbox_agents   GET /conversations/agents (peran section 'inbox' dari
                                               SECTION_ACCESS: owner, ops_admin, marketing_admin) —
                                               Inbox.jsx memakainya; PATCH assigned_to divalidasi.
frontend/src/lib/tracking.js                   GTM + PostHog dipindah dari public/index.html: dimuat
                                               HANYA dari situs publik, HANYA setelah consent, tidak
                                               pernah di /app, /track/, /schedule/, /review/ atau URL
                                               ber-?token=. dataLayer: page_view (SPA), view_item,
                                               begin_checkout, generate_lead, cta_click (quotation/
                                               booking/whatsapp/phone). Fix: page_view halaman pertama
                                               utk pengunjung yg sudah setuju dulu tidak terkirim.
                                               ID override: REACT_APP_GTM_ID / REACT_APP_POSTHOG_KEY.
frontend/public/index.html                     snippet GTM/PostHog dihapus; lang="id".
components/public/ConsentBanner.jsx            banner juga muncul bila hanya GTM/PostHog yang aktif.
components/public/PublicLayout.jsx             tidak inisialisasi pelacakan di rute privat/bertoken.
```

**Ronde 3 (2026-10-28) — perbaikan audit flow pembelian · harga · armada · keuangan**
```
services/geo.py              + BUSINESS_TZ / business_date() — SSOT tanggal WIB (surcharge, promo,
                             jadwal share); schedule_share.py kini mengimpornya.
services/pricing.py          + dp_amount_for() — SSOT nominal DP (pembulatan = harga); surcharge WIB.
services/promos.py           tanggal berlaku & weekend_only dinilai di kalender WIB.
services/booking_search.py   + quote_with_promo() (promo divalidasi PER UNIT di pencarian),
                             + requote_booking() / repriced_fields() — harga ulang (approve hold &
                             reschedule) mempertahankan add-on & promo; INV-1 tetap.
services/booking_cancel.py   BARU — pembukuan pembatalan (void tagihan terbuka, refund, invoice denda
                             jujur), dipanggil sekali oleh pemenang CAS di routers/bookings.cancel.
services/trips.py            + TripStateError, assert_trip_open(), mark_vehicle_in_use(),
                             release_vehicle() — SSOT status armada/trip: unit perawatan/nonaktif/
                             terjual tak ditimpa; trip selesai/batal tak bisa dihidupkan; fee unik.
services/availability.py     + named_lock() generik (vehicle_lock/driver_lock memakainya).
services/documents.py        + invoice_paid_portion() — alokasi pembayaran per invoice.
services/finance_automation  rekonsiliasi & sync per alokasi, lewati void; maintenance hanya `done`.
services/reports.py          summary() memfilter periode.
services/notifications.py    hold dgn bukti DP pending tidak dihanguskan (notif "verifikasi terlambat");
                             hold hangus melepas kuota promo.
schemas.py                   + APIModel (allow_inf_nan=False, |angka| ≤ MAX_NUMBER) — basis semua model.
server.py                    + handler TripStateError→400, OverflowError→400, 422 aman-JSON; index
                             unik driver_fee_entries.trip_id.
routers/*                    invoices (transisi + batas nominal), settings (PATCH merge pricing_*,
                             tolak Infinity), bookings (confirm guard, reschedule reprice, cancel CAS),
                             dispatch/driver (guard status, origin geo), vehicles/maintenance (odometer),
                             payroll/driver_fees (CAS & lock).
frontend BookingRescheduleDialog  + opsi "Hitung ulang harga"; Finance.jsx status invoice dari next_status.
tests/test_flow_fixes.py     BARU — 22 test regresi (fungsi murni + API/race paralel).
scripts/guardrails/verify_price_master.py  mengenali basis model APIModel.
```

**Ronde 4 (2026-10-28) — audit sopir, fee → keuangan, UI booking**
```
routers/booking_lifecycle.py BARU — setujui/tolak/selesai + reprice-preview (dipindah dari bookings.py)
services/booking_flow.py     + emit_booking_confirmed() (SSOT WA confirmed), pending_proof()
services/trips.py            + _FORWARD/TRIP_LABEL, assert_trip_state, notify_ops (notifikasi in-app tiap
                             update sopir), _on_trip_started (booking ongoing + WA enroute di SEMUA jalur),
                             save_pod (POD = bukti saja), reassign_trip_driver; finalize idempoten & menolak
                             trip standby (kecuali force) / odometer mundur
services/driver_fee_ledger.py BARU — akrual fee per trip, pelunasan FIFO, backfill data lama, proteksi
                             expense otomatis
services/payroll*.py         payroll tak membayar ulang trip ber-fee; rekap per sopir memuat fee
services/finance_automation  arus kas basis kas; laba per unit dari trip selesai
services/pricing.py          surcharge akhir pekan/libur PER HARI sewa
services/documents.py        item invoice = price_breakdown
services/events.py · geo.py  tanggal ISO di template notifikasi/WA → "28 Okt 2026 16.00 WIB" (fmt_wib)
routers/trips.py             scope sopir (trip sendiri), ?active=true + konteks booking
schemas_*.py                 semua model memakai APIModel (tolak Infinity/NaN)
frontend lib/statusLabels.js BARU — SSOT label/warna status booking, trip, pembayaran (paymentState)
frontend Dispatch.jsx        badge diterima sopir/tiba, tombol per fase + "Selesaikan" eksplisit
frontend DriverTaskCard/DriverWorkspace/DriverCheckin  aksi mengikuti fase, tugas batal tetap terlihat
frontend GpsTracking.jsx     trip aktif + segar 30 dtk; lib/mediaKind.backendHref utk tautan POD/bukti
tests/test_flow_fixes_r2.py  BARU — 12 test regresi ronde ini
```

**Ronde 5 (2026-10-28) — audit pengiriman dokumen, cetak & otomasi WhatsApp/OpenWA**
```
services/whatsapp.py         phone_variants (1 nomor = 1 percakapan), dedupe pesan masuk, cooldown balasan
                             otomatis (WIB), coba-ulang pesan gagal (retry_failed/resend_message), timeout
                             connect OpenWA 4 dtk
routers/whatsapp.py          /wa/webhook publik hanya Meta Cloud
routers/inbox.py             POST …/messages/{mid}/retry (tombol "Kirim ulang")
services/automation.py       rule baru (instruksi DP, hold hangus, bukti DP masuk/ditolak) + sync_system_rules
services/booking_flow.py     payment_note + emit_booking_confirmed dipakai payments/quotations/rombongan
services/notifications.py    overdue_reminder_due (WA tagihan bertahap), keberangkatan sekali per jadwal
services/documents.py        fdate WIB, kind_label/invoice_items (denda), issuer_of (penanda tangan),
                             paid_upto (kwitansi), OPEN_STATUS, naskah LUNAS/catatan
services/doc_script.py       CANCEL_FEE_SCRIPT (naskah invoice denda)
services/numbering.py        generate() melewati nomor yang sudah terpakai (_TAKEN_IN)
services/calendar_export.py  WIB, escape, nama perusahaan; routers/bookings._period_query (bulan WIB)
services/exporter.py         invoice_xlsx rinci & numerik; quotation_pdf nama perusahaan + tanggal ID
services/analytics.py        KPI BI memasukkan biaya perawatan selesai (= Laporan Keuangan)
services/pdf_layout.py · payroll_*.py · driver_report.py   escape teks pengguna di PDF
routers/documents.py         validasi tabel/section layout (422, bukan PDF 500)
routers/invoices.py          mutex + tolak tagihan tumpang-tindih, caption WA, void/refund ditolak
frontend lib/vehicleTypes.js BARU — SSOT label tipe armada (= backend VEHICLE_TYPE_LABELS)
frontend lib/apiError.js     BARU — detail galat API (string/array Pydantic) → teks Indonesia
frontend components/documents/layoutDiff.js · docErrors.js  BARU — simpan layout hanya selisih (pewarisan
                             __default__ tetap jalan); NumberingPanel tak lagi crash
frontend Inbox.jsx           status "Gagal" + tombol "Kirim ulang"
tests/test_wa_docs_fixes_r3.py BARU — 21 test regresi ronde ini
```

**Ronde 6 (2026-12-16) — kalender multi-hari**
```
services/schedule_share.py   overlap_filter() — SSOT "booking memakai unit di periode" (kalender, ekspor, share-link)
routers/bookings.py          _period_query memakai overlap_filter
frontend calendarCore.js     spanDayKeys, bucketByDay, segPrefix/segTitle, overlapsRange
frontend CalendarMonthGrid · DayListPanel · DepartureCalendar · PublicSchedule   chip per hari + grup harian
tests/test_calendar_multiday_r6.py BARU
```

**Ronde 6b (2026-12-16) — audit data putaran 2 (R2 relasi/siklus hidup, R3 keamanan, R5 kunci)**
```
services/booking_cancel.py   apply_cancel_effects() — SSOT efek anak batal (void invoice, sub-charter, tautan lacak)
services/availability.py     assert_vehicle_bookable() + BLOCKED_VEHICLE_STATUSES (SSOT lifecycle armada);
                             named_lock: lock ber-PEMILIK (release hanya oleh pemiliknya)
services/rbac_scope.py       driver_trip_scope() — trip & armada aktif milik sopir (locations, gps)
services/maintenance.py      strip_costs() — proyeksi perawatan tanpa biaya utk sopir
services/segments.py         _clean_criteria() — kriteria hanya skalar; regex di-escape
routers/booking_public.py    _booking_by_token() — token wajib & compare_digest
routers/public.py            lead-ads wajib LEAD_ADS_WEBHOOK_SECRET (deploy: compose, install, update.sh)
tests/test_audit_fixes_r6b.py BARU
services/finance.py          refresh_payment_status() — status bayar tanpa menimpa paid_amount (R4-03)
services/trips.py            sync_trip_revenue() (R4-28); MAX_TRIP_KM (R4-22)
services/xlsx_safe.py BARU   defuse_formulas(wb) — dipanggil sebelum setiap wb.save() ekspor (R4-30)
services/campaigns.py · conversions.py   klaim atomik sebelum kirim (R4-20)
```

**Ronde 6c (2026-12-16) — booking multi-unit satu transaksi (permintaan klien, desain audit R5)**
```
services/booking_groups.py BARU  create_group (saga + idempotensi + kunci armada→sopir), derive_group,
                                 plan_allocation (DP dulu → berangkat paling awal), record_group_payment
                                 (rencana disimpan → diterapkan via payments_core), evaluate_dp_gate (serentak),
                                 cancel_group, availability_matrix, sweep (scheduler), groups_with_money
services/payments_core.py BARU   record_payment(notify, promote, extra) — inti POST /payments dipindah ke sini
routers/booking_groups.py BARU   /api/booking-groups[...]
routers/bookings.py              POST /bookings/group = pembungkus create_group
routers/payments.py              anak grup → 409
services/notifications.py        penyapu hold sadar grup (grup ber-uang utuh; satu notifikasi/WA per grup)
frontend GroupBookingDialog (tulis ulang) · features/app/BookingGroupDetail.jsx BARU · App.js rute
         bookings/groups/:groupId · BookingListParts (GroupPill tertaut) · Bookings (filter Multi-unit)
         · lib/bookingRules.canPay (anak grup → tidak)
tests/test_booking_groups_r6.py BARU
```

**Ronde 7 (2026-12-16) — perbaikan audit menyeluruh (6 domain; rinci `docs/audit/perbaikan/*.md`)**
```
KEUANGAN     services/finance_controls.py   pemisahan tugas (S-11), rekening master sopir, refund bertahap,
                                            koreksi/pembalik pembayaran (L-18), saldo kas awal (L-20)
             frontend FinanceRefunds.jsx    antrean refund (keputusan → transfer + bukti)
OPERASIONAL  services/ops_integrity.py      trip aktif unik per booking (L-43), snapshot nama/koordinat aktif
                                            (L-63), cancel_fields seragam (L-68), validasi tanggal bisnis (L-49)
             services/geo.parse_input_dt    waktu tanpa zona = WIB (L-50); frontend lib/wibTime.js
KEAMANAN     services/session_tokens.py     token sesi ter-hash (S-07); services/security_setup.py (migrasi
                                            hash sesi, vault WA, peran aset dokumen); services/http_guards.py
                                            (batas body, header keamanan, IP tepercaya); services/privacy.py +
                                            routers/governance.py (UU PDP: ekspor/anonim, retensi OFF);
                                            routers/uploads_private.py (POD terautentikasi); lib/authedMedia.js,
                                            CustomerPrivacyActions.jsx, PrivacyGovernancePanel.jsx
MASTER/PESAN services/master_data.py        unik pesan WA & percakapan, sopir↔akun (S-10), arsip master (L-60/61)
             services/statuses.py           KAMUS status SSOT (L-64) ↔ frontend lib/statusLabels.js
             scripts/migrate_master_identity.py  normalisasi identitas pelanggan (DRY-RUN, L-59)
MULTI-UNIT   services/group_ops.py          batal sebagian + realokasi (H-10), jadwal ulang grup (H-14), active_op
             services/group_docs.py         invoice grup (H-07) & kwitansi per penerimaan (H-06, meterai)
             services/group_public.py       token grup HMAC + halaman publik + bukti grup (H-11);
                                            frontend features/public/GroupStatus.jsx
             services/payments_core.post_group_line   baris grup crash-safe (tulis baris → $inc sekali)
INFRA        services/migrations.py (schema_migrations, L-79) · services/relations.py (registri relasi, L-75)
             services/integrity_monitor.py + routers/integrity.py (pemantau invarian uang, L-80)
             deploy/restore_test.sh · deploy/enable_replset.sh (opsional K-13) · backup offsite terenkripsi
             .github/workflows/backend.yml + .github/CODEOWNERS (L-81) · memory/BUG_REGISTRY.md
Enum payments.cash_effect = in | out | none (non-kas: PPh 23, realokasi grup; False = data lama).
Tes: backend/tests/test_fix_{keuangan,operasional,keamanan,master,grup,infra}.py
```

**Ronde 7 putaran 2 (2026-12-16) — sisa temuan (rinci `docs/audit/perbaikan/{keuangan2,grup2,keamanan2}.md`)**
```
KEUANGAN     services/payments_core.py      L-72: tulis baris pending → $inc sekali (applied_payments) →
                                            applied; sweep_pending (scheduler) menyelesaikan/mengompensasi
             services/customer_credits.py   kredit pelanggan dari lebih bayar (apply/refund) — L-18
             services/booking_groups.reverse_group_payment   pembalik penerimaan grup (L-18)
             services/driver_fee_ledger.py  pembalik/penyesuaian/transfer fee sopir (L-27)
             services/documents.record_allocation   buku alokasi invoice append-only (L-32)
             services/finance.CASH_PAYMENTS_BASE/CASH_DATE_EXPR   SATU definisi pemasukan kas utk
                                            Ringkasan, Analitik, Payroll, Laba-Rugi, Arus kas
             routers/finance._adjust_group_child   penyesuaian tagihan anak grup (L-18 sisa)
             scripts/migrate_money_ints.py  uang float → integer (DRY-RUN bawaan, --apply)
MULTI-UNIT   services/group_integrity.py    INV-G1..G16 + validator $jsonSchema (H-20)
             scripts/guardrails/verify_group_writers.py   INV-GROUP-01: penulis koleksi grup satu pintu
             booking_groups.extend_hold · possible_duplicates · reports.txn_vs_units
KEAMANAN     services/mfa.py (TOTP owner, bawaan OFF) + frontend components/app/AccountMfaPanel.jsx
             services/audit.py rantai hash + GET /api/audit-logs/verify (S-13)
             services/ratelimit.allow_db (koleksi rate_limits, S-18) · http_guards.AccessLogRedactor (S-17)
             GET/POST /api/bookings/{id}/public-link[/rotate] (S-12) · docker network data/wa (S-09)
INFRA        services/migrations.m_unique_small_keys + integrity_monitor.REQUIRED_UNIQUE (L-29 sisa)
Tes: backend/tests/test_fix_{keuangan2,grup2,keamanan2,merge_r2}.py
KEUANGAN 23/12  services/revenue.py           SATU sumber pendapatan & biaya semua layar (settled|cash|accrual),
                                              DP ditahan, jembatan kas ↔ pendapatan. Jangan menjumlah `payments` sendiri
             services/finance_controls.py   assert_open (kunci bulan) + transaction_date (tanggal mundur) — panggil
                                              sebelum menulis pembayaran/biaya bertanggal
             components/app/finance/        ProfitLoss, YearlyRecap, RulesDialog, CustomerCredits, PaymentDateDialog,
                                              useMonthList
```
