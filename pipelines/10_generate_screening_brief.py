"""Write reports/hoskote_screening_brief.md from the database. Read-only on the database; no arguments."""
import sys
from datetime import date

import duckdb

from landdb import ASKING_DATE, DB, ROOT, STALE_DAYS

OUT = ROOT / "reports" / "hoskote_screening_brief.md"
MATURE_BASE_LAKH = 90  # 2017-18 dry rate per acre from which a village counts as mature
TOP = 10
HIGHWAYS = "['NH4_NH75', 'NH207_STRR', 'CHENNAI_EXP', 'SH35', 'SH82', 'SH95', 'SH96']"  # as in 09_verify_velocity.py
STATUSES = ("COMPLETED", "UNDER_CONSTRUCTION", "ANNOUNCED")


def rows(con, sql: str) -> list[dict]:
    cur = con.execute(sql)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def num(value, digits: int = 0, suffix: str = "") -> str:
    return "NULL" if value is None else f"{value:,.{digits}f}{suffix}"


def table(headers: list[str], body: list[list]) -> list[str]:
    if not body:
        return ["None.", ""]
    cells = [[str(c).replace("|", "\\|").replace("\n", " ") for c in r] for r in body]
    return ["| " + " | ".join(r) + " |" for r in [headers, ["---"] * len(headers), *cells]] + [""]


def flags(row: dict) -> str:
    return "; ".join(row["review_reasons"]) or "none"


def places(items: list[dict]) -> str:
    return ", ".join(f"{r['village_canonical']} ({r['hobli']})" for r in items) or "none"


def hobli(row: dict, risk_hoblis: set[str]) -> str:
    return row["hobli"] + (" (acquisition risk)" if row["hobli"] in risk_hoblis else "")


def tie_note(ranked: list[dict], metric: str) -> list[str]:
    """Name the villages that miss the cut only because equal values are listed alphabetically."""
    left_out = [r for r in ranked[TOP:] if abs(r[metric] - ranked[TOP - 1][metric]) < 1e-9]
    if not left_out:
        return []
    return [f"**Tie at the cut-off:** equal to rank {TOP}, left out only by alphabetical order: {places(left_out)}.", ""]


# The functions down to asking_rows() are shared with app.py.
def laggard_pool(con) -> list[dict]:
    """Highway villages below their hobli median, furthest behind first. Mature ones included."""
    return rows(con, f"""
        SELECT *, list_filter(corridor_tags, lambda x: x IN {HIGHWAYS}) AS highways
        FROM v_hoskote_gv_velocity
        WHERE list_has_any(corridor_tags, {HIGHWAYS}) AND vs_hobli_median_pct < 0
        ORDER BY round(vs_hobli_median_pct, 6), hobli, village_canonical""")


def site_growth(con) -> list[dict]:
    return rows(con, """
        SELECT * FROM v_hoskote_gv_velocity WHERE approved_site_cagr_6yr IS NOT NULL
        ORDER BY round(approved_site_cagr_6yr, 6) DESC, hobli, village_canonical""")


def plotted_matches(con) -> list[dict]:
    return rows(con, """
        SELECT m.*, n.villages AS villages_for_id
        FROM v_hoskote_plotted_rera_match m
        JOIN (SELECT rera_id, count(DISTINCT location_id) AS villages
              FROM v_hoskote_plotted_rera_match GROUP BY 1) n USING (rera_id)
        ORDER BY hobli, village_canonical, project_name, rera_id""")


def risk_hoblis_of(items: list[dict]) -> set[str]:
    """The hoblis of catalysts whose notes carry an acquisition risk."""
    return {h.strip() for c in items if "ACQUISITION RISK" in (c["notes"] or "")
            for h in (c["hobli_list"] or "").split(";") if h.strip()}


def catalyst_rows(con) -> tuple[list[dict], set[str]]:
    """Hoskote catalysts, and their hoblis with an acquisition risk."""
    infra = rows(con, "SELECT * FROM infra_catalysts WHERE taluk = 'Hoskote' ORDER BY status, name")
    return infra, risk_hoblis_of(infra)


