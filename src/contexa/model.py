"""Unified document model shared by every format.

Each extractor (PPTX, DOCX, PDF) turns its source file into a ``Document``.
Everything downstream (boilerplate removal, figure handling, Markdown
rendering, the audit report, search) works on this one shape, so adding a
new input format only means writing a new extractor.

Structure:
    Document  -> one source file
      Unit    -> a slide, a page, or a section of a Word document
        Block -> one piece of content: heading, text, list, table, chart,
                 diagram, figure, notes, comment
Every Block carries a ``locator`` pointing back to where it came from
(e.g. "slide 12", "page 4", "block b00031"), which is what makes the output
traceable.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Block kinds
HEADING = "heading"
TEXT = "text"
LIST = "list"
TABLE = "table"
CHART = "chart"
DIAGRAM = "diagram"
FIGURE = "figure"
NOTES = "notes"
COMMENT = "comment"


@dataclass
class Block:
    kind: str
    locator: str
    text: str = ""
    level: int = 0                                # heading level, or list indent
    items: list[tuple[int, str]] = field(default_factory=list)   # (indent, text) for lists
    rows: list[list[str]] = field(default_factory=list)          # tables
    mermaid: str = ""                             # diagrams rendered as Mermaid
    figure_id: str = ""                           # FIGURE: link to Document.figures
    meta: dict[str, Any] = field(default_factory=dict)

    def plain_text(self) -> str:
        """All human-readable text in the block, used for boilerplate
        detection and search."""
        parts = [self.text]
        parts += [t for _, t in self.items]
        parts += [" ".join(r) for r in self.rows]
        return "\n".join(p for p in parts if p)


@dataclass
class Unit:
    kind: str            # "slide" | "page" | "section"
    number: int
    title: str = ""
    blocks: list[Block] = field(default_factory=list)


@dataclass
class Figure:
    """An image found in the source. Only figures with ``kept=True`` are
    written to figures/ and referenced in CONTEXT.md; the rest are listed in
    the audit with the reason they were dropped."""
    figure_id: str
    locator: str
    data: bytes
    ext: str
    width: int
    height: int
    sha256: str
    area_fraction: float = 0.0     # share of the slide/page it covers, if known
    ocr_text: str = ""
    kept: bool = True
    drop_reason: str = ""
    output_name: str = ""          # e.g. figures/fig_03.png once written
    output_size: tuple[int, int] = (0, 0)
    banner_candidate: bool = False  # thin strip; dropped later if OCR finds no text


@dataclass
class Document:
    source_name: str
    source_sha256: str
    fmt: str                                   # "pptx" | "docx" | "pdf"
    units: list[Unit] = field(default_factory=list)
    figures: list[Figure] = field(default_factory=list)
    links: list[dict[str, Any]] = field(default_factory=list)
    header_footer: list[str] = field(default_factory=list)   # DOCX headers/footers, once
    warnings: list[str] = field(default_factory=list)
    # Coverage checks filled by the extractor: list of (severity, area, message)
    findings: list[tuple[str, str, str]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    removed_boilerplate: list[tuple[str, int]] = field(default_factory=list)  # (line, occurrences)

    def figure(self, figure_id: str) -> Figure | None:
        return next((f for f in self.figures if f.figure_id == figure_id), None)
