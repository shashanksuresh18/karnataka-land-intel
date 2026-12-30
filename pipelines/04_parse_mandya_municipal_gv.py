"""Parse the Mandya municipal ward guidance values into guidance_values.

Covers PDF pp. 13-247: wards 1-7 and 9-35, Sl. 1-1783. The gazette file has no Ward 8 and no
rural hoblis. Idempotent: replaces the Mandya rows.
"""
import re
import sys
from collections import Counter

import pymupdf

from gazette import in_band, lines_of, number, row_bands, rules, site_rates, verbatim
from landdb import ROOT, load_guidance

sys.stdout.reconfigure(encoding="utf-8")

PDF = "data/raw/sro_guidance_pdfs/mandya/Mandya.pdf"
EFFECTIVE = "2023-10-01"
FIRST_PDF_PAGE = 13

# Serial column, then name/PID column. The other edges vary by page and are read from the
# ruled lines: Kannada/English split at x=347 or 381, rate column from x=627 or 689.
SERIAL_X = (68, 115)
RIGHT_X = 721
WARD = re.compile(r"WARD NO-\s*(\d+)\s*\(Block-\s*(\d+)\)")

# Printed serials known to repeat, by occurrence.
SERIAL_DEFECTS = {
    ("335", 2): "335_dup_expected_345",
    ("763", 1): "763_dup", ("763", 2): "763_dup",
    ("1697", 1): "1697_dup", ("1697", 2): "1697_dup",
}


def edge(vertical: list[tuple], low: float, high: float, y: float) -> float | None:
    """The rightmost vertical rule between low and high that crosses height y."""
    return max((x for x, y0, y1 in vertical if low < x < high and y0 - 1 <= y <= y1 + 1),
               default=None)


def join_pids(lines: list[str]) -> str:
    """Rejoin PIDs that wrap after a hyphen."""
    text = ""
    for line in lines:
        text += line if text.endswith("-") or not text else " " + line
    return text


def read_band(words: list[tuple], vertical: list[tuple], horizontal: list[tuple],
              band: tuple[float, float]) -> dict:
    """Split one ruled row into serial, Kannada name, English name, PID lines and rate lines."""
    middle = (band[0] + band[1]) / 2
    rate_x = edge(vertical, 600, 710, middle)
    if rate_x is None:
        raise SystemExit(f"No rate column rule at y={middle:.0f}")
    inside = in_band(words, band)
    cell = {
        "serial": lines_of([w for w in inside if w[0] < SERIAL_X[1] - 1]),
        "kannada": [], "english": [], "pids": [],
        "rate": lines_of([w for w in inside if w[0] >= rate_x - 1]),
    }
    body = [w for w in inside if SERIAL_X[1] - 1 <= w[0] < rate_x - 1]
    for part in row_bands([(band[0], 0, 999), (band[1], 0, 999)]
                          + [h for h in horizontal if band[0] < h[0] < band[1]], 200):
        words_here = in_band(body, part)
        split = edge(vertical, 300, 400, (part[0] + part[1]) / 2)
        if split is None:
            cell["pids"] += lines_of(words_here)
        else:
            cell["kannada"] += lines_of([w for w in words_here if w[0] < split - 1])
            cell["english"] += lines_of([w for w in words_here if w[0] >= split - 1])
    if len(inside) != sum(len(line.split()) for lines in cell.values() for line in lines):
        raise SystemExit(f"Words lost in the row at y={middle:.0f}")
    return cell


def extract() -> list[dict]:
    records: list[dict] = []
    ward = block = None
    doc = pymupdf.open(ROOT / PDF)
    for page in list(doc)[FIRST_PDF_PAGE - 1:]:
        page_no = page.number + 1
        words = page.get_text("words")
        if page.get_text().split()[0] != str(page_no + 1):
            raise SystemExit(f"PDF page {page_no}: unexpected printed page number")
        vertical, horizontal = rules(page)
        for band in row_bands(horizontal, 90):
            cell = read_band(words, vertical, horizontal, band)
            serial = " ".join(cell["serial"])
            text = " ".join(cell["english"] + cell["pids"])
            if not any(cell.values()) or "VILLAGE/LAYOUT/WARD" in text:
                continue
            heading = WARD.search(text)
            # Sl. 490 and 1703 are real rows whose cell also covers the next block's heading.
            merged = bool(heading and cell["rate"])
            if heading and not merged:
                ward, block = heading.groups()
                if not serial:
                    continue
            if serial:
                if not serial.isdigit():
                    raise SystemExit(f"PDF page {page_no}: unexpected serial {serial!r}")
                records.append({"serial": serial, "ward": ward, "block": block, "page": page_no,
                                "heading": bool(heading) and not merged, "merged": merged,
                                "cells": cell})
            else:  # rest of a row that began on the previous page
                for name, lines in cell.items():
                    records[-1]["cells"][name] += lines
            if merged:
                records[-1]["merged"] = True
                ward, block = heading.groups()
    return records


