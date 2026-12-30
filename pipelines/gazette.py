"""Shared helpers for reading ruled gazette tables by coordinates.

Rows come from the horizontal rules that cross the serial-number column, and columns from
fixed x boundaries. Library table detection is not used: it splits wrapped cells into
extra rows and columns.
"""
import json

import pymupdf

SQFT_PER_SQM = 10.7639
SQFT_PER_ACRE = 43560


def rules(page: pymupdf.Page) -> tuple[list[tuple], list[tuple]]:
    """Return (vertical, horizontal) rules as (position, start, end)."""
    vertical, horizontal = [], []
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "l":
                x0, y0, x1, y1 = *item[1], *item[2]
            elif item[0] == "re":
                x0, y0, x1, y1 = item[1]
            else:
                continue
            x0, x1, y0, y1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
            if x1 - x0 < 2 and y1 - y0 > 2:
                vertical.append(((x0 + x1) / 2, y0, y1))
            elif y1 - y0 < 2 and x1 - x0 > 2:
                horizontal.append(((y0 + y1) / 2, x0, x1))
    return vertical, horizontal


def row_bands(horizontal: list[tuple], x: float) -> list[tuple[float, float]]:
    """Vertical extents between successive rules that cross position x."""
    ys: list[float] = []
    for y in sorted(y for y, x0, x1 in horizontal if x0 - 1 <= x <= x1 + 1):
        if not ys or y - ys[-1] > 3:
            ys.append(y)
    return list(zip(ys, ys[1:]))


def lines_of(words: list[tuple]) -> list[str]:
    """Join words into visual lines, top to bottom and left to right."""
    lines: list[list[tuple]] = []
    for w in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        if lines and abs((w[1] + w[3]) / 2 - (lines[-1][0][1] + lines[-1][0][3]) / 2) < 5:
            lines[-1].append(w)
        else:
            lines.append([w])
    return [" ".join(w[4] for w in sorted(line)) for line in lines]


def in_band(words: list[tuple], band: tuple[float, float]) -> list[tuple]:
    return [w for w in words if band[0] <= (w[1] + w[3]) / 2 < band[1]]


def split_columns(words: list[tuple], edges: list[float]) -> list[list[str]]:
    """Assign each word to a column by its left edge and return the lines of each column."""
    columns: list[list[tuple]] = [[] for _ in edges[:-1]]
    for w in words:
        for i in range(len(edges) - 1):
            if edges[i] - 1 <= w[0] < edges[i + 1] - 1:
                columns[i].append(w)
                break
    return [lines_of(c) for c in columns]


def number(text: str) -> float | None:
    """Parse a rate cell. Raises on anything that is neither blank nor a plain number."""
    text = text.strip()
    if text in ("", "-", "--"):
        return None
    return float(text.replace(",", ""))


def site_rates(rate_per_sqm: float | None) -> tuple[float | None, float | None]:
    if rate_per_sqm is None:
        return None, None
    per_sqft = rate_per_sqm / SQFT_PER_SQM
    return per_sqft, per_sqft * SQFT_PER_ACRE


def verbatim(cells: dict) -> str:
    return json.dumps(cells, ensure_ascii=False)
