"""Local-only dashboard: streamlit run app.py (from this folder, so .streamlit/config.toml applies).

Read-only. Every query opens and closes its own connection, so the command-line loaders can still write.
Rankings and ages come from pipelines/10_generate_screening_brief.py and all parcel figures from
pipelines/07_lookup_parcel.py. No valuation maths belongs in this file.
"""
import contextlib
import importlib
import io
import sys
import threading
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent / "pipelines"))
brief = importlib.import_module("10_generate_screening_brief")
lookup = importlib.import_module("07_lookup_parcel")
from landdb import DB, STALE_DAYS  # noqa: E402

STDOUT_LOCK = threading.Lock()  # redirect_stdout is process-wide
RED, AMBER = "background-color: rgba(220, 50, 47, 0.22)", "background-color: rgba(230, 160, 0, 0.20)"


@contextlib.contextmanager
def database():
    con = duckdb.connect(str(DB), read_only=True)
    try:
        yield con
    finally:
        con.close()


# ---- Cached reads -------------------------------------------------------------------------------

def frame(rows: list[dict]) -> pd.DataFrame:
    """Lists become text, so tables and filters stay simple."""
    return pd.DataFrame([{k: ", ".join(map(str, v)) if isinstance(v, list) else v for k, v in r.items()} for r in rows])


@st.cache_data(ttl=60)
def load_screener() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    with database() as con:
        lag, growth, matches = brief.laggard_pool(con), brief.site_growth(con), brief.plotted_matches(con)
        hoblis = brief.rows(con, "SELECT * FROM v_hoskote_hobli_velocity ORDER BY median_dry_pct_change DESC")
        risk = brief.catalyst_rows(con)[1]
    projects: dict[str, list[str]] = {}
    for m in matches:
        projects.setdefault(m["location_id"], []).append(m["project_name"])
    for r in lag + growth:
        r["acquisition_risk"] = r["hobli"] in risk
    for r in growth:
        r["rera_matches"] = projects.get(r["location_id"], [])
    return frame(lag), frame(growth), frame(matches), frame(hoblis)


@st.cache_data(ttl=60)
def load_asking() -> pd.DataFrame:
    with database() as con:
        df = frame(brief.asking_rows(con, date.today()))
    if len(df):
        df["label"] = df["label"].str.replace("*", "", regex=False)
        df["is_outlier"] = [{True: "yes", False: "no"}.get(v, "not tested") for v in df["is_outlier"]]
    return df


@st.cache_data(ttl=60)
def load_mandya_asking() -> pd.DataFrame:
    with database() as con:
        df = frame(brief.rows(con, """
            SELECT * FROM v_mandya_asking_vs_guidance
            ORDER BY ask_to_median_multiple NULLS LAST, listing_id"""))
    if len(df):
        df["is_outlier"] = [{True: "yes", False: "no"}.get(v, "not tested") for v in df["is_outlier"]]
        df["ward"] = [str(int(w)) if pd.notna(w) else "NO WARD MATCH" for w in df["ward_no"]]
        for column in ("survey_or_project", "notes", "source"):
            df[column] = df[column].fillna("")
    return df


@st.cache_data(ttl=60)
def load_catalysts() -> pd.DataFrame:
    with database() as con:
        rows = brief.rows(con, "SELECT * FROM infra_catalysts ORDER BY status, name")
    for r in rows:
        r["acquisition_risk"] = "ACQUISITION RISK" in (r["notes"] or "")
        for column in ("district", "taluk", "hobli_list", "notes", "source_url"):
            r[column] = r[column] or ""
    return frame(rows)


@st.cache_data(ttl=60)
def load_mandya_wards() -> pd.DataFrame:
    with database() as con:
        return frame(brief.rows(con, "SELECT * FROM v_mandya_ward_matrix ORDER BY ward_no"))


@st.cache_data(ttl=60)
def load_coverage() -> pd.DataFrame:
    with database() as con:
        return frame(brief.rows(con, """
            SELECT 'asking_prices' AS table_name, count(*) AS row_count, count(location_id) AS with_location,
                   count(survey_or_project) AS with_survey_or_project FROM asking_prices
            UNION ALL SELECT 'parcel_legal_checks', count(*), count(location_id), count(survey_or_project)
                FROM parcel_legal_checks
            UNION ALL SELECT 'registered_transactions', count(*), count(location_id), count(survey_no)
                FROM registered_transactions
            UNION ALL SELECT 'ground_truth_notes', count(*), count(location_id), count(survey_or_project)
                FROM ground_truth_notes"""))


