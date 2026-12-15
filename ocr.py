"""Image / PDF -> text extraction for AccentVoice.

Uses EasyOCR (pure Python, no Tesseract binary needed).

Pipeline (per image or PDF page):
  1. Decode safely (EXIF rotation, alpha flattened onto white, size guards).
  2. Normalise: rescale so text is legible yet fast on CPU, invert light-on-dark.
  3. Deskew tilted pages (via OpenCV when available).
  4. Run EasyOCR and filter low-confidence noise tokens.
  5. Rebuild readable text: sort words top-to-bottom and left-to-right,
     join lines into paragraphs, de-hyphenate, and clean punctuation.

PDFs with a real text layer are read directly (instant and exact); scanned
PDF pages are rendered via PDFium and OCR'd.
"""
from __future__ import annotations

import io
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache

from PIL import Image, ImageOps, UnidentifiedImageError

try:
    import cv2          # type: ignore
    import numpy as np  # type: ignore
except Exception:
    cv2 = None
    np = None

logger = logging.getLogger("accentvoice.ocr")

MAX_PIXELS = 40_000_000          # refuse decompression bombs
MAX_PDF_PAGES = 15
TARGET_LONG_SIDE = 1400          # upscale tiny images for legibility
MAX_LONG_SIDE = 2000             # cap large photos for fast CPU EasyOCR
Image.MAX_IMAGE_PIXELS = MAX_PIXELS

# EasyOCR supported languages offered in AccentVoice
LANGUAGE_LABELS: dict[str, str] = {
    "en": "English",
    "hi": "Hindi",
    "bn": "Bengali",
    "ta": "Tamil",
    "te": "Telugu",
    "mr": "Marathi",
    "kn": "Kannada",
}

# Language code -> TTS locale prefix (includes scripts supported via PDF text layer)
LANGUAGE_LOCALE: dict[str, str] = {
    "en": "en",
    "hi": "hi",
    "bn": "bn",
    "ta": "ta",
    "te": "te",
    "mr": "mr",
    "gu": "gu",
    "kn": "kn",
    "ml": "ml",
}

# EasyOCR enforces script compatibility per recognition model.
# Devanagari languages ("hi", "mr") share a model and can be combined with "en";
# other Indic models only pair with "en".
_DEVANAGARI_LANGS = {"hi", "mr"}

# Unicode script ranges used to guess the spoken language of extracted text.
SCRIPT_RANGES = {
    "deva": (0x0900, 0x097F),
    "beng": (0x0980, 0x09FF),
    "gujr": (0x0A80, 0x0AFF),
    "taml": (0x0B80, 0x0BFF),
    "telu": (0x0C00, 0x0C7F),
    "knda": (0x0C80, 0x0CFF),
    "mlym": (0x0D00, 0x0D7F),
}
SCRIPT_TO_LOCALE = {
    "deva": "hi",
    "beng": "bn",
    "gujr": "gu",
    "taml": "ta",
    "telu": "te",
    "knda": "kn",
    "mlym": "ml",
}


class OCRError(Exception):
    """A problem the user can fix (bad file, unsupported language, no text found, ...)."""


@dataclass
class PageResult:
    text: str
    confidence: float
    words: int
    method: str
    lang: str = ""


@dataclass
class OCRResult:
    text: str
    confidence: float
    words: int
    pages: int
    language: str
    detected_locale: str
    method: str
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "text": self.text,
            "confidence": round(self.confidence, 1),
            "words": self.words,
            "characters": len(self.text),
            "pages": self.pages,
            "language": self.language,
            "detected_locale": self.detected_locale,
            "method": self.method,
            "warnings": self.warnings,
        }


# ---------------------------------------------------------------------------
# EasyOCR reader cache (loading models takes a few seconds; cache per lang)
# ---------------------------------------------------------------------------
@lru_cache(maxsize=8)
def _get_reader(lang_tuple: tuple[str, ...]):
    import easyocr  # lazy import so server startup stays instant
    return easyocr.Reader(list(lang_tuple), gpu=False, verbose=False)


# ---------------------------------------------------------------------------
# Language helpers
# ---------------------------------------------------------------------------
def ocr_available() -> bool:
    """Return True when EasyOCR is importable."""
    try:
        import easyocr  # noqa: F401
        return True
    except ImportError:
        return False


# Backwards-compatible alias
tesseract_available = ocr_available


@lru_cache(maxsize=1)
def installed_languages() -> tuple[str, ...]:
    if not ocr_available():
        return tuple()
    return tuple(LANGUAGE_LABELS.keys())


