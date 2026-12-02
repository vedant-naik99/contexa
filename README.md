# Contexa

**Turn decks, Word documents and PDFs into lean Markdown you can hand to an AI, on your own machine.**

Uploading a 40-slide deck or a scanned PDF to Claude or ChatGPT is expensive and lossy. Every slide repeats the same footer and logo, diagrams arrive as images that cost 1,000+ tokens each, and scanned pages may not be readable at all. Contexa compiles those files into one compact `COLLECTION.md` that keeps the content and drops the noise. It also tells you exactly what it left out.

- **Runs locally.** No AI calls, no network calls. Your originals are read in memory and never copied.
- **Lean by default.** Repeated footers, slide numbers, logos and layout metadata are stripped.
- **Diagrams rebuilt as text.** Frameworks drawn from PowerPoint shapes become Markdown tables, Mermaid flowcharts and nested lists, instead of images.
- **Honest about gaps.** Every file gets an `audit.md` listing what was extracted, what was left out on purpose, and what may be missing.

## What it does with each format

| | Extracted | Rebuilt or cleaned |
|---|---|---|
| **PowerPoint** (.pptx) | Titles, bullets with levels, tables, chart data, speaker notes, hyperlinks, text in nested groups, SmartArt | Shapes laid out in a grid → table (BCG, Ansoff, 2×2s). Boxes joined by arrows → Mermaid flowchart. SmartArt → nested list. Repeated footers and logos removed |
| **Word** (.docx) | Headings (split into sections), lists with levels, tables incl. nested tables, footnotes and endnotes, comments, hyperlinks, equations, images in place, headers/footers once | Tracked changes shown as accepted, and flagged in the audit |
| **PDF** | Text in reading order, including two-column layouts; tables; headings by font size; bullet lists; highlights and sticky notes; links | Scanned pages OCR'd. Running headers, footers and page numbers removed |
| **Old formats** (.ppt, .doc) | Converted automatically if LibreOffice is installed | |

### How diagrams are handled

Most course frameworks are drawn from shapes, not pasted as pictures. The file stores each box's text, its position, and which arrow connects which boxes, so the structure can be rebuilt exactly:

```mermaid
flowchart LR
  n1["Inbound logistics"] --> n2["Operations"] --> n3["Outbound logistics"] --> n4["Marketing and sales"]
```

That's about 60 tokens. The same diagram as an image costs roughly 1,000–1,500.

Diagrams that *are* pictures (a textbook screenshot, a scanned page) can't be reliably turned back into structure without an AI model. For those, Contexa:
- keeps any text OCR finds, grouped by position;
- drops logos, icons and repeated template art;
- saves the remaining figures, downscaled, in `figures/`, with a note in `CONTEXT.md` like `[Figure: figures/fig_01.png, slide 7, ~1,233 tokens if uploaded]`.

You then upload only the figures you actually need the AI to see.

## Results

Measured on the realistic test fixtures in `tests/fixtures.py` (a 7-slide deck, a Word report, a 3-page PDF), against the previous version of this tool:

| File | Previous Markdown output | Contexa `CONTEXT.md` | Smaller by |
|---|---|---|---|
| Deck (.pptx) | ~7,994 tokens | ~378 tokens | 95% |
| Report (.docx) | ~1,457 tokens | ~260 tokens | 82% |
| Reading (.pdf) | ~4,154 tokens | ~246 tokens | 94% |

**On a real course deck:** a 149-slide lecture deck exported from PowerPoint to PDF (7.7 MB, 260 images) compiles in about 75 seconds to **~24,000 tokens**. Anthropic's documentation says an uploaded PDF costs roughly 1,500–3,000 text tokens per page plus an image of every page, so that deck uploaded directly would come to well over 200,000 tokens. Contexa kept 69 of the 260 images as figures. It left out 191: logos, icons, repeated template art, mask fragments and decorative banners. It also read five image-only slides with OCR.

The smaller output also carries *more* usable content: the matrix structure, the flowchart, and the scanned page's text, which the earlier version missed. Your own files will differ. Each file's `audit.md` reports its own token estimate.

