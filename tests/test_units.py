from lxml import etree

from contexa.boilerplate import remove_boilerplate
from contexa.diagrams import flow_to_mermaid, grid_to_table, smartart_tree
from contexa.model import LIST, TEXT, Block, Document, Unit
from contexa.oxml import resolve_target


def test_resolve_target_normalises_parent_segments():
    assert resolve_target("ppt/slides/slide1.xml", "../charts/chart1.xml") == "ppt/charts/chart1.xml"
    assert resolve_target("ppt/slides/slide1.xml", "../media/my%20image.png") == "ppt/media/my image.png"
    assert resolve_target("word/document.xml", "/word/media/a.png") == "word/media/a.png"


def _box(x, y, text, w=10, h=10):
    return {"x": x, "y": y, "w": w, "h": h, "text": text}


def test_grid_to_table():
    boxes = [_box(0, 0, "A"), _box(20, 0, "B"), _box(0, 20, "C"), _box(20, 20, "D")]
    assert grid_to_table(boxes) == [["A", "B"], ["C", "D"]]
    assert grid_to_table(boxes[:3]) is None                        # fewer than 4 boxes
    assert grid_to_table(boxes[:3] + [_box(40, 40, "E")]) is None  # not a full grid
    assert grid_to_table(boxes[:3] + [_box(20, 20, "D", w=40)]) is None  # mixed sizes


def test_flow_to_mermaid_escapes_and_orders():
    nodes = {"1": {"text": 'Say "hi"', "x": 0, "y": 0}, "2": {"text": "Next", "x": 50, "y": 0}}
    mer = flow_to_mermaid(nodes, [("1", "2")])
    assert mer.splitlines() == ["flowchart LR", '  n1["Say #quot;hi#quot;"]', '  n2["Next"]', "  n1 --> n2"]


SMARTART = b"""<dgm:dataModel xmlns:dgm="http://schemas.openxmlformats.org/drawingml/2006/diagram"
 xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><dgm:ptLst>
 <dgm:pt modelId="0" type="doc"/>
 <dgm:pt modelId="1"><dgm:t><a:p><a:r><a:t>Five Forces</a:t></a:r></a:p></dgm:t></dgm:pt>
 <dgm:pt modelId="2"><dgm:t><a:p><a:r><a:t>Rivalry</a:t></a:r></a:p></dgm:t></dgm:pt>
 <dgm:pt modelId="3"><dgm:t><a:p><a:r><a:t>Buyers</a:t></a:r></a:p></dgm:t></dgm:pt>
 <dgm:pt modelId="9" type="pres"/></dgm:ptLst><dgm:cxnLst>
 <dgm:cxn modelId="c1" srcId="0" destId="1" srcOrd="0"/>
 <dgm:cxn modelId="c2" srcId="1" destId="3" srcOrd="1"/>
 <dgm:cxn modelId="c3" srcId="1" destId="2" srcOrd="0"/>
 <dgm:cxn modelId="c4" type="presOf" srcId="1" destId="9"/></dgm:cxnLst></dgm:dataModel>"""


def test_smartart_tree_follows_parent_links_and_order():
    assert smartart_tree(etree.fromstring(SMARTART)) == [(0, "Five Forces"), (1, "Rivalry"), (1, "Buyers")]


def _doc(lines_per_unit):
    doc = Document("x", "", "pptx")
    for i, lines in enumerate(lines_per_unit, start=1):
        doc.units.append(Unit("slide", i, f"T{i}", [Block(TEXT, f"slide {i}", text="\n".join(lines))]))
    return doc


def test_boilerplate_keeps_content_that_differs_only_by_number():
    doc = _doc([[f"Point about topic {i}", "Footer line"] for i in range(1, 5)])
    remove_boilerplate(doc)
    assert [u.blocks[0].text for u in doc.units] == [f"Point about topic {i}" for i in range(1, 5)]
    assert doc.removed_boilerplate == [("Footer line", 4)]


