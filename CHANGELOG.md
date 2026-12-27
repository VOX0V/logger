# Changelog

## 0.5.10

- Export: all YAML settings in one zip (shared ones for administrators).
- Breakdown: columns (section, group, label, source, hidden) and extra lines set in `breakdown.yml`.
- Reports: PDF line thickness set in `reports.yml`.
- New login page layout; remaining French messages translated.

## 0.5.9

- Logbook footer dates: one month list per sheet (`labels.months_left`, `labels.months_right`).
- Logbook footer drawn as one thick box without inner vertical lines.
- Line thickness and thick line colour set in the layout file (`lines:`).

## 0.5.8

- Cleanup: unused code removed, comments, messages, tests and documentation translated to English.
- Static file URLs carry a version fingerprint, so no cache purge is needed after an update.
- Logbook month names and the period label are now in English in the default layout.
- `docker-compose.yml` uses the published image.
- New tests for pages, reference data, raw and work data, profiles, journal and status API.

## 0.5.7

- Import and conversion tests rewritten; PDF, report settings and header tests added.

## 0.5.6

- Logbook totals tests rewritten; report and layout tests added.

## 0.5.5

- Tests re-enabled and updated; flight number matching now reads misc_flight_number.

## 0.5.4

- Monthly report settings in <user>_reports.yml. A flight with no landing no longer counts one.

## 0.5.3

- Logbook header rows and totals block configurable in logbook_layout.yml; line breaks in header labels.

## 0.5.2

- Logbook headers, columns, totals and footer are now read from logbook_layout.yml (web and PDF).
- Added cross-country Co-Pilot columns and a single Instruction column.

## 0.5.1 — Simpler status API, ports, icon

- **Status API**: no more token. Disabled by default; `STATUS_API=true` in `.env` enables it. Still served only on port 8001 (404 on 8000). `STATUS_API_TOKEN` and its 401/journal event are gone.
- **Compose**: ports `8000:8000` and `8001:8001`; `LOGGER_BIND`, `LOGGER_PORT`, `STATUS_BIND` and `STATUS_HOST_PORT` removed. An optional `image:` line (commented) points to the published image. `tests/test_deploy_files.py` updated accordingly.
- **Icon**: new logo (`static/logo.svg`, `icon-512.png`, `icon-192.png`, `icon-180.png`) shown left of "Logger" in the header; clicking it opens the logbook. Used as favicon and apple-touch-icon. These files are readable cross-origin (`Cross-Origin-Resource-Policy: cross-origin`) so they can be used as the Homepage widget image.
- `.env.example`: `COOKIE_SECURE=0` is documented for direct HTTP access on the LAN.
- `SECURITY.md`, README and the model document updated. Tests were neither run nor extended.
- `VERSION` is now 0.5.1.

## 0.5.0 — Security hardening and read-only status API (port 8001)

- **Status API**: `GET /api/status` on a dedicated port (8001), read-only, disabled unless `STATUS_API_TOKEN` (32 characters minimum) is set, `Authorization: Bearer` token. It returns the version, process uptime, account counts, number of flights and total hours (the `total`, `single_engine`, `multi_engine` and `ifr` measures of the Graph files, summed over all accounts), the date of the last flight, the last import and the last conversion (from the journals), and security counters (last login, failed logins and alerts over 24 h). No user name or flight detail is returned. Result cached for 30 s. The two ports are separated by the application: on 8001 only this route exists, on 8000 it answers 404. Do not route 8001 through the proxy or tunnel.
- **Journal**: a login attempt on an unknown account no longer records the typed text (it may be a password typed in the wrong field) but a short `unknown:<hmac>` tag.
- **Last administrator**: the check and the change (role, deactivation, deletion) now run in one locked SQLite transaction; two admins can no longer remove each other's rights at the same time.
- **Temporary password**: while it has not been changed, the profile actions (email, identity, qualifications, license image) are refused by the server.
- **Recovery CLI**: `manage.py activate <user>`, `manage.py set-role <user> <admin|user>`, `manage.py purge-deleted --days N [--dry-run]`.
- **HSTS** is sent whenever `HSTS_ENABLED=1`, also behind a TLS-terminating proxy (the app sees plain HTTP there).
- **Secrets**: `SECRET_KEY_FILE`, `ADMIN_PASSWORD_FILE`, `STATUS_API_TOKEN_FILE` read the value from a file.
- **Proxy**: a warning is logged once when `X-Forwarded-For` arrives while `TRUSTED_PROXIES=0`; `.env.example` explains how to count proxies.
- `Dockerfile` exposes 8001 (second gunicorn bind); `docker-compose.yml` publishes it on `STATUS_BIND` (127.0.0.1 by default).
- `SECURITY.md` brought up to date (it still said 0.2.0). `CLEAR` still asks for the typed confirmation only (decision kept).
- Not done: pinning the base image and the GitHub actions by digest. Tests were neither run nor extended for these changes.
- `VERSION` is now 0.5.0.