@st.cache_data(ttl=60)
def load_places() -> tuple[pd.DataFrame, list[int]]:
    with database() as con:
        villages = frame(brief.rows(con, """
            SELECT village_canonical AS village, hobli FROM locations_crosswalk
            WHERE taluk = 'Hoskote' ORDER BY 1, 2"""))
        wards = [r["ward_no"] for r in brief.rows(con, "SELECT ward_no FROM v_mandya_ward_summary ORDER BY 1")]
    return villages, wards


def run_lookup(argv: list[str]) -> tuple[int, dict, str]:
    """Run the command-line lookup in this process. Return its exit code, figures and printed report."""
    text = io.StringIO()
    with STDOUT_LOCK, contextlib.redirect_stdout(text), contextlib.redirect_stderr(text):
        try:
            args = lookup.parse_args(argv)
        except SystemExit:  # argparse has printed what is wrong
            return 1, {}, text.getvalue()
        with database() as con:
            code, result = lookup.report(con, args)
    return code, result, text.getvalue()


# ---- Tabs ---------------------------------------------------------------------------------------

def show(df: pd.DataFrame, columns: dict[str, str], digits: int = 0, style=None) -> None:
    """Show the chosen columns under readable names. style takes a source row and returns CSS or ''."""
    if df.empty:
        st.info("Nothing to show with these filters.")
        return
    view = df[list(columns)].rename(columns=columns)
    decimals = view.select_dtypes("float").columns
    styled = view.style.format({c: f"{{:,.{digits}f}}" for c in decimals}, na_rep="NULL")
    if style:
        css = [style(r) for r in df.to_dict("records")]
        styled = styled.apply(lambda col: css, axis=0)
    st.dataframe(styled, hide_index=True)


def risk_style(row: dict) -> str:
    return AMBER if row["acquisition_risk"] else ""


def screener_tab() -> None:
    if st.radio("Taluk", ["Hoskote", "Mandya"], horizontal=True, key="scr_taluk") == "Mandya":
        mandya_screener()
    else:
        hoskote_screener()


def mandya_screener() -> None:
    df = load_mandya_wards()
    st.subheader("Mandya city wards")
    st.caption("2023-24 gazette, city wards only: no rural Mandya rates are on file. The gazette prints one site rate "
               "per road, shown here as the approved-site rate.")
    if st.checkbox("Hide wards with review flags", key="mnd_flags"):
        df = df[df["flagged_rows"] == 0]
    st.write(f"{len(df)} wards")
    show(df.assign(source_note=df["source_note"].fillna("")), {
        "ward_no": "Ward", "priced_rows": "Priced roads",
        "min_site_sqm": "Min Rs/sqm", "median_site_sqm": "Median Rs/sqm", "max_site_sqm": "Max Rs/sqm",
        "min_site_sqft": "Min Rs/sqft", "median_site_sqft": "Median Rs/sqft", "max_site_sqft": "Max Rs/sqft",
        "est_commercial_min_sqft": "Commercial min Rs/sqft (est.)",
        "est_commercial_median_sqft": "Commercial median Rs/sqft (est.)",
        "est_commercial_max_sqft": "Commercial max Rs/sqft (est.)", "industrial_rows": "Industrial-area roads",
        "rera_projects_by_name": "K-RERA plotted match", "flagged_rows": "Flagged roads", "source_note": "Note"})
    st.caption("Commercial (est.) is not printed in the gazette: it is the site rate plus the Annexure-1 uplift for "
               "unlisted commercial sites, without industrial-area roads.")
    if len(df):
        st.caption(f"K-RERA lists {df['rera_plotted_in_taluk'].iloc[0]} plotted projects in Mandya taluk; "
                   f"{int((df['rera_plotted_matches'] > 0).sum())} of the wards shown have a match by name. K-RERA gives "
                   "no village, so no match does not mean no project there.")


