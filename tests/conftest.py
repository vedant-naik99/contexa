import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from fixtures import build_all  # noqa: E402

from contexa.compile import compile_file, write_collection  # noqa: E402
from contexa.ocr import ocr_available  # noqa: E402

needs_ocr = pytest.mark.skipif(not ocr_available(), reason="Tesseract OCR not installed")


@pytest.fixture(scope="session")
def sources():
    return build_all()


@pytest.fixture(scope="session")
def compiled(tmp_path_factory, sources):
    """Compile all fixtures once; tests read the output."""
    out = tmp_path_factory.mktemp("collection")
    taken: set[str] = set()
    results = {name: compile_file(name, data, out, taken) for name, data in sources.items()}
    summary = write_collection(out, "Fixtures", list(results.values()))
    return {"dir": out, "results": results, "summary": summary}


def context(compiled, name: str) -> str:
    r = compiled["results"][name]
    return (Path(r["path"]) / "CONTEXT.md").read_text(encoding="utf-8")


def audit(compiled, name: str) -> str:
    r = compiled["results"][name]
    return (Path(r["path"]) / "audit.md").read_text(encoding="utf-8")