## 0.4.9 — Totals block of the left page follows the model (no vertical lines between Signature and Date)

- **Logbook, screen and PDF** (left page): in the totals block, columns A to F no longer have vertical lines between the empty cell, column D and the date cell, nor between "Signature", column D and "Date". The vertical line between the date cell and the GRAND TOTAL, the outer left border and the thick lines are kept. Column D has no horizontal line under it; the lines above "Signature" and "Date" are kept.
- Screen: classes `bl0`, `br0`, `bt0`, `bb0` (no left/right/top/bottom border) on those cells. PDF: the grid of the left sheet is drawn in two parts (data and header rows; totals from column G) plus the two lines above "Signature" and "Date".
- `VERSION` is now 0.4.9.

## 0.4.8 — Left page of the logbook (screen and PDF) and shipped graph file

- **Logbook, screen**: the left page now has the thick right border (class `outer-right` on the last single-engine column: header, data rows, totals, footer).
- **Logbook, screen and PDF**: "Page Totals", "Totals forwarded" and "Totals to date" are centered and underlined; "Signature" and "Date" are centered (in the PDF the three labels are `Paragraph` cells).
- **Graph**: the shipped `graph/10_hours.yml` no longer depends on `time_flight_decimal`: hours are the sum of the `time_se_*` and `time_me_*` columns (single-engine and multi-engine measures follow the same columns). `ifr` uses `time_ifr`, the departure chart uses `location_departure_code`. The day/night charts stay removed. A copy edited in the Graph page (appdata) still takes precedence over this file.
- Frames and merges between the totals cells were not changed.
- `VERSION` is now 0.4.8.

## 0.4.7 — Graphs follow the renamed entities; the journal is split into an import log and a conversion log

- **Graph**: the charts read the new entity names again. `graph.py` now uses `date_year` and `date_month` for the year, month and year-month groupings. In `graph/10_hours.yml`: `flight_time` → `time_flight_decimal`, `ifr` → `time_ifr`, `departure_code` → `location_departure_code`, `engines` → `aircraft_engine` (values `single` / `multi`).
- **Graph**: the "Day and night per year" chart and its `day` / `night` measures are removed.
- **Data page**: the "Journal" row is removed. The Import row has an **Import log** button and the Convert row a **Conversion log** button.
- The journal page is split in two: `/journal/import` (imports) and `/journal/convert` (conversions). Cancelling an import or a conversion returns to its own page. `/journal` redirects to the import log.
- `VERSION` is now 0.4.7.

## 0.4.6 — After a Clear nothing is left in the databases; the columns come back with an import or a conversion

- After a **Clear** the raw and work databases only hold their technical columns: no data column and no row. The Data and Work data pages show no column at all until something is imported or converted.
- The data columns are created when an import is **validated** or when a conversion is **validated** (not when the review page is opened, and not at login any more). Cancelling a review leaves the databases as they were.
- The raw and work grids only show the columns that exist in their table; the review pages still show the configured columns.
- `config.load_data_view` / `load_logbook_view` take `existing_only` (True by default); `converter.engine.build_logbook` takes `sync_schema` (the review passes False).
- `init_user_db` no longer adds the data columns (the tables are created with their technical columns only). Saving the Raw DB / Work DB settings still creates the chosen columns at once.
- `VERSION` is now 0.4.6.