def hoskote_screener() -> None:
    lag, growth, matches, hoblis = load_screener()
    chosen = st.multiselect("Hobli (all if empty)", sorted(growth["hobli"].unique()), key="scr_hobli")
    hide_flagged = st.checkbox("Hide villages with review or print flags", key="scr_flags")

    def common(df: pd.DataFrame) -> pd.DataFrame:
        if chosen:
            df = df[df["hobli"].isin(chosen)]
        return df[~df["has_review_flags"]] if hide_flagged else df

    st.caption("Amber rows: hobli with a recorded land-acquisition risk.")
    st.subheader("Low-base corridor laggards")
    st.caption("Highway villages whose dry-land guidance rose less than the hobli median. They trail in government "
               "guidance, not in market price. The 2023-24 farmland unit (Rs lakh/acre) is provisional.")
    left, right = st.columns(2)
    limit = left.number_input("Hide villages at or above this 2017-18 dry rate (lakh/acre)", 1,
                              value=brief.MATURE_BASE_LAKH, key="scr_limit")
    tags = sorted({t for v in lag["highways"] for t in v.split(", ")})
    roads = right.multiselect("Highway (all if empty)", tags, key="scr_roads")
    df = common(lag[lag["dry_2017_lakh"] < limit])
    if roads:
        df = df[[bool(set(v.split(", ")) & set(roads)) for v in df["highways"]]]
    st.write(f"{len(df)} villages, furthest behind first")
    show(df, {"village_canonical": "Village", "hobli": "Hobli", "highways": "Highways",
              "dry_2017_lakh": "Dry 2017-18", "dry_2023_lakh": "Dry 2023-24", "dry_pct_change": "Change %",
              "hobli_median_dry_pct_change": "Hobli median %", "vs_hobli_median_pct": "Gap (pp)",
              "road_dry_2023_lakh": "Best road 2023-24", "review_reasons": "Review flags"}, style=risk_style)

    st.subheader("High-velocity approved sites")
    st.caption("Approved-site guidance, 6-year CAGR. 2017-18 rates come from a third-party copy.")
    left, right = st.columns(2)
    floor = left.number_input("Minimum CAGR %", 0.0, value=15.0, step=1.0, key="scr_cagr")
    only_rera = right.checkbox("Only villages with a K-RERA plotted match", key="scr_rera")
    df = common(growth[growth["approved_site_cagr_6yr"] >= floor])
    if only_rera:
        df = df[df["rera_matches"] != ""]
    st.write(f"{len(df)} villages, fastest first")
    show(df, {"village_canonical": "Village", "hobli": "Hobli", "approved_site_2017_sqft": "2017-18 Rs/sqft",
              "approved_site_2023_sqft": "2023-24 Rs/sqft", "approved_site_cagr_6yr": "CAGR %",
              "rera_matches": "K-RERA plotted match", "review_reasons": "Review flags"}, digits=1, style=risk_style)

    with st.expander(f"All K-RERA plotted matches ({len(matches)})"):
        st.caption("Matched on layout name only: K-RERA gives no village. A passed date does not mean unfinished, "
                   "because the snapshot has no completion status.")
        show(matches, {"village_canonical": "Village", "hobli": "Hobli", "layout_name": "Gazette layout",
                       "project_name": "K-RERA project", "promoter_name": "Promoter", "rera_id": "K-RERA ID",
                       "match_method": "Match", "villages_for_id": "Villages for this ID",
                       "revised_completion_date": "Latest date", "latest_date_passed": "Date passed",
                       "delay_months": "Extended (months)", "review_reason": "Review flags"}, digits=1)

    st.subheader("Hobli velocity")
    show(hoblis, {"hobli": "Hobli", "matched_villages": "Villages", "flagged_villages": "Flagged",
                  "median_dry_pct_change": "Dry %", "median_dry_cagr_6yr": "Dry CAGR %",
                  "median_road_dry_pct_change": "Road dry %", "median_gramatana_pct_change": "Gramatana %",
                  "median_approved_site_pct_change": "Approved site %",
                  "median_approved_site_cagr_6yr": "Approved site CAGR %"}, digits=1)


def asking_tab() -> None:
    area = st.radio("Area", ["Hoskote (Farmland)", "Mandya (Urban Plots)"], horizontal=True, key="ask_area")
    if area == "Mandya (Urban Plots)":
        mandya_asking()
    else:
        hoskote_asking()


