"""Print read-only checks and rankings for the 2017-18 to 2023-24 Hoskote comparison."""
import sys

import duckdb
import pandas as pd

from landdb import DB

sys.stdout.reconfigure(encoding="utf-8")
con = duckdb.connect(str(DB), read_only=True)
pd.set_option("display.width", 250, "display.max_rows", 500, "display.max_columns", 50, "display.max_colwidth", 90)

HIGHWAYS = "['NH4_NH75', 'NH207_STRR', 'CHENNAI_EXP', 'SH35', 'SH82', 'SH95', 'SH96']"
# '*' marks a village with a review flag in either year.
NAME = "village_canonical || CASE WHEN has_review_flags THEN ' *' ELSE '' END AS village"


def show(title: str, sql: str) -> None:
    print(f"\n== {title} ==")
    df = con.sql(sql).df().round(1)
    print(df.to_string(index=False) if len(df) else "none")


show("Row counts", """
    SELECT fiscal_year, source_tier, sro_name, count(*) AS n, count(DISTINCT gv_id) AS ids,
           count(*) - count(raw_rate_value) AS null_rate, count(*) - count(location_id) AS null_location,
           count(*) FILTER (needs_manual_review) AS flagged
    FROM guidance_values GROUP BY ALL ORDER BY 1 DESC, 3""")
show("K-RERA", "SELECT count(*) AS rera_projects FROM rera_projects")

print("\n== 2017-18 serials ==")
serials = {int(s) for (s,) in con.execute(
    "SELECT DISTINCT raw_serial_no FROM guidance_values WHERE fiscal_year = '2017-18'").fetchall()}
for label, low, high in (("Town", 1, 82), ("Rural", 83, 659)):
    missing = sorted(set(range(low, high + 1)) - serials)
    print(f"{label} {low}-{high}: {high - low + 1 - len(missing)} of {high - low + 1}; missing: {missing or 'none'}")

show("2017-18 row-level flags", """
    SELECT reason, count(DISTINCT raw_serial_no) AS serials,
           CASE WHEN count(DISTINCT raw_serial_no) <= 40
                THEN array_to_string(list_sort(list(DISTINCT raw_serial_no::INT)), ' ') END AS serial_list
    FROM (SELECT raw_serial_no, unnest(string_split(review_reason, ';')) AS reason
          FROM guidance_values WHERE fiscal_year = '2017-18')
    GROUP BY 1 ORDER BY 2 DESC""")
show("Village coverage", """
    SELECT count(*) AS villages, count(dry_2017_lakh) AS dry_2017, count(dry_2023_lakh) AS dry_2023,
           count(dry_pct_change) AS dry_both, count(road_dry_pct_change) AS road_both,
           count(approved_site_pct_change) AS approved_both, count(gramatana_pct_change) AS gramatana_both,
           count(*) FILTER (has_review_flags) AS flagged
    FROM v_hoskote_gv_velocity""")
show("Hobli velocity", "SELECT * FROM v_hoskote_hobli_velocity ORDER BY median_dry_pct_change DESC")
show("Top 15 by dry land change (* = review flag)", f"""
    SELECT hobli, {NAME}, dry_2017_lakh, dry_2023_lakh, dry_pct_change, dry_cagr_6yr, approved_site_pct_change,
           corridor_tags
    FROM v_hoskote_gv_velocity ORDER BY dry_pct_change DESC NULLS LAST, hobli, village_canonical LIMIT 15""")
show("Top 15 by approved-site change (* = review flag)", f"""
    SELECT hobli, {NAME}, approved_site_2017_sqft, approved_site_2023_sqft, approved_site_pct_change,
           approved_site_cagr_6yr, dry_pct_change, corridor_tags
    FROM v_hoskote_gv_velocity ORDER BY approved_site_pct_change DESC NULLS LAST, hobli, village_canonical LIMIT 15""")
show("Laggards: named highway, dry land change furthest below the hobli median", f"""
    SELECT hobli, {NAME}, dry_2017_lakh, dry_2023_lakh, dry_pct_change, hobli_median_dry_pct_change AS hobli_median,
           vs_hobli_median_pct, road_dry_pct_change, approved_site_pct_change,
           list_filter(corridor_tags, lambda x: x IN {HIGHWAYS}) AS highways
    FROM v_hoskote_gv_velocity
    WHERE list_has_any(corridor_tags, {HIGHWAYS}) AND vs_hobli_median_pct < 0
    ORDER BY vs_hobli_median_pct, hobli, village_canonical LIMIT 10""")
