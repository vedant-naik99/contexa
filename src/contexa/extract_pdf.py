"""PDF extractor.

Handles: reading order on two-column pages, tables (via PyMuPDF's table
finder), headings inferred from font size, bullet lists, highlights and
sticky-note annotations, links, embedded images, and scanned pages (OCR on
a page render when there is no text layer).
"""
from __future__ import annotations

import re
import statistics

import pymupdf

from .model import HEADING, LIST, NOTES, TABLE, TEXT, Block, Document, Figure, Unit
from .ocr import ocr_available, ocr_image
from .oxml import sha256_bytes

BULLET = re.compile(r"^\s*([•·▪●○◦■□\-–—*]|\d{1,2}[.)]|[a-z][.)])\s+")
SCAN_COVER = 0.7         # an image covering 70%+ of a near-textless page = scanned page
MIN_TEXT_CHARS = 25
SCAN_MAX_TEXT = 200


def _overlaps(a, b, frac: float = 0.5) -> bool:
    """True if box a's centre lies inside box b."""
    cx, cy = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
    return b[0] <= cx <= b[2] and b[1] <= cy <= b[3]


def _column_order(items: list[dict], width: float) -> list[dict]:
    """Order blocks for reading. On two-column pages, read the left column
    then the right within each band between full-width blocks (headings,
    figures that span the page). Single-column pages read top to bottom."""
    mid, slack = width / 2, width * 0.05
    for it in items:
        x0, _, x1, _ = it["bbox"]
        it["col"] = "full" if (x0 < mid - slack and x1 > mid + slack) else ("left" if x1 <= mid + slack else "right")
    left = [i for i in items if i["col"] == "left"]
    right = [i for i in items if i["col"] == "right"]
    two_col = len(left) >= 2 and len(right) >= 2 and any(
        l["bbox"][1] < r["bbox"][3] and r["bbox"][1] < l["bbox"][3] for l in left for r in right)
    if not two_col:
        return sorted(items, key=lambda i: (round(i["bbox"][1] / 3), i["bbox"][0]))

    ordered: list[dict] = []
    band: list[dict] = []
    for it in sorted(items, key=lambda i: i["bbox"][1]):
        if it["col"] == "full":
            ordered += sorted([b for b in band if b["col"] == "left"], key=lambda i: i["bbox"][1])
            ordered += sorted([b for b in band if b["col"] == "right"], key=lambda i: i["bbox"][1])
            ordered.append(it)
            band = []
        else:
            band.append(it)
    ordered += sorted([b for b in band if b["col"] == "left"], key=lambda i: i["bbox"][1])
    ordered += sorted([b for b in band if b["col"] == "right"], key=lambda i: i["bbox"][1])
    return ordered


