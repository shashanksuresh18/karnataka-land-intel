"""Load data/ground_truth/*.csv (not *_template.csv). Safe to re-run: tables mirror the files."""
import csv
import hashlib
import sys
from datetime import date

import pyarrow as pa

from landdb import ASKING_DATE, ROOT, STALE_DAYS, connect
from locate import TALUK_ALIASES, key, parcel_key, resolve

DIR = ROOT / "data" / "ground_truth"

# Exact factors from CLAUDE.md, as square feet per unit.
SQFT_PER = {"sqft": 1.0, "sqm": 10.7639, "gunta": 1089.0, "acre": 43560.0, "hectare": 2.471 * 43560.0}
SQFT_PER_ACRE = 43560.0
CATEGORIES = {"AGRICULTURAL", "DC_CONVERTED", "GP_ESWATHU", "RERA_PLOTTED"}
STATUSES = {"ANNOUNCED", "APPROVED", "FUNDED_ACQUIRED", "UNDER_CONSTRUCTION", "COMPLETED", "STALLED"}
MIN_FOR_OUTLIERS = 5
YES_NO = {"TRUE": True, "YES": True, "FALSE": False, "NO": False}


def number(text: str | None, field: str) -> float | None:
    if not text:
        return None
    try:
        value = float(text.replace(",", "").replace("₹", "").strip())
    except ValueError:
        raise ValueError(f"{field}: '{text}' is not a plain number") from None
    if not 0 < value < float("inf"):
        raise ValueError(f"{field}: must be above zero")
    return value


def day(text: str | None, field: str) -> date | None:
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        raise ValueError(f"{field}: '{text}' is not YYYY-MM-DD") from None


def one_of(text: str | None, allowed, field: str) -> str:
    if text not in allowed:
        raise ValueError(f"{field}: '{text or ''}' is not one of {', '.join(sorted(allowed))}")
    return text


def unit(text: str | None, field: str) -> str:
    """'sq ft', 'Sqft' and 'sq.ft' all mean 'sqft'. Callers keep the original text as the raw unit."""
    name = "".join((text or "").casefold().replace(".", "").split())
    if name not in SQFT_PER:
        one_of(text, SQFT_PER, field)
    return name


def area(r: dict) -> dict:
    value = number(r["area_value"], "area_value")
    if value is None:
        return {"raw_area": None, "raw_area_unit": r["area_unit"], "area_sqft": None, "area_acres": None}
    sqft = value * SQFT_PER[unit(r["area_unit"], "area_unit")]
    return {"raw_area": value, "raw_area_unit": r["area_unit"], "area_sqft": sqft, "area_acres": sqft / SQFT_PER_ACRE}


def rates(price: float | None, sqft: float | None) -> dict:
    per_sqft = price / sqft if price and sqft else None
    return {"price_per_sqft": per_sqft, "price_per_acre": per_sqft and per_sqft * SQFT_PER_ACRE}


def place(con, r: dict) -> dict:
    matches, notes = resolve(con, r["taluk"] or "", r["village_canonical"] or "", r["hobli"])
    usable = [m for m in matches if m["method"] != "NAMED_IN_ROW"]
    if len(usable) == 1:
        location, note = usable[0]["location_id"], usable[0]["method"]
    elif usable:
        location, note = None, "AMBIGUOUS: in " + ", ".join(m["hobli"] for m in usable)
    else:
        location, note = None, "UNMATCHED: " + ("; ".join(notes) or "only named inside another village's row")
    raw = " | ".join(r[c] or "" for c in ("district", "taluk", "hobli", "village_canonical"))
    return {"location_id": location, "location_note": note, "raw_location": raw}


def asking(con, r: dict) -> dict:
    a, price = area(r), number(r["total_price_inr"], "total_price_inr")
    captured, listed = day(r["captured_date"], "captured_date"), day(r["listing_date"], "listing_date")
    if listed and listed > (captured or date.today()):
        raise ValueError("listing_date: after captured_date or in the future")
    return a | rates(price, a["area_sqft"]) | place(con, r) | {
        "land_category": one_of(r["land_category"], CATEGORIES, "land_category"),
        "survey_or_project": r["survey_or_project"], "asking_price_inr": price,
        "source": r["source"], "source_url": r["source_url"],
        "captured_date": captured, "listing_date": listed,
        "road_width_ft": number(r["road_width_ft"], "road_width_ft"),
        "approval_claimed": r["approval_claimed"], "notes": r["notes"]}


