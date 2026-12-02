"""Local web app server. Standard library only.

Binds to 127.0.0.1, so nothing is reachable from other machines. Uploaded
files are read in memory and never written to disk; only the compiled
output is saved, in the library folder (default ~/Contexa).
"""
from __future__ import annotations

import io
import json
import mimetypes
import shutil
import threading
import uuid
import webbrowser
import zipfile
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from .compile import Options, compile_file, slugify, write_collection
from .ocr import ocr_available
from .render import estimate_tokens
from .search import bundle, search

MAX_UPLOAD = 300 * 1024 * 1024


class State:
    def __init__(self, library: Path):
        self.library = library
        self.batches: dict[str, dict] = {}
        self.lock = threading.Lock()


def _collections(library: Path) -> list[dict]:
    out = []
    if not library.exists():
        return out
    for d in sorted(library.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        coll = d / "COLLECTION.md"
        if d.is_dir() and coll.exists():
            files = [c.parent.name for c in d.glob("*/CONTEXT.md")]
            out.append({"name": d.name, "files": len(files),
                        "tokens": estimate_tokens(coll.read_text(encoding="utf-8")),
                        "modified": datetime.fromtimestamp(coll.stat().st_mtime).strftime("%d %b %Y, %H:%M")})
    return out


def make_handler(state: State):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"Contexa/{__version__}"

        def log_message(self, fmt, *args):  # quiet console
            pass

        # -- helpers -------------------------------------------------------
        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, status: int = 200):
            self._send(status, json.dumps(obj).encode(), "application/json")

        def _error(self, msg: str, status: int = 400):
            self._json({"error": msg}, status)

        def _collection_dir(self, name: str) -> Path | None:
            d = (state.library / name).resolve()
            if d.parent != state.library.resolve() or not d.is_dir():
                return None
            return d

        # -- routes --------------------------------------------------------
        def do_GET(self):
            url = urlparse(self.path)
            qs = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path == "/":
                html = resources.files("contexa").joinpath("web/index.html").read_bytes()
                return self._send(200, html, "text/html; charset=utf-8")
            if url.path == "/api/status":
                return self._json({"version": __version__, "ocr": ocr_available(),
                                   "library": str(state.library), "collections": _collections(state.library)})
            if url.path == "/api/file":
                d = self._collection_dir(qs.get("collection", ""))
                if not d:
                    return self._error("collection not found", 404)
                f = (d / unquote(qs.get("path", ""))).resolve()
                if d not in f.parents or not f.is_file():
                    return self._error("file not found", 404)
                ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
                if f.suffix == ".md":
                    ctype = "text/markdown; charset=utf-8"
                extra = {"Content-Disposition": f'attachment; filename="{f.name}"'} if qs.get("download") else None
                return self._send(200, f.read_bytes(), ctype, extra)
            if url.path == "/api/zip":
                d = self._collection_dir(qs.get("collection", ""))
                if not d:
                    return self._error("collection not found", 404)
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                    for f in sorted(d.rglob("*")):
                        if f.is_file():
                            zf.write(f, f.relative_to(d.parent))
                return self._send(200, buf.getvalue(), "application/zip",
                                  {"Content-Disposition": f'attachment; filename="{d.name}.zip"'})
            if url.path == "/api/search":
                hits = search(state.library, qs.get("q", ""), top=int(qs.get("top", 8)),
                              collection=qs.get("collection") or None)
                if qs.get("bundle"):
                    text = bundle(qs.get("q", ""), hits, int(qs.get("max_tokens", 4000)))
                    return self._send(200, text.encode(), "text/markdown; charset=utf-8",
                                      {"Content-Disposition": 'attachment; filename="context-bundle.md"'})
                return self._json({"results": [{"location": h.location, "collection": h.collection,
                                                 "score": round(h.score, 2), "text": h.text,
                                                 "tokens": estimate_tokens(h.text)} for h in hits]})
            return self._error("not found", 404)

        def do_POST(self):
            url = urlparse(self.path)
            qs = {k: v[0] for k, v in parse_qs(url.query).items()}
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_UPLOAD:
                return self._error("upload too large", 413)
            body = self.rfile.read(length) if length else b""

            if url.path == "/api/batch":
                opts = json.loads(body or b"{}")
                name = slugify(opts.get("name") or f"collection-{datetime.now():%Y%m%d-%H%M}")
                d, n = state.library / name, 2
                while d.exists():
                    d, n = state.library / f"{name}-{n}", n + 1
                d.mkdir(parents=True)
                bid = uuid.uuid4().hex
                with state.lock:
                    state.batches[bid] = {"dir": d, "name": opts.get("name") or d.name, "taken": set(), "results": [],
                                          "opts": Options(ocr=bool(opts.get("ocr", True)),
                                                          strip_boilerplate=bool(opts.get("boilerplate", True)),
                                                          figures=bool(opts.get("figures", True)))}
                return self._json({"batch": bid, "collection": d.name})

            batch = state.batches.get(qs.get("batch", ""))
            if url.path in ("/api/compile", "/api/finalize") and not batch:
                return self._error("unknown batch; start a new compile", 404)

            if url.path == "/api/compile":
                name = unquote(qs.get("name", "file"))
                with state.lock:
                    taken = batch["taken"]
                result = compile_file(name, body, batch["dir"], taken, batch["opts"])
                with state.lock:
                    batch["results"].append(result)
                public = {k: v for k, v in result.items() if k not in ("doc", "path")}
                return self._json(public)

            if url.path == "/api/finalize":
                summary = write_collection(batch["dir"], batch["name"], batch["results"])
                for r in batch["results"]:
                    r.pop("doc", None)  # free memory; output is on disk
                if summary["files"] == 0:
                    shutil.rmtree(batch["dir"], ignore_errors=True)
                state.batches.pop(qs["batch"], None)
                return self._json({**summary, "collection": batch["dir"].name})

            if url.path == "/api/delete":
                d = self._collection_dir(qs.get("collection", ""))
                if not d:
                    return self._error("collection not found", 404)
                shutil.rmtree(d)
                return self._json({"deleted": d.name})
            return self._error("not found", 404)

    return Handler


def serve(library: Path, port: int = 8765, open_browser: bool = True) -> None:
    library.mkdir(parents=True, exist_ok=True)
    state = State(library)
    httpd = None
    for p in range(port, port + 20):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", p), make_handler(state))
            break
        except OSError:
            continue
    if httpd is None:
        raise SystemExit(f"No free port between {port} and {port + 19}")
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    print(f"Contexa {__version__} running at {url}")
    print(f"Library: {library}")
    print("Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        httpd.server_close()
