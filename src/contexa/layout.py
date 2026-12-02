"""Reading order for positioned text, using recursive XY-cut.

A page (or an image of a slide) is split on whitespace: first into columns
where a clear vertical gutter runs down the region, otherwise into rows at
the topmost horizontal gap, and so on recursively. This keeps each heading
with its own bullets on grid layouts (3x2 course-outline slides, side-by-side
comparison boxes) and reads two-column articles column by column.
"""
from __future__ import annotations

TOL = 1.0


def _gaps(items: list[dict], axis: int) -> list[tuple[float, float]]:
    """Whitespace gaps along an axis (0 = x, 1 = y) not covered by any item."""
    spans = sorted((it["bbox"][axis], it["bbox"][axis + 2]) for it in items)
    gaps, end = [], spans[0][1]
    for s, e in spans[1:]:
        if s > end + TOL:
            gaps.append((end, s))
        end = max(end, e)
    return gaps


def _extent(items: list[dict]) -> float:
    return max(i["bbox"][3] for i in items) - min(i["bbox"][1] for i in items)


def _column_cut(items: list[dict], min_col_gap: float):
    """Best vertical gutter with real content on both sides, or None."""
    if len(items) < 4:
        return None
    height = _extent(items) or 1
    best = None
    for g0, g1 in _gaps(items, 0):
        if g1 - g0 < min_col_gap:
            continue
        left = [i for i in items if i["bbox"][2] <= g0 + TOL]
        right = [i for i in items if i["bbox"][2] > g0 + TOL]
        if (len(left) >= 2 and len(right) >= 2
                and _extent(left) >= 0.6 * height and _extent(right) >= 0.6 * height):
            if best is None or g1 - g0 > best[0]:
                best = (g1 - g0, left, right)
    return best


def _split_rows(items: list[dict], y: float) -> tuple[list[dict], list[dict]]:
    return ([i for i in items if i["bbox"][3] <= y + TOL], [i for i in items if i["bbox"][3] > y + TOL])


def xy_order(items: list[dict], min_col_gap: float, min_row_gap: float = 2.0, _depth: int = 0) -> list[dict]:
    """Return items (dicts with 'bbox' = (x0, y0, x1, y1)) in reading order."""
    if len(items) <= 1 or _depth > 40:
        return list(items)
    again = lambda part: xy_order(part, min_col_gap, min_row_gap, _depth + 1)

    # 1. Columns: a vertical gutter with real content on both sides.
    best = _column_cut(items, min_col_gap)
    if best:
        _, left, right = best
        return again(left) + again(right)

    # 2. Rows. A full-width title or footer can hide the columns under it,
    #    so first try peeling off the top band, then the bottom band. If
    #    neither exposes columns, cut at the widest gap: small gaps sit
    #    between a heading and its own bullets and must not be cut first.
    rows = [g for g in _gaps(items, 1) if g[1] - g[0] >= min_row_gap]
    if rows:
        if _column_cut(_split_rows(items, rows[0][0])[1], min_col_gap):
            cut = rows[0][0]
        elif _column_cut(_split_rows(items, rows[-1][0])[0], min_col_gap):
            cut = rows[-1][0]
        else:
            cut = max(rows, key=lambda g: g[1] - g[0])[0]
        top, bottom = _split_rows(items, cut)
        if top and bottom:
            return again(top) + again(bottom)

    # 3. Any vertical gap at all (side-by-side items on one row).
    cols = _gaps(items, 0)
    if cols:
        g0 = max(cols, key=lambda g: g[1] - g[0])[0]
        left = [i for i in items if i["bbox"][2] <= g0 + TOL]
        right = [i for i in items if i["bbox"][2] > g0 + TOL]
        if left and right:
            return again(left) + again(right)

    return sorted(items, key=lambda i: (i["bbox"][1], i["bbox"][0]))
