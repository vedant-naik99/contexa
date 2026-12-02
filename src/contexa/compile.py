"""Compile files into lean context. One bad file never stops a batch.

Output for a batch ("collection"):

    <collection>/
      COLLECTION.md          every file's context in one upload-ready file
      <file-slug>/
        CONTEXT.md           lean context for this file (upload this)
        audit.md             what was extracted, left out, or may be missing
        figures/fig_01.png   only images worth uploading, downscaled

Original files are read in memory and never copied into the output.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path

from .boilerplate import remove_boilerplate
from .figures import triage, write_figures
from .model import Document
from .ocr import ocr_available, ocr_image
from .render import render_audit, render_collection, render_context

SUPPORTED = {".pptx", ".docx", ".pdf"}
LEGACY = {".ppt": "pptx", ".doc": "docx"}


@dataclass
class Options:
    ocr: bool = True
    strip_boilerplate: bool = True
    figures: bool = True
    max_file_mb: int = 200
    max_figure_side: int = 1200


def slugify(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(name).stem).strip("-._")
    return s[:80] or "file"


def _unique_slug(name: str, taken: set[str]) -> str:
    base = slugify(name)
    slug, n = base, 2
    while slug.lower() in taken:
        slug, n = f"{base}-{n}", n + 1
    taken.add(slug.lower())
    return slug


def _soffice() -> str | None:
    for cand in ("soffice", "libreoffice", "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        path = shutil.which(cand) or (cand if Path(cand).exists() else None)
        if path:
            return path
    return None


def _convert_legacy(name: str, data: bytes) -> tuple[str, bytes]:
    ext = Path(name).suffix.lower()
    target = LEGACY[ext]
    soffice = _soffice()
    if not soffice:
        raise ValueError(f"{ext} is an old Office format. Save it as .{target} first, "
                         "or install LibreOffice so Contexa can convert it automatically.")
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / f"input{ext}"
        src.write_bytes(data)
        subprocess.run([soffice, "--headless", "--convert-to", target, "--outdir", td, str(src)],
                       check=True, capture_output=True, timeout=180)
        out = Path(td) / f"input.{target}"
        if not out.exists():
            raise ValueError(f"LibreOffice could not convert this {ext} file")
        return f"{Path(name).stem}.{target}", out.read_bytes()


def extract(name: str, data: bytes, opts: Options) -> Document:
    ext = Path(name).suffix.lower()
    try:
        if ext == ".pptx":
            from .extract_pptx import extract_pptx
            return extract_pptx(name, data)
        if ext == ".docx":
            from .extract_docx import extract_docx
            return extract_docx(name, data)
        if ext == ".pdf":
            from .extract_pdf import extract_pdf
            return extract_pdf(name, data, ocr=opts.ocr)
    except zipfile.BadZipFile:
        raise ValueError(f"not a valid {ext} file (it may be corrupt, or a different format renamed to {ext})")
    except ValueError:
        raise
    except Exception as exc:
        if type(exc).__name__ in ("PackageNotFoundError", "FileDataError", "EmptyFileError"):
            raise ValueError(f"could not open as {ext}: the file may be corrupt") from exc
        raise
    raise ValueError(f"unsupported file type {ext or '(none)'}; Contexa reads .pptx, .docx and .pdf")


def compile_file(name: str, data: bytes, collection_dir: Path, taken: set[str], opts: Options | None = None) -> dict:
    """Compile one file. Never raises: failures come back as {"ok": False, "error": ...}."""
    opts = opts or Options()
    result = {"name": name, "ok": False, "error": None}
    try:
        if not data:
            raise ValueError("file is empty")
        if len(data) > opts.max_file_mb * 1024 * 1024:
            raise ValueError(f"file is larger than the {opts.max_file_mb} MB limit")
        if Path(name).suffix.lower() in LEGACY:
            name, data = _convert_legacy(name, data)

        doc = extract(name, data, opts)
        if opts.strip_boilerplate and doc.fmt in ("pptx", "pdf"):
            remove_boilerplate(doc)
        triage(doc)
        if not opts.figures:
            for f in doc.figures:
                if f.kept:
                    f.kept, f.drop_reason = False, "figures turned off"
        if opts.ocr:
            for f in doc.figures:
                if f.kept:
                    f.ocr_text, _ = ocr_image(f.data)
        for f in doc.figures:
            if f.kept and f.banner_candidate and not f.ocr_text:
                f.kept, f.drop_reason = False, "thin decorative strip with no readable text"

        slug = _unique_slug(name, taken)
        out = collection_dir / slug
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        write_figures(doc, out, opts.max_figure_side)
        (out / "CONTEXT.md").write_text(render_context(doc), encoding="utf-8")
        settings = {"ocr": opts.ocr and ocr_available(), "strip_boilerplate": opts.strip_boilerplate, "figures": opts.figures}
        (out / "audit.md").write_text(render_audit(doc, settings), encoding="utf-8")

        result.update({
            "ok": True, "slug": slug, "path": str(out), "doc": doc, "format": doc.fmt,
            "units": len(doc.units), "unit_kind": doc.units[0].kind if doc.units else "unit",
            "tokens": doc.stats.get("context_tokens", 0),
            "figures_kept": sum(1 for f in doc.figures if f.kept),
            "figures_dropped": sum(1 for f in doc.figures if not f.kept),
            "boilerplate_removed": len(doc.removed_boilerplate),
            "findings": [{"severity": s, "area": a, "message": m} for s, a, m in doc.findings],
        })
    except ValueError as exc:
        result["error"] = str(exc)
    except Exception as exc:  # unexpected: report it, keep the batch going
        result["error"] = f"unexpected error ({type(exc).__name__}: {exc})"
    return result


def write_collection(collection_dir: Path, name: str, results: list[dict]) -> dict:
    ok = [r for r in results if r.get("ok")]
    text = render_collection(name, [{"doc": r["doc"], "slug": r["slug"]} for r in ok])
    (collection_dir / "COLLECTION.md").write_text(text, encoding="utf-8")
    return {"files": len(ok), "failed": len(results) - len(ok), "tokens": sum(r["tokens"] for r in ok)}


def iter_inputs(paths: list[Path]):
    """Expand folders into supported files, skipping Office lock files."""
    allowed = SUPPORTED | set(LEGACY)
    for p in paths:
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and f.suffix.lower() in allowed and not f.name.startswith("~$"):
                    yield f
        else:
            yield p


def compile_batch(paths: list[Path], collection_dir: Path, name: str | None = None,
                  opts: Options | None = None, progress=None) -> tuple[list[dict], dict]:
    collection_dir.mkdir(parents=True, exist_ok=True)
    taken: set[str] = set()
    results = []
    files = list(iter_inputs(paths))
    for i, f in enumerate(files, start=1):
        if progress:
            progress(i, len(files), f.name)
        try:
            data = f.read_bytes()
        except OSError as exc:
            results.append({"name": f.name, "ok": False, "error": f"could not read file ({exc})"})
            continue
        results.append(compile_file(f.name, data, collection_dir, taken, opts))
    summary = write_collection(collection_dir, name or collection_dir.name, results)
    return results, summary


def options_dict(opts: Options) -> dict:
    return asdict(opts)