def test_boilerplate_without_position_info_only_strips_exact_repeats():
    # No vertical position known: lines that differ by a number are distinct content.
    doc = _doc([[f"Course pack {i}"] for i in range(1, 5)])
    remove_boilerplate(doc)
    assert [u.blocks[0].text for u in doc.units] == [f"Course pack {i}" for i in range(1, 5)]
    doc = _doc([["Step", "3"], ["Other"], ["More"], ["Again"]])
    remove_boilerplate(doc)
    assert doc.units[0].blocks[0].text == "Step\n3"  # a lone "3" on slide 1 is content


def test_boilerplate_ignores_short_decks_and_lists():
    doc = _doc([["Same"], ["Same"]])
    remove_boilerplate(doc)
    assert doc.units[0].blocks[0].text == "Same"
    doc = Document("x", "", "pdf")
    for i in range(1, 5):
        doc.units.append(Unit("page", i, "", [Block(LIST, f"page {i}", items=[(0, "Repeat"), (0, f"Unique {i * 7}")])]))
    remove_boilerplate(doc)
    assert [u.blocks[0].items for u in doc.units][0] == [(0, "Unique 7")]


def test_footer_with_page_number_in_margin_is_removed_but_body_is_not():
    doc = Document("x", "", "pdf")
    for i in range(1, 5):
        doc.units.append(Unit("page", i, "", [
            Block(TEXT, f"page {i}", text=f"Lecture {i} covers pricing", meta={"y": 0.4}),
            Block(TEXT, f"page {i}", text=f"Course Pack · Strategy {i}", meta={"y": 0.95}),
            Block(TEXT, f"page {i}", text=str(i), meta={"y": 0.5}),
        ]))
    remove_boilerplate(doc)
    for i, u in enumerate(doc.units, start=1):
        texts = [b.text for b in u.blocks]
        assert f"Lecture {i} covers pricing" in texts      # body text with the same number survives
        assert str(i) in texts                              # a lone number mid-page is content
        assert not any("Course Pack" in t for t in texts)   # margin footer with page number removed


def _b(x0, y0, x1, y1, t):
    return {"bbox": (x0, y0, x1, y1), "t": t}


def test_xy_order_grid_keeps_each_heading_with_its_bullets():
    from contexa.layout import xy_order
    items = [_b(30, 10, 600, 60, "Title"),
             _b(40, 100, 300, 120, "A head"), _b(40, 125, 300, 140, "A1"), _b(40, 145, 300, 160, "A2"),
             _b(400, 100, 650, 120, "B head"), _b(400, 125, 650, 140, "B1"),
             _b(780, 100, 1000, 120, "C head"), _b(780, 125, 1000, 140, "C1"),
             _b(40, 300, 300, 320, "D head"), _b(40, 325, 300, 340, "D1"),
             _b(400, 300, 650, 320, "E head"), _b(400, 325, 650, 340, "E1")]
    order = [i["t"] for i in xy_order(items, min_col_gap=12)]
    assert order[0] == "Title"
    for head, *rest in (["A head", "A1", "A2"], ["B head", "B1"], ["C head", "C1"], ["D head", "D1"], ["E head", "E1"]):
        i = order.index(head)
        assert order[i + 1:i + 1 + len(rest)] == rest


def test_xy_order_full_width_footer_does_not_hide_columns():
    from contexa.layout import xy_order
    items = [_b(40, 60, 230, 85, "Title")]
    items += [_b(40, 120 + i * 90, 280, 140 + i * 90, f"L{i}") for i in range(3)]
    items += [_b(315, 120 + i * 90, 555, 140 + i * 90, f"R{i}") for i in range(3)]
    items += [_b(40, 800, 555, 815, "Footer spanning the page")]
    order = [i["t"] for i in xy_order(items, min_col_gap=12)]
    assert order == ["Title", "L0", "L1", "L2", "R0", "R1", "R2", "Footer spanning the page"]
