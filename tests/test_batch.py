import io

import pymupdf
from docx import Document

from contexa.compile import Options, compile_batch, compile_file, write_collection


def _pdf(text: str) -> bytes:
    pdf = pymupdf.open()
    pdf.new_page().insert_text((72, 72), text)
    return pdf.tobytes()


def test_failures_are_isolated(tmp_path, sources):
    taken: set[str] = set()
    cases = [("good.pdf", _pdf("hello")), ("empty.docx", b""), ("corrupt.pptx", b"PK\x03\x04garbage"),
             ("renamed.docx", b"%PDF-1.4 not really"), ("notes.txt", b"plain text"),
             ("deck.pptx", sources["Industry_Analysis.pptx"])]
    results = [compile_file(n, d, tmp_path, taken) for n, d in cases]
    ok = {r["name"]: r["ok"] for r in results}
    assert ok == {"good.pdf": True, "empty.docx": False, "corrupt.pptx": False, "renamed.docx": False,
                  "notes.txt": False, "deck.pptx": True}
    errors = {r["name"]: r["error"] for r in results if not r["ok"]}
    assert errors["empty.docx"] == "file is empty"
    assert "unsupported file type" in errors["notes.txt"]
    assert "corrupt" in errors["corrupt.pptx"] or "not a valid" in errors["corrupt.pptx"]
    summary = write_collection(tmp_path, "mixed", results)
    assert summary == {"files": 2, "failed": 4, "tokens": summary["tokens"]}


def test_duplicate_names_do_not_overwrite(tmp_path):
    taken: set[str] = set()
    a = compile_file("Notes.pdf", _pdf("first file"), tmp_path, taken)
    b = compile_file("Notes.pdf", _pdf("second file"), tmp_path, taken)
    assert a["slug"] == "Notes" and b["slug"] == "Notes-2"
    assert "first file" in (tmp_path / "Notes" / "CONTEXT.md").read_text()
    assert "second file" in (tmp_path / "Notes-2" / "CONTEXT.md").read_text()


def test_size_limit(tmp_path):
    r = compile_file("big.pdf", b"x" * (2 * 1024 * 1024), tmp_path, set(), Options(max_file_mb=1))
    assert not r["ok"] and "1 MB limit" in r["error"]


def test_empty_document_compiles(tmp_path):
    buf = io.BytesIO()
    Document().save(buf)
    r = compile_file("blank.docx", buf.getvalue(), tmp_path, set())
    assert r["ok"] and r["tokens"] < 60


def test_collection_combines_files_with_figure_paths(compiled):
    text = (compiled["dir"] / "COLLECTION.md").read_text(encoding="utf-8")
    assert text.startswith("# Collection: Fixtures")
    for name in ("Industry_Analysis.pptx", "FD_Report.docx", "Five_Forces_Reading.pdf"):
        assert f"## {name}" in text
    assert "`Industry_Analysis/figures/fig_01.png`" in text  # paths work from the collection root
    assert compiled["summary"]["failed"] == 0


def test_compile_batch_from_folder(tmp_path, sources):
    src = tmp_path / "src"
    (src / "week1").mkdir(parents=True)
    for n, d in sources.items():
        (src / "week1" / n).write_bytes(d)
    (src / "~$lockfile.docx").write_bytes(b"lock")  # Office lock files are skipped
    results, summary = compile_batch([src], tmp_path / "out", "Week 1")
    assert len(results) == 3 and summary["files"] == 3
    assert (tmp_path / "out" / "COLLECTION.md").exists()


def test_deterministic_output(tmp_path, sources):
    """Same input and settings give the same CONTEXT.md."""
    data = sources["Five_Forces_Reading.pdf"]
    a = compile_file("x.pdf", data, tmp_path / "a", set())
    b = compile_file("x.pdf", data, tmp_path / "b", set())
    assert (tmp_path / "a/x/CONTEXT.md").read_text() == (tmp_path / "b/x/CONTEXT.md").read_text()


def test_legacy_ppt_converted_with_libreoffice(tmp_path, sources):
    import shutil
    import subprocess

    import pytest
    from contexa.compile import _soffice
    if not _soffice():
        pytest.skip("LibreOffice not installed")
    src = tmp_path / "deck.pptx"
    src.write_bytes(sources["Industry_Analysis.pptx"])
    subprocess.run([_soffice(), "--headless", "--convert-to", "ppt", "--outdir", str(tmp_path), str(src)],
                   check=True, capture_output=True, timeout=180)
    r = compile_file("Old.ppt", (tmp_path / "deck.ppt").read_bytes(), tmp_path / "out", set())
    assert r["ok"], r["error"]
    assert "BCG growth-share matrix" in (tmp_path / "out" / "Old" / "CONTEXT.md").read_text()
