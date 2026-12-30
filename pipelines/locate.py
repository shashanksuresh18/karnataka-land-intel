"""Resolve a typed village name to locations_crosswalk rows. Never guesses between hoblis."""
import difflib
import re

TALUK_ALIASES = {"hosakote": "Hoskote", "hoskote": "Hoskote", "mandya": "Mandya"}


def key(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def parcel_key(text: str | None) -> str:
    """Comparable survey number, PID or project name. Keeps / and - in numbers: 25/3 is not 253."""
    text = re.sub(r"^\s*(sy|survey)\b\.?\s*(no\b\.?)?\s*", "", (text or "").lower())
    return re.sub(r"[^a-z0-9/-]", "", text) if text[:1].isdigit() else key(text)


def _same_hobli(asked: str, actual: str) -> bool:
    return key(asked) in (key(actual), key(actual.split("(")[0]))


def resolve(con, taluk: str, village: str, hobli: str | None = None) -> tuple[list[dict], list[str]]:
    """Return (matches, notes). More than one match means the name is ambiguous.

    Methods, first that finds anything wins:
      EXACT             the crosswalk's own spelling, ignoring case and punctuation
      GAZETTE_SPELLING  a gazette row under that village starts with this name
      NAMED_IN_ROW      the text appears inside a gazette row, such as a layout or road name
    """
    taluk = TALUK_ALIASES.get(key(taluk), taluk)
    rows = con.execute(
        "SELECT location_id, hobli, village_canonical, jurisdiction_type "
        "FROM locations_crosswalk WHERE taluk = ? ORDER BY 1", [taluk]
    ).fetchall()
    places = {r[0]: dict(zip(("location_id", "hobli", "village", "jurisdiction_type"), r)) for r in rows}
    asked = key(village)
    if not places or not asked:
        return [], [f"No locations loaded for taluk '{taluk}'" if not places else "No village name given"]

    found = {i for i, p in places.items() if asked in (key(p["village"]), key(p["village"]).replace("mandyacity", ""))}
    method = "EXACT"
    if not found:
        texts = con.execute(
            "SELECT DISTINCT location_id, raw_village_name FROM v_guidance_current "
            "WHERE raw_village_name IS NOT NULL AND location_id IN "
            "(SELECT location_id FROM locations_crosswalk WHERE taluk = ?)", [taluk]
        ).fetchall()
        words = [w for w in re.split(r"[^a-z0-9]+", village.lower()) if w]
        starts = re.compile(r"\W*" + r"\W+".join(map(re.escape, words)) + r"\b", re.I)
        found, method = {i for i, t in texts if starts.match(t)}, "GAZETTE_SPELLING"
        if not found and len(asked) >= 5:
            found, method = {i for i, t in texts if asked in key(t)}, "NAMED_IN_ROW"

    notes = []
    if found and hobli:
        inside = {i for i in found if _same_hobli(hobli, places[i]["hobli"])}
        if not inside:
            notes.append(f"'{village}' is not in hobli '{hobli}'; it is in "
                         + ", ".join(sorted({places[i]["hobli"] for i in found})))
        found = inside
    elif not found:
        close = difflib.get_close_matches(village.title(), sorted({p["village"] for p in places.values()}), 3, 0.7)
        notes.append(f"'{village}' not found" + (f"; closest: {', '.join(close)}" if close else ""))
    return [places[i] | {"method": method} for i in sorted(found)], notes
