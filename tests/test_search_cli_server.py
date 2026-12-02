import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer

from contexa.cli import main
from contexa.search import bundle, search
from contexa.server import State, make_handler


def test_search_finds_passage_with_location(compiled):
    hits = search(compiled["dir"].parent, "value chain logistics")
    assert hits and hits[0].location == "Industry_Analysis.pptx › Slide 4: Value chain primary activities"


def test_search_across_formats(compiled):
    files = {h.file for h in search(compiled["dir"].parent, "rivalry", top=10)}
    assert {"Industry_Analysis.pptx", "Five_Forces_Reading.pdf"} <= files


def test_bundle_respects_token_budget(compiled):
    hits = search(compiled["dir"].parent, "force rivalry buyer power", top=10)
    small = bundle("forces", hits, max_tokens=60)
    assert small.startswith("# Context bundle: forces")
    assert "left out to stay under 60 tokens" in small
    assert len(small) < len(bundle("forces", hits, max_tokens=10_000))


def test_cli_compile_and_search(tmp_path, sources, capsys):
    src = tmp_path / "files"
    src.mkdir()
    for n, d in sources.items():
        (src / n).write_bytes(d)
    lib = tmp_path / "lib"
    assert main(["--library", str(lib), "compile", str(src), "--name", "Strategy"]) == 0
    assert (lib / "Strategy" / "COLLECTION.md").exists()
    assert main(["--library", str(lib), "search", "BCG matrix"]) == 0
    assert "Slide 3: BCG growth-share matrix" in capsys.readouterr().out
    out = tmp_path / "bundle.md"
    assert main(["--library", str(lib), "search", "BCG", "--out", str(out)]) == 0
    assert out.read_text().startswith("# Context bundle: BCG")


def _server(lib):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(State(lib)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


def _req(url, data=None):
    with urllib.request.urlopen(urllib.request.Request(url, data=data, method="POST" if data is not None else "GET")) as r:
        return r.status, r.read()


def test_web_app_end_to_end(tmp_path, sources):
    lib = tmp_path / "lib"
    lib.mkdir()
    httpd, base = _server(lib)
    try:
        status, page = _req(base + "/")
        assert status == 200 and b"contexa" in page
        b = json.loads(_req(base + "/api/batch", json.dumps({"name": "Week 1"}).encode())[1])
        for name, data in sources.items():
            r = json.loads(_req(f"{base}/api/compile?batch={b['batch']}&name={name}", data)[1])
            assert r["ok"], r
        bad = json.loads(_req(f"{base}/api/compile?batch={b['batch']}&name=broken.pptx", b"nope")[1])
        assert not bad["ok"]
        fin = json.loads(_req(f"{base}/api/finalize?batch={b['batch']}", b"")[1])
        assert fin["files"] == 3 and fin["failed"] == 1
        coll = fin["collection"]
        status, md = _req(f"{base}/api/file?collection={coll}&path=COLLECTION.md")
        assert md.startswith(b"# Collection: Week 1")
        hits = json.loads(_req(f"{base}/api/search?q=five+forces")[1])["results"]
        assert hits
        status, z = _req(f"{base}/api/zip?collection={coll}")
        assert z[:2] == b"PK"
        status_info = json.loads(_req(base + "/api/status")[1])
        assert status_info["collections"][0]["files"] == 3
        try:  # path traversal must be refused
            _req(f"{base}/api/file?collection={coll}&path=../../etc/passwd")
            raise AssertionError("traversal allowed")
        except urllib.error.HTTPError as e:
            assert e.code == 404
        _req(f"{base}/api/delete?collection={coll}", b"")
        assert not (lib / coll).exists()
    finally:
        httpd.shutdown()
