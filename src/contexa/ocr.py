"""Local OCR via Tesseract, keeping words grouped by where they sit.

Plain ``image_to_string`` returns one stream of text, which turns a diagram
into a jumble. ``image_to_data`` reports which block and paragraph each word
belongs to, so text that sits inside the same box stays together and boxes
come out in reading order. OCR output is always treated as unverified.
"""
from __future__ import annotations

import io
import shutil
from functools import lru_cache


@lru_cache(maxsize=1)
def ocr_available() -> bool:
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return shutil.which("tesseract") is not None


def ocr_image(data: bytes, min_conf: int = 40) -> tuple[str, str]:
    """OCR image bytes. Returns (text, status). Text groups words into
    blocks separated by blank lines; low-confidence words are dropped."""
    if not ocr_available():
        return "", "ocr_unavailable"
    try:
        import pytesseract
        from PIL import Image

        img = Image.open(io.BytesIO(data))
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        # Small images OCR badly; upscale them.
        if max(img.size) < 1000:
            scale = 1000 / max(img.size)
            img = img.resize((int(img.width * scale), int(img.height * scale)))
        d = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
    except Exception as exc:  # corrupt image, tesseract crash, etc.
        return "", f"ocr_failed: {exc}"

    groups: dict[tuple[int, int, int], list[str]] = {}
    order: list[tuple[int, int, int]] = []
    for i, word in enumerate(d["text"]):
        word = (word or "").strip()
        try:
            conf = float(d["conf"][i])
        except (TypeError, ValueError):
            conf = -1
        if not word or conf < min_conf:
            continue
        key = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(word)

    blocks: list[str] = []
    current_block = None
    for key in order:
        line = " ".join(groups[key])
        if current_block is not None and key[0] == current_block:
            blocks[-1] += "\n" + line
        else:
            blocks.append(line)
            current_block = key[0]
    text = "\n\n".join(blocks).strip()
    return text, ("ok" if text else "no_text_detected")
