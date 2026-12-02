"""Shared helpers for reading Office Open XML (PPTX/DOCX) packages."""
from __future__ import annotations

import hashlib
import posixpath
import zipfile
from pathlib import PurePosixPath
from urllib.parse import unquote

from lxml import etree

XML_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, recover=True, huge_tree=False)

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "dgm": "http://schemas.openxmlformats.org/drawingml/2006/diagram",
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "pic": "http://schemas.openxmlformats.org/drawingml/2006/picture",
}


def q(prefix: str, tag: str) -> str:
    """Clark-notation tag name, e.g. q('w', 't') -> '{...main}t'."""
    return f"{{{NS[prefix]}}}{tag}"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_xml(zf: zipfile.ZipFile, name: str):
    """Parse an XML part; returns None if missing or unreadable (never raises)."""
    try:
        return etree.fromstring(zf.read(name), parser=XML_PARSER)
    except Exception:
        return None


def rels_map(zf: zipfile.ZipFile, rels_path: str) -> dict[str, dict[str, str]]:
    root = read_xml(zf, rels_path)
    if root is None:
        return {}
    out: dict[str, dict[str, str]] = {}
    for rel in root.xpath("./rel:Relationship", namespaces=NS):
        out[rel.get("Id", "")] = {
            "target": rel.get("Target", ""),
            "type": rel.get("Type", ""),
            "mode": rel.get("TargetMode", "Internal"),
        }
    return out


def rels_path_for(part: str) -> str:
    p = PurePosixPath(part)
    return str(p.parent / "_rels" / (p.name + ".rels"))


def resolve_target(source_part: str, target: str) -> str:
    """Resolve a relationship target relative to the part that references it.

    Targets are often relative and climb directories ('../charts/chart1.xml').
    The result must be normalised, or the zip lookup silently fails — this was
    the v0.3 bug that dropped speaker notes and chart data.
    """
    if target.startswith("/"):
        return posixpath.normpath(target.lstrip("/"))
    base = str(PurePosixPath(source_part).parent)
    return posixpath.normpath(posixpath.join(base, unquote(target)))
