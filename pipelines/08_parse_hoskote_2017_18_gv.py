"""Parse the 2017-18 Hoskote guidance values (a third-party English copy) into guidance_values.

Town: Sl. 1-82. Villages: Sl. 83-659. Loaded as source_tier SECONDARY_COPY, so current-rate views
and the parcel lookup never read it. Idempotent: replaces the 2017-18 rows only.

The PDF prints no hobli headings. Its villages run in the same order as the 2023-24 gazette, so
each hobli starts at the serial of its first village, and every rural row is flagged for that.
"""
import re
import sys

import duckdb
import pymupdf

from gazette import in_band, number, row_bands, rules, site_rates, split_columns, verbatim
from landdb import DB, ROOT, load_guidance
from locate import key

sys.stdout.reconfigure(encoding="utf-8")

PDF = "data/raw/sro_guidance_pdfs/hoskote_2017_18/Hosakote_2017_18.pdf"
EFFECTIVE = "2017-04-01"  # start of the financial year; the PDF prints no date
SECONDARY = "secondary_copy_exact_effective_date_unverified"
TOWN_PAGES = 6

TOWN_EDGES = [24, 66, 214, 298, 758]
TOWN_COLUMNS = ["serial", "english", "SITE_MUNICIPAL", "APARTMENT_SBUA"]
RURAL_EDGES = [24, 66, 214, 298, 373, 440, 517, 594, 651, 758]
RURAL_COLUMNS = ["serial", "english", "AGRI_DRY", "AGRI_WET", "AGRI_GARDEN",
                 "SITE_GRAMATANA", "SITE_APPROVED", "APARTMENT_SBUA", "VILLA_PLOT"]
AGRI = RURAL_COLUMNS[2:5]
UNITS = dict.fromkeys(AGRI, "INR_LAKH_PER_ACRE") | {
    "APARTMENT_SBUA": "INR_PER_SQM_SBUA", "VILLA_PLOT": "INR_PER_SQM_SBUA"}

# First serial of each hobli, and the village it must name.
HOBLI_STARTS = {83: ("Kasaba", "Alappanahalli"), 199: ("Anugondanahalli", "Anugondanahlli"),
                277: ("Sulibele", "Agrahara T"), 396: ("Nandagudi", "Agrahara Vadahalli"),
                524: ("Jadigenahalli", "Appasandra")}
# Printed spelling -> 2023-24 village, each at the same place in the village order.
ALIASES = {199: "Anugondanahalli", 372: "Shivapura", 385: "Sonnapura", 393: "Hosadimbahalli1"}

# Defects read off the page images. Rates stay on the serial they are printed against.
KNOWN_DEFECTS = {
    71: "apartment_rate_may_belong_to_sl_72",
    122: "road_row_with_site_rate_and_no_farmland_rate",
    234: "name_cell_shifted_rates_follow_narayanakere",
    290: "survey_cell_is_spreadsheet_date",
    368: "village_only_row_names_a_highway",
    570: "rate_printed_on_unnumbered_line_above",
}

HIGHWAY = re.compile(r"\(?\s*\bN\.?\s*H\.?\s*-?\s*(?:4|207)\s*\)?", re.I)
ROAD = re.compile(r"roa\s?d|\bN\.?\s*H\b|\bNH\s*\d", re.I)
SURVEY_WORD = re.compile(r"[\s,(]*\bsy\.?\s*no\b[\s.':s,>]*$|[\s,(.]+$", re.I)
INDUSTRIAL = re.compile(r"ind\w{0,2}us?trial", re.I)


