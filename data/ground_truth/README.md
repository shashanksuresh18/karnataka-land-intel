# Ground-truth CSV files

Copy a template, drop `_template` from the name (for example `asking_prices_2026_12.csv`), fill it in, then run:

```powershell
.venv\Scripts\python pipelines\06_load_ground_truth.py
```

The loader ignores `*_template.csv` and recognizes each file by its header, so keep the header unchanged.
The database mirrors these files: edit or delete a CSV row and re-run, and the database follows.

| Template | Table | Use |
|---|---|---|
| `asking_prices` | `asking_prices` | Portal and board asking prices |
| `ground_truth_notes` | `ground_truth_notes` | Broker quotes and site visits |
| `infra_catalysts` | `infra_catalysts` | Roads, industrial areas and other projects |
| `registered_txns_manual` | `registered_transactions` | Sales typed in from ECs |
| `parcel_legal_checks` | `parcel_legal_checks` | Documents you have checked for one parcel |

Git tracks only the templates and this file, not your filled-in CSV files. OneDrive may still sync them.

## Legal checks

One row per parcel and land category. `survey_or_project` must be one survey number, PID or project name,
because `07_lookup_parcel.py` matches it exactly: a check of `25` does not cover `25/3`.

- `TRUE`: you saw the document and it is in order. `FALSE`: you checked and it failed. Empty: not checked.
- `checked_date` is required. List the files you relied on in `source_docs`.
- A new check of the same parcel is a new row: the newest `checked_date` is used.

| Category | Checks that must all be `TRUE` |
|---|---|
| `AGRICULTURAL` | `rtc_pahani_verified`, `mr_mutation_verified`, `ptcl_scst_clear`, `sketch_11e_phodi_verified`, `ec_post2004_clear` |
| `DC_CONVERTED` | `sec95_conversion_verified`, `alienation_sketch_verified`, `masterplan_zone_clear`, `ec_post2004_clear` |
| `GP_ESWATHU` | `eswathu_form9_11b_verified`, `authority_sanction_verified`, `ec_post2004_clear` |
| `RERA_PLOTTED` | `rera_verified`, `authority_sanction_verified`, `ec_post2004_clear`, `mca_spv_checked` |

The loader computes `legal_readiness_score` (share of these that are `TRUE`, 0-100), `meets_category_threshold`
(all of them) and `missing_checks`. The rules are in `v_legal_requirements` in `sql/02_views.sql`.

The lookup shows `POTENTIALLY_UNDERVALUED` only if the threshold is met **and** the price is in the bottom quarter of
at least 5 registered or asking prices for the same village and category. Otherwise a cheap parcel stays
`DISCOUNTED_HIGH_RISK` or `INSUFFICIENT_COMPS`. This is a record of your own checks, not title clearance.

## Values

- `taluk`: `Hoskote` or `Mandya`. `hobli`: needed when a village name occurs in two hoblis
  (Muthsandra, Bisanahalli and 11 others).
- `village_canonical`: spelling as in `locations_crosswalk`. For Mandya city use `Mandya City Ward 1`.
  Unknown or ambiguous names are loaded without a location and listed by the loader.
- `land_category`: `AGRICULTURAL`, `DC_CONVERTED`, `GP_ESWATHU` or `RERA_PLOTTED`
- `area_unit`: `sqft`, `sqm`, `gunta`, `acre` or `hectare`. `quoted_unit`: the rate is per one of these. Case, spaces and dots are ignored (`sq ft`, `Sqft`, `sq.ft`); your text is kept as the raw unit.
- Money: plain rupees, such as `7500000` or `"75,00,000"` (quote it if it has commas). Not `75 lakh`.
- Dates: `YYYY-MM-DD`
- `listing_date` (asking prices): the day the seller posted the listing. Leave it empty if unknown, never guess;
  `captured_date` is then used for its age. Asking prices older than 180 days are marked `STALE`.
- `status` (catalysts): `ANNOUNCED`, `APPROVED`, `FUNDED_ACQUIRED`, `UNDER_CONSTRUCTION`, `COMPLETED` or `STALLED`
- `approval_claimed` is what the seller says. It never counts as a verified approval.

Leave unknown cells empty. Rows with an invalid value are skipped and listed with their line number.
