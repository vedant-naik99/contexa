"""Decide which images are worth keeping, and write the kept ones out small.

Images are the most expensive thing to hand an AI (roughly 1,000-1,600
tokens each), and most images in a deck are logos, icons or template art.
Only large, unique images are kept as figures; everything else is dropped
from the lean output and listed in the audit with the reason.
"""
from __future__ import annotations

import io
from collections import defaultdict
from pathlib import Path

from .model import Document

MIN_SIDE_PX = 120
MIN_AREA_PX = 40_000
MIN_AREA_FRACTION = 0.03
REPEAT_UNITS = 3


def _unit_of(locator: str) -> str:
    # "slide 12 / s012-o004" -> "slide 12"
    return locator.split("/")[0].strip()


def _shape_stats(data: bytes) -> tuple[float, int, float] | None:
    """(share of near-black pixels, number of colours covering >=1%,
    share of the two most common colours), on a 48x48 thumbnail."""
    from collections import Counter
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(data)).convert("RGB").resize((48, 48))
    except Exception:
        return None
    px = list(im.tobytes())
    rgb = [(px[i], px[i + 1], px[i + 2]) for i in range(0, len(px), 3)]
    n = len(rgb)
    counts = Counter((r >> 4, g >> 4, b >> 4) for r, g, b in rgb)
    dark = sum(1 for r, g, b in rgb if r < 24 and g < 24 and b < 24) / n
    top2 = sum(c for _, c in counts.most_common(2)) / n
    return dark, sum(1 for c in counts.values() if c / n >= 0.01), top2


def triage(doc: Document) -> None:
    units_by_hash: dict[str, set[str]] = defaultdict(set)
    for f in doc.figures:
        units_by_hash[f.sha256].add(_unit_of(f.locator))

    seen_hashes: set[str] = set()
    for f in doc.figures:
        repeats = len(units_by_hash[f.sha256])
        if f.drop_reason:  # extractor already decided (e.g. full-page scan)
            f.kept = False
        elif min(f.width, f.height) and (min(f.width, f.height) < MIN_SIDE_PX or f.width * f.height < MIN_AREA_PX):
            f.kept, f.drop_reason = False, f"too small ({f.width}x{f.height}px), likely an icon or bullet"
        elif repeats >= REPEAT_UNITS:
            f.kept, f.drop_reason = False, f"repeated on {repeats} {doc.units[0].kind if doc.units else 'unit'}s, likely a logo or template graphic"
        elif 0 < f.area_fraction < MIN_AREA_FRACTION:
            f.kept, f.drop_reason = False, f"covers only {f.area_fraction:.0%} of the {_unit_of(f.locator).split()[0]}, likely decorative"
        elif (stats := _shape_stats(f.data)) and stats[0] >= 0.35 and stats[1] <= 6:
            # Transparency masks and cut-out shapes come out as mostly-black
            # images with one flat shape: fragments of a design, not content.
            f.kept, f.drop_reason = False, "flat shape or mask fragment, likely part of a design element"
        elif f.sha256 in seen_hashes:
            f.kept, f.drop_reason = False, "duplicate of an earlier figure"
        else:
            f.kept = True
            w, h = f.width or 1, f.height or 1
            stats = _shape_stats(f.data)
            if max(w / h, h / w) >= 5 and stats and stats[2] >= 0.85:
                f.banner_candidate = True
        if f.kept:
            seen_hashes.add(f.sha256)


def image_tokens(width: int, height: int) -> int:
    """Rough token cost of sending an image to Claude: (w*h)/750, with
    large images capped because they are downscaled before being read.
    An estimate only; other models count differently."""
    if not width or not height:
        return 1200
    return int(min(width * height / 750, 1600))


def write_figures(doc: Document, out_dir: Path, max_side: int = 1200) -> None:
    from PIL import Image

    kept = [f for f in doc.figures if f.kept]
    if not kept:
        return
    fig_dir = out_dir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    for n, f in enumerate(kept, start=1):
        try:
            img = Image.open(io.BytesIO(f.data))
            img.load()
            if max(img.size) > max_side:
                img.thumbnail((max_side, max_side))
            photo = f.ext.lower() in ("jpg", "jpeg")
            if photo:
                name = f"fig_{n:02d}.jpg"
                img.convert("RGB").save(fig_dir / name, "JPEG", quality=85, optimize=True)
            else:
                name = f"fig_{n:02d}.png"
                if img.mode not in ("RGB", "RGBA", "L", "LA", "P"):
                    img = img.convert("RGBA")
                img.save(fig_dir / name, "PNG", optimize=True)
            f.output_size = img.size
        except Exception:
            # Formats Pillow can't open (e.g. EMF/WMF vector art): keep as-is.
            name = f"fig_{n:02d}.{f.ext or 'bin'}"
            (fig_dir / name).write_bytes(f.data)
            f.output_size = (f.width, f.height)
        f.output_name = f"figures/{name}"