def extract() -> list[dict]:
    """One record per serial. A band without a serial belongs to the row it is printed beside."""
    records: list[dict] = []
    pending: list[list[list[str]]] = []
    doc = pymupdf.open(ROOT / PDF)
    for page in doc:
        town = page.number < TOWN_PAGES
        edges, names = (TOWN_EDGES, TOWN_COLUMNS) if town else (RURAL_EDGES, RURAL_COLUMNS)
        vertical, horizontal = rules(page)
        missing = [e for e in edges if not any(abs(e - x) <= 2 for x, *_ in vertical)]
        if missing:
            raise SystemExit(f"PDF page {page.number + 1}: no ruled line near x={missing}")
        words, used = page.get_text("words"), 0
        for band in row_bands(horizontal, 45):
            inside = in_band(words, band)
            used += len(inside)
            cells = split_columns(inside, edges)
            serial, text = " ".join(cells[0]), " ".join(cells[1])
            if serial == "1" and text == "2":
                continue  # column-number row
            if not serial.isdigit():
                if serial and page.number not in (0, TOWN_PAGES):
                    raise SystemExit(f"PDF page {page.number + 1}: unexpected serial {serial!r}")
                if serial or not text:
                    continue  # title, header or blank band
                if re.match(r"[\d\s,.&-]+$", text) and not pending:
                    records[-1]["cells"]["english"] += cells[1]  # rest of the survey list above
                else:
                    pending.append(cells)  # name printed above the band with the serial
                continue
            merged = [sum(parts, []) for parts in zip(*pending, cells)]
            pending = []
            records.append({"serial": int(serial), "town": town, "page": page.number + 1,
                            "cells": dict(zip(names, merged))})
        if used != len(words):
            raise SystemExit(f"PDF page {page.number + 1}: {len(words) - used} words outside the table")
    if pending:
        raise SystemExit("Name without a serial at the end")
    return records


def split_name(name: str) -> tuple[str, str | None]:
    """Return (road or layout name, survey numbers)."""
    plain = HIGHWAY.sub(lambda m: "#" * len(m[0]), name)  # hide the 4 and 207 of highway names
    found = re.search(r"\d", plain)
    if not found:
        return name.strip(" (.,"), None
    head, tail = name[:found.start()], name[found.start():]
    after = re.search(r"\bMain Road\b", tail)  # Sl. 481 prints the road name last
    if after:
        head, tail = f"{head.strip()} {after[0]}", tail[:after.start()]
    tail = re.sub(r"(\d)\s*[-_]\s*(\d)", r"\1 to \2", tail)
    return SURVEY_WORD.sub("", head).strip(), tail.strip(" .,)&(") or None


def annotate(records: list[dict], places: dict) -> list[str]:
    """Add village, band, location and review reasons. Returns the villages with no 2023-24 match."""
    hobli = village = location = None
    base_rates: dict = {}
    unmatched = []
    for r in records:
        serial = r["serial"]
        r["name"] = name = " ".join(" ".join(r["cells"]["english"]).split())
        r["rates"] = rates = {c: v for c in r["cells"] if c not in ("serial", "english")
                              and (v := number(" ".join(r["cells"][c]))) is not None}
        r["reasons"] = [SECONDARY]
        r["inferred"] = False
        if serial in KNOWN_DEFECTS:
            r["reasons"].append(KNOWN_DEFECTS[serial])
        if not rates:
            r["reasons"].append("no_rate_printed")
        if r["town"]:
            r.update(ward="Town", band=name, surveys=None, base=False, location=places["Kasaba (Town)", key("Hoskote Town")])
            if re.search(r"\bsy\b|\d/\d", name, re.I):
                r["band"], r["surveys"] = split_name(name)
            continue

        if serial in HOBLI_STARTS:
            hobli, first = HOBLI_STARTS[serial]
            if name != first:
                raise SystemExit(f"Sl. {serial}: expected {first}, found {name}")
        r["ward"] = hobli
        r["reasons"].append("hobli_inferred_from_row_order")
        r["band"], r["surveys"] = split_name(name)
        if serial == 290:
            r["surveys"] = None
        farmland = any(c in rates for c in AGRI)
        r["base"] = serial == 368 or "SITE_GRAMATANA" in rates or (
            farmland and bool(name) and not ROAD.search(name) and r["surveys"] is None)
        if r["base"]:
            printed = HIGHWAY.sub("", name).strip()
            village = ALIASES.get(serial, printed)
            location = places.get((hobli, key(village)))
            if location is None:
                unmatched.append(f"Sl. {serial} {printed} ({hobli})")
                r["reasons"].append("village_not_in_2023_24_gazette")
            elif serial in ALIASES:
                r["reasons"].append(f"village_spelling_matched_by_position_to_{village}")
            base_rates, r["band"] = rates, "BASE"
        elif not name:
            r["reasons"].append("blank_name_cell")
            r["inferred"] = True
        elif key(village)[:5] not in key(name):
            r["reasons"].append("village_inferred_from_row_order")
            r["inferred"] = True
        if serial == 234:
            r["inferred"] = True
        r["location"] = location
        if farmland and not r["base"] and not ROAD.search(name) and key(r["band"]) in ("", key(village)):
            r["reasons"].append("road_name_missing")

        if r["surveys"] and re.search(r"\d \d", r["surveys"]):
            r["reasons"].append("survey_number_split_by_line_wrap")
        if farmland and not all(c in rates for c in AGRI):
            r["reasons"].append("partial_farmland_rates")
        elif farmland:
            if not rates["AGRI_DRY"] <= rates["AGRI_WET"] <= rates["AGRI_GARDEN"]:
                r["reasons"].append("inverted_agri_rates")
            if not r["base"] and any(rates[c] < base_rates.get(c, 0) for c in AGRI):
                r["reasons"].append("road_rate_below_village_base")
        if rates.get("SITE_APPROVED", 0) > 5 * rates.get("SITE_GRAMATANA", float("inf")):
            r["reasons"].append("gramatana_far_below_approved_site")
    return unmatched