def available_language_options() -> list[dict]:
    langs = installed_languages()
    if not langs:
        return []
    options = [{"code": "auto", "label": "Detect automatically", "locale": ""}]
    options += [
        {"code": c, "label": LANGUAGE_LABELS[c], "locale": LANGUAGE_LOCALE[c]}
        for c in langs
    ]
    for c in langs:
        if c != "en":
            options.append({
                "code": f"en+{c}",
                "label": f"English + {LANGUAGE_LABELS[c]}",
                "locale": LANGUAGE_LOCALE[c],
            })
    return options


def validate_language(lang: str) -> str:
    lang = (lang or "auto").strip().lower()
    if lang == "auto":
        if not ocr_available():
            raise OCRError("Text recognition engine (EasyOCR) is not installed on the server.")
        return "auto"
    parts = list(dict.fromkeys(p for p in lang.split("+") if p))
    known = set(LANGUAGE_LABELS.keys())
    if not parts or any(p not in known for p in parts) or len(parts) > 3:
        raise OCRError("That reading language isn't available. Choose another language.")
    non_en = [p for p in parts if p != "en"]
    if len(non_en) > 1 and not all(p in _DEVANAGARI_LANGS for p in non_en):
        raise OCRError("Combine at most one Indian script with English (for example, en+ta or en+hi).")
    return "+".join(parts)


def detect_locale(text: str, fallback: str = "en") -> str:
    counts = {k: 0 for k in SCRIPT_RANGES}
    latin = 0
    for ch in text:
        o = ord(ch)
        if ch.isascii() and ch.isalpha():
            latin += 1
            continue
        for script, (lo, hi) in SCRIPT_RANGES.items():
            if lo <= o <= hi:
                counts[script] += 1
                break
    script, n = max(counts.items(), key=lambda kv: kv[1])
    if n and n >= latin * 0.5 and script in SCRIPT_TO_LOCALE:
        return SCRIPT_TO_LOCALE[script]
    return "en" if latin else fallback


# ---------------------------------------------------------------------------
# Image preparation
# ---------------------------------------------------------------------------
def _load_image(data: bytes) -> list[Image.Image]:
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Image.DecompressionBombError as exc:
        raise OCRError("This image is too large. Please use a smaller image.") from exc
    except (UnidentifiedImageError, OSError) as exc:
        raise OCRError("This file couldn't be opened as an image. Try a JPG, PNG, WEBP or PDF.") from exc

    frames = []
    n = getattr(img, "n_frames", 1)
    for i in range(min(n, MAX_PDF_PAGES)):
        if n > 1:
            img.seek(i)
        frame = ImageOps.exif_transpose(img.copy()) if i == 0 else img.copy()
        frames.append(frame)
        if img.format not in ("TIFF",):
            break
    return frames