def asking_rows(con, today: date) -> list[dict]:
    """v_asking_vs_guidance with each listing's age: usable and fresh first, outliers last."""
    data = rows(con, f"""
        SELECT v.*, a.listing_date, a.source, {ASKING_DATE} AS dated
        FROM v_asking_vs_guidance v JOIN asking_prices a USING (listing_id)""")
    for r in data:
        r["age"] = (today - r["dated"]).days if r["dated"] else None
        r["stale"] = r["age"] is not None and r["age"] > STALE_DAYS
        r["fresh"] = r["listing_date"] is not None and not r["stale"]
        r["label"] = "**STALE**" if r["stale"] else "FRESH" if r["fresh"] else "AGE UNKNOWN"
        if r["is_outlier"]:
            r["label"] += " **OUTLIER**"
    data.sort(key=lambda r: (bool(r["is_outlier"]), r["stale"], not r["fresh"], r["ask_to_base_multiple"] or 1e9,
                             r["listing_id"]))
    return data


def laggards(con, risk_hoblis: set[str]) -> tuple[list[str], list[dict]]:
    pool = laggard_pool(con)
    mature = [r for r in pool if r["dry_2017_lakh"] >= MATURE_BASE_LAKH]
    ranked = [r for r in pool if r["dry_2017_lakh"] < MATURE_BASE_LAKH]
    top = ranked[:TOP]
    out = [
        f"## 1. Top {TOP} low-base corridor laggards", "",
        "Villages with a national or state highway named in the 2023-24 gazette, ranked by how far their dry-land "
        "guidance rise trails the hobli median (percentage points). Main-road-only villages are not included.", "",
        *table(["#", "Village", "Hobli", "Highways", "Dry 2017-18 (lakh/acre)", "Dry 2023-24", "Change",
                "Hobli median", "Gap (pp)", "Best road 2023-24", "Review / print flags"],
               [[i, r["village_canonical"], hobli(r, risk_hoblis),
                 ", ".join(r["highways"]), num(r["dry_2017_lakh"]), num(r["dry_2023_lakh"]),
                 num(r["dry_pct_change"], 0, "%"), num(r["hobli_median_dry_pct_change"], 0, "%"),
                 num(r["vs_hobli_median_pct"]), num(r["road_dry_2023_lakh"]), flags(r)]
                for i, r in enumerate(top, 1)]),
        *tie_note(ranked, "vs_hobli_median_pct"),
        f"- Filtered out as mature (2017-18 dry rate of {MATURE_BASE_LAKH} lakh/acre or more): {places(mature)}.",
        "- A laggard trails in *government guidance*, not in market price. The next revision may or may not close the gap.",
        "- Every 2023-24 farmland rate is provisional: the unit (Rs lakh/acre) is not printed in the pages on file.", "",
    ]
    return out, top


