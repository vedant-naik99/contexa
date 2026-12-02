"""Search across every compiled file, using the CONTEXT.md files themselves.

Each "## " heading in a CONTEXT.md (a slide, page or section) is one
searchable passage, so a result always comes with its source location.
Ranking is BM25, a standard keyword-relevance formula: deterministic, local,
no embeddings or AI calls. Results can be exported as a context bundle
capped at a token budget, for when one task needs passages from many files.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .render import estimate_tokens

STOPWORDS = set("""a an and are as at be by for from has have in is it its of on or that the this to was were
will with what which who how why when where do does did can could should would not no yes i you we they""".split())
_WORD = re.compile(r"[a-z0-9]+(?:['-][a-z0-9]+)*")


def tokenize(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in STOPWORDS and len(w) > 1]


@dataclass
class Passage:
    file: str          # source file name, e.g. "Week3_Strategy.pptx"
    collection: str    # collection folder name
    heading: str       # "Slide 12: Value chain"
    text: str
    path: str          # path to the CONTEXT.md it came from
    score: float = 0.0

    @property
    def location(self) -> str:
        return f"{self.file} › {self.heading}"


def load_passages(library: Path) -> list[Passage]:
    passages: list[Passage] = []
    for ctx in sorted(library.rglob("CONTEXT.md")):
        lines = ctx.read_text(encoding="utf-8").splitlines()
        file_name = lines[0][2:].strip() if lines and lines[0].startswith("# ") else ctx.parent.name
        collection = ctx.parent.parent.name
        heading, buf = None, []
        def flush():
            body = "\n".join(buf).strip()
            if heading and body:
                passages.append(Passage(file_name, collection, heading, body, str(ctx)))
        for line in lines[1:]:
            if line.startswith("## "):
                flush()
                heading, buf = line[3:].strip(), []
            elif heading is not None:
                buf.append(line)
        flush()
    return passages


def search(library: Path, query: str, top: int = 8, collection: str | None = None) -> list[Passage]:
    passages = load_passages(library)
    if collection:
        passages = [p for p in passages if p.collection == collection]
    q = tokenize(query)
    if not passages or not q:
        return []
    docs = [Counter(tokenize(p.heading + " " + p.text)) for p in passages]
    n = len(docs)
    avg = sum(sum(d.values()) for d in docs) / n or 1
    df = Counter(t for d in docs for t in set(d))
    k1, b = 1.5, 0.75
    phrase = " ".join(query.lower().split())
    for p, d in zip(passages, docs):
        length = sum(d.values()) or 1
        s = 0.0
        for t in q:
            if t in d:
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                s += idf * d[t] * (k1 + 1) / (d[t] + k1 * (1 - b + b * length / avg))
        if s and len(q) > 1 and phrase in " ".join((p.heading + " " + p.text).lower().split()):
            s *= 1.5  # exact phrase match
        if s and any(t in p.heading.lower() for t in q):
            s *= 1.2  # match in the slide/section title
        p.score = s
    hits = sorted((p for p in passages if p.score > 0), key=lambda p: -p.score)
    return hits[:top]


def bundle(query: str, hits: list[Passage], max_tokens: int = 4000) -> str:
    """Export the top passages as one Markdown file, within a token budget.
    Every passage keeps its source location."""
    out = [f"# Context bundle: {query}", ""]
    body: list[str] = []
    used, files, included = 0, set(), 0
    for h in hits:
        block = [f"## {h.location}", "", h.text, ""]
        cost = estimate_tokens("\n".join(block))
        if included and used + cost > max_tokens:
            break
        body += block
        used += cost
        files.add(h.file)
        included += 1
    skipped = len(hits) - included
    note = f"_{included} passage{'s' if included != 1 else ''} from {len(files)} file{'s' if len(files) != 1 else ''}, ~{used:,} tokens"
    note += f"; {skipped} lower-ranked match{'es' if skipped != 1 else ''} left out to stay under {max_tokens:,} tokens._" if skipped else "._"
    return "\n".join(out + [note, "", "Selected by keyword relevance (BM25), locally. Headings give each passage's source.", ""] + body).rstrip() + "\n"
