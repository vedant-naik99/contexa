from conftest import audit, context, needs_ocr
from fixtures import LEFT_COL, RIGHT_COL

PDF = "Five_Forces_Reading.pdf"


def test_two_column_reading_order(compiled):
    md = context(compiled, PDF)
    positions = [md.index(t) for t in LEFT_COL + RIGHT_COL]
    assert positions == sorted(positions), "left column must be read fully before the right"


def test_heading_table_list(compiled):
    md = context(compiled, PDF)
    assert "## Page 1: The Five Forces" in md
    assert "| Rivalry | High |" in md and "| Buyer power | Medium |" in md
    assert "- Map each force before choosing a strategy\n- Revisit the analysis every year" in md


def test_footer_and_page_numbers_removed(compiled):
    md = context(compiled, PDF)
    assert "Course Pack" not in md
    assert "Course Pack · Competitive Strategy" in audit(compiled, PDF)


def test_highlight_annotation_and_link(compiled):
    md = context(compiled, PDF)
    assert 'Highlight: "Key takeaway: structure drives returns." (Use this in the exam answer)' in md
    assert "- https://hbr.org (page 2)" in md


@needs_ocr
def test_scanned_page_ocr(compiled):
    md = context(compiled, PDF)
    assert "Entry barriers include scale" in md
    assert "full-page scan; its text was recovered by OCR" in audit(compiled, PDF)
