"""Local OCR via Tesseract, keeping words grouped by where they sit.

Plain ``image_to_string`` returns one stream of text, which turns a diagram
into a jumble. ``image_to_data`` reports which block and paragraph each word
belongs to, so text that sits inside the same box stays together and boxes
come out in reading order. OCR output is always treated as unverified.
"""
from __future__ import annotations

import io
import re
import shutil
from functools import lru_cache


@lru_cache(maxsize=1)
def ocr_available() -> bool:
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return shutil.which("tesseract") is not None


def ocr_image(data: bytes, min_conf: int = 30) -> tuple[str, str]:
    """OCR image bytes. Returns (text, status). Text groups words into
    blocks separated by blank lines; low-confidence words are dropped."""
    if not ocr_available():
        return "", "ocr_unavailable"
    try:
        import pytesseract
        from PIL import Image

        from PIL import ImageOps
        img = Image.open(io.BytesIO(data))
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            bg = Image.new("RGBA", img.size, "white")
            img = Image.alpha_composite(bg, img)
        # Greyscale + auto-contrast: markedly better on light-on-dark text
        # (white text in coloured boxes is common on slides).
        img = ImageOps.autocontrast(img.convert("L"))
        # Small images OCR badly; upscale them.
        if max(img.size) < 1000:
            scale = 1000 / max(img.size)
            img = img.resize((int(img.width * scale), int(img.height * scale)))
        d = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
    except Exception as exc:  # corrupt image, tesseract crash, etc.
        return "", f"ocr_failed: {exc}"

    from .layout import xy_order

    # Words grouped into Tesseract's lines, in left-to-right order.
    lines: dict[tuple[int, int, int], list[dict]] = {}
    for i, word in enumerate(d["text"]):
        word = (word or "").strip()
        try:
            conf = float(d["conf"][i])
        except (TypeError, ValueError):
            conf = -1
        if not word or conf < min_conf:
            continue
        key = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        x, y, w, h = d["left"][i], d["top"][i], d["width"][i], d["height"][i]
        lines.setdefault(key, []).append({"text": word, "bbox": (x, y, x + w, y + h)})
    if not lines:
        return "", "no_text_detected"

    # Tesseract sometimes runs one "line" across two side-by-side boxes.
    # Split a line wherever the gap between words is far wider than a space.
    segments: list[dict] = []
    heights = sorted(w["bbox"][3] - w["bbox"][1] for ws in lines.values() for w in ws)
    line_h = heights[len(heights) // 2] or 10
    for words in lines.values():
        words.sort(key=lambda w: w["bbox"][0])
        cur = [words[0]]
        for w in words[1:]:
            if w["bbox"][0] - cur[-1]["bbox"][2] > 2.5 * line_h:
                segments.append(cur)
                cur = [w]
            else:
                cur.append(w)
        segments.append(cur)
    items = [{"text": " ".join(w["text"] for w in seg),
              "bbox": (min(w["bbox"][0] for w in seg), min(w["bbox"][1] for w in seg),
                       max(w["bbox"][2] for w in seg), max(w["bbox"][3] for w in seg))} for seg in segments]

    ordered = xy_order(items, min_col_gap=1.5 * line_h, min_row_gap=0.3 * line_h)

    # Re-join into paragraphs: a new paragraph starts after a vertical gap or
    # when reading jumps to a different column.
    paras: list[list[str]] = []
    prev = None
    for it in ordered:
        x0, y0, _, _ = it["bbox"]
        if prev is None or y0 - prev["bbox"][3] > 1.3 * line_h or y0 < prev["bbox"][1] or abs(x0 - prev["bbox"][0]) > 4 * line_h:
            paras.append([])
        paras[-1].append(it["text"])
        prev = it
    # Icons and photos produce symbol soup ("Plo @ 123/755"). Keep a line
    # only if it is mostly letters/digits and has at least one real word.
    def real(line: str) -> bool:
        chars = [c for c in line if not c.isspace()]
        alnum = sum(c.isalnum() or c in "%₹$€£.,-–'’" for c in chars)
        if not chars or alnum / len(chars) < 0.7:
            return False
        # A real word, or a figure such as "20%", "₹1,200", "2014-2023".
        return bool(re.search(r"[A-Za-z]{3,}", line) or re.fullmatch(r"[\d.,%₹$€£+\-–/: ]*\d[\d.,%₹$€£+\-–/: ]*", line.strip()))

    paras = [[ln for ln in p if real(ln)] for p in paras]
    text = "\n\n".join("\n".join(p) for p in paras if p).strip()
    if not re.search(r"[A-Za-z]{4,}", text):
        text = ""
    return text, ("ok" if text else "no_text_detected")