def _block_text(lines: list[str]) -> tuple[str, list[str] | None]:
    """Join PDF lines into a paragraph, or return list items if the block
    is a bulleted/numbered list."""
    lines = [ln.strip() for ln in lines if ln.strip()]
    if not lines:
        return "", None
    if sum(1 for ln in lines if BULLET.match(ln)) >= max(1, len(lines) // 2) and BULLET.match(lines[0]):
        items, cur = [], ""
        for ln in lines:
            if BULLET.match(ln):
                if cur:
                    items.append(cur)
                cur = BULLET.sub("", ln, count=1)
            else:
                cur += " " + ln
        items.append(cur)
        return "", items
    text = ""
    for ln in lines:
        if text.endswith("-") and ln[:1].islower():
            text = text[:-1] + ln  # re-join hyphenated words
        else:
            text = f"{text} {ln}" if text else ln
    return text, None


def extract_pdf(name: str, data: bytes, ocr: bool = True) -> Document:
    pdf = pymupdf.open(stream=data, filetype="pdf")
    if pdf.needs_pass:
        raise ValueError("PDF is password-protected")
    doc = Document(name, sha256_bytes(data), "pdf")

    # Pass 1: raw text blocks per page, plus document-wide body font size.
    raw_pages = []
    sizes: list[float] = []
    for page in pdf:
        d = page.get_text("dict")
        blocks = []
        for b in d.get("blocks", []):
            if b.get("type") != 0:
                continue
            lines, bsizes = [], []
            for line in b.get("lines", []):
                t = "".join(s.get("text", "") for s in line.get("spans", []))
                if t.strip():
                    lines.append(t)
                    bsizes += [s.get("size", 0) for s in line.get("spans", []) if s.get("text", "").strip()]
            if lines:
                blocks.append({"bbox": b["bbox"], "lines": lines, "size": max(bsizes) if bsizes else 0})
                sizes += bsizes
        raw_pages.append(blocks)
    body_size = statistics.median(sizes) if sizes else 0

    fig_n = 0
    for pno, page in enumerate(pdf, start=1):
        loc = f"page {pno}"
        unit = Unit("page", pno)
        width, height = page.rect.width, page.rect.height
        page_area = width * height or 1
        items: list[dict] = []

        tables = []
        try:
            for t in page.find_tables().tables:
                rows = [[(c or "").strip() for c in r] for r in t.extract()]
                if len(rows) >= 2 and max(len(r) for r in rows) >= 2:
                    tables.append(t.bbox)
                    items.append({"bbox": t.bbox, "block": Block(TABLE, loc, rows=rows)})
        except Exception:
            pass

        for b in raw_pages[pno - 1]:
            if any(_overlaps(b["bbox"], tb) for tb in tables):
                continue  # text already captured inside a table
            text, list_items = _block_text(b["lines"])
            is_heading = (body_size and b["size"] >= 1.2 * body_size and text and len(text) <= 150 and len(b["lines"]) <= 2)
            if is_heading:
                block = Block(HEADING, loc, text=text, level=1 if b["size"] >= 1.6 * body_size else 2)
            elif list_items:
                block = Block(LIST, loc, items=[(0, i) for i in list_items])
            else:
                block = Block(TEXT, loc, text=text)
            items.append({"bbox": b["bbox"], "block": block})

        text_chars = sum(len(b.plain_text()) for b in (i["block"] for i in items))

        # Embedded images.
        page_scan_fig = None
        for img in page.get_images(full=True):
            xref = img[0]
            try:
                info = pdf.extract_image(xref)
                rects = page.get_image_rects(xref)
            except Exception:
                continue
            if not info or not info.get("image"):
                continue
            area = sum(r.width * r.height for r in rects) / page_area if rects else 0.0
            fig_n += 1
            fig = Figure(f"img{fig_n}", loc, info["image"], info.get("ext", "png"),
                         info.get("width", 0), info.get("height", 0), sha256_bytes(info["image"]),
                         area_fraction=min(area, 1.0))
            doc.figures.append(fig)
            top = rects[0].y0 if rects else 0
            # A big image on a page with little real text is a scan. Scans in
            # course packs often have a stamped footer, so allow some text.
            if area >= SCAN_COVER and text_chars < SCAN_MAX_TEXT:
                page_scan_fig = fig
            else:
                items.append({"bbox": (rects[0].x0, top, rects[0].x1, rects[0].y1) if rects else (0, 0, width, 0),
                              "block": Block("figure", loc, figure_id=fig.figure_id)})

        # Scanned page: OCR a render of the whole page.
        if page_scan_fig or (text_chars < MIN_TEXT_CHARS and page.get_images()):
            if ocr and ocr_available():
                pix = page.get_pixmap(dpi=200)
                text, status = ocr_image(pix.tobytes("png"))
                if text:
                    # Skip OCR'd lines the text layer already has (e.g. a stamped footer).
                    letters = lambda s: re.sub(r"[^a-z]", "", s.lower())  # OCR misreads punctuation/digits
                    have = [letters(ln) for i in items for ln in i["block"].plain_text().splitlines()]
                    have = [h for h in have if len(h) >= 8]
                    for para in text.split("\n\n"):
                        p = letters(para)
                        if len(p) >= 8 and any(p in h or h in p for h in have):
                            continue
                        items.append({"bbox": (0, 0, width, 0), "block": Block(TEXT, loc, text=" ".join(para.split()), meta={"ocr": True})})
                    doc.stats["ocr_pages"] = doc.stats.get("ocr_pages", 0) + 1
                    if page_scan_fig:
                        page_scan_fig.drop_reason = "full-page scan; its text was recovered by OCR"
                else:
                    doc.findings.append(("high", "ocr", f"{loc}: scanned page, but OCR found no readable text ({status})"))
            else:
                why = "OCR is turned off" if not ocr else "Tesseract OCR is not installed"
                doc.findings.append(("high", "ocr", f"{loc}: looks like a scanned page with no text layer, and {why}"))
                if page_scan_fig:
                    page_scan_fig.drop_reason = ""  # keep it: it's the only copy of the content

        for it in _column_order(items, width):
            blk = it["block"]
            if not blk.meta.get("ocr"):
                blk.meta.setdefault("y", it["bbox"][1] / height if height else None)
            if not unit.title and blk.kind == HEADING and it["bbox"][1] < height * 0.25:
                unit.title = blk.text
                continue
            if blk.kind == LIST and unit.blocks and unit.blocks[-1].kind == LIST:
                unit.blocks[-1].items += blk.items  # one PDF text block per bullet line
                continue
            unit.blocks.append(blk)

        # Annotations: highlights and sticky notes are often the reader's own notes.
        notes = []
        try:
            for a in page.annots() or []:
                kind = a.type[1]
                content = (a.info or {}).get("content", "").strip()
                if kind in ("Highlight", "Underline", "Squiggly", "StrikeOut"):
                    marked = " ".join(page.get_textbox(a.rect).split())
                    if marked or content:
                        notes.append((0, f"{kind}: \"{marked}\"" + (f" ({content})" if content else "")))
                elif content:
                    notes.append((0, f"{kind} note: {content}"))
        except Exception:
            pass
        if notes:
            unit.blocks.append(Block(NOTES, loc, items=notes, meta={"label": "Annotations"}))

        for link in page.get_links():
            if link.get("uri"):
                doc.links.append({"url": link["uri"], "where": loc})

        garbled = sum(b.plain_text().count("�") for b in unit.blocks)
        if garbled > 20:
            doc.findings.append(("medium", "text", f"{loc}: {garbled} unreadable characters; the PDF's fonts may lack "
                                 "a text mapping, check this page against the original"))
        doc.units.append(unit)

    # De-duplicate links (the same URL often appears on many pages).
    seen, links = set(), []
    for l in doc.links:
        if l["url"] not in seen:
            seen.add(l["url"])
            links.append(l)
    doc.links = links
    pdf.close()
    return doc