def mandya_asking() -> None:
    df = load_mandya_asking()
    if df.empty:
        st.info("No Mandya plot asking prices loaded.")
        return
    left, right = st.columns(2)
    stale = left.toggle(f"Show STALE (over {STALE_DAYS} days)", value=True, key="ask_mnd_stale")
    outliers = right.toggle("Show outliers", value=True, key="ask_mnd_outliers")
    total = len(df)
    if not stale:
        df = df[df["age_status"] != "STALE"]
    if not outliers:
        df = df[df["is_outlier"] != "yes"]
    multiples = df.loc[df["is_outlier"] != "yes", "ask_to_median_multiple"].astype(float)
    cells = st.columns(5)
    cells[0].metric("Listings shown", f"{len(df)} of {total}")
    cells[1].metric("With a ward", int(df["ward_no"].notna().sum()))
    cells[2].metric("STALE", int((df["age_status"] == "STALE").sum()))
    cells[3].metric("Age unknown", int((df["age_status"] == "AGE UNKNOWN").sum()))
    middle = multiples.median()
    cells[4].metric(f"Median ask / ward median (n={multiples.count()}, no outliers)",
                    "NULL" if pd.isna(middle) else f"{middle:.1f}x")
    st.warning("Confidence: LOW for every row. Asking prices are a ceiling and guidance is a floor: a low multiple is "
               "a lead to check, not a bargain. Rates are for the whole ward, not the plot's own road.")
    show(df, {"ward": "Ward", "place": "Place", "survey_or_project": "Project or PID", "land_category": "Category",
              "area_sqft": "Sq ft", "asking_price_inr": "Ask Rs", "ask_sqft": "Ask Rs/sqft",
              "min_site_sqft": "Ward min Rs/sqft", "median_site_sqft": "Ward median Rs/sqft",
              "max_site_sqft": "Ward max Rs/sqft", "ask_to_median_multiple": "Ask / median",
              "ask_to_max_multiple": "Ask / max", "listing_date": "Posted", "age_days": "Age (days)",
              "age_status": "Status", "is_outlier": "Outlier", "source": "Source", "notes": "Notes",
              "listing_id": "Listing"}, digits=2,
         style=lambda r: RED if r["is_outlier"] == "yes" else AMBER if r["age_status"] == "STALE" else "")
    st.caption("Lowest multiple first. Red: outlier. Amber: STALE. AGE UNKNOWN: no posting date, so age counts from "
               "the capture date. NO WARD MATCH: the locality could not be tied to one ward, so it has no multiple.")


def hoskote_asking() -> None:
    df = load_asking()
    if df.empty:
        st.info("No farmland asking prices loaded.")
        return
    left, right = st.columns(2)
    stale = left.toggle(f"Show STALE (over {STALE_DAYS} days)", value=True, key="ask_stale")
    outliers = right.toggle("Show outliers", value=True, key="ask_outliers")
    total = len(df)
    if not stale:
        df = df[~df["stale"]]
    if not outliers:
        df = df[df["is_outlier"] != "yes"]
    usable = df[df["is_outlier"] != "yes"]
    cells = st.columns(5)
    cells[0].metric("Listings shown", f"{len(df)} of {total}")
    cells[1].metric("Fresh", int(df["fresh"].sum()))
    cells[2].metric("STALE", int(df["stale"].sum()))
    cells[3].metric("Age unknown", int((~df["fresh"] & ~df["stale"]).sum()))
    middle = usable["ask_to_base_multiple"].median()
    cells[4].metric(f"Median ask / base (n={usable['ask_to_base_multiple'].count()}, no outliers)",
                    "NULL" if pd.isna(middle) else f"{middle:.1f}x")
    st.warning("Confidence: LOW for every row. Asking prices are a ceiling and guidance is a floor: a low multiple is "
               "a lead to check, not a bargain.")
    show(df, {"village_canonical": "Village", "hobli": "Hobli", "area_acres": "Acres",
              "implied_cr_per_acre": "Ask Rs cr/acre", "base_dry_lakh": "Base dry lakh/acre",
              "max_road_dry_lakh": "Best road lakh/acre", "ask_to_base_multiple": "Ask / base",
              "ask_to_road_multiple": "Ask / road", "road_width_ft": "Road ft", "listing_date": "Posted",
              "dated": "Age from", "age": "Age (days)", "label": "Status", "is_outlier": "Outlier", "source": "Source",
              "notes": "Notes", "listing_id": "Listing"}, digits=2,
         style=lambda r: RED if r["is_outlier"] == "yes" else AMBER if r["stale"] else "")
    st.caption("Red: outlier. Amber: STALE. AGE UNKNOWN: no posting date, so age counts from the capture date.")


