# Karnataka Land Intelligence

Local DuckDB stack. Scope and rules are in `CLAUDE.md`. Outputs are risk indicators, not legal title clearance.

## Setup

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install duckdb pyarrow pandas pdfplumber pymupdf requests huggingface_hub streamlit
```

## Load and verify K-RERA

```powershell
.venv\Scripts\python pipelines\01_load_krera.py
.venv\Scripts\python pipelines\02_verify_krera.py
```

`01_load_krera.py` needs internet. It applies `sql/01_schema.sql` and `sql/02_views.sql`, downloads the current
snapshot to `data/raw/k_rera_parquet/<commit>/`, prints its structure, then loads `data/land_intel.duckdb`.
Re-running is safe: rows are upserted by `rera_id`, and rows missing from the latest snapshot are removed.
Older raw snapshots are kept. It stops if new `project_type` values appear.

`02_verify_krera.py` is read-only. Close other programs using the database before running either script.

Source: [AskRera, K-RERA Registered Projects](https://huggingface.co/datasets/askrera/karnataka-rera-registered-projects)
(CC BY 4.0), compiled from K-RERA public filings.

## `rera_projects`

| Column | Type | Source / rule |
|---|---|---|
| `rera_id` | VARCHAR, primary key | as is |
| `project_name`, `promoter_name` | VARCHAR | as is |
| `district`, `taluk` | VARCHAR | normalized, see below |
| `village_or_address` | VARCHAR | always NULL: the source has no address |
| `project_type` | VARCHAR | as is |
| `is_plotted` | BOOLEAN | `project_type = 'Plotted Development'`; Mixed Development is not counted |
| `status` | VARCHAR | registration status, not construction progress |
| `approval_date` | DATE | `registration_date` |
| `original_completion_date` | DATE | `original_completion` |
| `revised_completion_date` | DATE | `proposed_completion`; equals the original if never extended |
| `delay_months` | DOUBLE | days between the two dates / 30.4375, 1 decimal |
| `total_units` | INTEGER | as is; often NULL |
| `raw_source_date` | DATE | `as_of` |
| `ingested_at` | TIMESTAMP | load time |
| `district_raw`, `taluk_raw` | VARCHAR | untouched source values |
| `pincode` | VARCHAR | as is; mostly NULL |
| `source_file` | VARCHAR | snapshot path under `data/raw/k_rera_parquet/` |

`delay_months` measures extensions on file, not actual handover. A value of 0 does not mean on time: the project
may be past its date with no extension filed.

Normalization (case-insensitive; everything else is only trimmed):

- District: `Bangalore Rural`, `Bengaluru North`, `Bangalore North` -> `Bengaluru Rural`; `Bangalore Urban` -> `Bengaluru Urban`
- Taluk: `Hosakote` -> `Hoskote`. The `Bengaluru North` taluk is not changed.

## Load and verify guidance values

```powershell
.venv\Scripts\python pipelines\03_parse_hoskote_gv.py
.venv\Scripts\python pipelines\04_parse_mandya_municipal_gv.py
.venv\Scripts\python pipelines\05_verify_gv.py
.venv\Scripts\python pipelines\08_parse_hoskote_2017_18_gv.py
.venv\Scripts\python pipelines\09_verify_velocity.py
```

The parsers can be re-run safely. Each replaces only its own SRO and year, and never overwrites existing
`locations_crosswalk` rows. They stop with an error if a page does not match the expected layout.
`gazette.py` (table reading) and `landdb.py` (database access) are shared helpers.

- One `guidance_values` row is one rate cell. A Hoskote village row gives up to seven.
- **Read current rates from `v_guidance_current`, not the table.** The table also holds the 2017-18 Hoskote rates,
  from a third-party copy (`source_tier = 'SECONDARY_COPY'`), used only for the trend views.
- Filter on `needs_manual_review` and `review_reason` before using a rate.
- **All Hoskote farmland rates are provisional:** the gazette pages do not print the unit (assumed Rs lakh per acre).
- `page_no` is the PDF page. `raw_source_row` holds the cells as extracted.
- For apartments, the rate is per area of super built-up space, so `rate_per_acre` is not a land price.
  Use `v_guidance_land` for land only.
- Mandya coverage is the city wards only. The gazette file has no Mandya rural rates.

## Add your own prices and notes

Fill in copies of the templates in `data/ground_truth/` (see the README there), then run
`pipelines\06_load_ground_truth.py`. Git ignores the filled-in files.

## Look up a parcel

```powershell
.venv\Scripts\python pipelines\07_lookup_parcel.py --taluk hoskote --village Alappanahalli --survey 25 `
    --area 20 --unit gunta --category AGRICULTURAL --price 7500000
```

