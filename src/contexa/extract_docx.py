"""Word (.docx) extractor.

Text is read from the XML directly rather than via python-docx's
``paragraph.text``, which skips runs inside tracked insertions, some
hyperlinks and equations. The document is split into sections at its
top-level headings so every block has a findable location.
"""
from __future__ import annotations

import io
import re
import zipfile

from docx import Document as load_docx
from docx.text.paragraph import Paragraph

from .model import COMMENT, FIGURE, HEADING, LIST, NOTES, TABLE, TEXT, Block, Document, Figure, Unit
from .oxml import NS, q, read_xml, rels_map, resolve_target, sha256_bytes

M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
PAGE_AREA_EMU = 7772400 * 10058400  # US Letter; close enough to A4 for a share-of-page estimate
DOC_PART = "word/document.xml"


class _Ctx:
    def __init__(self, rels):
        self.rels = rels
        self.insertions = 0
        self.deletions = 0


def _inline(el, ctx: _Ctx, refs: dict, out: list[str]) -> None:
    """Collect the visible text of a paragraph (or part of one) in order,
    recording footnote/comment references and images along the way."""
    for ch in el:
        tag = ch.tag
        if not isinstance(tag, str) or tag == MC_FALLBACK:
            continue
        if tag in (q("w", "del"), q("w", "moveFrom")):
            ctx.deletions += 1
            continue
        if tag in (q("w", "ins"), q("w", "moveTo")):
            ctx.insertions += 1
            _inline(ch, ctx, refs, out)
        elif tag == q("w", "hyperlink"):
            sub: list[str] = []
            _inline(ch, ctx, refs, sub)
            text = "".join(sub)
            rel = ctx.rels.get(ch.get(q("r", "id")) or "", {})
            url = rel.get("target") if rel.get("mode") == "External" else ""
            out.append(f"[{text}]({url})" if url and text.strip() and url not in text else text)
        elif tag == q("w", "t"):
            out.append(ch.text or "")
        elif tag == q("w", "tab"):
            out.append(" ")
        elif tag in (q("w", "br"), q("w", "cr")):
            out.append("\n")
        elif tag == q("w", "footnoteReference"):
            out.append(f"[^{ch.get(q('w', 'id'))}]")
            refs["fn"].append(ch.get(q("w", "id")))
        elif tag == q("w", "endnoteReference"):
            out.append(f"[^e{ch.get(q('w', 'id'))}]")
            refs["en"].append(ch.get(q("w", "id")))
        elif tag == q("w", "commentReference"):
            refs["cm"].append(ch.get(q("w", "id")))
        elif tag == f"{{{M_NS}}}oMath":
            eq = "".join(ch.itertext()).strip()
            if eq:
                out.append(f" `{eq}` ")
        elif tag == q("w", "drawing") or tag.endswith("}pict"):
            for blip in ch.iterfind(f".//{q('a', 'blip')}"):
                rid = blip.get(q("r", "embed")) or blip.get(q("r", "link"))
                ext = ch.find(f".//{q('wp', 'extent')}")
                size = (int(ext.get("cx", 0)), int(ext.get("cy", 0))) if ext is not None else (0, 0)
                refs["img"].append((rid, size))
            _inline(ch, ctx, refs, out)  # text boxes inside drawings
        else:
            _inline(ch, ctx, refs, out)


def _para(p_el, ctx: _Ctx) -> tuple[str, dict]:
    refs = {"fn": [], "en": [], "cm": [], "img": []}
    out: list[str] = []
    _inline(p_el, ctx, refs, out)
    text = re.sub(r"[ \t]+", " ", "".join(out))
    text = "\n".join(line.strip() for line in text.split("\n")).strip()
    return text, refs


def _cell_text(tc, ctx: _Ctx) -> str:
    parts = []
    for ch in tc:
        if ch.tag == q("w", "p"):
            t, _ = _para(ch, ctx)
            if t:
                parts.append(t)
        elif ch.tag == q("w", "tbl"):
            rows = [" | ".join(_cell_text(c, ctx) for c in tr.iterfind(q("w", "tc")))
                    for tr in ch.iterfind(q("w", "tr"))]
            parts.append("[nested table: " + "; ".join(rows) + "]")
        elif ch.tag == q("w", "sdt"):
            content = ch.find(q("w", "sdtContent"))
            if content is not None:
                parts.append(_cell_text(content, ctx))
    return " ".join(parts)