def quote(con, r: dict) -> dict:
    rate = number(r["quoted_rate"], "quoted_rate")
    per_sqft = rate / SQFT_PER[unit(r["quoted_unit"], "quoted_unit")] if rate else None
    return place(con, r) | {
        "survey_or_project": r["survey_or_project"],
        "land_category": one_of(r["land_category"], CATEGORIES, "land_category"),
        "raw_quoted_rate": rate, "raw_quoted_unit": r["quoted_unit"],
        "quoted_price_per_sqft": per_sqft, "quoted_price_per_acre": per_sqft and per_sqft * SQFT_PER_ACRE,
        "broker_or_contact": r["broker_or_contact"], "approval_claimed": r["approval_claimed"],
        "legal_flags": r["legal_flags"], "visit_date": day(r["visit_date"], "visit_date"), "notes": r["notes"]}


def catalyst(con, r: dict) -> dict:
    if not r["name"]:
        raise ValueError("name: empty")
    year = number(r["expected_year"], "expected_year")
    return {"district": r["district"], "taluk": TALUK_ALIASES.get(key(r["taluk"]), r["taluk"]),
            "hobli_list": r["hobli_list"], "name": r["name"], "category": r["category"],
            "status": one_of(r["status"], STATUSES, "status"), "expected_year": year and int(year),
            "source_url": r["source_url"], "verified_date": day(r["verified_date"], "verified_date"),
            "notes": r["notes"]}


def registered(con, r: dict) -> dict:
    a, price = area(r), number(r["declared_value_inr"], "declared_value_inr")
    return a | rates(price, a["area_sqft"]) | place(con, r) | {
        "survey_no": r["survey_no"], "doc_no": r["doc_no"], "sro_name": r["sro_name"],
        "reg_date": day(r["reg_date"], "reg_date"), "doc_type": r["doc_type"],
        "land_category": one_of(r["land_category"], CATEGORIES, "land_category"),
        "declared_value_inr": price, "source_doc": r["source_doc"], "notes": r["notes"]}


def legal(con, r: dict) -> dict:
    """Score = share of the category's required checks that are TRUE. The threshold needs all of them."""
    category = one_of(r["land_category"], CATEGORIES, "land_category")
    if not parcel_key(r["survey_or_project"]):
        raise ValueError("survey_or_project: empty, and a check belongs to one parcel")
    checked = day(r["checked_date"], "checked_date")
    if checked is None or checked > date.today():
        raise ValueError("checked_date: empty or in the future")
    names = [c for (c,) in con.execute("SELECT DISTINCT check_name FROM v_legal_requirements").fetchall()]
    checks = {c: r[c] and YES_NO[one_of(r[c].upper(), YES_NO, c)] for c in names}
    needed = con.execute("SELECT check_name, label FROM v_legal_requirements WHERE land_category = ? ORDER BY step",
                         [category]).fetchall()
    missing = [label + (" (FAILED)" if checks[c] is False else "") for c, label in needed if not checks[c]]
    return checks | place(con, r) | {
        "survey_or_project": r["survey_or_project"], "land_category": category, "checked_date": checked,
        "legal_readiness_score": 100 * (len(needed) - len(missing)) / len(needed),
        "meets_category_threshold": not missing, "missing_checks": "; ".join(missing) or None,
        "source_docs": r["source_docs"], "notes": r["notes"]}


# template stem: (table, id column, price column for outliers, row builder)
KINDS = {
    "asking_prices": ("asking_prices", "listing_id", "price_per_sqft", asking),
    "ground_truth_notes": ("ground_truth_notes", "note_id", "quoted_price_per_sqft", quote),
    "infra_catalysts": ("infra_catalysts", "catalyst_id", None, catalyst),
    "registered_txns_manual": ("registered_transactions", "txn_id", "price_per_sqft", registered),
    "parcel_legal_checks": ("parcel_legal_checks", "check_id", None, legal),
}


def row_id(kind: str, r: dict) -> str:
    """Hash of the row, or of the deed's identity so one deed typed twice counts once."""
    if kind == "registered_txns_manual" and r["doc_no"] and r["reg_date"]:
        parts = [r[c] or "" for c in ("sro_name", "doc_no", "reg_date", "survey_no")]
    else:
        parts = [v or "" for v in r.values()]
    return "CSV-" + hashlib.sha1("\x1f".join(p.casefold() for p in parts).encode()).hexdigest()[:16]