def velocity(con, risk_hoblis: set[str]) -> tuple[list[str], list[dict], list[dict]]:
    ranked = site_growth(con)
    rank = {r["location_id"]: i for i, r in enumerate(ranked, 1)}
    cagr = {r["location_id"]: r["approved_site_cagr_6yr"] for r in ranked}
    matches = plotted_matches(con)
    by_village: dict[str, list[dict]] = {}
    for m in matches:
        by_village.setdefault(m["location_id"], []).append(m)
    top = ranked[:TOP]
    in_top = {r["location_id"] for r in top}

    def project(m: dict) -> str:
        notes = [m["match_method"], f"latest date {m['revised_completion_date']}"
                 + (" PASSED" if m["latest_date_passed"] else "")]
        if m["delay_months"]:
            notes.append(f"extended {m['delay_months']:.1f} months")
        if m["villages_for_id"] > 1:
            notes.append("same ID matched to more than one village")
        if m["rera_land_basis"] != "PLOTTED":
            notes.append(m["rera_land_basis"])
        return f"{m['project_name']} `{m['rera_id']}` ({', '.join(notes)})"

    others = [ms for loc, ms in by_village.items() if loc not in in_top]
    others.sort(key=lambda ms: (rank.get(ms[0]["location_id"], 10**6), ms[0]["village_canonical"]))
    out = [
        f"## 2. Top {TOP} approved-site villages by growth, with K-RERA plotted matches", "",
        "Approved-site guidance rate, 2017-18 to 2023-24, as a 6-year CAGR.", "",
        *table(["#", "Village", "Hobli", "2017-18 (Rs/sqft)", "2023-24 (Rs/sqft)", "CAGR", "Review / print flags",
                "K-RERA plotted match (by name)"],
               [[i, r["village_canonical"], hobli(r, risk_hoblis),
                 num(r["approved_site_2017_sqft"]), num(r["approved_site_2023_sqft"]),
                 num(r["approved_site_cagr_6yr"], 1, "%"), flags(r),
                 "; ".join(project(m) for m in by_village.get(r["location_id"], [])) or "no match found"]
                for i, r in enumerate(top, 1)]),
        *tie_note(ranked, "approved_site_cagr_6yr"),
        f"**Matched plotted projects outside the top {TOP}:**", "",
        *table(["Village", "Hobli", f"Rank of {len(ranked)} (ties alphabetical)", "CAGR", "K-RERA plotted match (by name)"],
               [[ms[0]["village_canonical"], ms[0]["hobli"], rank.get(ms[0]["location_id"], "not ranked"),
                 num(cagr.get(ms[0]["location_id"]), 1, "%"), "; ".join(project(m) for m in ms)] for ms in others]),
        "- Matches use layout names only: K-RERA gives no village, so a match does not prove the location, and "
        "\"no match found\" does not prove the layout is unregistered.",
        "- PASSED means the latest completion date on file is over. The snapshot has no completion status, so the "
        "project may be finished.",
        "- 2017-18 rates come from a third-party copy, not the gazette.", "",
    ]
    return out, top, matches


def asking(con, today: date) -> tuple[list[str], list[dict]]:
    data = asking_rows(con, today)
    below = [r for r in data if r["ask_to_base_multiple"] is not None and r["ask_to_base_multiple"] < 1]
    out = [
        "## 3. Asking price against guidance", "",
        f"Farmland asking prices as multiples of the village's 2023-24 dry rate. n = {len(data)}: "
        f"{sum(r['fresh'] for r in data)} fresh, {sum(r['stale'] for r in data)} STALE (over {STALE_DAYS} days), "
        f"{sum(not r['fresh'] and not r['stale'] for r in data)} with no posting date. "
        f"Outliers, counted within those: {sum(bool(r['is_outlier']) for r in data)}. "
        "**Confidence: LOW for every row.**", "",
        *table(["Village", "Hobli", "Acres", "Ask (Rs cr/acre)", "Base dry (lakh/acre)", "Best road dry", "Ask / base",
                "Ask / road", "Road (ft)", "Posted", "Age (days)", "Status", "Source", "Listing"],
               [[r["village_canonical"], r["hobli"] or "NULL", num(r["area_acres"], 2), num(r["implied_cr_per_acre"], 2),
                 num(r["base_dry_lakh"]), num(r["max_road_dry_lakh"]), num(r["ask_to_base_multiple"], 2, "x"),
                 num(r["ask_to_road_multiple"], 2, "x"), num(r["road_width_ft"]),
                 r["listing_date"] or (f"unknown (captured {r['dated']})" if r["dated"] else "NULL"), num(r["age"]),
                 r["label"], r["source"], r["listing_id"]] for r in data]),
        "- Asking prices are a ceiling and guidance is a floor. A low multiple is a lead to check, not a bargain.",
        "- AGE UNKNOWN: no posting date, so age counts from the capture date and the listing may be much older.",
        f"- Outlier test not run for {sum(r['is_outlier'] is None for r in data)} rows: too few prices in the village.",
    ]
    out += [f"- {r['village_canonical']} {num(r['area_acres'], 2)} acres asks below the village base rate "
            f"({num(r['ask_to_base_multiple'], 2)}x) and is {r['label']}. With no survey number or legal check, "
            "treat it as high risk or a listing error, not as cheap land." for r in below]
    return out + [""], data


