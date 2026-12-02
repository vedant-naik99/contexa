from conftest import audit, context, needs_ocr

DOC = "FD_Report.docx"


def test_compiles_into_sections(compiled):
    r = compiled["results"][DOC]
    assert r["ok"], r["error"]
    md = context(compiled, DOC)
    assert "## Executive summary" in md and "## Process analysis" in md
    assert "### Current state" in md


def test_tracked_changes_shown_as_accepted(compiled):
    md = context(compiled, DOC)
    assert "We recommend automating KYC checks to cut turnaround." in md
    assert "hiring more staff" not in md
    assert "tracked insertion" in audit(compiled, DOC)


def test_hyperlink_footnote_comment(compiled):
    md = context(compiled, DOC)
    assert "[RBI master direction](https://rbi.org.in/fd-directions)" in md
    assert "9 days end to end[^1]" in md
    assert "[^1] Based on 2025 branch audit data." in md
    assert "> Comment (Reviewer A): Check this with the ops team" in md


def test_orphan_footnote_flagged(compiled):
    assert "not anchored to body text" in audit(compiled, DOC)


def test_list_levels_and_nested_table(compiled):
    md = context(compiled, DOC)
    assert "- Customer submits form\n  - Branch verifies documents" in md
    assert "[nested table: Maker 2 \\| Checker 3]" in md


def test_header_footer_once_and_inline_image(compiled):
    md = context(compiled, DOC)
    assert md.count("GIM Term V · Business Analysis") == 1
    assert "figures/fig_01.png" in md
