"""Look up one parcel: guidance bands, statutory notes, K-RERA flags, comparables, valuation band.

Read-only: nothing typed here is saved. Output is a risk indicator, not title clearance.

  python pipelines/07_lookup_parcel.py --taluk hoskote --village Alappanahalli --survey 25
      --area 20 --unit gunta --category AGRICULTURAL --price 7500000 --price-unit total
"""
import argparse
import re
import sys
from datetime import date, timedelta
from statistics import quantiles

import duckdb

from landdb import ASKING_DATE, DB, STALE_DAYS
from locate import key, parcel_key, resolve

SQFT_PER = {"sqft": 1.0, "sqm": 10.7639, "gunta": 1089.0, "acre": 43560.0}
FARM = ("AGRI_DRY", "AGRI_WET", "AGRI_GARDEN")
SITE_FOR = {"GP_ESWATHU": ("SITE_GRAMATANA",), "RERA_PLOTTED": ("SITE_APPROVED",)}
MIN_COMPS = 5
RECENT = timedelta(days=730)
CATEGORIES = ["AGRICULTURAL", "DC_CONVERTED", "GP_ESWATHU", "RERA_PLOTTED"]


def money(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"Rs {value / 1e7:,.2f} crore" if value >= 1e7 else f"Rs {value / 1e5:,.2f} lakh"


def span(low: float | None, high: float | None, fmt=money) -> str:
    return fmt(low) if low == high else f"{fmt(low)} to {fmt(high)}"


def heading(text: str) -> None:
    print(f"\n== {text} ==")


def survey_hit(listed: str | None, asked: str) -> str | None:
    """FULL if the listing covers the survey number, SUBDIVISION if it lists only parts of it."""
    want = re.fullmatch(r"\s*(\d+)\s*(?:/\s*([\w/]+))?\s*", asked)
    number, part = int(want[1]), (want[2] or "").upper()
    partial = False
    # "in between Sy No 5 & 7" describes a road, not the numbers in the band.
    text = re.sub(r"in between[^,]*", "", listed or "")
    for m in re.finditer(r"(\d+)(?:\s*/\s*([\w/]+))?(?:\s*to\s*(\d+))?", text):
        first, sub, last = int(m[1]), (m[2] or "").upper(), int(m[3] or m[1])
        if not first <= number <= last:
            continue
        if not sub or sub == part or last > first:
            return "FULL"
        partial |= not part
    return "SUBDIVISION" if partial else None


def dicts(con, sql: str, params=()) -> list[dict]:
    cur = con.execute(sql, list(params))
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def road_words(text: str) -> set[str]:
    """'M.C. East Rd (2)' and 'M C Road East(2)' both give {MC, EAST, RD}."""
    text = re.sub(r"\([^)]*\)", " ", text.upper().replace("ROAD", "RD"))
    text = re.sub(r"[^A-Z0-9]+", " ", text)
    return set(re.sub(r"\b([A-Z]) (?=[A-Z]\b)", r"\1", text).split())


def guidance_rows(con, location_ids: list[str]) -> list[dict]:
    return dicts(con, """
        SELECT g.*, t.corridor_tags, t.is_road_band FROM v_guidance_current g JOIN v_corridor_tags t USING (gv_id)
        WHERE list_contains(?, g.location_id) AND g.raw_rate_value IS NOT NULL
        ORDER BY g.gv_id""", [location_ids])


def pick_hoskote(con, a, place: dict, notes: list[str]) -> list[dict]:
    rows = guidance_rows(con, [place["location_id"]])
    town = place["hobli"] == "Kasaba (Town)"
    if a.category in ("AGRICULTURAL", "DC_CONVERTED") and not town:
        wanted = FARM
    else:
        wanted = ("SITE_MUNICIPAL",) if town else SITE_FOR.get(a.category, ())
    rows = [r for r in rows if r["land_category"] in wanted]
    base = [r for r in rows if r["is_catchall_band"]]
    other = [r for r in rows if not r["is_catchall_band"]]
    if a.project:
        named = [r for r in other if key(a.project) in key(r["raw_village_name"])]
        if named:
            return named
        notes.append(f"No gazette row under this village names '{a.project}'")
    if a.survey:
        hits = []
        for r in other:
            hit = survey_hit(r["attached_survey_nos"], a.survey)
            if hit:
                hits.append(r)
                if hit == "SUBDIVISION":
                    notes.append(f"Sl. {r['raw_serial_no']} lists only subdivisions of Sy. {a.survey}: check which one")
        if hits:
            serials = list(dict.fromkeys(r["raw_serial_no"] for r in hits))
            if len(serials) > 1:
                notes.append(f"FLAG: Sy. {a.survey} is in {len(serials)} bands (Sl. {', '.join(serials)}); "
                             "the SRO must confirm which applies")
            return hits
        notes.append(f"Sy. {a.survey} is not listed in any road or layout band; general village rate used")
    elif other and base:
        bands = len({r["raw_serial_no"] for r in other})
        notes.append(f"No survey number given: general village rate used, but {bands} road or layout band(s) may apply")
    if not base and other:
        notes.append(f"No general rate here; all {len(other)} rows shown. Narrow it with --project")
    return base or other


def pick_mandya(con, a, notes: list[str]) -> list[dict]:
    """Mandya has city roads only: match a ward ('Ward 1') or a road name, optionally with --hobli 'Ward 1'."""
    rows = dicts(con, """
        SELECT g.*, t.corridor_tags, t.is_road_band FROM v_guidance_current g JOIN v_corridor_tags t USING (gv_id)
        WHERE g.sro_name = 'Mandya' AND g.raw_rate_value IS NOT NULL ORDER BY g.raw_serial_no::INT""")
    ward = a.hobli if a.hobli and key(a.hobli).startswith("ward") else None
    asked = re.sub(r"(?i)^mandya city\s+", "", a.village)
    if re.fullmatch(r"(?i)ward\s*\d+", asked):
        ward, asked = asked, a.project or ""
    if ward:
        rows = [r for r in rows if key(r["ward_or_hobli"]) == key(ward)]
        if key(ward) == "ward8":
            notes.append("Ward 8 is absent in the gazette (Sl. 550-648 skipped)")
    if asked:
        words = road_words(asked)
        same = [r for r in rows if road_words(r["raw_village_name"]) == words]
        if not same:
            same = [r for r in rows if words and words <= road_words(r["raw_village_name"])]
            if same:
                notes.append("No road has exactly this name; roads containing it are shown")
        rows = same
    wards = {r["ward_or_hobli"] for r in rows}
    if len(wards) > 1:
        notes.append(f"FLAG: road found in {len(wards)} wards with different rates; add --hobli \"Ward N\"")
    if a.survey:
        by_pid = [r for r in rows if a.survey in re.split(r"[,\s]+", r["attached_survey_nos"] or "")]
        if by_pid:
            return by_pid
        notes.append(f"PID '{a.survey}' not found in these rows")
    return rows


def statutory(con, a, guntas: float, notes: list[str]) -> float | None:
    """Print the rule that applies and return the share of the gazette rate that sets the parcel's value."""
    if a.taluk == "hoskote":
        print("Annexure-1 status: PENDING_BLR_RURAL_ANNEXURE_1 (Hoskote printed pp. 1-168 not on file)")
        print("Mandya's area bands are NOT applied here.")
        if a.category in ("AGRICULTURAL", "DC_CONVERTED") and guntas <= 12.5:
            print(f"{guntas:.2f} guntas is small: a site-rate rule may apply. Check with the SRO.")
        if a.category == "DC_CONVERTED":
            print("Farmland rate shown as a floor only: the uplift for converted land is not known yet. A conversion")
            print("order alone does not raise guidance value until non-agricultural use (KLR Act s. 95(2)(vi)).")
        return 1.0
    status = "VERIFIED_FROM_PDF_RECHECK_P3_VISUAL"
    if a.category in ("GP_ESWATHU", "RERA_PLOTTED"):
        print("Site rate applies in full. Area bands cover only farmland and undeveloped converted land.")
        return 1.0
    band, pct = con.execute("""
        SELECT band, site_rate_pct::DOUBLE FROM v_annexure1_bands
        WHERE inside_municipal AND ? > min_guntas AND (max_guntas IS NULL OR ? <= max_guntas)""",
        [guntas, guntas]).fetchall()[0]
    if a.category == "AGRICULTURAL" and band != "<=5g":
        pct = None
    print(f"Mandya Annexure-1, inside municipal limits: {guntas:.2f} guntas, band {band} ({status})")
    if pct is None:
        print("This band is based on the farmland rate, which the Mandya gazette file does not have: no value.")
    else:
        print(f"Value = {pct:.0%} of the site rate, or the farmland rate per sqm if higher.")
        print("No farmland rate is on file for Mandya, so the guidance value below is a minimum.")
    print("Not added: road (+30/35/50%), corner (+10%) and commercial (+50%) uplifts, which apply only if unlisted.")
    return pct


def trend_section(con, place: dict) -> None:
    """Village change since 2017-18 beside its hobli median. Context only: valuation never reads it."""
    rows = dicts(con, """
        SELECT v.*, h.* EXCLUDE (hobli) FROM v_hoskote_gv_velocity v JOIN v_hoskote_hobli_velocity h USING (hobli)
        WHERE location_id = ?""", [place["location_id"]])
    if not rows:
        print("Not available: the trend covers villages, not Hoskote Town.")
        return
    r = rows[0]
    print(f"{'':<22}{'2017-18':>9}{'2023-24':>9}{'change':>9}{'hobli median':>14}")
    for label, old, new, change in (
        ("Dry, lakh/acre", "dry_2017_lakh", "dry_2023_lakh", "dry_pct_change"),
        ("Road dry, lakh/acre", "road_dry_2017_lakh", "road_dry_2023_lakh", "road_dry_pct_change"),
        ("Gramatana, Rs/sqft", "gramatana_2017_sqft", "gramatana_2023_sqft", "gramatana_pct_change"),
        ("Approved, Rs/sqft", "approved_site_2017_sqft", "approved_site_2023_sqft", "approved_site_pct_change"),
    ):
        cells = [f"{r[c]:,.0f}" if r[c] is not None else "n/a" for c in (old, new)]
        cells += [f"{r[c]:+.0f}%" if r[c] is not None else "n/a" for c in (change, f"median_{change}")]
        print(f"{label:<22}{cells[0]:>9}{cells[1]:>9}{cells[2]:>9}{cells[3]:>14}")
    gap = r["vs_hobli_median_pct"]
    if gap is not None:
        print(f"Dry land is {abs(gap):.1f} points {'above' if gap >= 0 else 'below'} the {r['hobli']} hobli median; "
              f"CAGR {r['dry_cagr_6yr']:.1f}% dry"
              + (f", {r['approved_site_cagr_6yr']:.1f}% approved site" if r["approved_site_cagr_6yr"] is not None else ""))
    if r["has_review_flags"]:
        print(f"REVIEW: {'; '.join(r['review_reasons'])}")
    print("Guidance values, not market prices. Not used in the valuation below.")


def rera_section(con, a, place: dict | None) -> None:
    if a.taluk == "mandya":
        print("Not linked: Mandya ward rows name roads, not projects.")
        return
    rows = dicts(con, "SELECT * FROM v_hoskote_layout_rera_match "
                      "WHERE location_id = ? AND gv_land_category <> 'APARTMENT_SBUA' "
                      "ORDER BY raw_serial_no::INT, rera_id", [place["location_id"]])
    if a.project:
        rows = [r for r in rows if key(a.project) in key(r["layout_name"]) or key(a.project) in key(r["project_name"])]
    if not rows:
        print("No gazette layout here matches a K-RERA project by name. That is not proof of no registration.")
    if rows:
        print("The K-RERA snapshot has no completion status: a project past its date may be finished.")
    for r in rows:
        late = ("extended by {:.1f} months".format(r["delay_months"]) if r["extended"]
                else "PAST DUE, no extension filed" if r["past_due_unextended"] else "no extension on file")
        print(f"Sl. {r['raw_serial_no']} {r['layout_name']} -> {r['project_name']} [{r['promoter_name']}]"
              + ("" if r["rera_is_plotted"] else f" | NOT PLOTTED: {r['project_type']}"))
        print(f"  {r['rera_id']} | {r['status']} | {late} | latest date {r['revised_completion_date']}"
              f"{' (PASSED)' if r['latest_date_passed'] else ''} "
              f"| data as of {r['raw_source_date']}")
        print(f"  match {r['match_method']} {r['match_score']:.2f}"
              + (f" | REVIEW: {r['review_reason']}" if r["needs_manual_review"] else "")
              + " | name only, K-RERA gives no village")
        n, extended, overdue = con.execute("""
            SELECT count(*), count(*) FILTER (revised_completion_date > original_completion_date),
                   count(*) FILTER (revised_completion_date < raw_source_date
                                    AND revised_completion_date = original_completion_date)
            FROM rera_projects WHERE promoter_name = ?""", [r["promoter_name"]]).fetchall()[0]
        print(f"  promoter statewide (same spelling): {n} projects, {extended} extended, {overdue} past due unextended")


def comparables(con, location_ids: list[str], category: str) -> dict[str, dict]:
    """Prices per tier in the same place and category. Tiers are never mixed."""
    tiers = {}
    for name, table, price, day in (
        ("Registered (EC)", "registered_transactions", "price_per_sqft", "reg_date"),
        ("Asking", "asking_prices", "price_per_sqft", ASKING_DATE),
        ("Broker / site notes", "ground_truth_notes", "quoted_price_per_sqft", "visit_date"),
    ):
        rows = con.execute(f"""
            SELECT {price}, {day}, COALESCE(is_outlier, FALSE) FROM {table}
            WHERE list_contains(?, location_id) AND land_category = ?""", [location_ids, category]).fetchall()
        kept = [(p, d) for p, d, outlier in rows if p is not None and not outlier]
        days = [d for _, d in kept if d]
        tiers[name] = {"n_total": len(rows), "n_usable": len(kept), "outliers": sum(o for *_, o in rows), "prices": [p for p, _ in kept],
                       "latest": max(days, default=None),
                       "recent": sum(d >= date.today() - RECENT for d in days),
                       "stale": sum(is_stale(d) for d in days) if name == "Asking" else 0,
                       "fresh": sum(not is_stale(d) for d in days)}
    return tiers


def is_stale(day: date | None) -> bool:
    return day is not None and (date.today() - day).days > STALE_DAYS


def asking_section(con, location_ids: list[str], category: str) -> None:
    """Each asking price with its age, newest first."""
    for r in dicts(con, f"""
            SELECT *, {ASKING_DATE} AS dated FROM asking_prices
            WHERE list_contains(?, location_id) AND land_category = ?
            ORDER BY dated DESC NULLS LAST, listing_id""", [location_ids, category]):
        if r["dated"] is None:
            age = "no date"
        else:
            age = (f"{'listed' if r['listing_date'] else 'captured (listing date unknown)'} {r['dated']}, "
                   f"{(date.today() - r['dated']).days} days old")
        rate = "no rate" if r["price_per_sqft"] is None else f"Rs {r['price_per_sqft']:,.0f}/sqft"
        size = "area unknown" if r["area_acres"] is None else f"{r['area_acres']:.2f} acres"
        print(f"  {rate}, {size} | {age}" + (" | STALE" if is_stale(r["dated"]) else "")
              + (" | outlier, not used" if r["is_outlier"] else ""))


def legal_check(con, a, location_ids: list[str]) -> dict | None:
    """Newest check of exactly this parcel; on a tie, the lowest score. A check of Sy. 25 says nothing on 25/3."""
    wanted = {parcel_key(t) for t in (a.survey, a.project) if t}
    rows = dicts(con, """
        SELECT * FROM parcel_legal_checks WHERE list_contains(?, location_id) AND land_category = ?
        ORDER BY checked_date DESC, legal_readiness_score""", [location_ids, a.category])
    return next((r for r in rows if parcel_key(r["survey_or_project"]) in wanted), None)


def legal_section(con, a, check: dict | None) -> list[dict]:
    """Print the required checks and return them; state is True, False (failed) or None (not done)."""
    if check:
        print(f"Checked {check['checked_date']}: {check['survey_or_project']}, score "
              f"{check['legal_readiness_score']:.0f}/100, threshold {'MET' if check['meets_category_threshold'] else 'NOT MET'}")
        print(f"Documents: {check['source_docs'] or 'none listed'}")
    else:
        print("Score 0/100, threshold NOT MET: no check on file for this parcel and category"
              + ("" if a.survey or a.project else " (give --survey or --project to match one)"))
    missing, steps = [], []
    for name, label in con.execute("SELECT check_name, label FROM v_legal_requirements WHERE land_category = ? "
                                   "ORDER BY step", [a.category]).fetchall():
        state = check and check[name]
        print(f"  [{'x' if state else '!' if state is False else ' '}] {label}{' - FAILED' if state is False else ''}")
        steps.append({"label": label, "state": state})
        if not state:
            missing.append(name)
    print(f"missing_checks: {'; '.join(missing) or 'none'}")
    return steps


def valuation(price: float | None, low: float | None, high: float | None, tiers: dict, flagged: bool,
              legal_ok: bool = False):
    """Return (band, reason, confidence, reason). Prices are per sqft.

    legal_ok means every required check is recorded as verified. Without it a cheap price is
    DISCOUNTED_HIGH_RISK, never POTENTIALLY_UNDERVALUED. approval_claimed never counts.
    """
    tier = next((t for t in ("Registered (EC)", "Asking") if len(tiers[t]["prices"]) >= MIN_COMPS), None)
    cuts = quantiles(tiers[tier]["prices"], n=4, method="inclusive") if tier else None
    if price is None:
        band, why = "NOT_ASSESSED", "no --price given"
    elif cuts and price <= cuts[0]:
        band = "POTENTIALLY_UNDERVALUED" if legal_ok else "DISCOUNTED_HIGH_RISK"
        why = (f"price is in the bottom quarter of {len(tiers[tier]['prices'])} {tier} prices and the required legal "
               f"checks are {'all recorded as verified' if legal_ok else 'not all verified'}")
    elif low is not None and price < low and not legal_ok:
        band, why = "DISCOUNTED_HIGH_RISK", ("price is below every matched guidance rate and the required legal checks "
                                             "are not all verified")
    elif cuts:
        band = "OVERPRICED" if price >= cuts[2] else "FAIR_BAND"
        why = f"against {len(tiers[tier]['prices'])} {tier} prices, middle half Rs {cuts[0]:,.0f}-{cuts[2]:,.0f}/sqft"
    else:
        band, why = "INSUFFICIENT_COMPS", (
            f"needs {MIN_COMPS} usable prices in one tier for this place and category: "
            + ", ".join(f"{t} {tiers[t]['n_usable']}" for t in ("Registered (EC)", "Asking")))
        if high is not None and price < high:
            why += "; price is below some matched guidance rates"
    asks = tiers["Asking"]
    ages = f"{asks['fresh']} fresh and {asks['stale']} STALE of {asks['n_usable']} usable asking prices"
    if not tier:
        return band, why, "LOW", "no usable comparable set" + (f"; {ages}" if asks["n_usable"] else "")
    if tier == "Asking":
        if asks["fresh"] < MIN_COMPS:
            return band, why, "LOW", f"{ages}; needs {MIN_COMPS} fresh"
        return band, why, "MEDIUM", f"asking prices only; {ages}"
    recent = tiers[tier]["recent"] >= MIN_COMPS
    if recent and not flagged:
        return band, why, "HIGH", f"{MIN_COMPS}+ registered sales in 24 months, guidance rows unflagged"
    if recent:
        return band, why, "MEDIUM", "guidance rows need review"
    return band, why, "LOW", "comparables are older than 24 months"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Look up one parcel. Read-only; not title clearance.")
    p.add_argument("--taluk", required=True, type=str.lower, choices=["hoskote", "mandya"])
    p.add_argument("--village", required=True, help="village; for Mandya a ward ('Ward 1') or a road name")
    p.add_argument("--hobli", help="needed if the village name repeats; for Mandya 'Ward N' narrows a road")
    p.add_argument("--survey", help="survey number, such as 25 or 25/3; for Mandya a PID")
    p.add_argument("--project", help="layout or project name")
    p.add_argument("--area", required=True, type=float)
    p.add_argument("--unit", required=True, choices=list(SQFT_PER))
    p.add_argument("--category", required=True, type=str.upper, choices=CATEGORIES)
    p.add_argument("--price", type=float, help="rupees")
    p.add_argument("--price-unit", choices=["total", "sqft", "acre", "gunta"], default="total")
    p.add_argument("--jurisdiction", choices=["urban", "gp"], help="if omitted, both rates are shown when unknown")
    a = p.parse_args(argv)
    if not 0 < a.area < float("inf") or (a.price is not None and not 0 < a.price < float("inf")):
        p.error("--area and --price must be above zero")
    if a.taluk == "hoskote" and a.survey and not re.fullmatch(r"\s*\d+\s*(/\s*[\w/]+)?\s*", a.survey):
        p.error("--survey must look like 25 or 25/3")
    return a


def report(con, a) -> tuple[int, dict]:
    """Print the full report. Return the exit code and the same figures as data, for app.py.

    0: done. 1: place not found. 2: ambiguous, see "matches".
    """
    notes: list[str] = []
    out: dict = {"notes": notes, "matches": []}
    place = None

    if a.taluk == "hoskote":
        matches, problems = resolve(con, a.taluk, a.village, a.hobli)
        if len(matches) != 1:
            for problem in problems:
                print(problem)
            out["matches"] = matches
            if not matches:
                return 1, out
            print(f"AMBIGUOUS: '{a.village}' is in {len(matches)} places. Re-run with --hobli.")
            for m in matches:
                rates = con.execute(
                    "SELECT base_dry_lakh_acre, approved_site_sqft FROM v_hoskote_village_matrix WHERE location_id = ?",
                    [m["location_id"]]).fetchall()
                detail = " | base dry Rs {:g} lakh/acre, approved site Rs {:,.0f}/sqft".format(*rates[0]) \
                    if rates and None not in rates[0] else ""
                print(f"  --hobli \"{m['hobli']}\"  ({m['village']}){detail}")
            print("No value was calculated.")
            return 2, out
        place = matches[0]
        if place["method"] != "EXACT":
            notes.append(f"'{a.village}' matched to {place['village']} by {place['method']}: confirm")
        if place["method"] == "NAMED_IN_ROW" or (place["hobli"] == "Kasaba (Town)" and place["method"] != "EXACT"):
            a.project = a.project or a.village
        rows = pick_hoskote(con, a, place, notes)
        where = f"{place['village']}, {place['hobli']} hobli, Hoskote"
    else:
        rows = pick_mandya(con, a, notes)
        where = f"{a.village}, Mandya city"
        if not rows:
            print(f"No Mandya rate for '{a.village}'. Only city wards 1-7 and 9-35 are loaded, no rural villages.")
            for note in notes:
                print(f"- {note}")
            return 1, out

    sqft = a.area * SQFT_PER[a.unit]
    guntas = sqft / SQFT_PER["gunta"]
    declared = None if a.price is None else a.price * (1 if a.price_unit == "total" else sqft / SQFT_PER[a.price_unit])
    print(f"{where} | {a.category} | {a.area:g} {a.unit} = {sqft:,.0f} sqft = {guntas:.2f} guntas")
    if declared is not None:
        print(f"Price {money(declared)} = Rs {declared / sqft:,.0f}/sqft = {money(declared / sqft * 43560)} per acre")

    heading("Statutory rule")
    pct = statutory(con, a, guntas, notes)

    heading("Guidance value")
    values, shown, bands = [], set(), []
    for r in rows:
        if r["raw_serial_no"] + r["gv_id"][:3] not in shown:
            shown.add(r["raw_serial_no"] + r["gv_id"][:3])
            print(f"Sl. {r['raw_serial_no']} (PDF p. {r['page_no']}, {r['ward_or_hobli']}"
                  + (f" Block {r['block_no']}" if r["block_no"] else "")
                  + f"): {'general village rate' if r['is_catchall_band'] else r['survey_or_road_band'].rstrip(' (')}"
                  + (f" [{', '.join(r['corridor_tags'])}]" if r["corridor_tags"] else ""))
            raw = r["raw_source_row"]
            print(f"  raw: {raw[:1500]}{'... (cut)' if len(raw) > 1500 else ''}")
        value = None if pct is None else r["rate_per_sqft"] * pct * sqft
        if value is not None:
            values.append(value)
        unit = "lakh/acre (assumed unit)" if r["land_category"] in FARM else "per sqm"
        bands.append({"serial": r["raw_serial_no"], "page": r["page_no"], "place": r["ward_or_hobli"],
                      "band": "general village rate" if r["is_catchall_band"] else r["survey_or_road_band"],
                      "land": r["land_category"], "rate": r["raw_rate_value"], "unit": unit, "parcel_value": value,
                      "review": r["review_reason"] if r["needs_manual_review"] else None})
        print(f"  {r['land_category']}: {r['raw_rate_value']:,.0f} {unit} -> parcel {money(value)}"
              + (f" | REVIEW: {r['review_reason']}" if r["needs_manual_review"] else ""))
    if not rows:
        print("No rate for this category in the gazette row.")
    low, high = (min(values), max(values)) if values else (None, None)
    if a.category in ("AGRICULTURAL", "DC_CONVERTED") and a.taluk == "hoskote" and len(values) > 1:
        notes.append("Range covers dry, wet and garden land: the RTC shows which applies")
    print(f"Parcel guidance value: {span(low, high)}")
    for note in notes:
        print(f"- {note}")

    out |= {"where": where, "sqft": sqft, "declared": declared, "bands": bands, "low": low, "high": high,
            "closing": [], "tax_flag": None}

    heading("Closing cost and tax flag")
    if declared is None:
        print("Give --price to estimate these.")
    else:
        kinds = {"urban": ["URBAN"], "gp": ["GRAM_PANCHAYAT"]}.get(a.jurisdiction)
        if not kinds:
            known = "MUNICIPAL" if a.taluk == "mandya" else place["jurisdiction_type"]
            kinds = [known] if known else ["URBAN", "GRAM_PANCHAYAT"]
        bases = [max(declared, v) for v in (low, high) if v is not None] or [declared]
        for kind in kinds:
            rate = float(con.execute("SELECT total_rate FROM v_closing_cost_rates WHERE jurisdiction_type = ?",
                                     [kind]).fetchall()[0][0])
            out["closing"].append({"jurisdiction": kind, "rate": rate, "low": min(bases) * rate, "high": max(bases) * rate})
            print(f"{kind} {rate:.2%} on the higher of price and guidance: "
                  f"{span(min(bases) * rate, max(bases) * rate)}")
        if not values:
            print("No guidance value: based on price only, so a minimum.")
        limit = max(50000, 0.10 * declared)
        over = sum(v - declared > limit for v in values)
        if values:
            gap = f"guidance is {span(low - declared, high - declared, lambda v: f'Rs {v / 1e5:+,.2f} lakh')} against price"
            verdict = "NO" if not over else "YES" if over == len(values) else f"YES for {over} of {len(values)} rates"
            out["tax_flag"] = verdict
            print(f"Income-tax safe-harbour flag: {verdict} ({gap}; limit {money(limit)}). Ask a CA; not tax advice.")
        print("Rates effective 2025-08-31. Re-check the notification before a real transaction.")

    if place:
        heading("Historical Guidance Trend (2017–18 → 2023–24, secondary copy)")
        trend_section(con, place)

    heading("K-RERA")
    rera_section(con, a, place)

    heading("Local price evidence (same place and category)")
    location_ids = sorted({r["location_id"] for r in rows}) or [place["location_id"]]
    tiers = comparables(con, location_ids, a.category)
    for name, t in tiers.items():
        print(f"{name}: n_total = {t['n_total']}, n_usable = {t['n_usable']}, outliers {t['outliers']}, latest {t['latest'] or 'none'}"
              + (f", STALE {t['stale']} of {t['n_usable']} usable (over {STALE_DAYS} days)" if t["stale"] else ""))
        if name == "Asking":
            asking_section(con, location_ids, a.category)

    heading("Legal readiness")
    check = legal_check(con, a, location_ids)
    steps = legal_section(con, a, check)

    heading("Valuation")
    flagged = any(r["needs_manual_review"] for r in rows) or not rows
    band, why, confidence, because = valuation(
        declared and declared / sqft, low and low / sqft, high and high / sqft, tiers, flagged,
        bool(check and check["meets_category_threshold"]))
    print(f"Valuation band: {band} ({why})")
    print(f"Confidence: {confidence} ({because})")
    print(f"Guidance date: {', '.join(sorted({str(r['effective_date']) for r in rows})) or 'none'}")
    print("Risk indicator only, not title clearance.")
    out |= {"tiers": tiers, "check": check, "legal_steps": steps, "valuation": band, "valuation_why": why,
            "confidence": confidence, "confidence_why": because}
    return 0, out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    a = parse_args()
    with duckdb.connect(str(DB), read_only=True) as con:
        return report(con, a)[0]


if __name__ == "__main__":
    sys.exit(main())
