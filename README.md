# Karnataka Land Intelligence

Local DuckDB stack. Scope and rules are in `CLAUDE.md`. Outputs are risk indicators, not legal title clearance.

## Setup

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install duckdb pyarrow pandas pdfplumber pymupdf requests huggingface_hub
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

## Other tables and views

Created empty: `locations_crosswalk`, `guidance_values`, `registered_transactions`, `asking_prices`,
`ground_truth_notes`, `infra_catalysts`. Full definitions are in `sql/01_schema.sql`.

- `v_closing_cost_rates`: rates effective 2025-08-31 (7.60% urban, 7.65% Gram Panchayat)
- `closing_cost(declared, guidance, jurisdiction)`: `SELECT * FROM closing_cost(5000000, 6000000, 'URBAN')`
- `v_transaction_closing_cost`: minimum cost per transaction, on declared value only, plus the 12.5-gunta flag