def _body_items(body):
    """Body children in order, unwrapping content controls (w:sdt)."""
    for ch in body:
        if ch.tag == q("w", "sdt"):
            content = ch.find(q("w", "sdtContent"))
            if content is not None:
                yield from _body_items(content)
        else:
            yield ch


def _notes(zf, part: str, tag: str) -> dict[str, str]:
    root = read_xml(zf, part)
    out: dict[str, str] = {}
    if root is None:
        return out
    for n in root.iterfind(q("w", tag)):
        if n.get(q("w", "type")) in ("separator", "continuationSeparator", "continuationNotice"):
            continue
        text = " ".join("".join(n.xpath(".//w:t/text()", namespaces=NS)).split())
        out[n.get(q("w", "id"))] = text
    return out


def extract_docx(name: str, data: bytes) -> Document:
    d = load_docx(io.BytesIO(data))
    zf = zipfile.ZipFile(io.BytesIO(data))
    names = set(zf.namelist())
    doc = Document(name, sha256_bytes(data), "docx")
    rels = rels_map(zf, "word/_rels/document.xml.rels")
    ctx = _Ctx(rels)
    footnotes = _notes(zf, "word/footnotes.xml", "footnote")
    endnotes = _notes(zf, "word/endnotes.xml", "endnote")
    comments: dict[str, dict] = {}
    croot = read_xml(zf, "word/comments.xml")
    if croot is not None:
        for c in croot.iterfind(q("w", "comment")):
            comments[c.get(q("w", "id"))] = {
                "author": c.get(q("w", "author")),
                "text": " ".join("".join(c.xpath(".//w:t/text()", namespaces=NS)).split()),
            }

    # Pass 1: flatten the body into (kind, payload) items with block ids.
    items: list[dict] = []
    body = d.element.body
    for n, el in enumerate(_body_items(body), start=1):
        bid = f"b{n:05d}"
        if el.tag == q("w", "p"):
            text, refs = _para(el, ctx)
            style = ""
            try:
                style = Paragraph(el, d._body).style.name or ""
            except Exception:
                pass
            m = re.match(r"Heading (\d)", style)
            level = int(m.group(1)) if m else (1 if style == "Title" else 0)
            numpr = el.find(f"{q('w', 'pPr')}/{q('w', 'numPr')}")
            ilvl = 0
            if numpr is not None:
                lv = numpr.find(q("w", "ilvl"))
                ilvl = int(lv.get(q("w", "val"), 0)) if lv is not None else 0
            is_list = numpr is not None or style.startswith("List")
            lm = re.match(r"List(?: Bullet| Number| Continue| Paragraph)? (\d)$", style)
            if numpr is None and lm:
                ilvl = int(lm.group(1)) - 1  # "List Bullet 2" is the second level
            items.append({"id": bid, "type": "p", "text": text, "refs": refs,
                          "heading": level if text else 0, "list": is_list, "ilvl": ilvl})
        elif el.tag == q("w", "tbl"):
            rows = [[_cell_text(tc, ctx) for tc in tr.iterfind(q("w", "tc"))] for tr in el.iterfind(q("w", "tr"))]
            items.append({"id": bid, "type": "tbl", "rows": rows})
        elif el.tag == q("w", "altChunk"):
            doc.findings.append(("high", "embedded", f"block {bid}: an imported document chunk (altChunk) is not extracted"))

    # Pass 2: split into sections at the top heading level actually used.
    levels = [it["heading"] for it in items if it.get("heading")]
    split_level = min(levels) if levels else 0
    unit = Unit("section", 1, "Opening text")
    doc.units.append(unit)
    fig_n = 0
    used_fn, used_en, used_cm, used_media = set(), set(), set(), set()

    def flush_notes(u: Unit, fns: list[str], ens: list[str]) -> None:
        if fns:
            u.blocks.append(Block(NOTES, u.blocks[-1].locator if u.blocks else "", items=[
                (0, f"[^{i}] {footnotes.get(i, '(footnote text not found)')}") for i in fns], meta={"label": "Footnotes"}))
        if ens:
            u.blocks.append(Block(NOTES, u.blocks[-1].locator if u.blocks else "", items=[
                (0, f"[^e{i}] {endnotes.get(i, '(endnote text not found)')}") for i in ens], meta={"label": "Endnotes"}))

    pending_fn: list[str] = []
    pending_en: list[str] = []
    for it in items:
        loc = f"block {it['id']}"
        if it["type"] == "p" and split_level and it["heading"] == split_level:
            flush_notes(unit, pending_fn, pending_en)
            pending_fn, pending_en = [], []
            unit = Unit("section", len(doc.units) + 1, it["text"])
            doc.units.append(unit)
            continue
        if it["type"] == "tbl":
            if any(any(c.strip() for c in r) for r in it["rows"]):
                unit.blocks.append(Block(TABLE, loc, rows=it["rows"]))
            continue
        text, refs = it["text"], it["refs"]
        for rid, (cx, cy) in refs["img"]:
            rel = rels.get(rid or "")
            if not rel or rel["mode"] == "External":
                continue
            part = resolve_target(DOC_PART, rel["target"])
            if part not in names:
                continue
            blob = zf.read(part)
            used_media.add(part)
            fig_n += 1
            w = h = 0
            try:
                from PIL import Image
                w, h = Image.open(io.BytesIO(blob)).size
            except Exception:
                pass
            fig = Figure(f"img{fig_n}", loc, blob, part.rsplit(".", 1)[-1], w, h, sha256_bytes(blob),
                         area_fraction=(cx * cy) / PAGE_AREA_EMU if cx and cy else 0.0)
            doc.figures.append(fig)
            unit.blocks.append(Block(FIGURE, loc, figure_id=fig.figure_id))
        if text:
            if it["heading"]:
                unit.blocks.append(Block(HEADING, loc, text=text, level=max(1, it["heading"] - split_level)))
            elif it["list"]:
                if unit.blocks and unit.blocks[-1].kind == LIST:
                    unit.blocks[-1].items.append((it["ilvl"], text))
                else:
                    unit.blocks.append(Block(LIST, loc, items=[(it["ilvl"], text)]))
            else:
                unit.blocks.append(Block(TEXT, loc, text=text))
        for cid in refs["cm"]:
            used_cm.add(cid)
            c = comments.get(cid, {"text": "(comment text not found)"})
            if c.get("text"):
                unit.blocks.append(Block(COMMENT, loc, text=c["text"], meta={"author": c.get("author")}))
        for fid in refs["fn"]:
            used_fn.add(fid)
            pending_fn.append(fid)
        for eid in refs["en"]:
            used_en.add(eid)
            pending_en.append(eid)
    flush_notes(unit, pending_fn, pending_en)
    if not doc.units[0].blocks and len(doc.units) > 1:
        doc.units.pop(0)
        for i, u in enumerate(doc.units, start=1):
            u.number = i

    # Headers and footers: kept once, not per page.
    seen: set[str] = set()
    for s in d.sections:
        for hf in (s.header, s.first_page_header, s.even_page_header, s.footer, s.first_page_footer, s.even_page_footer):
            try:
                if hf.is_linked_to_previous:
                    continue
                for p in hf.paragraphs:
                    t = " ".join(p.text.split())
                    if t and t not in seen:
                        seen.add(t)
                        doc.header_footer.append(t)
            except Exception:
                continue

    # Coverage checks.
    for label, defined, used in (("footnote", footnotes, used_fn), ("endnote", endnotes, used_en), ("comment", comments, used_cm)):
        orphan = sorted(set(defined) - used)
        if orphan:
            doc.findings.append(("medium" if label != "comment" else "low", label,
                                 f"{len(orphan)} {label}(s) exist but are not anchored to body text "
                                 f"(they may sit in a header, footer or text box): ids {', '.join(orphan[:10])}"))
    if ctx.insertions or ctx.deletions:
        doc.findings.append(("low", "tracked changes", f"document has {ctx.insertions} tracked insertion(s) and "
                             f"{ctx.deletions} deletion(s); CONTEXT.md shows the text as if all changes were accepted"))
    body_media = {resolve_target(DOC_PART, r["target"]) for r in rels.values()
                  if r["type"].endswith("/image") and r["mode"] != "External"}
    for part in sorted(body_media - used_media):
        if part in names:
            doc.findings.append(("medium", "image", f"image `{part}` is referenced in the body but was not placed "
                                 "(it may be a background or a shape fill)"))
    for part in sorted(n for n in names if n.startswith("word/embeddings/") and not n.endswith("/")):
        doc.findings.append(("low", "embedded", f"embedded file `{part.split('/')[-1]}` is not extracted; open the original"))
    doc.stats["tracked_insertions"] = ctx.insertions
    doc.stats["tracked_deletions"] = ctx.deletions
    return doc
