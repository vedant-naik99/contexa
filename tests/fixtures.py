"""Generators for realistic, messy test documents.

Real course material is messy in predictable ways: a footer and logo on
every slide, slide numbers, frameworks drawn from shapes, nested groups,
tracked changes, footnotes, two-column PDFs, scanned pages. These builders
reproduce those patterns so the tests exercise them without needing
anyone's private files.
"""
from __future__ import annotations

import io
import re
import zipfile

import pymupdf
from docx import Document as DocxDocument
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches as DInches
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.util import Inches, Pt

FOOTER = "© GIM 2026 | Competitive Strategy | Term V"


def _png(w: int, h: int, color=(31, 92, 74), text: str | None = None, size: int = 48) -> bytes:
    img = Image.new("RGB", (w, h), "white" if text else color)
    if text:
        d = ImageDraw.Draw(img)
        font = ImageFont.load_default(size=size)
        y = 30
        for line in text.split("\n"):
            d.text((40, y), line, fill="black", font=font)
            y += int(size * 1.5)
        d.rectangle([10, 10, w - 10, h - 10], outline=color, width=6)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


LOGO = _png(220, 90, (200, 40, 40))
DIAGRAM_IMG = _png(1400, 900, text="Five Forces\nSupplier Power\nBuyer Power\nThreat of Substitutes", size=64)


def build_deck() -> bytes:
    prs = Presentation()
    blank, title_only, title_body = prs.slide_layouts[6], prs.slide_layouts[5], prs.slide_layouts[1]

    def chrome(slide, n):
        tb = slide.shapes.add_textbox(Inches(0.3), Inches(7.05), Inches(6), Inches(0.35))
        tb.text_frame.text = FOOTER
        num = slide.shapes.add_textbox(Inches(9.2), Inches(7.05), Inches(0.6), Inches(0.35))
        num.text_frame.text = str(n)
        slide.shapes.add_picture(io.BytesIO(LOGO), Inches(8.6), Inches(0.1), Inches(1.2), Inches(0.5))

    # 1: title slide
    s = prs.slides.add_slide(prs.slide_layouts[0])
    s.shapes.title.text = "Industry Analysis"
    s.placeholders[1].text = "Session 3: frameworks for strategy"
    chrome(s, 1)

    # 2: bullets with levels, a hyperlink, speaker notes
    s = prs.slides.add_slide(title_body)
    s.shapes.title.text = "Why industry structure matters"
    tf = s.placeholders[1].text_frame
    tf.text = "Profitability differs widely across industries"
    p = tf.add_paragraph(); p.text = "Airlines earn below their cost of capital"; p.level = 1
    p = tf.add_paragraph(); r = p.add_run(); r.text = "Read the HBR article"
    r.hyperlink.address = "https://hbr.org/2008/01/the-five-competitive-forces-that-shape-strategy"
    s.notes_slide.notes_text_frame.text = "Ask the class which industries they think are most profitable."
    chrome(s, 2)

    # 3: BCG matrix drawn from four boxes, plus axis labels of a different size
    s = prs.slides.add_slide(title_only)
    s.shapes.title.text = "BCG growth-share matrix"
    for r_i, row in enumerate([["Stars", "Question marks"], ["Cash cows", "Dogs"]]):
        for c_i, label in enumerate(row):
            box = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(2 + c_i * 3.2), Inches(1.8 + r_i * 2.4), Inches(3), Inches(2.2))
            box.text_frame.text = label
    s.shapes.add_textbox(Inches(0.2), Inches(3.5), Inches(1.6), Inches(0.4)).text_frame.text = "Market growth"
    s.shapes.add_textbox(Inches(4), Inches(6.5), Inches(2.5), Inches(0.4)).text_frame.text = "Relative market share"
    chrome(s, 3)

    # 4: a process drawn as boxes joined by connector arrows
    s = prs.slides.add_slide(title_only)
    s.shapes.title.text = "Value chain primary activities"
    steps = ["Inbound logistics", "Operations", "Outbound logistics", "Marketing and sales"]
    boxes = []
    for i, t in enumerate(steps):
        b = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.4 + i * 2.4), Inches(3), Inches(1.9), Inches(1.1))
        b.text_frame.text = t
        boxes.append(b)
    for a, b in zip(boxes, boxes[1:]):
        c = s.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, 0, 0, 0, 0)
        c.begin_connect(a, 3)
        c.end_connect(b, 1)
    chrome(s, 4)

    # 5: chart and table
    s = prs.slides.add_slide(title_only)
    s.shapes.title.text = "Industry returns"
    cd = CategoryChartData()
    cd.categories = ["Airlines", "Software", "Pharma"]
    cd.add_series("ROIC %", (4.5, 22.0, 18.5))
    s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(0.4), Inches(1.6), Inches(5), Inches(3.5), cd)
    t = s.shapes.add_table(3, 2, Inches(5.8), Inches(1.6), Inches(3.8), Inches(1.5)).table
    for r_i, row in enumerate([["Force", "Strength"], ["Rivalry", "High"], ["Entry barriers", "Low"]]):
        for c_i, v in enumerate(row):
            t.cell(r_i, c_i).text = v
    chrome(s, 5)

    # 6: text inside a group inside a group
    s = prs.slides.add_slide(title_only)
    s.shapes.title.text = "Nested groups"
    outer = s.shapes.add_group_shape()
    inner = outer.shapes.add_group_shape()
    inner.shapes.add_textbox(Inches(1), Inches(2), Inches(3), Inches(0.6)).text_frame.text = "Deeply nested insight"
    outer.shapes.add_textbox(Inches(1), Inches(3), Inches(3), Inches(0.6)).text_frame.text = "Outer group note"
    chrome(s, 6)

    # 7: a framework pasted as a picture
    s = prs.slides.add_slide(title_only)
    s.shapes.title.text = "Porter's Five Forces"
    s.shapes.add_picture(io.BytesIO(DIAGRAM_IMG), Inches(1.5), Inches(1.5), Inches(7), Inches(4.5))
    chrome(s, 7)

    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _hyperlink(paragraph, text: str, url: str) -> None:
    rid = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
    paragraph._p.append(parse_xml(f'<w:hyperlink {nsdecls("w", "r")} r:id="{rid}"><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:hyperlink>'))


