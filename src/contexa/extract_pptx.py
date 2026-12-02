"""PowerPoint (.pptx) extractor."""
from __future__ import annotations

import io
import re
import zipfile
from typing import Any

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER

from .diagrams import flow_to_mermaid, grid_to_table, smartart_tree
from .model import CHART, DIAGRAM, FIGURE, LIST, NOTES, TABLE, TEXT, Block, Document, Figure, Unit
from .oxml import NS, q, read_xml, rels_map, rels_path_for, resolve_target, sha256_bytes

TITLE_TYPES = {PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE, PP_PLACEHOLDER.VERTICAL_TITLE}
BODY_TYPES = {PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT, PP_PLACEHOLDER.VERTICAL_BODY}
HYPERLINK_REL = "/hyperlink"


def _num(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def _identity(x, y, w, h):
    return x, y, w, h


def _group_transform(grp, parent):
    """Child shapes of a group use the group's own coordinate space; map
    them back to slide coordinates (needed for nested groups)."""
    xfrm = grp._element.find(f"{q('p', 'grpSpPr')}/{q('a', 'xfrm')}")
    if xfrm is None:
        return parent
    def val(tag, a1, a2):
        el = xfrm.find(q("a", tag))
        return (int(el.get(a1, 0)), int(el.get(a2, 0))) if el is not None else (0, 0)
    ox, oy = val("off", "x", "y")
    ex, ey = val("ext", "cx", "cy")
    cox, coy = val("chOff", "x", "y")
    cex, cey = val("chExt", "cx", "cy")
    sx = ex / cex if cex else 1
    sy = ey / cey if cey else 1
    def tf(x, y, w, h):
        return parent(ox + (x - cox) * sx, oy + (y - coy) * sy, w * sx, h * sy)
    return tf


def _walk(shapes, tf=_identity, path=()):
    for shp in shapes:
        if shp.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _walk(shp.shapes, _group_transform(shp, tf), path + (shp.shape_id,))
        else:
            rect = tf(shp.left or 0, shp.top or 0, shp.width or 0, shp.height or 0)
            yield shp, rect


def _para_text(p) -> str:
    parts = []
    for r in p.runs:
        t = r.text
        try:
            addr = r.hyperlink.address
        except Exception:
            addr = None
        if addr and t.strip() and addr not in t:
            parts.append(f"[{t}]({addr})")
        else:
            parts.append(t)
    text = "".join(parts)
    # Line breaks (a:br) and fields are not runs; fall back if runs were empty.
    return text if text.strip() else p.text


def _placeholder_type(shp):
    if not shp.is_placeholder:
        return None
    try:
        return shp.placeholder_format.type
    except Exception:
        return None


def _chart_block(chart, locator: str, zf, slide_part: str, rels: dict) -> Block:
    title = ""
    try:
        if chart.has_title and chart.chart_title.has_text_frame:
            title = chart.chart_title.text_frame.text.strip()
    except Exception:
        pass
    ctype = ""
    try:
        ctype = str(chart.chart_type).split(" (")[0].replace("_", " ").lower()
    except Exception:
        pass
    rows: list[list[str]] = []
    try:
        cats = [str(c) for c in chart.plots[0].categories]
        series = [s for plot in chart.plots for s in plot.series]
        rows = [["Category"] + [s.name or f"Series {i + 1}" for i, s in enumerate(series)]]
        values = [list(s.values) for s in series]
        n = max([len(cats)] + [len(v) for v in values]) if values else len(cats)
        for i in range(n):
            rows.append([cats[i] if i < len(cats) else str(i + 1)]
                        + [_num(v[i]) if i < len(v) else "" for v in values])
    except Exception:
        rows = []
    return Block(CHART, locator, rows=rows, meta={"title": title, "chart_type": ctype})


def _text_lines(shp) -> list[tuple[int, str]]:
    out = []
    for p in shp.text_frame.paragraphs:
        t = _para_text(p).strip()
        if t:
            out.append((p.level or 0, t))
    return out


def _reading_order(items: list[tuple[float, float, Block]], band: float, height: float) -> list[Block]:
    """Sort by vertical band, then left to right. Records each block's
    vertical position (share of slide height) so boilerplate removal can
    tell footers in the margin from body text."""
    for top, _, b in items:
        b.meta.setdefault("y", top / height if height else None)
    return [b for _, _, b in sorted(items, key=lambda it: (round(it[0] / band), it[1]))]


def extract_pptx(name: str, data: bytes) -> Document:
    prs = Presentation(io.BytesIO(data))
    zf = zipfile.ZipFile(io.BytesIO(data))
    names = set(zf.namelist())
    doc = Document(name, sha256_bytes(data), "pptx")
    sw, sh = prs.slide_width or 1, prs.slide_height or 1
    fig_n = 0
    captured_chart_parts: set[str] = set()
    captured_diagram_parts: set[str] = set()
    captured_media_hashes: set[str] = set()
    slide_media: dict[str, set[str]] = {}

    for idx, slide in enumerate(prs.slides, start=1):
        loc = f"slide {idx}"
        slide_part = str(slide.part.partname).lstrip("/")
        rels = rels_map(zf, rels_path_for(slide_part))
        unit = Unit("slide", idx)
        placed: list[tuple[float, float, Block]] = []
        free_boxes: list[dict[str, Any]] = []
        connectors: list[tuple[str, str]] = []
        shape_info: dict[str, dict[str, Any]] = {}

        for shp, (x, y, w, h) in _walk(slide.shapes):
            ph = _placeholder_type(shp)
            el = shp._element

            # Connector arrows glued to shapes: remember the link.
            if el.tag == q("p", "cxnSp"):
                st = el.find(f".//{q('a', 'stCxn')}")
                en = el.find(f".//{q('a', 'endCxn')}")
                if st is not None and en is not None:
                    connectors.append((st.get("id"), en.get("id")))
                continue

            if ph in TITLE_TYPES and shp.has_text_frame and shp.text_frame.text.strip():
                if not unit.title:
                    unit.title = " ".join(shp.text_frame.text.split())
                    continue

            if getattr(shp, "has_table", False) and shp.has_table:
                rows = [[c.text for c in r.cells] for r in shp.table.rows]
                placed.append((y, x, Block(TABLE, loc, rows=rows)))
                continue

            if getattr(shp, "has_chart", False) and shp.has_chart:
                placed.append((y, x, _chart_block(shp.chart, loc, zf, slide_part, rels)))
                try:
                    captured_chart_parts.add(str(shp.chart.part.partname).lstrip("/"))
                except Exception:
                    pass
                continue

            rel_ids = el.find(f".//{q('dgm', 'relIds')}")
            if rel_ids is not None:
                rid = rel_ids.get(q("r", "dm"))
                if rid in rels:
                    part = resolve_target(slide_part, rels[rid]["target"])
                    items = smartart_tree(read_xml(zf, part))
                    if items:
                        captured_diagram_parts.add(part)
                        placed.append((y, x, Block(DIAGRAM, loc, items=items, meta={"label": "Diagram (SmartArt)"})))
                    else:
                        doc.findings.append(("medium", "smartart", f"{loc}: SmartArt found but its text could not be read"))
                continue

            image = None
            if shp.shape_type == MSO_SHAPE_TYPE.PICTURE or (ph is not None and hasattr(shp, "image")):
                try:
                    image = shp.image
                except Exception:
                    image = None
            if image is not None:
                fig_n += 1
                blob = image.blob
                digest = sha256_bytes(blob)
                captured_media_hashes.add(digest)
                try:
                    pw, phh = image.size
                except Exception:
                    pw, phh = 0, 0
                fig = Figure(f"img{fig_n}", loc, blob, image.ext or "bin", pw, phh, digest,
                             area_fraction=(w * h) / (sw * sh) if w and h else 0.0)
                doc.figures.append(fig)
                placed.append((y, x, Block(FIGURE, loc, figure_id=fig.figure_id)))
                continue

            if shp.has_text_frame and shp.text_frame.text.strip():
                lines = _text_lines(shp)
                if not lines:
                    continue
                if any(lvl > 0 for lvl, _ in lines) or (ph in BODY_TYPES and len(lines) > 1):
                    block = Block(LIST, loc, items=lines)
                else:
                    block = Block(TEXT, loc, text="\n".join(t for _, t in lines))
                info = {"id": str(shp.shape_id), "x": x, "y": y, "w": w, "h": h,
                        "text": "\n".join(t for _, t in lines), "block": block}
                if ph is None:
                    shape_info[str(shp.shape_id)] = info
                    free_boxes.append(info)
                else:
                    placed.append((y, x, block))

            # Shape-level click hyperlinks.
            for hl in el.iterfind(f".//{q('p', 'cNvPr')}/{q('a', 'hlinkClick')}"):
                rid = hl.get(q("r", "id"))
                if rid in rels and rels[rid]["mode"] == "External":
                    doc.links.append({"url": rels[rid]["target"], "where": loc})

        # Boxes joined by connectors -> Mermaid flowchart.
        used: set[str] = set()
        edges = [(s, t) for s, t in connectors if s in shape_info and t in shape_info]
        if edges:
            nodes = {k: shape_info[k] for k in {n for e in edges for n in e}}
            mer = flow_to_mermaid(nodes, edges)
            if mer:
                top = min(n["y"] for n in nodes.values())
                left = min(n["x"] for n in nodes.values())
                placed.append((top, left, Block(DIAGRAM, loc, mermaid=mer, meta={"label": "Diagram (from connected shapes)"})))
                used |= set(nodes)

        # Similar-sized boxes laid out in a grid -> table (2x2 matrices etc.).
        remaining = [b for b in free_boxes if b["id"] not in used]
        grid_rows, grid_ids = _find_grid(remaining)
        if grid_rows:
            top = min(b["y"] for b in remaining if b["id"] in grid_ids)
            left = min(b["x"] for b in remaining if b["id"] in grid_ids)
            placed.append((top, left, Block(DIAGRAM, loc, rows=grid_rows, meta={"label": "Matrix (from shape layout)"})))
            used |= grid_ids

        for b in free_boxes:
            if b["id"] not in used:
                placed.append((b["y"], b["x"], b["block"]))

        unit.blocks = _reading_order(placed, band=sh * 0.04, height=sh)

        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip() if slide.notes_slide.notes_text_frame else ""
            if notes:
                unit.blocks.append(Block(NOTES, loc, text=notes, meta={"label": "Speaker notes"}))

        # External hyperlinks in the slide's relationships not already captured.
        known = {l["url"] for l in doc.links} | {u for blk in unit.blocks for u in re.findall(r"\]\(([^)]+)\)", blk.plain_text())}
        for rel in rels.values():
            if rel["mode"] == "External" and rel["type"].endswith(HYPERLINK_REL) and rel["target"] not in known:
                doc.links.append({"url": rel["target"], "where": loc})
                known.add(rel["target"])
            if rel["type"].endswith("/image") and rel["mode"] != "External":
                slide_media.setdefault(resolve_target(slide_part, rel["target"]), set()).add(loc)

        _crosscheck_text(zf, slide_part, unit, doc)
        doc.units.append(unit)

    _coverage(zf, names, doc, captured_chart_parts, captured_diagram_parts, captured_media_hashes, slide_media)
    return doc


def _find_grid(boxes: list[dict[str, Any]]) -> tuple[list[list[str]] | None, set[str]]:
    """Try the largest set of similar-sized boxes as a grid."""
    if len(boxes) < 4:
        return None, set()
    best: list[dict[str, Any]] = []
    for ref in boxes:
        group = [b for b in boxes if 0.7 * ref["w"] <= b["w"] <= 1.4 * ref["w"] and 0.7 * ref["h"] <= b["h"] <= 1.4 * ref["h"]]
        if len(group) > len(best):
            best = group
    if len(best) < 4:
        return None, set()
    rows = grid_to_table(best)
    return (rows, {b["id"] for b in best}) if rows else (None, set())


def _norm(s: str) -> str:
    return " ".join(re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s).split()).lower()