def catalysts(items: list[dict], risk_hoblis: set[str]) -> list[str]:
    out = ["## 4. Infrastructure catalysts by status", ""]
    groups = [(s, [c for c in items if c["status"] == s]) for s in STATUSES]
    groups.append(("Other statuses", [c for c in items if c["status"] not in STATUSES]))
    for title, group in groups:
        out += [f"### {title} ({len(group)})", ""]
        for c in group:
            facts = [f"hoblis: {c['hobli_list'] or 'not stated'}",
                     f"checked {c['verified_date']}" if c["verified_date"] else "**NOT VERIFIED**"]
            if c["expected_year"]:
                facts.insert(1, f"expected {c['expected_year']}")
            if c["status"] not in STATUSES:
                facts.insert(0, f"status {c['status']}")
            out.append(f"- **{c['name']}** ({'; '.join(facts)}). {c['notes'] or ''} [Source]({c['source_url']})")
        out += [""] if group else ["None.", ""]
    if risk_hoblis:
        out += [f"> **Acquisition risk: {', '.join(sorted(risk_hoblis))} hobli.** Land there could be compulsorily "
                "acquired under an announced project. Do not count the project as upside. Check survey numbers against "
                "any notification before paying an advance.", ""]
    return out


def gaps(con, asks: list[dict]) -> tuple[list[str], dict]:
    g = rows(con, """
        SELECT (SELECT count(*) FROM asking_prices WHERE survey_or_project IS NOT NULL)          AS ask_surveys,
               (SELECT count(*) FROM parcel_legal_checks)                                        AS legal_checks,
               (SELECT count(*) FROM registered_transactions)                                    AS registered,
               (SELECT count(*) FROM ground_truth_notes)                                         AS site_notes,
               (SELECT count(*) FROM v_guidance_current WHERE sro_name = 'Hoskote'
                  AND review_reason LIKE '%farmland_unit_pending%')                              AS unit_pending,
               count(*) AS places, count(kaveri_code) AS kaveri, count(bhoomi_village_code) AS bhoomi,
               count(planning_authority) AS authority
        FROM locations_crosswalk WHERE sro_name = 'Hoskote'""")[0]
    sulibele = [r for r in asks if r["village_canonical"] == "Sulibele"]
    g |= {"sulibele": len(sulibele), "sulibele_stale": sum(r["stale"] for r in sulibele)}
    newest = max((r["dated"] for r in sulibele if r["dated"]), default="NULL")
    checks = rows(con, "SELECT label FROM v_legal_requirements WHERE land_category = 'AGRICULTURAL' ORDER BY step")
    out = [
        "## 5. Open data gaps and next ground checks", "",
        *table(["Gap", "Now", "Effect"], [
            ["Asking prices with a survey number", f"{g['ask_surveys']} of {len(asks)}",
             "Without one, a parcel cannot be checked or matched to a road band"],
            ["Parcel legal checks", g["legal_checks"], "Without them, nothing can be rated POTENTIALLY_UNDERVALUED"],
            ["Registered transactions (EC)", g["registered"], "Needed to see what buyers declared"],
            ["Broker quotes / site visits", g["site_notes"], "Needed to cross-check asking prices"],
            ["Sulibele asking prices", f"{g['sulibele_stale']} of {g['sulibele']} STALE, newest {newest}",
             "STALE prices cannot raise confidence above LOW"],
            ["Hoskote farmland unit", f"{g['unit_pending']:,} rate cells pending",
             "Needs gazette pp. 1-168, which also hold the Hoskote Annexure-1 rules"],
            ["Planning authority per village", f"{g['authority']} of {g['places']} filled",
             "Needed to know whether HPA or STRR_LPA has jurisdiction"],
            ["Kaveri / Bhoomi village codes", f"{g['kaveri']} / {g['bhoomi']} of {g['places']} filled",
             "Needed to join EC and RTC records"],
        ]),
        "**Next checks, in order:**", "",
        "- [ ] Ask each fresh or undated lister in section 3 for the survey number, hobli and exact road frontage.",
        "- [ ] Call the Sulibele listers again: still for sale, and at what price? Record it as a new listing.",
        "- [ ] For any survey number obtained, verify these before negotiating: "
        + "; ".join(r["label"] for r in checks) + ".",
        "- [ ] For parcels in Nandagudi hobli, or near Thavarekere, ask KIADB and the DC office about acquisition "
        "notifications.",
        "- [ ] Pull ECs for one or two parcels per target village and load the registered prices.",
        "- [ ] Get printed pp. 1-168 of the Bengaluru Rural 2023-24 gazette.",
        "- [ ] Confirm HPA or STRR_LPA jurisdiction for the villages in sections 1 and 2.", "",
    ]
    return out, g


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    today = date.today()
    con = duckdb.connect(str(DB), read_only=True)
    infra, risk_hoblis = catalyst_rows(con)
    s1, lag = laggards(con, risk_hoblis)
    s2, fast, matches = velocity(con, risk_hoblis)
    s3, asks = asking(con, today)
    s4 = catalysts(infra, risk_hoblis)
    s5, g = gaps(con, asks)

    counts = {s: sum(c["status"] == s for c in infra) for s in sorted({c["status"] for c in infra})}
    matched = {m["location_id"] for m in matches}
    summary = [
        f"- Laggards: {', '.join(r['village_canonical'] for r in lag)}. Flagged: "
        f"{', '.join(r['village_canonical'] for r in lag if r['has_review_flags']) or 'none'}.",
        f"- Fastest approved-site growth: {', '.join(r['village_canonical'] for r in fast)}. With a K-RERA plotted match: "
        f"{', '.join(r['village_canonical'] for r in fast if r['location_id'] in matched) or 'none'}.",
        f"- Asking prices: {len(asks)}, of which {sum(r['stale'] for r in asks)} STALE and "
        f"{sum(r['fresh'] for r in asks)} with a posting date within {STALE_DAYS} days.",
        f"- Catalysts: {', '.join(f'{n} {s}' for s, n in counts.items())}. Hoblis with acquisition risk: "
        f"{', '.join(sorted(risk_hoblis)) or 'none recorded'}.",
        f"- Asking prices with a survey number: {g['ask_surveys']}. Legal checks: {g['legal_checks']}. "
        f"Sulibele prices STALE: {g['sulibele_stale']} of {g['sulibele']}.",
    ]
    text = "\n".join([
        "# Hoskote screening brief", "", f"Generated {today}. Personal use, local only.", "",
        "**These are leads to check, not valuations, advice or title clearance. No parcel here is rated undervalued.**", "",
        "## Summary", "", *summary, "", *s1, *s2, *s3, *s4, *s5])
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(text.rstrip() + "\n", encoding="utf-8")

    print(f"Wrote {OUT.relative_to(ROOT)} ({today})\n")
    print("\n".join(summary))
    print("\n== Source rows and nulls ==")
    print(con.sql("""
        SELECT 'v_hoskote_gv_velocity' AS source, count(*) AS n, count(*) - count(dry_pct_change) AS null_dry_or_ask_base,
               count(*) - count(approved_site_cagr_6yr) AS null_site_or_ask_road FROM v_hoskote_gv_velocity
        UNION ALL SELECT 'v_asking_vs_guidance', count(*), count(*) - count(ask_to_base_multiple),
               count(*) - count(ask_to_road_multiple) FROM v_asking_vs_guidance
        UNION ALL SELECT 'v_hoskote_plotted_rera_match', count(*), NULL, NULL FROM v_hoskote_plotted_rera_match
        UNION ALL SELECT 'infra_catalysts', count(*), NULL, NULL FROM infra_catalysts"""))
    print("== Sample: lowest asking multiples ==")
    print(con.sql("""SELECT village_canonical, area_acres, round(implied_cr_per_acre, 2) AS cr_per_acre, base_dry_lakh,
                            round(ask_to_base_multiple, 2) AS x_base, is_outlier
                     FROM v_asking_vs_guidance ORDER BY ask_to_base_multiple, listing_id LIMIT 6"""))
    con.close()


if __name__ == "__main__":
    main()
