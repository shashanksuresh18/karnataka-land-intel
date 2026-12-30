"""Print read-only sanity checks and pilot-area reports for rera_projects."""
import sys
from pathlib import Path

import duckdb
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")

DB = Path(__file__).resolve().parents[1] / "data" / "land_intel.duckdb"
PILOT_DISTRICTS = "('Bengaluru Rural', 'Mandya')"

# The source has no address text, so records are matched on every field that can reveal
# location. rera_code is the district/taluk code inside the RERA registration number.
PILOTS = {
    "Hoskote": {"name": "hosa?kote", "rera_code": "/1250/304/", "pins": "('562114', '562122')"},
    "Mandya": {"name": "mandya", "rera_code": "/1267/484/", "pins": "('571401', '571403')"},
}

# Averages cover extended projects only: a zero can hide a past-due project with no extension filed.
DELAY_STATS = """count(*) FILTER (delay_months > 0) AS extended,
    round(avg(delay_months) FILTER (delay_months > 0), 1) AS avg_delay_if_extended,
    max(delay_months) AS max_delay,
    count(*) FILTER (revised_completion_date < raw_source_date) AS past_latest_date,
    count(*) FILTER (delay_months = 0 AND revised_completion_date < raw_source_date)
        AS past_due_never_extended"""

con = duckdb.connect(str(DB), read_only=True)
pd.set_option("display.width", 260, "display.max_rows", 500, "display.max_columns", 50,
              "display.max_colwidth", 38)


def show(title: str, sql: str) -> None:
    print(f"\n== {title} ==")
    print(con.sql(sql).df().to_string(index=False))


show("Tables (row counts)", " UNION ALL ".join(
    f"SELECT '{t}' AS table_name, count(*) AS n FROM {t}"
    for (t,) in con.execute(
        "SELECT table_name FROM duckdb_tables() WHERE NOT internal AND schema_name = 'main' "
        "ORDER BY 1").fetchall()))

cols = [c for (c,) in con.execute(
    "SELECT column_name FROM duckdb_columns() WHERE table_name = 'rera_projects' "
    "ORDER BY column_index").fetchall()]
show("Statewide nulls per column", " UNION ALL ".join(
    f"SELECT '{c}' AS column_name, count(*) AS total, count(*) - count({c}) AS nulls "
    "FROM rera_projects" for c in cols))

show("Consistency (every count should be 0 except completion_before_approval)", """
    SELECT count(*) - count(DISTINCT rera_id) AS duplicate_ids,
           count(*) FILTER (is_plotted <> (project_type = 'Plotted Development')) AS bad_plotted,
           count(*) FILTER (delay_months < 0) AS negative_delay,
           count(*) FILTER (original_completion_date < approval_date) AS completion_before_approval
    FROM rera_projects""")

show("District x taluk x is_plotted", f"""
    SELECT district, taluk, count(*) FILTER (is_plotted) AS plotted,
           count(*) FILTER (NOT is_plotted) AS not_plotted, count(*) AS total
    FROM rera_projects WHERE district IN {PILOT_DISTRICTS}
    GROUP BY ROLLUP (district, taluk) ORDER BY district NULLS LAST, taluk NULLS LAST""")

for pilot, m in PILOTS.items():
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE hits AS
        SELECT *, concat_ws('+',
            CASE WHEN taluk = '{pilot}' THEN 'taluk' END,
            CASE WHEN contains(rera_id, '{m["rera_code"]}') THEN 'rera_code' END,
            CASE WHEN regexp_matches(project_name || ' ' || promoter_name, '{m["name"]}', 'i')
                 THEN 'name' END,
            CASE WHEN pincode IN {m["pins"]} THEN 'pincode' END) AS matched_on
        FROM rera_projects WHERE is_plotted""")
    con.execute("DELETE FROM hits WHERE matched_on = ''")
    show(f"{pilot}: plotted matches", f"""
        SELECT count(*) AS matches, count(*) FILTER (taluk = '{pilot}') AS in_taluk,
               count(total_units) AS with_units, {DELAY_STATS}
        FROM hits""")
    show(f"{pilot}: matches filed under another taluk", f"""
        SELECT rera_id, project_name, district, taluk, pincode, matched_on
        FROM hits WHERE taluk <> '{pilot}'""")
    show(f"{pilot}: plotted developments, longest delay first (max 25)", """
        SELECT rera_id, project_name, promoter_name, status, total_units AS units,
               strftime(original_completion_date, '%Y-%m-%d') AS original,
               strftime(revised_completion_date, '%Y-%m-%d') AS revised,
               delay_months, matched_on
        FROM hits ORDER BY delay_months DESC, rera_id LIMIT 25""")

show("Top 10 promoters by plotted layouts, Bengaluru Rural + Mandya districts", f"""
    SELECT upper(regexp_replace(trim(promoter_name), '\\s+', ' ', 'g')) AS promoter,
           count(*) AS plotted_layouts,
           {DELAY_STATS}
    FROM rera_projects WHERE is_plotted AND district IN {PILOT_DISTRICTS}
    GROUP BY 1 ORDER BY 2 DESC, past_due_never_extended DESC, 1 LIMIT 10""")

show("Mixed Development projects in pilot taluks (not counted as plotted)", """
    SELECT t.taluk, count(r.rera_id) AS mixed_development
    FROM (VALUES ('Hoskote'), ('Mandya')) t (taluk)
    LEFT JOIN rera_projects r ON r.taluk = t.taluk AND r.project_type = 'Mixed Development'
    GROUP BY 1 ORDER BY 1""")

print("\n== KAMALYA VIHAR: raw source row ==")
for (name,) in con.execute("SELECT DISTINCT source_file FROM rera_projects").fetchall():
    raw = pd.read_parquet(DB.parent / "raw" / "k_rera_parquet" / name)
    print(raw[raw.project_name.str.contains("KAMALYA VIHAR", case=False)].T.to_string(header=False))

show("Closing-cost rates", "SELECT * FROM v_closing_cost_rates")
show("Closing cost: 50 lakh declared, 60 lakh guidance, urban",
     "SELECT * FROM closing_cost(5000000, 6000000, 'URBAN')")