def _flatten(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        img = Image.alpha_composite(bg, img)
    return img.convert("RGB")


def _rescale(img: Image.Image) -> Image.Image:
    w, h = img.size
    long_side = max(w, h)
    if long_side < TARGET_LONG_SIDE:
        factor = min(3.0, TARGET_LONG_SIDE / long_side)
        if factor > 1.15:
            img = img.resize((int(w * factor), int(h * factor)), Image.LANCZOS)
    elif long_side > MAX_LONG_SIDE:
        factor = MAX_LONG_SIDE / long_side
        img = img.resize((int(w * factor), int(h * factor)), Image.LANCZOS)
    return img


def _maybe_invert(img: Image.Image) -> Image.Image:
    gray = img.convert("L")
    hist = gray.histogram()
    total = sum(hist)
    mean = sum(i * c for i, c in enumerate(hist)) / max(total, 1)
    if mean < 105:
        return ImageOps.invert(img.convert("RGB"))
    return img


def _deskew(img: Image.Image) -> Image.Image:
    if cv2 is None:
        return img
    try:
        arr = np.array(img.convert("L"))
        scale = 900 / max(arr.shape)
        small = cv2.resize(arr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else arr
        bw = cv2.adaptiveThreshold(small, 1, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 15)
        bw = bw.astype(np.float32)
        h, w = bw.shape
        centre = (w / 2, h / 2)

        def sharpness(angle: float) -> float:
            m = cv2.getRotationMatrix2D(centre, angle, 1.0)
            rot = cv2.warpAffine(bw, m, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)
            rows = rot.sum(axis=1)
            return float(np.sum(np.diff(rows) ** 2))

        coarse = max(np.arange(-15, 15.5, 1.0), key=sharpness)
        fine = max(np.arange(coarse - 1, coarse + 1.01, 0.2), key=sharpness)
        angle = float(fine)
        if abs(angle) < 0.4:
            return img
        return img.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=(255, 255, 255))
    except Exception:
        logger.debug("deskew failed", exc_info=True)
        return img


# ---------------------------------------------------------------------------
# EasyOCR recognition + text reconstruction
# ---------------------------------------------------------------------------
NOISE_TOKEN = re.compile(r"^[\W_]{1,3}$", re.UNICODE)


def _lang_tuple(lang: str) -> tuple[str, ...]:
    """'en+hi' -> ('en', 'hi'); 'auto' -> ('en',)."""
    if lang == "auto":
        return ("en",)
    return tuple(dict.fromkeys(lang.split("+")))


def _run_easyocr(img: Image.Image, lang: str) -> list[tuple]:
    """Return EasyOCR results: [(bbox, text, conf), ...]."""
    reader = _get_reader(_lang_tuple(lang))
    arr = np.array(img) if np is not None else img
    return reader.readtext(arr, detail=1, paragraph=False)


def _easyocr_to_words(results: list[tuple]) -> list[dict]:
    """Convert EasyOCR results into word dictionaries with coordinates."""
    words = []
    for i, (bbox, text, conf) in enumerate(results):
        token = (text or "").strip()
        if not token:
            continue
        conf_pct = float(conf) * 100.0
        if NOISE_TOKEN.match(token) and conf_pct < 60 and token not in {"&", "-", "–", "?", "!", "%", "₹", "$"}:
            continue
        if conf_pct < 10 and len(token) <= 2:
            continue
        try:
            xs = [float(pt[0]) for pt in bbox]
            ys = [float(pt[1]) for pt in bbox]
            line_y = sum(ys) / len(ys)
            x_left = min(xs)
            height = max(12.0, max(ys) - min(ys))
        except Exception:
            line_y, x_left, height = float(i * 20), 0.0, 20.0
        words.append({
            "text": token,
            "conf": conf_pct,
            "line_y": line_y,
            "x": x_left,
            "height": height,
            "idx": i,
        })
    return words


def _build_text_from_words(words: list[dict], keep_lines: bool) -> str:
    if not words:
        return ""
    heights = sorted(w["height"] for w in words)
    median_h = heights[len(heights) // 2]
    line_tol = max(12.0, median_h * 0.55)

    # Sort top-to-bottom first, cluster into visual lines, then sort left-to-right within each line.
    by_y = sorted(words, key=lambda w: (w["line_y"], w["x"], w["idx"]))
    lines: list[list[dict]] = []
    cur_y: float | None = None
    cur_line: list[dict] = []
    for w in by_y:
        if cur_y is None or abs(w["line_y"] - cur_y) > line_tol:
            if cur_line:
                lines.append(sorted(cur_line, key=lambda item: (item["x"], item["idx"])))
            cur_line = [w]
            cur_y = w["line_y"]
        else:
            cur_line.append(w)
            cur_y = (cur_y * (len(cur_line) - 1) + w["line_y"]) / len(cur_line)
    if cur_line:
        lines.append(sorted(cur_line, key=lambda item: (item["x"], item["idx"])))

    joined_lines = [" ".join(item["text"] for item in ln) for ln in lines]
    if keep_lines:
        return "\n".join(joined_lines)
    text = " ".join(joined_lines)
    text = re.sub(r"(\w)[-‐] (\w)", r"\1\2", text)
    return text


def clean_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = (text.replace("\u2018", "'").replace("\u2019", "'")
                .replace("\u201c", '"').replace("\u201d", '"')
                .replace("\ufb01", "fi").replace("\ufb02", "fl")
                .replace("\u00a0", " "))
    text = re.sub(r"(?<=[ऀ-ൿ])\s*\|(?!\|)", "।", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r" +([,.;:!?%)।॥])", r"\1", text)
    text = re.sub(r"(?m)^(?:[|¦]+\s*)+", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _ocr_image(img: Image.Image, lang: str, keep_lines: bool) -> PageResult:
    w, h = img.size
    if w < 10 or h < 10:
        raise OCRError("This image is too small to read.")
    img = _flatten(img)
    img = _rescale(img)
    img = _maybe_invert(img)
    img = _deskew(img)

    if lang == "auto":
        en_results = _run_easyocr(img, "en")
        en_words = _easyocr_to_words(en_results)
        en_conf = sum(w["conf"] for w in en_words) / len(en_words) if en_words else 0.0
        if len(en_words) >= 3 and en_conf >= 55.0:
            words, used_lang = en_words, "en"
        else:
            hi_results = _run_easyocr(img, "en+hi")
            hi_words = _easyocr_to_words(hi_results)
            hi_conf = sum(w["conf"] for w in hi_words) / len(hi_words) if hi_words else 0.0
            if hi_words and (len(hi_words) * hi_conf > len(en_words) * en_conf):
                words, used_lang = hi_words, "en+hi"
            else:
                words, used_lang = en_words, "en"
    else:
        results = _run_easyocr(img, lang)
        words = _easyocr_to_words(results)
        used_lang = lang

    text = clean_text(_build_text_from_words(words, keep_lines))
    confs = [w["conf"] for w in words]
    mean_conf = sum(confs) / len(confs) if confs else 0.0
    return PageResult(
        text=text,
        confidence=mean_conf,
        words=len(words),
        method="ocr:easyocr",
        lang=used_lang,
    )


def _pdf_pages(data: bytes, lang: str, keep_lines: bool) -> tuple[list[PageResult], list[str]]:
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise OCRError("PDF support isn't installed on the server.") from exc
    try:
        pdf = pdfium.PdfDocument(data)
    except Exception as exc:
        raise OCRError("This PDF couldn't be opened. It may be damaged or password-protected.") from exc

    warnings: list[str] = []
    total = len(pdf)
    if total > MAX_PDF_PAGES:
        warnings.append(f"Only the first {MAX_PDF_PAGES} of {total} pages were read.")
    results: list[PageResult] = []
    for i in range(min(total, MAX_PDF_PAGES)):
        page = pdf[i]
        textpage = page.get_textpage()
        embedded = textpage.get_text_range() or ""
        textpage.close()
        embedded = embedded.replace("\r\n", "\n").replace("\r", "\n")
        embedded = re.sub("[\ufffe\x02]\n?", "", embedded)
        embedded = "".join(ch for ch in embedded if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
        if len(re.sub(r"\s", "", embedded)) >= 25:
            if not keep_lines:
                embedded = re.sub(r"(\w)-\n(\w)", r"\1\2", embedded)
                embedded = re.sub(r"(?<!\n)\n(?!\n)", " ", embedded)
            results.append(PageResult(clean_text(embedded), 99.0, len(embedded.split()), "pdf-text", ""))
        else:
            bitmap = page.render(scale=200 / 72)
            results.append(_ocr_image(bitmap.to_pil(), lang, keep_lines))
        page.close()
    pdf.close()
    return results, warnings


def extract_text(data: bytes, lang: str = "en", keep_lines: bool = False) -> OCRResult:
    if not data:
        raise OCRError("The file is empty.")
    lang = validate_language(lang)

    if data[:5] == b"%PDF-":
        pages, warnings = _pdf_pages(data, lang, keep_lines)
    else:
        frames = _load_image(data)
        if frames[0].width * frames[0].height > MAX_PIXELS:
            raise OCRError("This image is too large. Please use a smaller image.")
        pages = [_ocr_image(f, lang, keep_lines) for f in frames]
        warnings = []

    pages_with_text = [p for p in pages if p.text]
    if not pages_with_text:
        raise OCRError("No readable text was found. Try a sharper, well-lit photo with the text filling the frame.")

    sep = "\n\n"
    text = sep.join(p.text for p in pages_with_text)
    words = sum(p.words for p in pages_with_text)
    conf = (
        sum(p.confidence * max(p.words, 1) for p in pages_with_text)
        / max(sum(max(p.words, 1) for p in pages_with_text), 1)
    )
    methods = sorted({p.method.split(":")[0] for p in pages_with_text})

    if conf < 60:
        warnings.append("Some words may be wrong because the image is blurry, small or low-contrast. Please check the text before listening.")
    elif conf < 75:
        warnings.append("A few words may need checking.")

    if lang == "auto":
        used = [p.lang for p in pages_with_text if p.lang]
        lang = max(set(used), key=used.count) if used else "auto"
    fallback_locale = LANGUAGE_LOCALE.get(lang.split("+")[-1], "en")
    return OCRResult(
        text=text,
        confidence=conf,
        words=words,
        pages=len(pages),
        language=lang,
        detected_locale=detect_locale(text, fallback_locale),
        method="+".join(methods),
        warnings=warnings,
    )
