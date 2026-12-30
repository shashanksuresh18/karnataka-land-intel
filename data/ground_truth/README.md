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

## Values

- `taluk`: `Hoskote` or `Mandya`. `hobli`: needed when a village name occurs in two hoblis
  (Muthsandra, Bisanahalli and 11 others).
- `village_canonical`: spelling as in `locations_crosswalk`. For Mandya city use `Mandya City Ward 1`.
  Unknown or ambiguous names are loaded without a location and listed by the loader.
- `land_category`: `AGRICULTURAL`, `DC_CONVERTED`, `GP_ESWATHU` or `RERA_PLOTTED`
- `area_unit`: `sqft`, `sqm`, `gunta`, `acre` or `hectare`. `quoted_unit`: the rate is per one of these.
- Money: plain rupees, such as `7500000` or `"75,00,000"` (quote it if it has commas). Not `75 lakh`.
- Dates: `YYYY-MM-DD`
- `status` (catalysts): `ANNOUNCED`, `APPROVED`, `FUNDED_ACQUIRED`, `UNDER_CONSTRUCTION` or `COMPLETED`
- `approval_claimed` is what the seller says. It never counts as a verified approval.

Leave unknown cells empty. Rows with an invalid value are skipped and listed with their line number.