## 0.4.5 — Clear starts again from zero

- **Clear** (raw data and work data) no longer only deletes the rows: the database file is deleted (columns and content) and recreated empty with the current structure, and the journal of that database is cleared (imports for the raw data, conversions and their saved states for the work data). A review waiting in the temporary database is dropped too.
- This also fixes the error after clearing with 0.4.4: the old tables kept their former column names (`id`, `created_at`...). Clear now rebuilds them with the technical names.
- `VERSION` is now 0.4.5.

## 0.4.4 — Technical columns are entities (prefix + name)

- Every technical column of the raw data (`users` table) and of the work data (`logbook` table) now has a name of the form prefix + name and is an entity of the **technical** group of the entities database:
  - raw: `technical_raw_id` (key, was `id`), `technical_import_date` (was `created_at`), `technical_modification_date` (was `updated_at`), `technical_import_source` (was `import_source`), `technical_import_profile` (was `import_profile`);
  - work: `technical_work_id` (key, was `id`), `technical_raw_id` (was `raw_id`: the raw row a work row comes from), `technical_import_date`, `technical_modification_date`, `technical_import_source`.
- The six technical entities (`technical_raw_id`, `technical_work_id`, `technical_import_date`, `technical_modification_date`, `technical_import_source`, `technical_import_profile`) are in the shipped `importer/entities.yml`, so a new entities database contains them. The entities of the technical group are never offered as ordinary data columns: the technical columns above take their place.
- **No migration of existing databases**: delete the raw and work data (and the entities database if you want it seeded again with the technical entities) and import again. An entities database that already has technical entities of its own keeps working; add `technical_raw_id` and `technical_work_id` to it from Data > Entities.
- The grids and the pages still exchange the row key under the name `id` (mapped to the key of each table), so the browser side is unchanged.
- Location and aircraft databases are not concerned for now.
- `VERSION` is now 0.4.4.

## 0.4.3 — Import: no comparison between the lines of a file