- Read-only: nothing you type is saved. `--help` lists every option.
- A village name found in two hoblis stops with a list; add `--hobli`.
- For Mandya, `--village` takes a ward or road name, and `--hobli "Ward 1"` narrows a road.
- `POTENTIALLY_UNDERVALUED` needs all legal checks for the category recorded as verified, plus 5 or more
  comparable prices. See `data/ground_truth/README.md`.

## Screening brief

```powershell
.venv\Scripts\python pipelines\10_generate_screening_brief.py
```

Read-only on the database. Overwrites `reports/hoskote_screening_brief.md`, which Git ignores because it quotes your
asking prices. The date is inside the file. It lists leads to check, never valuations.

## Dashboard

From the project folder (so `.streamlit/config.toml` applies):

```powershell
.venv\Scripts\activate
streamlit run app.py
```

Opens at http://localhost:8501; Ctrl+C stops it. Reachable from this computer only, and read-only on the database.
Tabs: screener (Hoskote or Mandya), asking vs. guidance, parcel lookup, catalysts and data gaps.
You can run the loaders while it is open. Results are cached for 60 seconds; **Refresh Data** clears them at once.

## Other tables and views

Empty until you add CSV files: `registered_transactions`, `asking_prices`, `ground_truth_notes`, `infra_catalysts`,
`parcel_legal_checks`.
Full definitions are in `sql/01_schema.sql`.

- `v_corridor_tags`: highways, main roads and industrial areas named in each gazette row
- `v_hoskote_village_matrix`: one row per village: base and road rates, site rates, ratios, missing data
- `v_hoskote_layout_rera_match`: gazette layouts matched to K-RERA projects by name only
  (the snapshot has no village and no completion status, so a past-due project may be finished)
- `v_hoskote_plotted_rera_match`: the same without apartments; Mixed Development is marked in `rera_land_basis`
- `v_asking_vs_guidance`: farmland asking prices as multiples of village dry rates, base and best road
- `v_mandya_ward_summary`: rates per ward
- `v_mandya_ward_matrix`: the same in Rs/sqm and Rs/sqft, with K-RERA name matches and *estimated* commercial rates
  (site rate plus the Annexure-1 uplift: the gazette prints no commercial rate)
- `v_mandya_asking_vs_guidance`: Mandya plot asking prices against ward site rates; empty until prices are loaded
- `v_guidance_current`: rows of the latest official gazette
- `v_hoskote_gv_velocity`: change per village from 2017-18 to 2023-24, against its hobli median
- `v_hoskote_hobli_velocity`: the same, summarized per hobli
- `v_legal_requirements`: legal checks each land category needs
- `v_guidance_land`: priced land rows, without apartments and villas
- `v_closing_cost_rates`: rates effective 2025-08-31 (7.60% urban or municipal, 7.65% Gram Panchayat)
- `closing_cost(declared, guidance, jurisdiction)`: `SELECT * FROM closing_cost(5000000, 6000000, 'URBAN')`
- `v_annexure1_bands` and `annexure1_mandya(...)`: Mandya area bands and uplifts from the gazette's Annexure-1
- `v_transaction_closing_cost`: minimum cost per transaction, on declared value only, plus the Annexure-1 rule status.
  Hoskote rules are pending, so parcels up to 12.5 guntas only get a `needs_annexure1_check` flag.
