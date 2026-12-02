"""Strip text that repeats on most slides or pages.

Footers, copyright lines, course codes and slide numbers repeat on nearly
every slide of a course deck. Repeated 40 times they cost real tokens and
add nothing, so lines that appear on at least half the units (and at least
3 of them) are removed from the lean output and listed once in the audit.
Titles, tables and speaker notes are never touched.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict

from .model import LIST, TEXT, Document

MAX_LINE_LEN = 100
# Page/slide counters ("12", "Page 3 of 20", "Slide 4/18"). Only these are
# matched with the number ignored; every other line must repeat exactly, so
# "Point about topic 1" and "Point about topic 2" are never confused.
# A bare number is only treated as a counter when it equals the unit's own
# number (checked separately), so step labels like "3" in a diagram survive.
_COUNTER = re.compile(r"^((page|slide|p\.|pg\.?)\s*\d+(\s*(of|/)\s*\d+)?|\d+\s*(of|/)\s*\d+)$", re.I)


def _norm(line: str) -> str:
    return " ".join(line.split()).lower()


def remove_boilerplate(doc: Document, min_units: int = 3, share: float = 0.5) -> None:
    units = doc.units
    if len(units) < min_units:
        return
    threshold = max(min_units, math.ceil(share * len(units)))

    def in_margin(b) -> bool:
        y = b.meta.get("y")
        return y is not None and (y < 0.1 or y > 0.88)

    def key_of(line: str, unit_number: int, margin: bool) -> str:
        # Footers often carry the page number on the same line
        # ("Course Pack · Strategy 3"). For text in the top/bottom margin
        # only, drop this unit's own number so the line matches across
        # pages. Body text must match exactly: "Topic 3" on slide 3 is content.
        if margin:
            line = re.sub(rf"(?<![\d.,]){unit_number}(?![\d.,%])", " ", line)
        return _norm(line)

    count: dict[str, int] = defaultdict(int)
    first_form: dict[str, str] = {}
    for u in units:
        seen: set[str] = set()
        for b in u.blocks:
            if b.kind not in (TEXT, LIST):
                continue
            lines = b.text.splitlines() if b.kind == TEXT else [t for _, t in b.items]
            for line in lines:
                if not line.strip() or len(line) > MAX_LINE_LEN:
                    continue
                key = key_of(line, u.number, in_margin(b))
                if not key:
                    continue
                if key not in seen:
                    seen.add(key)
                    count[key] += 1
                    first_form.setdefault(key, line.strip())
    repeated = {k for k, c in count.items() if c >= threshold}

    def drop(line: str, unit_number: int, margin: bool) -> bool:
        s = line.strip()
        if not s:
            return False
        if (margin and s == str(unit_number)) or _COUNTER.match(s):  # slide/page counters
            return True
        return len(line) <= MAX_LINE_LEN and key_of(line, unit_number, margin) in repeated

    for u in units:
        kept_blocks = []
        for b in u.blocks:
            if b.kind == TEXT:
                lines = [ln for ln in b.text.splitlines() if not drop(ln, u.number, in_margin(b))]
                b.text = "\n".join(lines).strip()
                if not b.text:
                    continue
            elif b.kind == LIST:
                b.items = [(i, t) for i, t in b.items if not drop(t, u.number, in_margin(b))]
                if not b.items:
                    continue
            kept_blocks.append(b)
        u.blocks = kept_blocks

    doc.removed_boilerplate = sorted(((first_form[k], count[k]) for k in repeated), key=lambda x: -x[1])
