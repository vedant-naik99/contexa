from conftest import audit, context, needs_ocr
from fixtures import FOOTER

DECK = "Industry_Analysis.pptx"


def test_compiles(compiled):
    r = compiled["results"][DECK]
    assert r["ok"], r["error"]
    assert r["units"] == 7 and r["unit_kind"] == "slide"


def test_titles_bullets_links_and_notes(compiled):
    md = context(compiled, DECK)
    assert "## Slide 2: Why industry structure matters" in md
    assert "- Profitability differs widely across industries\n  - Airlines earn below their cost of capital" in md
    assert "[Read the HBR article](https://hbr.org/2008/01/the-five-competitive-forces-that-shape-strategy)" in md
    assert "**Speaker notes:** Ask the class which industries they think are most profitable." in md


def test_repeated_footer_and_slide_numbers_removed(compiled):
    md = context(compiled, DECK)
    assert FOOTER not in md
    assert f'"{FOOTER}" (7×)' in audit(compiled, DECK)
    # slide numbers were separate text boxes; none should survive as bare lines
    assert not any(line.strip() in {str(n) for n in range(1, 8)} for line in md.splitlines())


def test_matrix_drawn_from_shapes_becomes_table(compiled):
    md = context(compiled, DECK)
    assert "| Stars | Question marks |" in md
    assert "| Cash cows | Dogs |" in md
    assert "Market growth" in md and "Relative market share" in md  # axis labels kept as text


def test_connected_shapes_become_mermaid_in_flow_order(compiled):
    md = context(compiled, DECK)
    assert "```mermaid\nflowchart LR" in md
    assert '  n1["Inbound logistics"]' in md
    assert "  n1 --> n2\n  n2 --> n3\n  n3 --> n4" in md


def test_chart_and_table(compiled):
    md = context(compiled, DECK)
    assert "| Category | ROIC % |" in md and "| Software | 22 |" in md
    assert "| Rivalry | High |" in md


def test_nested_group_text(compiled):
    md = context(compiled, DECK)
    assert "Deeply nested insight" in md and "Outer group note" in md


def test_logo_dropped_diagram_kept(compiled):
    r = compiled["results"][DECK]
    assert r["figures_kept"] == 1
    assert "figures/fig_01.png" in context(compiled, DECK)
    assert (compiled["dir"] / r["slug"] / "figures" / "fig_01.png").exists()


@needs_ocr
def test_ocr_text_from_pasted_framework(compiled):
    md = context(compiled, DECK)
    assert "Supplier Power" in md and "Buyer Power" in md


def test_no_json_and_no_text_lost(compiled):
    r = compiled["results"][DECK]
    assert not list((compiled["dir"] / r["slug"]).rglob("*.json"))
    assert not [f for f in r["findings"] if f["area"] == "text"]  # XML cross-check found nothing missing
