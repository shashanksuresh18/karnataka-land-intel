"""Parse the Hoskote SRO 2023-24 guidance values into guidance_values.

Town: Sl. 1-215. Rural: Sl. 216-991. Annexure-3 (printed pp. 235-241) is skipped: it holds
building and apartment rules, not land rates. Idempotent: replaces the Hoskote rows.
"""
import re
import sys
from collections import defaultdict

import pymupdf

from gazette import in_band, number, row_bands, rules, site_rates, split_columns, verbatim
from landdb import ROOT, load_guidance

sys.stdout.reconfigure(encoding="utf-8")

PDF = "data/raw/sro_guidance_pdfs/hoskote/Hoskote.pdf"
EFFECTIVE = "2023-10-01"
PRINTED_OFFSET = 168
LAST_PDF_PAGE = 66

# Column edges in points. check_edges() confirms them against the ruled lines on each page.
TOWN_EDGES = [35, 61, 220, 367, 494, 607, 756]
TOWN_COLUMNS = ["serial", "kannada", "english", "ward", "SITE_MUNICIPAL", "APARTMENT_SBUA"]
RURAL_EDGES = [35, 74, 227, 347, 374, 427, 487, 554, 620, 700, 756]
RURAL_COLUMNS = ["serial", "kannada", "english", "AGRI_DRY", "AGRI_WET", "AGRI_GARDEN",
                 "SITE_GRAMATANA", "SITE_APPROVED", "APARTMENT_SBUA", "VILLA_PLOT"]
AGRI = ("AGRI_DRY", "AGRI_WET", "AGRI_GARDEN")
RATE_COLUMNS = set(TOWN_COLUMNS[4:] + RURAL_COLUMNS[3:])

HOBLIS = ["Kasaba", "Anugondanahalli", "Sulibele", "Nandagudi", "Jadigenahalli"]
HOBLI_WORD = "ºÉÆÃ§½"
# The Sulibele heading prints Kannada in the English column too.
KANNADA_HOBLIS = {"¸ÀÆ°¨É¯É": "Sulibele"}

# The 2017-18 copy prints Rs lakh per acre, but only the missing pp. 1-168 can settle it for 2023-24.
UNIT_PENDING = "farmland_unit_pending_pp_1_168_supported_by_2017_18_copy"

# Gazette defects found by reading the document; see CLAUDE.md.
# Sl. 297/298 and 757/758 are not listed: each pair names two different highways.
KNOWN_DUPLICATE_BANDS = {217, 218, 350, 351, 385, 386, 674, 675, 815, 816, 911, 912}
# Sl. 823 is Alagondanahalli's base row (its Kannada cell says so), but its English cell
# is a copy of Sl. 822, the Attivatta NH-4 row.
COPIED_ENGLISH_CELL = {823: "Alagondanahalli"}

INDUSTRIAL = re.compile(r"ind\w{0,2}us?trial", re.I)
ROAD = re.compile(
    r"\bN\.?\s?H\b|\bS\.?\s?H\b|NH\s?-?\s?\d|SH\s?-?\s?\d|\broa?d\b|\braod\b|highway|attached",
    re.I)
SURVEY = re.compile(
    r"\b(?:attached\s+)?(?:s?serve|survey|sy|s)\b[\s./]*no\b[\s.]*|\battached\s+sy\b[\s.]*", re.I)
KANNADA_SURVEY = re.compile(r"(?:¸ÀªÉð|¸ÀgÉé|¸À\.)\s*£ÀA[\s.]*")


def check_edges(page: pymupdf.Page, edges: list[float]) -> None:
    ruled = {round(x) for x, y0, y1 in rules(page)[0]}
    missing = [e for e in edges if not any(abs(e - r) <= 2 for r in ruled)]
    if missing:
        raise SystemExit(f"PDF page {page.number + 1}: no ruled line near x={missing}")


