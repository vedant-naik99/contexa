"""Command line interface.

    contexa serve                      open the local web app
    contexa compile FILES_OR_FOLDERS   compile into a collection
    contexa search "query"             search everything compiled so far
    contexa doctor                     check optional tools (OCR, LibreOffice)
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from . import __version__

DEFAULT_LIBRARY = Path.home() / "Contexa"


def _cmd_compile(args) -> int:
    from .compile import Options, compile_batch, slugify

    paths = [Path(p).expanduser() for p in args.paths]
    missing = [p for p in paths if not p.exists()]
    if missing:
        print(f"Not found: {', '.join(map(str, missing))}", file=sys.stderr)
        return 2
    name = args.name or (paths[0].name if len(paths) == 1 and paths[0].is_dir()
                         else f"collection-{datetime.now():%Y%m%d-%H%M}")
    out = Path(args.library).expanduser() / slugify(name)
    opts = Options(ocr=not args.no_ocr, strip_boilerplate=not args.keep_boilerplate, figures=not args.no_figures)
    results, summary = compile_batch(paths, out, name, opts,
                                     progress=lambda i, n, f: print(f"[{i}/{n}] {f}", file=sys.stderr))
    if not results:
        print("No .pptx, .docx or .pdf files found.", file=sys.stderr)
        return 1
    print()
    for r in results:
        if r["ok"]:
            flag = f"  ({len(r['findings'])} to review in audit.md)" if r["findings"] else ""
            print(f"  ok   {r['name']}: {r['units']} {r['unit_kind']}s, ~{r['tokens']:,} tokens, "
                  f"{r['figures_kept']} figure{'s' if r['figures_kept'] != 1 else ''}{flag}")
        else:
            print(f"  FAIL {r['name']}: {r['error']}")
    print(f"\n{summary['files']} compiled, {summary['failed']} failed, ~{summary['tokens']:,} tokens total")
    print(f"Upload this: {out / 'COLLECTION.md'}")
    return 0 if summary["files"] else 1


def _cmd_search(args) -> int:
    from .search import bundle, search

    lib = Path(args.library).expanduser()
    hits = search(lib, args.query, top=args.top, collection=args.collection)
    if not hits:
        print("No matches.")
        return 1
    if args.out:
        Path(args.out).write_text(bundle(args.query, hits, args.max_tokens), encoding="utf-8")
        print(f"Wrote {args.out}")
        return 0
    for h in hits:
        snippet = " ".join(h.text.split())[:160]
        print(f"{h.score:5.1f}  {h.location}\n       {snippet}\n")
    return 0


def _cmd_serve(args) -> int:
    from .server import serve
    serve(Path(args.library).expanduser(), port=args.port, open_browser=not args.no_browser)
    return 0


def _cmd_doctor(_args) -> int:
    import shutil
    from .compile import _soffice
    from .ocr import ocr_available
    checks = [
        ("Python 3.10+", sys.version_info >= (3, 10), sys.version.split()[0]),
        ("OCR (Tesseract + pytesseract)", ocr_available(),
         "found" if ocr_available() else "missing: brew install tesseract && pip install pytesseract"),
        ("LibreOffice (optional, converts .ppt/.doc)", bool(_soffice()),
         "found" if _soffice() else "missing: only needed for old .ppt/.doc files"),
    ]
    for label, ok, detail in checks:
        print(f"  {'ok ' if ok else '-- '} {label}: {detail}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="contexa", description="Compile PPTX, DOCX and PDF into lean, AI-ready Markdown. Runs locally.")
    p.add_argument("--version", action="version", version=f"contexa {__version__}")
    p.add_argument("--library", default=str(DEFAULT_LIBRARY), help=f"where compiled collections live (default: {DEFAULT_LIBRARY})")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("compile", help="compile files or folders into a collection")
    c.add_argument("paths", nargs="+")
    c.add_argument("--name", help="collection name (default: folder name or date)")
    c.add_argument("--no-ocr", action="store_true", help="skip OCR on images and scanned pages")
    c.add_argument("--keep-boilerplate", action="store_true", help="keep repeated footers/headers")
    c.add_argument("--no-figures", action="store_true", help="don't save any figures")
    c.set_defaults(func=_cmd_compile)

    s = sub.add_parser("search", help="search everything compiled so far")
    s.add_argument("query")
    s.add_argument("--top", type=int, default=8)
    s.add_argument("--collection", help="limit to one collection")
    s.add_argument("--out", help="write a Markdown context bundle to this file")
    s.add_argument("--max-tokens", type=int, default=4000, help="token budget for --out (default 4000)")
    s.set_defaults(func=_cmd_search)

    v = sub.add_parser("serve", help="open the local web app")
    v.add_argument("--port", type=int, default=8765)
    v.add_argument("--no-browser", action="store_true")
    v.set_defaults(func=_cmd_serve)

    d = sub.add_parser("doctor", help="check optional tools")
    d.set_defaults(func=_cmd_doctor)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