def lookup_tab() -> None:
    villages, wards = load_places()
    taluk = st.radio("Taluk", ["Hoskote", "Mandya"], horizontal=True, key="lk_taluk")
    with st.form("lookup"):
        if taluk == "Hoskote":
            options = list(villages.itertuples(index=False, name=None))
            place = st.selectbox("Village", options, format_func=lambda v: f"{v[0]} ({v[1]})", index=None,
                                 placeholder="Type to search", key="lk_village")
        else:
            ward = st.selectbox("Ward (city only; no Mandya rural rates are on file)", wards, key="lk_ward")
            place = (f"Ward {ward}", None)
        c = st.columns(4)
        category = c[0].selectbox("Category", lookup.CATEGORIES, key="lk_category")
        area = c[1].number_input("Area", 0.0, value=1.0, key="lk_area")
        unit = c[2].selectbox("Unit", list(lookup.SQFT_PER), index=list(lookup.SQFT_PER).index("acre"), key="lk_unit")
        price = c[3].number_input("Asking total, Rs (0 = none)", 0.0, step=100000.0, format="%.0f", key="lk_price")
        c = st.columns(3)
        survey = c[0].text_input("Survey no. (optional)" if taluk == "Hoskote" else "PID (optional)", key="lk_survey")
        project = c[1].text_input("Layout or project (optional)" if taluk == "Hoskote" else "Road name (optional)",
                                  key="lk_project")
        jurisdiction = c[2].selectbox("Jurisdiction", ["unknown", "urban", "gp"], key="lk_jurisdiction")
        submitted = st.form_submit_button("Look up")
    if not submitted:
        return
    if place is None:
        st.error("Choose a village.")
        return
    # "--name=value" keeps typed text that starts with "-" from being read as an option.
    argv = [f"--taluk={taluk.lower()}", f"--village={place[0]}", f"--area={area!r}", f"--unit={unit}",
            f"--category={category}"]
    argv += [f"--{name}={value}" for name, value in (("hobli", place[1]), ("survey", survey.strip()),
                                                     ("project", project.strip())) if value]
    argv += [f"--price={price!r}"] if price else []
    argv += [f"--jurisdiction={jurisdiction}"] if jurisdiction != "unknown" else []
    code, r, text = run_lookup(argv)
    if code:
        st.error("No value was calculated.")
        st.code(text, language=None)
        return
    show_lookup(r, text)


def show_lookup(r: dict, text: str) -> None:
    money, span = lookup.money, lookup.span
    st.subheader(r["where"])
    box = {"DISCOUNTED_HIGH_RISK": st.error, "OVERPRICED": st.warning, "FAIR_BAND": st.info,
           "POTENTIALLY_UNDERVALUED": st.success}.get(r["valuation"], st.info)
    box(f"**{r['valuation']}**: {r['valuation_why']}")
    st.write(f"**Confidence {r['confidence']}**: {r['confidence_why']}")
    st.caption("Risk indicator only, not title clearance.")
    cells = st.columns([2, 1, 1])
    cells[0].metric("Parcel guidance value", span(r["low"], r["high"]))
    cells[1].metric("Asking total", money(r["declared"]))
    cells[2].metric("Tax safe-harbour flag", r["tax_flag"] or "n/a")
    if r["tax_flag"] and r["tax_flag"] != "NO":
        st.warning("Guidance is above the price by more than the safe-harbour limit. Ask a CA; not tax advice.")

    st.markdown("**Guidance bands**")
    bands = frame(r["bands"])
    if len(bands):
        bands["parcel_value"] = [money(b["parcel_value"]) for b in r["bands"]]
        bands["review"] = bands["review"].fillna("")
    show(bands, {"serial": "Sl.", "page": "PDF page", "place": "Hobli / ward", "band": "Band", "land": "Land",
                 "rate": "Gazette rate", "unit": "Unit", "parcel_value": "Parcel value",
                 "review": "Review flags"} if len(bands) else {})
    for note in r["notes"]:
        st.write(f"- {note}")

    left, right = st.columns(2)
    with left:
        st.markdown("**Closing cost**")
        if r["closing"]:
            st.table(pd.DataFrame([{"Jurisdiction": c["jurisdiction"], "Rate": f"{c['rate']:.2%}",
                                    "Cost": span(c["low"], c["high"])} for c in r["closing"]]))
            st.caption("On the higher of price and guidance. Rates effective 2025-08-31; re-check before a transaction."
                       + ("" if r["low"] is not None else " No guidance value here, so this is a minimum."))
        else:
            st.write("Enter an asking total to see this.")
        st.markdown("**Price evidence (same place and category)**")
        st.table(pd.DataFrame([{"Source": name, "n_total": t["n_total"], "n_usable": t["n_usable"],
                                "Outliers": t["outliers"], "STALE": str(t["stale"]) if name == "Asking" else "n/a",
                                "Latest": str(t["latest"] or "none")} for name, t in r["tiers"].items()]))
    with right:
        st.markdown("**Legal readiness**")
        check = r["check"]
        st.write(f"Score {check['legal_readiness_score']:.0f}/100, checked {check['checked_date']}, threshold "
                 f"{'met' if check['meets_category_threshold'] else 'NOT met'}" if check
                 else "Score 0/100, threshold NOT met: no check on file for this parcel")
        for step in r["legal_steps"]:
            st.write({True: "✅ ", False: "❌ FAILED: "}.get(step["state"], "⬜ Not done: ") + step["label"])
    with st.expander("Full report: statutory rule, trend, K-RERA, each comparable"):
        st.code(text, language=None)