def extract() -> list[dict]:
    """Return one record per serial number, with cells split over two pages rejoined."""
    records: list[dict] = []
    section, hobli = "town", None
    doc = pymupdf.open(ROOT / PDF)
    for page in list(doc)[:LAST_PDF_PAGE]:
        page_no = page.number + 1
        printed = page.get_text().split()[0]
        if printed != str(page_no + PRINTED_OFFSET):
            raise SystemExit(f"PDF page {page_no}: printed number is {printed}")
        words = page.get_text("words")
        if section == "town":
            check_edges(page, TOWN_EDGES)
        if section == "rural" or page_no == 9:
            check_edges(page, RURAL_EDGES)

        for band in row_bands(rules(page)[1], 45):
            inside = in_band(words, band)
            if section == "town" and any(w[4].startswith("Hobli/Village/Sy.No/") for w in inside):
                section = "rural"
                continue
            edges, names = ((TOWN_EDGES, TOWN_COLUMNS) if section == "town"
                            else (RURAL_EDGES, RURAL_COLUMNS))
            cells = dict(zip(names, split_columns(inside, edges)))
            serial = " ".join(cells["serial"])
            text = " ".join(cells["kannada"] + cells["english"])
            if not text or (section == "town" and not serial and "G¥À" in text):
                continue  # blank band, or the title between the two tables
            if serial == "1" and cells["kannada"] == ["2"]:
                continue  # column-number row under the first header
            if section == "rural" and HOBLI_WORD in text and not serial:
                hobli = next((h for h in HOBLIS if h in text), None) or next(
                    h for k, h in KANNADA_HOBLIS.items() if k in text)
                continue
            if serial.isdigit():
                records.append({"serial": int(serial), "section": section, "hobli": hobli,
                                "page": page_no, "cells": cells})
            elif serial:
                if "¸ÀA" not in serial:
                    raise SystemExit(f"PDF page {page_no}: unexpected serial {serial!r}")
            else:  # rest of a row that began on the previous page
                for name, lines in cells.items():
                    if lines and name in RATE_COLUMNS and records[-1]["cells"].get(name):
                        raise SystemExit(f"Sl. {records[-1]['serial']}: rate on both pages")
                    records[-1]["cells"][name] = records[-1]["cells"].get(name, []) + lines
    return records


def slug(text: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "-", text.upper()).strip("-")


def survey_numbers(english: str, kannada: str) -> str | None:
    """Text after 'Sy. No.', from the English cell or else the Kannada one."""
    for text, pattern in ((english, SURVEY), (kannada, KANNADA_SURVEY)):
        found = pattern.search(text)
        if found and re.search(r"\d", text[found.end():]):
            tail = re.sub(r"jAz\s?À", " to ", text[found.end():])
            return re.sub(r"\s+", " ", tail).strip(" .,)")
    return None


def road_class(name: str) -> str:
    compact = re.sub(r"[\s.()-]", "", name).upper()
    for pattern in (r"NH\d+", r"SH\d+"):
        found = re.search(pattern, compact)
        if found:
            return found[0]
    for key in ("EXPRESS", "NH", "SH", "SUBROAD", "MAIN"):
        if key in compact:
            return key
    return "ROAD"


def similar(name: str, village: str) -> bool:
    """True if the row names its village, allowing small spelling changes."""
    letters = lambda s: re.sub(r"[^a-z]", "", s.lower())
    return letters(village)[:5] in letters(name)


def annotate(records: list[dict]) -> None:
    """Add village, ward, band and review reasons to each record."""
    village, base_rates = None, {}
    ward = block = None
    for r in records:
        cells = r["cells"]
        name = " ".join(cells["english"])
        kannada = " ".join(cells["kannada"])
        rates = {c: number(" ".join(cells[c])) for c in cells if c in RATE_COLUMNS}
        r["reasons"], r["inferred"] = [], False
        zeros = [c for c, v in rates.items() if v == 0]
        if zeros:
            r["reasons"].append("zero_in_" + "_".join(zeros).lower())
        r["rates"] = rates = {c: v for c, v in rates.items() if v}
        if not rates:
            raise SystemExit(f"Sl. {r['serial']} has no rate")
        r["name"], r["kannada"] = name, kannada
        r["surveys"] = survey_numbers(name, kannada)

        if r["section"] == "town":
            found = re.findall(r"£[ÀA]+\s*(\d+)", " ".join(cells["ward"]))
            if len(found) == 2:
                ward, block = found
            elif cells["ward"]:
                raise SystemExit(f"Sl. {r['serial']}: unreadable ward {cells['ward']}")
            if "APARTMENT_SBUA" in rates:
                ward = block = None  # ward headings stop where the project list starts
            r.update(village="Hoskote Town", ward="Town" + (f" Ward {ward}" if ward else ""),
                     block=block, band=name, base=False)
            continue

        r.update(ward=r["hobli"], block=None)
        copied = COPIED_ENGLISH_CELL.get(r["serial"])
        # Only a village's general row carries a gramatana rate. Shettahalli K (Sl. 775)
        # has none, and is recognised as a farmland row naming no road or survey number.
        r["base"] = "SITE_GRAMATANA" in rates or (
            "AGRI_DRY" in rates and not ROAD.search(name) and not SURVEY.search(name))
        if r["base"]:
            village = copied or re.sub(r"\s*\(\s*N\s?H.*?\)", "", name).strip()
            village = village[0].upper() + village[1:]
            base_rates = rates
            r["band"] = "BASE"
        else:
            found = SURVEY.search(name)
            r["band"] = re.sub(r"(?i)\s*attached\s*$", "", name[:found.start()] if found else name)
            if not similar(name, village):
                r["reasons"].append("village_inferred_from_row_order")
                r["inferred"] = True
        r["village"] = village
        if copied:
            r["reasons"].append("english_cell_copied_from_previous_row")

        if all(c in rates for c in AGRI):
            dry, wet, garden = (rates[c] for c in AGRI)
            if dry > wet or wet > garden:
                r["reasons"].append("inverted_agri_rates")
            if not r["base"] and any(rates[c] < base_rates.get(c, 0) for c in AGRI):
                r["reasons"].append("road_rate_below_village_base")

    # Two bands for the same road in one village leave the applicable rate unclear.
    bands = defaultdict(list)
    for r in records:
        if r["section"] == "rural" and not r["base"] and "AGRI_DRY" in r["rates"]:
            bands[r["hobli"], r["village"], road_class(r["band"])].append(r["serial"])
    repeated = {s for group in bands.values() if len(group) > 1 for s in group}
    for r in records:
        if r["serial"] in KNOWN_DUPLICATE_BANDS | repeated:
            r["reasons"].append("duplicate_road_band")