def realign(records: list[dict]) -> None:
    """Undo a serial cell that also covers the previous row's PIDs and rate (Sl. 1480/1481).

    Recognised by two complete rates in one row after a row with none. The PIDs printed
    above the second road name belong to the first. The extracted cells stay in "raw".
    """
    for previous, r in zip([None] + records, records):
        r["raw"] = {k: list(v) for k, v in r["cells"].items()}
        r["realigned"] = False
        rates = r["cells"]["rate"]
        if len(rates) > 1 and all(len(x) >= 4 for x in rates):
            road = re.search(r"\((\d+)\)", " ".join(previous["cells"]["english"]))
            pids = r["cells"]["pids"]
            if (len(rates) != 2 or previous["cells"]["rate"] or previous["cells"]["pids"]
                    or not road or f"-{road[1]}-" not in pids[0]):
                raise SystemExit(f"Sl. {r['serial']}: cannot assign rates {rates}")
            previous["cells"].update(rate=rates[:1], pids=pids)
            r["cells"].update(rate=rates[1:], pids=[])
            previous["realigned"] = r["realigned"] = True


def build(records: list[dict]) -> tuple[list[dict], list[dict]]:
    locations, rows, seen = {}, [], Counter()
    totals = Counter(r["serial"] for r in records)
    for r in records:
        serial, cells = r["serial"], r["cells"]
        seen[serial] += 1
        name = WARD.sub("", " ".join(cells["english"])).strip() if r["merged"] else (
            " ".join(cells["english"]))
        pids = join_pids(cells["pids"])
        reasons = []
        defect = SERIAL_DEFECTS.get((serial, seen[serial]))
        if defect:
            reasons.append(defect)
        elif totals[serial] > 1 and serial != "335":
            raise SystemExit(f"Sl. {serial} repeats and is not a known defect")

        rate = number("".join(cells["rate"]))
        wrapped = len(cells["rate"]) > 1
        if wrapped:
            reasons.append("wrapped_rate_check")
        if r["realigned"]:
            reasons.append("serial_cell_misaligned")
        if r["merged"]:
            reasons.append("ward_heading_merged_into_row")
        if r["heading"]:
            reasons.append("heading_row_with_serial")
        elif rate is None:
            reasons.append("blank_rate")
        elif not 1000 <= rate <= 200000:
            reasons.append("implausible_rate")
        if not r["heading"] and not name:
            reasons.append("blank_name")
        # Every PID starts with its ward and block numbers.
        prefixes = set(re.findall(r"(?<![\w-])(\d+-\d+)-\d+-\w", pids))
        if prefixes - {f"{r['ward']}-{r['block']}"}:
            reasons.append("pid_prefix_differs_from_ward_block")

        location_id = f"MND-MND-MUNICIPAL-WARD-{int(r['ward']):02d}"
        locations.setdefault(location_id, {
            "location_id": location_id, "state": "Karnataka", "district": "Mandya",
            "taluk": "Mandya", "hobli": "Kasaba (Municipal)",
            "village_canonical": f"Mandya City Ward {r['ward']}",
            "jurisdiction_type": "MUNICIPAL", "sro_name": "Mandya",
            "crosswalk_status": "GAZETTE_ONLY_UNMATCHED",
        })
        per_sqft, per_acre = site_rates(rate)
        suffix = f"-{seen[serial]}" if totals[serial] > 1 else ""
        rows.append({
            "gv_id": f"MND-{int(serial):04d}{suffix}", "location_id": location_id,
            "sro_name": "Mandya", "raw_serial_no": serial,
            "ward_or_hobli": f"Ward {r['ward']}", "block_no": r["block"],
            "raw_village_name": name or None, "raw_kannada_name": " ".join(cells["kannada"]) or None,
            "survey_or_road_band": None if r["heading"] else name or None,
            "attached_survey_nos": pids or None,
            "land_category": None if r["heading"] else "SITE_MUNICIPAL",
            "raw_rate_value": rate, "raw_rate_unit": "INR_PER_SQM",
            "rate_per_sqft": per_sqft, "rate_per_acre": per_acre, "is_catchall_band": False,
            "effective_date": EFFECTIVE, "source_pdf": PDF, "page_no": r["page"],
            "source_tier": "OFFICIAL_GAZETTE", "fiscal_year": "2023-24",
            "parse_confidence": 0.5 if wrapped or r["realigned"] else 1.0,
            "needs_manual_review": bool(reasons), "review_reason": ";".join(reasons) or None,
            "raw_source_row": verbatim(r["raw"]),
        })
    return list(locations.values()), rows


def main() -> None:
    records = extract()
    realign(records)
    wards = {int(r["ward"]) for r in records}
    if wards != set(range(1, 36)) - {8}:
        raise SystemExit(f"Unexpected wards: {sorted(wards)}")
    load_guidance("Mandya", *build(records))


if __name__ == "__main__":
    main()