- The lines of an imported file are compared with the raw data **only**, never with each other: the same line can appear several times in a file (several identical flights the same day on the same machine) and nothing is flagged or ignored because of it. 0.4.2 wrongly treated such lines as duplicates of one another.
- A file line that looks like a database flight (identical or different) now comes with a choice per line: **Ignore**, **File** (take the file's values; only for “similar but different” lines) or **Add** (add it as a new flight). Pre-selected: **Add** for a line that is not the first one matching the same database flight, otherwise **File** when it only fills empty fields, otherwise **Ignore**. “Ignore all / File for all / Add all” buttons on each list.
- Lines with no match in the raw data are still added; nothing is written to the raw data before **Validate import**.
- Journal: an import entry also records how many lines were added by choice (`added_by_choice`); cancelling an import still removes only the rows it added.
- `merge.plan_review` no longer takes the staged lines of the same import into account; its entries carry `repeat` instead of `dup`.
- `VERSION` is now 0.4.3.

## 0.4.2 — Review before import and conversion, journal, no more duplicates

- **Import** no longer writes into the raw data directly. The rows of the file go into a temporary database (`<user>_temp.db`) and a review page lists: the flights **to be added**, the flights **already present** (ignored) and the **similar but different** flights, with a choice **line by line** (keep the database line, or take the file line). Nothing reaches the raw data until **Validate import**. Pre-selected: the file when it only fills empty fields, the database when the two disagree.
- **Convert** works the same way between the raw data and the work data: added rows, identical rows (ignored), rows that differ from the work data (keep the work data or take the rebuilt row, line by line) and rows only in the work data (keep or delete). Manual changes in the work data are no longer erased without a choice.
- The temporary database is deleted on validation, on **Cancel**, when a new import or conversion replaces it, and as soon as another page is opened.
- **Journal** (Data > Journal): every validated import and conversion is recorded. An import can be cancelled (the rows it added are removed from the raw data, nothing else); a conversion can be cancelled (the work data goes back to its state before the conversion, from a copy saved in `journal/`).
- The number of journal entries kept is set in `appdata/journal.yml` (`max_imports`, `max_conversions`, 10 by default; shipped as `defaults/journal.yml`).
- New system column `raw_id` in the work data (id of the raw row a work row comes from). Work rows created before 0.4.2 have none: at the first conversion they are paired with an identical rebuilt row, otherwise they appear under “only in the work data”.
- `merge.plan_review` (one entry per file line) added beside `plan_merge`; `converter.engine.build_logbook` splits the in-memory conversion from the writing. `refresh_logbook` still exists for direct use.
- The tests that import or convert through the web pages go through the review page now and have not been updated yet.
- `VERSION` is now 0.4.2.

## 0.4.1 — Logbook table aligned on the model, not editable on the page, PDF margin and centering

- **Logbook table** (page and PDF) now follows `logbook.xlsx`: header on 4 lines (group titles merged on 2 or 3 lines, year on the third line, Month/Day/Type… on the fourth), totals merged as in the model (A:C empty, D alone, E:F date, G:I “GRAND TOTAL”, J label; Signature A:C, Date E:F, grand total G:I) and a boxed footer row made of separate cells (“Page :”, number, “Period from:”, date, “to:”, date, e-mail), bold, labels on the right and values on the left.
- **Dates** of the totals and the footer are written in French as in the model: 5 juin 2013.
- **Logbook page**: the cells of the table can no longer be edited from the page (the editing will be redone later). The Data > Logbook grid is unchanged and still edits cells.
- **PDF**: a 2 u margin (`margin_outer_u`) on the left of the left sheet and on the right of the right sheet, so the outer vertical line of the table is no longer cut by the page edge. It is taken from the gutter of the same sheet, so each sheet still totals 1100 u.
- **PDF**: the table is centered vertically on the page (`center_vertical`, with `offset_top_u` as a fine adjustment).
- **Breakdown**: the license image now sits in the photo area at the top of the left box (above the phone number and e-mail), on the page and in the PDF, instead of at the top left of the title.
- `VERSION` is now 0.4.1.

## 0.4.0 — Data page reorganised, license image

- **Data page**: every button has the same size (150 px wide) and the “Convert Data” button stays green at that size. The “Roles” button is removed (the page and `roles.yml` remain). The “App Data” section is gone: import, edit, export and clear of the locations and aircraft types are now on the “Location DB” and “Aircraft DB” rows of “Databases”, before and after the settings button. “Logbook” and “Breakdown” are grouped in a new “Data view” section, and a “Data audit” section with the Audit button follows it.
- **Menu**: the Audit button leaves the top menu (it is on the Data page).
- **License upload** (My account): a JPG or PNG image (5 MB at most, checked on its content) is kept in the user's folder and shown at the top left of the Flight time breakdown page. It is not added to the PDF.
- `VERSION` is now 0.4.0.

## 0.3.4
- Audit: rows marked "empty" are skipped; airport code and simulator checks refined. Manual "Add a flight" form.

## 0.3.3
- All exports grouped under Export; new monthly report by month, year and aircraft type.

## 0.3.2
- Simpler navigation: Data and Export hub pages; all settings under My account.

## 0.3.1 and 0.3.0
- Flight time breakdown page and PDF, licence and qualification tracking. One set of widths and heights (in u) for the web page and the PDF. Layout file format changed (not compatible with 0.2.x files).

## 0.2.2
- Data integrity fixes: column renaming and imports never drop columns, case-insensitive account uniqueness, safer flight merging and Excel export, atomic writes of configuration files.

## 0.2.0
- Security release: no default credentials, CSRF protection, secure and revocable sessions, login rate limiting, password policy, security headers and log, upload safeguards, non-root container, dependency audit in CI.