def build(records: list[dict]) -> list[dict]:
    rows = []
    for r in records:
        for category, raw in (r["rates"] or {None: None}).items():
            if category in AGRI:
                per_acre = raw * 100000
                per_sqft = per_acre / 43560
            else:
                per_sqft, per_acre = site_rates(raw)
            # The town table prints plain "per Square Meter" for apartments.
            unit = "INR_PER_SQM" if r["town"] else UNITS.get(category, "INR_PER_SQM")
            if category == "SITE_APPROVED" and INDUSTRIAL.search(r["name"]):
                category = "SITE_INDUSTRIAL"
            rows.append({
                "gv_id": f"HSK17-{r['serial']:04d}-{category or 'NO_RATE'}", "location_id": r["location"],
                "sro_name": "Hoskote", "raw_serial_no": str(r["serial"]), "ward_or_hobli": r["ward"],
                "raw_village_name": r["name"] or None, "survey_or_road_band": r["band"] or None,
                "attached_survey_nos": r["surveys"], "land_category": category, "raw_rate_value": raw,
                "raw_rate_unit": unit if raw is not None else None,
                "rate_per_sqft": per_sqft, "rate_per_acre": per_acre, "is_catchall_band": r["base"],
                "effective_date": EFFECTIVE, "source_pdf": PDF, "page_no": r["page"],
                "parse_confidence": 0.5 if r["inferred"] else 1.0, "needs_manual_review": True,
                "review_reason": ";".join(r["reasons"]), "raw_source_row": verbatim(r["cells"]),
                "source_tier": "SECONDARY_COPY", "fiscal_year": "2017-18",
            })
    return rows


def main() -> None:
    records = extract()
    if [r["serial"] for r in records] != list(range(1, 660)):
        raise SystemExit("Serials are not exactly 1-659 in order")
    if sum(r["town"] for r in records) != 82:
        raise SystemExit("Town section is not 82 rows")
    con = duckdb.connect(str(DB), read_only=True)
    found = con.execute("SELECT hobli, village_canonical, location_id FROM locations_crosswalk "
                        "WHERE taluk = 'Hoskote'").fetchall()
    con.close()
    places = {(h, key(v)): i for h, v, i in found}
    unmatched = annotate(records, places)
    seen = {r["location"] for r in records}
    absent = sorted(f"{v} ({h})" for h, v, i in found if i not in seen)
    base = [r for r in records if r["base"]]
    if len({r["location"] for r in base if r["location"]}) != sum(r["location"] is not None for r in base):
        raise SystemExit("Two base rows share one village")

    load_guidance("Hoskote", [], build(records))
    print(f"Villages: {len(base)} printed, {len(base) - len(unmatched)} matched to 2023-24")
    print("In 2017-18 but not 2023-24:", "; ".join(unmatched) or "none")
    print("In 2023-24 but not 2017-18:", "; ".join(absent) or "none")
    print("Matched by position, spelling differs:", "; ".join(
        f"Sl. {r['serial']} {r['name']} -> {ALIASES[r['serial']]}" for r in base if r["serial"] in ALIASES))


if __name__ == "__main__":
    main()