def catalysts_tab() -> None:
    df = load_catalysts()
    if len(df):
        left, right = st.columns(2)
        districts = left.multiselect("District (all if empty)", sorted(df["district"].unique()), key="cat_district")
        if districts:
            df = df[df["district"].isin(districts)]
        taluks = right.multiselect("Taluk (all if empty)", sorted(df["taluk"].unique()), key="cat_taluk")
        if taluks:
            df = df[df["taluk"].isin(taluks)]
        df = df.copy()
    risk = sorted(brief.risk_hoblis_of(df.to_dict("records")))
    if risk:
        st.error(f"**Acquisition risk: {', '.join(risk)} hobli.** Land there could be compulsorily acquired under an "
                 "announced project. Do not count the project as upside. Check survey numbers before paying an advance.")
    columns = {"name": "Project", "taluk": "Taluk", "district": "District", "hobli_list": "Hoblis", "expected_year": "Expected", "verified_date": "Checked",
               "notes": "Notes", "source_url": "Source"}
    if df.empty:
        st.info("No catalysts loaded.")
    else:
        df["expected_year"] = [str(int(y)) if pd.notna(y) else "" for y in df["expected_year"]]
        df["verified_date"] = [str(d) if pd.notna(d) else "NOT VERIFIED" for d in df["verified_date"]]
        df["hobli_list"] = df["hobli_list"].replace("", "not stated")
        df["source_url"] = df["source_url"].replace("", "none on file")
        others = sorted(set(df["status"]) - set(brief.STATUSES))
        for status in (*brief.STATUSES, *others):
            group = df[df["status"] == status]
            st.subheader(f"{status} ({len(group)})")
            show(group, columns, style=risk_style)
        st.caption("Amber: acquisition risk noted. Read the notes: some entries are outside Karnataka or stalled.")

    st.subheader("Data coverage")
    cover = load_coverage()
    for cell, row in zip(st.columns(len(cover)), cover.to_dict("records")):
        cell.metric(row["table_name"], row["row_count"])
    show(cover, {"table_name": "Table", "row_count": "Rows", "with_location": "With a location",
                 "with_survey_or_project": "With a survey no. or project"})
    if not cover.set_index("table_name").loc["parcel_legal_checks", "row_count"]:
        st.warning("No legal checks on file, so no parcel can be rated POTENTIALLY_UNDERVALUED.")


def main() -> None:
    st.set_page_config(page_title="Karnataka Land Intelligence", layout="wide")
    st.title("Karnataka Land Intelligence")
    if st.sidebar.button("Refresh Data"):
        st.cache_data.clear()
    st.sidebar.caption("Local and read-only. Data is re-read at least every 60 seconds when the page is used. "
                       "Outputs are risk indicators, not title clearance or tax advice.")
    tabs = st.tabs(["Screener", "Asking vs. Guidance", "Parcel Lookup", "Catalysts & Data Gaps"])
    for tab, draw in zip(tabs, (screener_tab, asking_tab, lookup_tab, catalysts_tab)):
        with tab:
            try:
                draw()
            except duckdb.Error as error:
                st.error("The database could not be read. If a loader is running, wait for it to finish, then press "
                         "Refresh Data.")
                st.code(str(error), language=None)


if __name__ == "__main__":
    main()