def build(records: list[dict]) -> tuple[list[dict], list[dict]]:
    locations, rows = {}, []
    for r in records:
        town = r["section"] == "town"
        hobli = "Kasaba (Town)" if town else r["hobli"]
        location_id = f"BLRR-HSK-{slug(hobli)}-{slug(r['village'])}"
        locations.setdefault(location_id, {
            "location_id": location_id, "state": "Karnataka", "district": "Bengaluru Rural",
            "taluk": "Hoskote", "hobli": hobli, "village_canonical": r["village"],
            "jurisdiction_type": "MUNICIPAL" if town else None, "sro_name": "Hoskote",
            "crosswalk_status": "GAZETTE_ONLY_UNMATCHED",
        })
        for category, raw in r["rates"].items():
            reasons = list(r["reasons"])
            if category in AGRI:
                per_acre = raw * 100000
                per_sqft = per_acre / 43560
                unit = "INR_LAKH_PER_ACRE_PROVISIONAL"
                reasons.insert(0, UNIT_PENDING)
            else:
                per_sqft, per_acre = site_rates(raw)
                unit = "INR_PER_SQM_SBUA" if category == "APARTMENT_SBUA" else "INR_PER_SQM"
                if category == "SITE_APPROVED" and INDUSTRIAL.search(r["name"]):
                    category = "SITE_INDUSTRIAL"
            rows.append({
                "gv_id": f"HSK-{r['serial']:04d}-{category}", "location_id": location_id,
                "sro_name": "Hoskote", "raw_serial_no": str(r["serial"]),
                "ward_or_hobli": r["ward"], "block_no": r["block"],
                "raw_village_name": r["name"], "raw_kannada_name": r["kannada"],
                "survey_or_road_band": r["band"], "attached_survey_nos": r["surveys"],
                "land_category": category, "raw_rate_value": raw, "raw_rate_unit": unit,
                "rate_per_sqft": per_sqft, "rate_per_acre": per_acre,
                "is_catchall_band": r["base"], "effective_date": EFFECTIVE, "source_pdf": PDF,
                "page_no": r["page"], "parse_confidence": 0.5 if r["inferred"] else 1.0,
                "needs_manual_review": bool(reasons), "review_reason": ";".join(reasons) or None,
                "raw_source_row": verbatim(r["cells"]), "source_tier": "OFFICIAL_GAZETTE", "fiscal_year": "2023-24",
            })
    return list(locations.values()), rows


def main() -> None:
    records = extract()
    serials = [r["serial"] for r in records]
    if serials != list(range(1, 992)):
        raise SystemExit("Serials are not exactly 1-991 in order")
    if [r["section"] for r in records].count("town") != 215:
        raise SystemExit("Town section is not 215 rows")
    annotate(records)
    load_guidance("Hoskote", *build(records))
    print("Skipped Annexure-3 (printed pp. 235-241)")


if __name__ == "__main__":
    main()