def read_files(con) -> tuple[dict, list[str]]:
    headers = {}
    for kind in KINDS:
        with open(DIR / f"{kind}_template.csv", encoding="utf-8-sig", newline="") as f:
            headers[tuple(next(csv.reader(f)))] = kind
    loaded, problems = {kind: {} for kind in KINDS}, []
    for path in sorted(DIR.glob("*.csv")):
        if path.name.endswith("_template.csv"):
            continue
        with open(path, encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            kind = headers.get(tuple(reader.fieldnames or ()))
            if kind is None:
                raise SystemExit(f"{path.name}: header matches no template. Nothing was loaded.")
            for raw in reader:
                where = f"{path.name} line {reader.line_num}"
                if None in raw or None in raw.values():
                    problems.append(f"SKIPPED {where}: wrong number of columns")
                    continue
                r = {k: v.strip() or None for k, v in raw.items()}
                if not any(r.values()):
                    continue
                try:
                    row = KINDS[kind][3](con, r)
                except ValueError as e:
                    problems.append(f"SKIPPED {where}: {e}")
                    continue
                rid = row_id(kind, r)
                if rid in loaded[kind]:
                    problems.append(f"DUPLICATE {where}: same as an earlier row, not loaded again")
                    continue
                if "location_id" in row and row["location_id"] is None:
                    problems.append(f"NO LOCATION {where}: {row['location_note']}")
                loaded[kind][rid] = row | {KINDS[kind][1]: rid, "source_file": path.name}
    return loaded, problems


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    con = connect()
    loaded, problems = read_files(con)
    con.execute("BEGIN")
    for kind, (table, id_col, price_col, _) in KINDS.items():
        rows = list(loaded[kind].values())
        if rows:
            con.register("incoming", pa.Table.from_pylist(rows))
            con.execute(f"INSERT OR REPLACE INTO {table} BY NAME SELECT * FROM incoming")
            con.unregister("incoming")
        con.execute(f"DELETE FROM {table} WHERE source_file IS NOT NULL AND NOT list_contains(?::VARCHAR[], {id_col})",
                    [list(loaded[kind])])
        if price_col:
            # Tukey fences per village and category; NULL means too few rows to judge.
            con.execute(f"UPDATE {table} SET is_outlier = NULL")
            con.execute(f"""
                UPDATE {table} SET is_outlier = {price_col} NOT BETWEEN q1 - 1.5 * (q3 - q1) AND q3 + 1.5 * (q3 - q1)
                FROM (SELECT location_id AS loc, land_category AS cat,
                             quantile_cont({price_col}, 0.25) AS q1, quantile_cont({price_col}, 0.75) AS q3
                      FROM {table} WHERE location_id IS NOT NULL AND {price_col} IS NOT NULL
                      GROUP BY ALL HAVING count(*) >= {MIN_FOR_OUTLIERS}) q
                WHERE location_id = q.loc AND land_category = q.cat AND {price_col} IS NOT NULL""")
    con.execute("COMMIT")

    for line in problems:
        print(line)
    for kind, (table, _, price_col, _) in KINDS.items():
        has_place = kind != "infra_catalysts"
        located = "count(location_id)" if has_place else "NULL"
        outliers = "count(*) FILTER (is_outlier)" if price_col else "NULL"
        n, loc, out = con.execute(f"SELECT count(*), {located}, {outliers} FROM {table}").fetchall()[0]
        print(f"{table}: {n} rows" + (f", {loc} with a location" if has_place else "")
              + (f", {out} outliers" if price_col else ""))
    stale, listed, captured, undated = con.execute(f"""
        SELECT count(*) FILTER (current_date - {ASKING_DATE} > {STALE_DAYS}), count(listing_date),
               count(*) FILTER (listing_date IS NULL AND captured_date IS NOT NULL),
               count(*) FILTER ({ASKING_DATE} IS NULL)
        FROM asking_prices""").fetchall()[0]
    print(f"asking_prices age: {stale} STALE (over {STALE_DAYS} days); dated by listing_date {listed}, "
          f"by captured_date {captured}, undated {undated}")
    con.close()


if __name__ == "__main__":
    main()