def build_doc() -> bytes:
    d = DocxDocument()
    sec = d.sections[0]
    sec.header.paragraphs[0].text = "GIM Term V · Business Analysis"
    sec.footer.paragraphs[0].text = "Confidential: for class use"

    d.add_paragraph("Project Report", style="Title")
    d.add_heading("Executive summary", 1)
    p = d.add_paragraph("The bank's fixed deposit process takes 9 days end to end")
    p._p.append(parse_xml(f'<w:r {nsdecls("w")}><w:footnoteReference w:id="1"/></w:r>'))
    p.add_run(".")
    p = d.add_paragraph("We recommend ")
    p._p.append(parse_xml(f'<w:ins {nsdecls("w")} w:id="90" w:author="Vedant" w:date="2026-11-01T00:00:00Z"><w:r><w:t xml:space="preserve">automating KYC checks </w:t></w:r></w:ins>'))
    p._p.append(parse_xml(f'<w:del {nsdecls("w")} w:id="91" w:author="Vedant" w:date="2026-11-01T00:00:00Z"><w:r><w:delText xml:space="preserve">hiring more staff </w:delText></w:r></w:del>'))
    p.add_run("to cut turnaround.")
    p = d.add_paragraph("Source: ")
    _hyperlink(p, "RBI master direction", "https://rbi.org.in/fd-directions")
    c = d.add_paragraph("Turnaround target is 2 days.")
    d.add_comment(c.runs, text="Check this with the ops team", author="Reviewer A")

    d.add_heading("Process analysis", 1)
    d.add_heading("Current state", 2)
    d.add_paragraph("Customer submits form", style="List Bullet")
    d.add_paragraph("Branch verifies documents", style="List Bullet 2")
    d.add_paragraph("Account is opened", style="List Bullet")
    table = d.add_table(rows=3, cols=2)
    for r_i, row in enumerate([["Step", "Days"], ["Verification", "4"], ["Approval", ""]]):
        for c_i, v in enumerate(row):
            table.cell(r_i, c_i).text = v
    nested = table.cell(2, 1).add_table(rows=1, cols=2)
    nested.cell(0, 0).text = "Maker 2"
    nested.cell(0, 1).text = "Checker 3"
    d.add_picture(io.BytesIO(DIAGRAM_IMG), width=DInches(5))

    buf = io.BytesIO()
    d.save(buf)
    return _add_footnotes(buf.getvalue())


