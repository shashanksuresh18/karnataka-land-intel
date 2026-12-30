"""Print read-only checks and summaries for the current gazette rates (v_guidance_current)."""
import sys

import duckdb
import pandas as pd

from landdb import DB

sys.stdout.reconfigure(encoding="utf-8")
con = duckdb.connect(str(DB), read_only=True)
pd.set_option("display.width", 250, "display.max_rows", 500, "display.max_columns", 50,
              "display.max_colwidth", 60)

AGRI = "('AGRI_DRY', 'AGRI_WET', 'AGRI_GARDEN')"


def show(title: str, sql: str) -> None:
    print(f"\n== {title} ==")
    df = con.sql(sql).df()
    print(df.to_string(index=False) if len(df) else "none")


show("Rows by SRO and category", """
    SELECT sro_name, coalesce(land_category, '(heading, no rate)') AS land_category, count(*) AS n
    FROM v_guidance_current GROUP BY 1, 2 ORDER BY 1, 2""")
show("Total", "SELECT count(*) AS guidance_rows, count(DISTINCT gv_id) AS distinct_ids, "
              "(SELECT count(*) FROM rera_projects) AS rera_projects FROM v_guidance_current")

print("\n== Serial reconciliation ==")
# One gazette row can hold several rates, so count printed rows, not table rows.
printed_rows = con.execute("""
    SELECT sro_name, raw_serial_no::INTEGER, page_no, raw_source_row, count(*)
    FROM v_guidance_current GROUP BY 1, 2, 3, 4""").fetchall()
for label, sro, low, high, expected in (
    ("Hoskote Town", "Hoskote", 1, 215, 215),
    ("Hoskote Rural", "Hoskote", 216, 991, 776),
    ("Mandya Municipal", "Mandya", 1, 1783, 1783),
):
    serials = sorted(r[1] for r in printed_rows if r[0] == sro and low <= r[1] <= high)
    missing = sorted(set(range(low, high + 1)) - set(serials))
    ranges: list[list[int]] = []
    for s in missing:
        if ranges and s == ranges[-1][1] + 1:
            ranges[-1][1] = s
        else:
            ranges.append([s, s])
    gaps = ", ".join(str(a) if a == b else f"{a}-{b} ({b - a + 1})" for a, b in ranges)
    repeated = sorted({s for s in serials if serials.count(s) > 1})
    print(f"{label}: serial range {low}-{high} ({expected}); rows parsed {len(serials)}; "
          f"missing: {gaps or 'none'}; repeated: {repeated or 'none'}")

show("Nulls in key columns", """
    SELECT sro_name, count(*) AS n, count(*) - count(raw_rate_value) AS rate,
           count(*) - count(location_id) AS location, count(*) - count(raw_village_name) AS name,
           count(*) - count(raw_kannada_name) AS kannada,
           count(*) - count(attached_survey_nos) AS survey_or_pid
    FROM v_guidance_current GROUP BY 1 ORDER BY 1""")

show("Hoskote farmland, Rs lakh per acre (unit provisional)", f"""
    SELECT ward_or_hobli AS hobli, land_category, count(*) AS n, min(rate_per_acre) / 1e5 AS min,
           median(rate_per_acre) / 1e5 AS median, max(rate_per_acre) / 1e5 AS max
    FROM v_guidance_land WHERE land_category IN {AGRI} GROUP BY 1, 2 ORDER BY 1, 2""")
show("Hoskote sites, Rs per sqft", f"""
    SELECT CASE WHEN ward_or_hobli LIKE 'Town%' THEN 'Town' ELSE ward_or_hobli END AS hobli,
           land_category, count(*) AS n, round(min(rate_per_sqft)) AS min,
           round(median(rate_per_sqft)) AS median, round(max(rate_per_sqft)) AS max
    FROM v_guidance_land WHERE sro_name = 'Hoskote' AND land_category NOT IN {AGRI}
    GROUP BY 1, 2 ORDER BY 1, 2""")
show("Mandya wards, Rs per sqft", """
    SELECT ward_or_hobli AS ward, count(*) AS n, round(min(rate_per_sqft)) AS min,
           round(median(rate_per_sqft)) AS median, round(max(rate_per_sqft)) AS max
    FROM v_guidance_land WHERE sro_name = 'Mandya'
    GROUP BY 1 ORDER BY regexp_extract(ward, '\\d+')::INTEGER""")
show("Outliers: sites outside Rs 100-5,000/sqft, farmland outside Rs 10 lakh-5 crore/acre", f"""
    SELECT sro_name, raw_serial_no, raw_village_name, land_category, raw_rate_value,
           round(rate_per_sqft) AS per_sqft, round(rate_per_acre / 1e5, 1) AS lakh_per_acre
    FROM v_guidance_land
    WHERE CASE WHEN land_category IN {AGRI} THEN rate_per_acre NOT BETWEEN 1e6 AND 5e7
               ELSE rate_per_sqft NOT BETWEEN 100 AND 5000 END""")

show("Rows needing review", """
    SELECT sro_name, needs_manual_review, count(*) AS n
    FROM v_guidance_current GROUP BY 1, 2 ORDER BY 1, 2""")
show("Review reasons (a row can have several)", """
    SELECT sro_name, reason, count(*) AS rate_rows, count(DISTINCT raw_serial_no) AS serials,
           CASE WHEN count(DISTINCT raw_serial_no) <= 60 THEN
               array_to_string(list_sort(list(DISTINCT raw_serial_no::INTEGER)), ' ') END AS serial_list
    FROM (SELECT *, unnest(string_split(review_reason, ';')) AS reason FROM v_guidance_current)
    GROUP BY 1, 2 ORDER BY 1, 3 DESC""")

show("Locations", """
    SELECT sro_name, hobli, count(*) AS n FROM locations_crosswalk GROUP BY 1, 2 ORDER BY 1, 2""")
show("Repeated crosswalk keys", """
    SELECT district, taluk, hobli, village_canonical, count(*) AS n
    FROM locations_crosswalk GROUP BY ALL HAVING count(*) > 1""")
show("Hoskote village names found in more than one hobli", """
    SELECT lower(village_canonical) AS village, count(*) AS n,
           string_agg(hobli, ', ' ORDER BY hobli) AS hoblis
    FROM locations_crosswalk WHERE sro_name = 'Hoskote'
    GROUP BY 1 HAVING count(DISTINCT hobli) > 1 ORDER BY 1""")

for sro, serials in (("Hoskote", "'216', '219', '387', '823'"), ("Mandya", "'1', '1532', '1537'")):
    show(f"Spot check: {sro}", f"""
        SELECT g.raw_serial_no AS sl, g.page_no AS pdf_page, l.village_canonical,
               left(g.raw_village_name, 42) AS printed_name, g.land_category, g.raw_rate_value AS raw,
               round(g.rate_per_sqft, 1) AS per_sqft, round(g.rate_per_acre / 1e5, 1) AS lakh_acre,
               g.review_reason
        FROM v_guidance_current g JOIN locations_crosswalk l USING (location_id)
        WHERE g.sro_name = '{sro}' AND g.raw_serial_no IN ({serials})
        ORDER BY g.raw_serial_no::INTEGER, g.page_no, g.gv_id""")
