"""Rebuild the structure of diagrams drawn from shapes.

Course frameworks (BCG matrix, value chain, Porter's Five Forces) are usually
drawn in PowerPoint from boxes, arrows and SmartArt rather than pasted as a
picture. The file stores each box's text, position, and which arrow connects
which boxes, so the structure can be rebuilt without guessing:

- boxes arranged in a grid          -> Markdown table (2x2 matrices etc.)
- boxes joined by connector arrows  -> Mermaid flowchart
- SmartArt                          -> nested list from its parent/child links
"""
from __future__ import annotations

import statistics
from typing import Any

from .oxml import NS


def _cluster(values: list[float], tolerance: float) -> list[float]:
    """Group 1-D values that lie within ``tolerance`` of each other; returns
    the cluster centres in ascending order."""
    centres: list[list[float]] = []
    for v in sorted(values):
        if centres and v - centres[-1][-1] <= tolerance:
            centres[-1].append(v)
        else:
            centres.append([v])
    return [sum(c) / len(c) for c in centres]


def grid_to_table(boxes: list[dict[str, Any]]) -> list[list[str]] | None:
    """If the boxes form a full grid of similar-sized cells (at least 2x2),
    return the grid as table rows in reading order; otherwise None.

    Each box: {"x","y","w","h","text"} in any consistent unit.
    """
    boxes = [b for b in boxes if b.get("text", "").strip() and b["w"] > 0 and b["h"] > 0]
    if len(boxes) < 4:
        return None
    mw = statistics.median(b["w"] for b in boxes)
    mh = statistics.median(b["h"] for b in boxes)
    # Cells of a matrix are roughly the same size; reject mixed layouts.
    if any(not (0.6 * mw <= b["w"] <= 1.6 * mw and 0.6 * mh <= b["h"] <= 1.6 * mh) for b in boxes):
        return None
    xs = _cluster([b["x"] + b["w"] / 2 for b in boxes], 0.3 * mw)
    ys = _cluster([b["y"] + b["h"] / 2 for b in boxes], 0.3 * mh)
    if len(xs) < 2 or len(ys) < 2 or len(xs) * len(ys) != len(boxes):
        return None
    grid: list[list[str | None]] = [[None] * len(xs) for _ in ys]
    for b in boxes:
        cx, cy = b["x"] + b["w"] / 2, b["y"] + b["h"] / 2
        col = min(range(len(xs)), key=lambda i: abs(xs[i] - cx))
        row = min(range(len(ys)), key=lambda i: abs(ys[i] - cy))
        if grid[row][col] is not None:
            return None  # two boxes in one cell: not a clean grid
        grid[row][col] = " ".join(b["text"].split())
    return [[c or "" for c in row] for row in grid]


def _mermaid_label(text: str) -> str:
    text = " ".join(text.split())[:80]
    return text.replace('"', "#quot;") or " "


def flow_to_mermaid(nodes: dict[str, dict[str, Any]], edges: list[tuple[str, str]]) -> str:
    """nodes: id -> {"text","x","y"}; edges: (source_id, target_id).
    Only nodes that take part in an edge are drawn."""
    used: list[str] = []  # in flow order: first appearance along the arrows
    for s, t in edges:
        for n in (s, t):
            if n in nodes and n not in used:
                used.append(n)
    if not used or not edges:
        return ""
    dx = [abs(nodes[t]["x"] - nodes[s]["x"]) for s, t in edges if s in nodes and t in nodes]
    dy = [abs(nodes[t]["y"] - nodes[s]["y"]) for s, t in edges if s in nodes and t in nodes]
    direction = "LR" if sum(dx) >= sum(dy) else "TD"
    ids = {n: f"n{i + 1}" for i, n in enumerate(used)}
    lines = [f"flowchart {direction}"]
    for n in used:
        lines.append(f'  {ids[n]}["{_mermaid_label(nodes[n]["text"])}"]')
    for s, t in edges:
        if s in ids and t in ids:
            lines.append(f"  {ids[s]} --> {ids[t]}")
    return "\n".join(lines)


def smartart_tree(data_root) -> list[tuple[int, str]]:
    """Turn a SmartArt data part (dgm:dataModel) into (indent, text) items
    using its parent/child connections. Falls back to a flat list of node
    text if the connection list is missing."""
    if data_root is None:
        return []
    text_of: dict[str, str] = {}
    kind_of: dict[str, str] = {}
    for pt in data_root.iterfind(".//dgm:pt", namespaces=NS):
        mid = pt.get("modelId")
        if mid is None:
            continue
        kind_of[mid] = pt.get("type", "node")
        text_of[mid] = " ".join("".join(pt.xpath(".//a:t/text()", namespaces=NS)).split())

    children: dict[str, list[tuple[int, str]]] = {}
    for cxn in data_root.iterfind(".//dgm:cxn", namespaces=NS):
        if cxn.get("type", "parOf") != "parOf":
            continue
        src, dst = cxn.get("srcId"), cxn.get("destId")
        if kind_of.get(dst) not in ("node", "asst"):
            continue
        try:
            order = int(cxn.get("srcOrd", "0"))
        except ValueError:
            order = 0
        children.setdefault(src, []).append((order, dst))

    roots = [m for m, k in kind_of.items() if k == "doc"]
    items: list[tuple[int, str]] = []
    seen: set[str] = set()

    def walk(node: str, depth: int) -> None:
        for _, child in sorted(children.get(node, [])):
            if child in seen:
                continue
            seen.add(child)
            if text_of.get(child):
                items.append((depth, text_of[child]))
            walk(child, depth + 1)

    for r in roots:
        walk(r, 0)
    if not items:  # no usable hierarchy: keep the text, flat
        items = [(0, t) for m, t in text_of.items() if t and kind_of.get(m) in ("node", "asst")]
    return items