def _crosscheck_text(zf, slide_part: str, unit: Unit, doc: Document) -> None:
    """Information-loss check: every text run stored in the slide XML should
    appear somewhere in what was extracted."""
    root = read_xml(zf, slide_part)
    if root is None:
        doc.findings.append(("high", "slide", f"slide {unit.number}: slide XML could not be read"))
        return
    captured = _norm(" ".join([unit.title] + [b.plain_text() for b in unit.blocks]
                              + [b.mermaid for b in unit.blocks if b.mermaid]))
    missing = []
    for t in root.xpath(".//a:t/text()", namespaces=NS):
        n = _norm(t)
        if len(n) >= 3 and n not in captured:
            missing.append(t.strip())
    if missing:
        sample = "; ".join(f'"{m[:50]}"' for m in missing[:3])
        doc.findings.append(("medium", "text", f"slide {unit.number}: {len(missing)} text run(s) in the file "
                                                f"were not extracted, e.g. {sample}"))


def _coverage(zf, names, doc, chart_parts, diagram_parts, media_hashes, slide_media) -> None:
    referenced_charts = set()
    chart_backing = set()
    for n in names:
        if re.fullmatch(r"ppt/slides/_rels/slide\d+\.xml\.rels", n):
            slide_part = "ppt/slides/" + n.split("/")[-1][:-5]
            for rel in rels_map(zf, n).values():
                if rel["type"].endswith("/chart") and rel["mode"] != "External":
                    referenced_charts.add(resolve_target(slide_part, rel["target"]))
        if re.fullmatch(r"ppt/charts/_rels/chart\d+\.xml\.rels", n):
            chart_part = "ppt/charts/" + n.split("/")[-1][:-5]
            for rel in rels_map(zf, n).values():
                chart_backing.add(resolve_target(chart_part, rel["target"]))
    for part in sorted(referenced_charts - chart_parts):
        doc.findings.append(("high", "chart", f"chart `{part}` is on a slide but its data was not extracted"))

    for part, locs in sorted(slide_media.items()):
        if part in names:
            try:
                digest = sha256_bytes(zf.read(part))
            except Exception:
                continue
            if digest not in media_hashes:
                doc.findings.append(("medium", "image", f"image `{part}` on {', '.join(sorted(locs))} was not "
                                     "extracted (often a picture used as a shape fill or background)"))

    for part in sorted(n for n in names if re.fullmatch(r"ppt/diagrams/data\d+\.xml", n)):
        if part not in diagram_parts:
            doc.findings.append(("medium", "smartart", f"SmartArt data `{part}` was not linked to any slide shape"))

    for part in sorted(n for n in names if n.startswith("ppt/embeddings/") and not n.endswith("/")):
        if part not in chart_backing:
            doc.findings.append(("low", "embedded", f"embedded file `{part.split('/')[-1]}` is not extracted; "
                                 "open the original deck to see it"))
