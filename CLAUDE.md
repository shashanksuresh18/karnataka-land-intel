# Karnataka Land Intelligence (Personal Local Stack)

## Purpose & Scope
- Single-user, local-first land investment intelligence system for Karnataka (not a commercial product).
- Focus exclusively on **plots and land** (no apartments/societies).
- **Active Pilot Scope (V1):** Two taluks only:
  1. **Hoskote Taluk** (Bengaluru Rural District)
     - District rename alias: Bengaluru Rural District was renamed **Bengaluru North District** (July 2, 2025). Match BOTH `Bengaluru Rural` / `Bangalore Rural` AND `Bengaluru North` (district level only — do NOT confuse with Bengaluru North *taluk* in Bengaluru Urban or the GBA City Corporation).
     - Hoblis: Kasaba, Sulibele, Anugondanahalli, Jadigenahalli, Nandagudi
     - Planning Authorities to track: Hoskote Planning Authority (`HPA`, `hoskote.tpa.gov.in`) vs. `STRR_LPA` (carved-out 51 villages, 2016 notification)
     - Watchout: Verify district (`Bengaluru Rural` vs. `Bengaluru Urban`) — marketed "Hoskote" addresses and 16 Bidarahalli-hobli villages cross district lines. Watch `Hoskote`/`Hosakote` spelling variants.
  2. **Mandya Taluk** (Mandya District)
     - Hoblis: Kasaba, Basaralu, Keragodu (alias: Keregodu), Dudda, Kothathi
     - Planning Authority: Mandya Urban Development Authority (`MUDA_MANDYA`, `mandya.uda.gov.in` — NEVER confuse with Mysuru's MUDA).
- **Schema Scope:** Must support all Karnataka districts (`district -> taluk -> hobli -> village -> sro`) for lazy expansion later. Load K-RERA statewide for macro/delay context, but focus pricing, SRO parsing, and comps tightly on Hoskote and Mandya taluks.
- **UI rule (Milestone 6B+):** Data pipeline and verification first. A **local-only Streamlit UI** (`app.py`) is permitted. No cloud deployment, no paid APIs, no React, FastAPI or other UI or server unless explicitly instructed.
  - The UI never writes to DuckDB: one short-lived `read_only=True` connection per query, never a persistent one, so loaders can still run.
  - No valuation maths in `app.py`: it calls `pipelines/07_lookup_parcel.py` and `pipelines/10_generate_screening_brief.py`, and reads existing views.

## Tech Stack
- Python 3.11+, local virtual environment (`.venv`).
- **DuckDB** (`data/land_intel.duckdb`) with `spatial` extension as the single embedded database.
- Zero paid cloud services, zero hosted DBs, zero metered LLM APIs.
- Local drop-folder workflow for manually downloaded government PDFs (ECs, RTCs, Conversion Orders, SRO PDFs).

## Directory Structure
- `data/land_intel.duckdb` — single-file database (tables + spatial views)
- `data/raw/sro_guidance_pdfs/hoskote/` — Hoskote SRO official PDF(s) (`data/raw/sro_guidance_pdfs/hoskote/Hoskote.pdf`)
- `data/raw/sro_guidance_pdfs/hoskote_2017_18/` — 2017–18 Hoskote rates, third-party copy (`data/raw/sro_guidance_pdfs/hoskote_2017_18/Hosakote_2017_18.pdf`)
- `data/raw/sro_guidance_pdfs/mandya/` — Mandya SRO official PDF(s) (`data/raw/sro_guidance_pdfs/mandya/Mandya.pdf`)
- `data/raw/k_rera_parquet/` — downloaded K-RERA Parquet snapshots
- `data/raw/docs_inbox/` — drop folder for ECs, RTCs, Conversion Orders, 11E sketches, brochures
- `data/geo/` — GeoJSONs (NH-75, NH-275, STRR, KIADB nodes, lake/rajakaluve buffers)
- `data/ground_truth/` — CSV/YAML of manual broker quotes, asking captures & site visits
- `pipelines/` — modular, idempotent Python ingestion & verification scripts
- `sql/` — schema DDL and analytical SQL views
- `app.py` — local-only, read-only Streamlit dashboard (settings in `.streamlit/config.toml`)

## Unit Conversion Rules (NEVER Approximate)
- `1 acre = 40 guntas = 4,046.86 sq m = 43,560 sq ft`
- `1 gunta = 101.17 sq m = 1,089 sq ft`
- `1 hectare = 2.471 acres ≈ 98.84 guntas` (NOT 100 guntas)
- `1 sq m = 10.7639 sq ft` (exact) — use `10.764` when replicating statutory fee math per Mandya 2023–24 Annexure-1 Note #15
- Always normalize comparison metrics to BOTH `rate_per_sqft` (for sites/plots) and `rate_per_acre` (for agricultural parcels), while keeping `raw_rate_value` and `raw_rate_unit` untouched for auditability.

## The 4 Land Categories (Separate Pricing & Legal Logic)
1. `AGRICULTURAL`
   - Pricing: per acre / per gunta; drivers: road width/frontage, water, master-plan greenbelt/agricultural zone vs. yellow-zone proximity.
   - Legal checks: Bhoomi RTC (Pahani), Mutation Register (MR), PTCL/SC-ST grant check, 11E/Phodi/Akarbandh sketch, EC continuity (post-Apr 2004).
2. `DC_CONVERTED`
   - Pricing: per sq ft / per gunta; drivers: corridor access, conversion purpose, approach road.
   - Legal checks: Section 95 NA Conversion Order, alienation sketch, master-plan zone match, EC continuity. Note: Conversion order alone does not guarantee layout sanction!
3. `GP_ESWATHU`
   - Pricing: per sq ft; drivers: village boundary (gramatana) proximity, road access, loanability.
   - Legal checks: e-Swathu Form 9 & Form 11B, verification against planning authority (HPA/STRR_LPA/MUDA_MANDYA) to detect unapproved revenue layouts on AG-zone land.
4. `RERA_PLOTTED`
   - Pricing: per sq ft; drivers: authority sanction (HPA/STRR_LPA/BMRDA/DTCP/MUDA_MANDYA), road widths, amenities, net usable ratio.
   - Legal checks: K-RERA registration ID & phase, original vs. revised completion delay, complaints/mortgages, promoter MCA21 SPV/director DIN check, EC/release certificate.

## Karnataka Statutory Pricing Rules (Encode in SQL Views)
- **Guidance Value Baseline:** Current SRO gazetted baseline is the **2023–24 revision** (effective `2023-10-01`, superseding `2019-01-01` rates). Always store `effective_date` and `source_pdf` so historical (2019) and future revisions stack cleanly for trend analysis.
- **Section 95(2)(vi) Rule (KLR Act):** An NA conversion order does not by itself raise guidance value until the land is put to actual non-agricultural use.
- **Stamp Duty & Closing Costs (effective Aug 31, 2025, Notification No. RD/46/MNMU/2025):**
  - Base value = `GREATEST(declared_consideration, guidance_value)` (undervaluation can trigger Sec. 45(A)(1) Karnataka Stamp Act referral to DC).
  - Standard resale/plot rate: `5%` stamp duty + `10%` cess on duty (`0.5%`) + surcharge on duty (`2%` urban = `0.1%`, OR `3%` Gram Panchayat = `0.15%`) + `2%` registration fee (raised from 1% on Aug 31, 2025).
  - Totals: **`~7.60%` urban**, **`~7.65%` Gram Panchayat**. *(Re-check official notification before any actual transaction.)*
- **Tax Safe-Harbor Flag:** Flag any deal where `guidance_value > declared_price` by more than `GREATEST(50000, 0.10 * declared_price)` (Income-tax Act threshold — flag for CA review; verify current threshold and never give tax advice).
- **Under-Declaration Reality:** Kaveri EC declared values represent the *legal white-component floor*, NOT necessarily full market consideration. Portal asking prices represent the *inflated ceiling*.
- **Village ID Mismatch & Crosswalk Key:** Kaveri 2.0 village codes do NOT match Bhoomi village codes. Always resolve joins via `locations_crosswalk`, key uniquely by **`(district, taluk, hobli, village_canonical)`** (multiple village names repeat across hoblis in Hoskote), and flag fuzzy matches for manual review.

## Jurisdiction-Split Annexure-1 Rules (2023–24 Gazette, eff. 2023-10-01)
- **Mandya SRO (Rest-of-Karnataka Annexure-1 — excludes Bengaluru Urban, Bengaluru Rural, Ramanagara, Mangaluru City/Taluk, Mulki, Udupi, Mangaluru District):**
  - **Agricultural land OR converted undeveloped land, `<= 5 guntas` (inclusive)** (Note 1(A), printed p. 3): full applicable site rate OR agri rate converted to per-sqm (whichever is higher). Bands on printed pp. 3-4 were checked against the page images; re-check visually before a real transaction, because the text layer there is garbled.
  - Converted, undeveloped land *inside* municipal / town panchayat limits (CVC Rules 2003, Rule 6(2)(a)):
    - `> 5 to 7.5 guntas`: `70%` of site rate (or agri/sqm, higher).
    - `> 7.5 to 10 guntas`: `65%` of site rate (or agri/sqm, higher).
    - `> 10 to 20 guntas`: `60%` of site rate (or agri/sqm, higher).
    - `> 20 to 40 guntas (1 acre)`: `55%` of site rate (or agri/sqm, higher).
    - `> 1 acre`: base agri rate `+ 55%` (Industrial), `+ 65%` (Residential), `+ 80%` (Commercial / Non-residential).
  - Converted, undeveloped land *outside* municipal limits (full survey number, not partial):
    - `> 5 to 10 guntas`: `+65%` over base agri rate.
    - `> 10 guntas`: `+55%` Industrial, `+65%` Residential, `+80%` Commercial / Non-residential over base agri rate.
  - Sec. 109 (Karnataka Land Reforms Act, 1961): at permission stage (`>10 guntas` / full / hissa / partial), apply the converted rates above for the intended purpose; later transactions follow Rules 1 & 2.
  - Road-frontage uplifts (when not separately listed in the tables, including agri `<= 5 guntas`): NH / Bypass / Ring Road **`+50%`**, State Highway **`+35%`**, MDR / 80-ft arterial **`+30%`**.
  - Other site uplifts: Commercial / non-res (non-industrial, unlisted) **`+50%`** over res site rate; Corner / two-side road **`+10%`**; Industrial (unlisted): `<10 guntas` = res site rate, `>10 guntas` = full site rate on `GREATEST(10 guntas, built-up footprint)` + `50%` of site rate on remaining vacant area.
  - Local body upgrade: apply upgraded tier rates from the date of upgrade (Note #13).
- **Hoskote SRO (Bengaluru Rural District):** Uses separate **Bengaluru Rural Annexure-1 rules** (printed pp. 1–168 of the district gazette, pending retrieval/verification). **Do NOT apply Mandya's 5-gunta rule to Hoskote** until Bengaluru Rural Annexure-1 is verified.

## Known Gazette PDF Scope & Parsing Hazards (Verify Locally Before Ingest)
- **Mandya (`data/raw/sro_guidance_pdfs/mandya/Mandya.pdf`, 247 PDF pages = printed pp. 1–248):**
  - Printed p. 7 is missing. From PDF p. 7 onward, printed = PDF + 1.
  - Part-VIA, No. 25, Sept 30, 2023. The notification lists 8 Mandya SROs, but the file covers only the Notification, Annexure-1, PWD/amenity tables, and **Mandya Municipal Wards 1–7 and 9–35 (`Sl. 1–1783`)**. **NO Mandya rural hoblis and NO other 7 SROs.**
  - Ward 8 (`Sl. 550–648`) is skipped in the gazette itself: on PDF p. 89 (printed p. 90), Ward 9 `Sl. 649` directly follows `Sl. 549`.
  - **Encoding:** Printed pp. 1–13 have a garbled Unicode text layer (Thai/Malayalam glyphs); verify visually or by OCR before relying on clauses. ALL ward pages, printed p. 14 onward, use legacy font encoding: parse the English column, PIDs and numeric rates only, and keep raw Kannada verbatim.
  - **Serial defects:** a second `335` is printed for `345`; `1535` is missing; `763` and `1697` each appear twice for different roads; `745` is a ward heading with a serial number.
  - **Wrapped rates:** PDF pp. 209–221 have a narrow rate column that splits rates over two lines (`120` + `00` = 12000, `1800` + `0` = 18000).
  - **Misaligned cells:** `Sl. 1481`'s cell also covers the PIDs and rate of `Sl. 1480` (PDF p. 204). The cells of `Sl. 490` (PDF p. 81) and `Sl. 1703` (PDF p. 235) also cover the next block's heading.
- **Hoskote (`data/raw/sro_guidance_pdfs/hoskote/Hoskote.pdf`, 73 PDF pages = printed pp. 169–241, printed = PDF + 168):**
  - Serials are clean: Hoskote Town (`Sl. 1–215`, pp. 169–177) and Rural (`Sl. 216–991`): Kasaba (`216–386`, pp. 177–192), Anugondanahalli (`387–481`, pp. 192–198), Sulibele (`482–644`, pp. 198–209), Nandagudi (`645–809`, pp. 209–220), Jadigenahalli (`810–991`, pp. 220–234). Statewide Annexure-3 (`pp. 235–241`) is not parsed.
  - **Missing slice:** Printed pp. 1–168 (Notification + Bengaluru Rural Annexure-1) not in this file.
  - **Columns:** `dry, wet, garden, gramatana_site, approved_site, apartment, villa_plot`. The dry-land header (`ಖುಷ್ಕಿ`, legacy `RÄ¶Ì`) is present on printed p. 177.
  - **Units:** NOT printed on any rural page. Farmland columns are parsed provisionally as **Rs lakh/acre** (`needs_manual_review = TRUE`, `review_reason = 'farmland_unit_pending_pp_1_168_supported_by_2017_18_copy'`; keep the flag until pp. 1–168 are verified). Site columns are read as Rs/sqm, as printed on p. 169 for the Town table.
  - **Gazette-level defects (do NOT auto-"fix" silently):** Normalize legacy range token `jAzÀ` (`ರಿಂದ` → `to`) and strip stray non-Kannada glyphs (e.g., Telugu `ಮೊఖ్య`) only into cleaned fields while keeping raw text verbatim. Flag `needs_manual_review = TRUE` with `review_reason` on:
    - **Sl. 822/823 is the only known English-Kannada mismatch.** Row 823: `Alagondanahalli`'s base row (per its Kannada cell), but the whole English cell, name and survey numbers, is copied from Row 822 (Attivatta NH-4).
    - Inverted/anomalous agri rates (`dry > wet` or `wet > garden`, or Main Rd < base): inverted `332, 611, 696, 817, 839`; road below village base `660, 731, 740`. (`741/742`, Mothakadahalli, are normal: English and Kannada cells agree and rates rise 50 → 70. The drop is `739/740`, Mumynahosahalli, 70 → 50; the 2017–18 copy has 28 → 39, which strongly supports a print swap. Keep the printed values and the flag.)
    - Duplicate road bands for the same village: Sl. 217/218, 350/351, 385/386, 674/675, 815/816, 911/912. **Not duplicates:** `297/298` and `757/758` name different highways (NH-207 vs. NH-4).
    - Preserve verbatim gazette spellings (e.g., `Edipise Apartment`, `Forestight Encleve`) as aliases.
    - Known cross-hobli duplicate village names (e.g., `Bisanahalli`: Nandagudi Sl. 717 vs. Jadigenahalli Sl. 927; plus `Muthsandra`, `Shivanapura`, `Tharabahalli`, `Gullakayipura`, `Doddadenahalli`, etc.).
- **Hoskote 2017–18 (`data/raw/sro_guidance_pdfs/hoskote_2017_18/Hosakote_2017_18.pdf`, 53 PDF pages, `source_tier = 'SECONDARY_COPY'`):**
  - Retyped all-English copy from `brai.in`, not the gazette. Text is extractable. Town `Sl. 1–82` (PDF pp. 1–6), villages `Sl. 83–659` (pp. 7–53).
  - Explicitly states **"Rupees in Lakhs per Acre"** for farmland (p. 7), Rs/sqm for sites, and Rs/sqm of super built-up area for rural apartments and villas.
  - No effective date is printed, only "2017-18": `effective_date = '2017-04-01'` is provisional.
  - No hobli headings. Villages follow the 2023–24 order, so hoblis start at `83` Kasaba, `199` Anugondanahalli, `277` Sulibele, `396` Nandagudi, `524` Jadigenahalli.
  - **Defects:** `Sl. 290`'s survey numbers became the date `01/03/2017` (p. 29); `230` and `432` have blank names; `234`'s name cell is shifted (its rates follow Narayanakere NH-207); `71`'s apartment rate may belong to `72`; `122` is an NH-4 row with a site rate and no farmland rate; `72` and `154` have no rate; `570`'s rate is on an unnumbered line above it (p. 47).
- **Current vs. historical rows:** Read current rates only through `v_guidance_current` (`fiscal_year = '2023-24'`, `OFFICIAL_GAZETTE`). `SECONDARY_COPY` rows feed only `sql/04_historical_velocity.sql`, never valuation.

## Valuation & Confidence Scoring Rules
- **NEVER flag a parcel as "Undervalued" on price alone.**
  - `POTENTIALLY_UNDERVALUED`: Bottom-quartile price-to-guidance / price-to-comp ratio **AND** category Legal Readiness score meets minimum threshold.
  - `DISCOUNTED_HIGH_RISK`: Cheap price **WITHOUT** verified approvals/title/conversion checks.
  - `FAIR_BAND` / `OVERPRICED`: Within normal band / top-quartile spread relative to verified comps of the SAME land category.
- **Confidence Score (`HIGH` / `MEDIUM` / `LOW`):** Computed explicitly from source tier (`Guidance/EC` > `Filtered Asking (outlier-stripped)` > `Single Broker Quote`), sample size `n`, and data recency. Always show `n`, source dates, and missing checks alongside any price output.
- **Zero Hallucination Rule:** Never invent rates, survey numbers, village codes, or RERA dates. Unknown values = `NULL`. Always label outputs as risk indicators, never legal title clearance.

## Engineering Rules
- **Inspect first:** Always inspect raw PDFs/Parquet/CSVs and print sample rows + schema BEFORE writing an ingestion parser.
- **Idempotent scripts:** Re-running any script in `pipelines/` must upsert or replace cleanly without creating duplicates.
- **Flag, never silently repair:** Keep raw extracted text/values verbatim; log normalization mappings, aliases, and anomalies using `needs_manual_review = TRUE` + `review_reason`.
- **Verification required:** Every task must end with a DuckDB query showing row counts, null counts, and 5–10 sample rows for manual sanity-checking.
- **Keep raw untouched:** Never edit or delete files in `data/raw/`.
