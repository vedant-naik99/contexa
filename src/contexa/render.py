"""Render a Document as lean Markdown (CONTEXT.md), a batch as one combined
file (COLLECTION.md), and the audit as a readable report (audit.md).

CONTEXT.md is what you upload to an AI, so it carries content only: no
positions, no formatting metadata, no image bytes. Locations are kept at the
unit level ("## Slide 12", "## Page 4") because that is enough to cite a
source, and per-object IDs would cost tokens on every line.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

from . import __version__
from .figures import image_tokens
from .model import (CHART, COMMENT, DIAGRAM, FIGURE, HEADING, LIST, NOTES, TABLE, TEXT,
                    Block, Document, Unit)


def estimate_tokens(text: str) -> int:
    """Rough token estimate (~4 characters per token for English). Good
    enough to compare sizes; not an exact count for any specific model."""
    return math.ceil(len(text) / 4)


def _cell(s: str) -> str:
    return " ".join(str(s).split()).replace("|", "\\|")


def md_table(rows: list[list[str]]) -> list[str]:
    rows = [r for r in rows if any(str(c).strip() for c in r)]
    if not rows:
        return []
    width = max(len(r) for r in rows)
    rows = [list(r) + [""] * (width - len(r)) for r in rows]
    out = ["| " + " | ".join(_cell(c) for c in rows[0]) + " |",
           "| " + " | ".join("---" for _ in range(width)) + " |"]
    out += ["| " + " | ".join(_cell(c) for c in r) + " |" for r in rows[1:]]
    return out


def _unit_heading(u: Unit, doc: Document) -> str:
    if u.kind == "section":
        return u.title or f"Section {u.number}"
    label = f"{u.kind.capitalize()} {u.number}"
    return f"{label}: {u.title}" if u.title else label


def render_block(b: Block, doc: Document, fig_prefix: str = "") -> list[str]:
    if b.kind == HEADING:
        return [f"{'#' * min(6, 2 + max(1, b.level))} {b.text}", ""]
    if b.kind == TEXT:
        return [b.text, ""] if b.text else []
    if b.kind == LIST:
        return [f"{'  ' * i}- {t}" for i, t in b.items] + [""]
    if b.kind == TABLE:
        t = md_table(b.rows)
        return t + [""] if t else []
    if b.kind == CHART:
        title = b.meta.get("title") or "Chart"
        ctype = b.meta.get("chart_type")
        head = f"**{title}**" + (f" ({ctype})" if ctype else "")
        return [head, ""] + md_table(b.rows) + [""]
    if b.kind == DIAGRAM:
        label = b.meta.get("label", "Diagram")
        out = [f"**{label}:**", ""]
        if b.mermaid:
            out += ["```mermaid", b.mermaid, "```"]
        elif b.rows:
            out += md_table(b.rows)
        else:
            out += [f"{'  ' * i}- {t}" for i, t in b.items]
        return out + [""]
    if b.kind == FIGURE:
        f = doc.figure(b.figure_id)
        if not f or not f.kept:
            return []
        w, h = f.output_size or (f.width, f.height)
        line = f"[Figure: `{fig_prefix}{f.output_name}`, {b.locator}, ~{image_tokens(w, h):,} tokens if uploaded"
        line += ". Contains text, likely a chart or diagram]" if f.ocr_text else "]"
        out = [line]
        if f.ocr_text:
            out += ["", "Text in figure (OCR, unverified):", "", *[f"> {ln}" if ln else ">" for ln in f.ocr_text.splitlines()]]
        return out + [""]
    if b.kind == NOTES:
        label = b.meta.get("label", "Notes")
        if b.items:
            return [f"**{label}:**", ""] + [f"- {t}" for _, t in b.items] + [""]
        return [f"**{label}:** {b.text}", ""] if "\n" not in b.text else [f"**{label}:**", "", b.text, ""]
    if b.kind == COMMENT:
        who = b.meta.get("author") or "Reviewer"
        return [f"> Comment ({who}): {b.text}", ""]
    return []


def render_body(doc: Document, heading_level: int = 2, fig_prefix: str = "") -> list[str]:
    out: list[str] = []
    if doc.header_footer:
        out += ["**Header/footer text:** " + " · ".join(doc.header_footer), ""]
    for u in doc.units:
        body: list[str] = []
        for b in u.blocks:
            body += render_block(b, doc, fig_prefix)
        if not body and not u.title:
            continue  # empty slide/page: listed in the audit instead
        out += [f"{'#' * heading_level} {_unit_heading(u, doc)}", ""] + body
    links = [l for l in doc.links if l.get("url") and not l.get("inline")]
    if links:
        out += [f"{'#' * heading_level} Links", ""]
        out += [f"- {l['url']}" + (f" ({l['where']})" if l.get("where") else "") for l in links] + [""]
    return out


def unit_label(doc: Document) -> str:
    n = len(doc.units)
    kind = doc.units[0].kind if doc.units else "unit"
    return f"{n} {kind}{'s' if n != 1 else ''}"


def render_context(doc: Document) -> str:
    body = render_body(doc)
    head = [f"# {doc.source_name}", "",
            f"_{doc.fmt.upper()} · {unit_label(doc)} · compiled locally by Contexa {__version__}. "
            "Headings give the source location; figures are referenced, not embedded._", ""]
    text = "\n".join(head + body).rstrip() + "\n"
    doc.stats["context_tokens"] = estimate_tokens(text)
    return text


def render_collection(name: str, entries: list[dict]) -> str:
    """entries: {"doc": Document, "slug": str} for each successfully compiled file."""
    total = sum(e["doc"].stats.get("context_tokens", 0) for e in entries)
    out = [f"# Collection: {name}", "",
           f"_{len(entries)} file{'s' if len(entries) != 1 else ''} · ~{total:,} tokens · compiled locally by "
           f"Contexa {__version__} on {datetime.now(timezone.utc):%Y-%m-%d}._", "",
           *md_table([["File", "Type", "Size", "~Tokens", "Figures"]] + [
               [e["doc"].source_name, e["doc"].fmt.upper(), unit_label(e["doc"]),
                f"{e['doc'].stats.get('context_tokens', 0):,}",
                str(sum(1 for f in e["doc"].figures if f.kept))] for e in entries]), ""]
    for e in entries:
        doc = e["doc"]
        out += ["---", "", f"## {doc.source_name}", ""]
        out += render_body(doc, heading_level=3, fig_prefix=f"{e['slug']}/")
    return "\n".join(out).rstrip() + "\n"


def render_audit(doc: Document, settings: dict) -> str:
    kept = [f for f in doc.figures if f.kept]
    dropped = [f for f in doc.figures if not f.kept]
    bp_tokens = sum(estimate_tokens(line) * n for line, n in doc.removed_boilerplate)
    fig_tokens = sum(image_tokens(*(f.output_size or (f.width, f.height))) for f in kept)
    empty_units = [u for u in doc.units if not u.blocks and not u.title]

    out = [f"# Audit: {doc.source_name}", "",
           "This report is for you, not for the AI. It shows what Contexa extracted, what it "
           "left out on purpose, and what may be missing.", "",
           "## Summary", "",
           f"- Source: `{doc.source_name}` ({doc.fmt.upper()}, {unit_label(doc)})",
           f"- SHA-256: `{doc.source_sha256}`",
           f"- Compiled: {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC by Contexa {__version__}",
           f"- Settings: " + ", ".join(f"{k}={v}" for k, v in settings.items()), "",
           "## Token report (estimates)", "",
           f"- `CONTEXT.md`: **~{doc.stats.get('context_tokens', 0):,} tokens**",
           f"- Repeated boilerplate removed: ~{bp_tokens:,} tokens saved",
           f"- Figures kept in `figures/`: {len(kept)} (~{fig_tokens:,} tokens if you upload all of them)",
           f"- Images left out: {len(dropped)}", ""]

    sev_rank = {"high": 0, "medium": 1, "low": 2}
    findings = sorted(doc.findings, key=lambda f: sev_rank.get(f[0], 3))
    out += ["## Possible gaps", ""]
    if findings or empty_units:
        out += [f"- **{sev.upper()}** ({area}): {msg}" for sev, area, msg in findings]
        if empty_units:
            kind = empty_units[0].kind
            out.append(f"- **LOW** (empty): no text on {kind}(s) "
                       + ", ".join(str(u.number) for u in empty_units[:30])
                       + (" …" if len(empty_units) > 30 else ""))
    else:
        out.append("None found. Every part Contexa knows how to look for was extracted. "
                   "This is a structural check: it does not prove the content was understood correctly.")
    out.append("")

    if doc.removed_boilerplate:
        out += ["## Boilerplate removed", "", "Lines repeated across most "
                f"{doc.units[0].kind}s, removed from `CONTEXT.md`:", ""]
        out += [f"- \"{line}\" ({n}×)" for line, n in doc.removed_boilerplate] + [""]

    if doc.figures:
        out += ["## Images", ""]
        out += md_table([["Figure", "Location", "Original size", "Status"]] + [
            [f.output_name or f.figure_id, f.locator, f"{f.width}×{f.height}",
             "kept" + (" (OCR text found)" if f.ocr_text else "") if f.kept else f"left out: {f.drop_reason}"]
            for f in doc.figures]) + [""]

    if doc.warnings:
        out += ["## Warnings", ""] + [f"- {w}" for w in doc.warnings] + [""]
    return "\n".join(out).rstrip() + "\n"