## Install (macOS)

You need Python 3.10 or newer. The Python that ships with macOS is too old, so install one with [Homebrew](https://brew.sh):

```bash
brew install python tesseract          # tesseract is optional, needed for OCR
python3 -m venv ~/.contexa
source ~/.contexa/bin/activate
pip install "contexa[ocr] @ git+https://github.com/vedant-naik99/contexa.git"
contexa doctor                         # checks OCR and LibreOffice
```

On Windows or Linux it's the same, with Tesseract from your package manager. LibreOffice is only needed for old `.ppt`/`.doc` files.

## Use it

### Web app

```bash
contexa serve
```

This opens a page in your browser at `http://127.0.0.1:8765`. Drop in files or a whole folder, name the collection, and click **Compile**. You get:
- a token count per file;
- the **Copy COLLECTION.md** button: paste the result into your AI chat;
- each file's `CONTEXT.md` and `audit.md` to preview;
- search across everything you've compiled, with a **Download bundle** of just the matching passages, capped at a token budget.

The server only listens on your own machine. Compiled output is saved in `~/Contexa` (change it with `--library`).

### Command line

```bash
contexa compile ~/Downloads/Strategy-Week-3 --name "Strategy Week 3"
contexa search "five forces buyer power"
contexa search "five forces" --out bundle.md --max-tokens 3000
```

## Output

```
~/Contexa/Strategy-Week-3/
├── COLLECTION.md             ← upload this: every file, one document
├── Industry_Analysis/
│   ├── CONTEXT.md            ← one file's lean context
│   ├── audit.md              ← for you: what was kept, dropped, or may be missing
│   └── figures/fig_01.png    ← only images worth uploading
└── FD_Report/ …
```

Headings carry the source location (`## Slide 12: Value chain`, `## Page 4`, `## Executive summary`), so an AI can cite where an answer came from.

## Limits

Contexa reduces information loss and tells you about likely gaps. It cannot guarantee zero loss for every document.
- **The audit is structural.** It checks that every part Contexa knows how to find was extracted, and cross-checks slide text against the raw file. It can't prove the content was understood correctly.
- **OCR can be wrong.** OCR text is always marked as unverified.
- **PDF layout is reconstructed by heuristics.** Grids, two-column pages, side-by-side boxes and ruled tables work well: a whitespace-based reader keeps each heading with its own text. Complex magazine layouts and borderless tables can still come out in the wrong order.
- **Picture diagrams keep their words but not their structure.** That needs the image itself (see above).
- **Embedded files are listed but not opened.** That covers Excel or PDF files embedded inside a deck or document.
- **Token counts are estimates**, at about 4 characters per token. Image costs use Claude's published formula. Other models count differently.

## Development

```bash
git clone https://github.com/vedant-naik99/contexa.git && cd contexa
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

The tests build messy, realistic documents from code: repeated footers and logos, shape-drawn matrices, connector flowcharts, nested groups, tracked changes, footnotes, two-column PDFs, ruled tables, highlights and scanned pages. They also cover failure handling for empty, corrupt, renamed and duplicate-name files. CI runs them on Linux with Python 3.10 and 3.13.

Code layout (`src/contexa/`):

| Module | Role |
|---|---|
| `model.py` | One document model shared by every format (Document → slides/pages/sections → blocks) |
| `extract_pptx.py`, `extract_docx.py`, `extract_pdf.py` | Format readers |
| `diagrams.py` | Grid → table, connectors → Mermaid, SmartArt → tree |
| `layout.py` | Reading order for PDF pages and OCR text (recursive XY-cut on whitespace) |
| `boilerplate.py`, `figures.py`, `ocr.py` | Cleaning, image triage, OCR |
| `render.py` | `CONTEXT.md`, `COLLECTION.md`, `audit.md` |
| `compile.py`, `search.py` | Batch compile with failure isolation; BM25 keyword search |
| `cli.py`, `server.py`, `web/index.html` | Interfaces |

## License

MIT