def _add_footnotes(data: bytes) -> bytes:
    footnotes = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
        '<w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>'
        '<w:footnote w:id="1"><w:p><w:r><w:t>Based on 2025 branch audit data.</w:t></w:r></w:p></w:footnote>'
        '<w:footnote w:id="2"><w:p><w:r><w:t>Orphan footnote with no reference.</w:t></w:r></w:p></w:footnote>'
        '</w:footnotes>')
    zin = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            body = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                body = body.replace(b"</Types>", b'<Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/></Types>')
            elif item.filename == "word/_rels/document.xml.rels":
                body = body.replace(b"</Relationships>", b'<Relationship Id="rIdFn1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/></Relationships>')
            zout.writestr(item, body)
        zout.writestr("word/footnotes.xml", footnotes)
    return out.getvalue()


LEFT_COL = ["Porter argues that five forces shape industry profitability.",
            "Rivalry among existing competitors is the most visible force.",
            "Barriers to entry protect incumbents from new players."]
RIGHT_COL = ["Buyer power rises when customers are concentrated.",
             "Supplier power matters when inputs are scarce.",
             "Substitutes cap the price an industry can charge."]


def build_pdf() -> bytes:
    pdf = pymupdf.open()
    w, h = 595, 842
    logo_xref = None

    def chrome(page, n):
        nonlocal logo_xref
        page.insert_text((40, h - 30), "Course Pack · Competitive Strategy", fontsize=8)
        page.insert_text((w - 60, h - 30), str(n), fontsize=8)
        rect = pymupdf.Rect(w - 110, 20, w - 40, 48)
        if logo_xref is None:
            logo_xref = page.insert_image(rect, stream=LOGO)
        else:
            page.insert_image(rect, xref=logo_xref)

    # Page 1: heading + two-column body
    p = pdf.new_page(width=w, height=h)
    p.insert_text((40, 80), "The Five Forces", fontsize=24)
    for i, t in enumerate(LEFT_COL):
        p.insert_textbox(pymupdf.Rect(40, 120 + i * 90, 280, 200 + i * 90), t, fontsize=11)
    for i, t in enumerate(RIGHT_COL):
        p.insert_textbox(pymupdf.Rect(315, 120 + i * 90, 555, 200 + i * 90), t, fontsize=11)
    chrome(p, 1)

    # Page 2: a ruled table, a bullet list, a highlight with a comment, a link
    p = pdf.new_page(width=w, height=h)
    p.insert_text((40, 80), "Force assessment", fontsize=18)
    rows = [["Force", "Rating"], ["Rivalry", "High"], ["Buyer power", "Medium"]]
    for r_i, row in enumerate(rows):
        for c_i, v in enumerate(row):
            rect = pymupdf.Rect(40 + c_i * 200, 110 + r_i * 30, 240 + c_i * 200, 140 + r_i * 30)
            p.draw_rect(rect, color=(0, 0, 0), width=0.8)
            p.insert_text((rect.x0 + 6, rect.y0 + 20), v, fontsize=11)
    y = 260
    for item in ["• Map each force before choosing a strategy", "• Revisit the analysis every year"]:
        p.insert_text((40, y), item, fontsize=11)
        y += 18
    p.insert_text((40, 330), "Key takeaway: structure drives returns.", fontsize=11)
    hl = p.add_highlight_annot(pymupdf.Rect(38, 318, 260, 334))
    hl.set_info(content="Use this in the exam answer")
    hl.update()
    p.insert_text((40, 370), "More at hbr.org", fontsize=11)
    p.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(38, 358, 140, 374), "uri": "https://hbr.org"})
    chrome(p, 2)

    # Page 3: a scanned page (an image of text, no text layer)
    p = pdf.new_page(width=w, height=h)
    scan = _png(1240, 1754, text="Scanned lecture notes\nEntry barriers include scale\nand switching costs", size=56)
    p.insert_image(p.rect, stream=scan)
    chrome(p, 3)

    data = pdf.tobytes()
    pdf.close()
    return data


def build_all() -> dict[str, bytes]:
    return {"Industry_Analysis.pptx": build_deck(), "FD_Report.docx": build_doc(), "Five_Forces_Reading.pdf": build_pdf()}
