"""Unit and API tests for AccentVoice."""
from __future__ import annotations

import asyncio
import io
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException, UploadFile
from PIL import Image

import app
import ocr


def _png_bytes(size=(200, 100), color=(255, 255, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="PNG")
    return buf.getvalue()


class TestOCRHelpers(unittest.TestCase):
    def test_validate_language_valid(self):
        self.assertEqual(ocr.validate_language("auto"), "auto")
        self.assertEqual(ocr.validate_language("en"), "en")
        self.assertEqual(ocr.validate_language("en+hi"), "en+hi")
        self.assertEqual(ocr.validate_language("hi+mr"), "hi+mr")

    def test_validate_language_rejects_unknown_or_incompatible(self):
        with self.assertRaises(ocr.OCRError):
            ocr.validate_language("xyz")
        with self.assertRaises(ocr.OCRError):
            ocr.validate_language("hi+ta")

    def test_detect_locale_scripts(self):
        self.assertEqual(ocr.detect_locale("Hello world from AccentVoice"), "en")
        self.assertEqual(ocr.detect_locale("नमस्ते दुनिया यह हिंदी पाठ है"), "hi")
        self.assertEqual(ocr.detect_locale("வணக்கம் தமிழ்"), "ta")
        self.assertEqual(ocr.detect_locale("বাংলা পাঠ"), "bn")
        self.assertEqual(ocr.detect_locale("తెలుగు వచనం"), "te")
        self.assertEqual(ocr.detect_locale("ಕನ್ನಡ ಪಠ್ಯ"), "kn")

    def test_clean_text_and_danda(self):
        raw = "  \u201cHello\u201d\u00a0world ,  ﬁle |   \n\n\n\nनमस्ते |  "
        cleaned = ocr.clean_text(raw)
        self.assertIn('"Hello" world, file |', cleaned)
        self.assertIn("नमस्ते।", cleaned)
        self.assertNotIn("\n\n\n", cleaned)

    def test_word_sorting_top_to_bottom_left_to_right(self):
        # Out-of-order bounding boxes across two visual lines
        raw = [
            ([[120, 10], [200, 10], [200, 35], [120, 35]], "world", 0.95),
            ([[10, 12], [90, 12], [90, 34], [10, 34]], "Hello", 0.98),
            ([[10, 60], [120, 60], [120, 85], [10, 85]], "second", 0.92),
            ([[130, 62], [200, 62], [200, 86], [130, 86]], "line", 0.91),
        ]
        words = ocr._easyocr_to_words(raw)
        self.assertEqual(ocr._build_text_from_words(words, keep_lines=True), "Hello world\nsecond line")
        self.assertEqual(ocr._build_text_from_words(words, keep_lines=False), "Hello world second line")

    def test_image_preprocessing_helpers(self):
        dark = Image.new("RGB", (100, 100), color=(10, 10, 10))
        inverted = ocr._maybe_invert(dark)
        self.assertGreater(inverted.getpixel((50, 50))[0], 200)

        rgba = Image.new("RGBA", (50, 50), color=(0, 0, 0, 0))
        flat = ocr._flatten(rgba)
        self.assertEqual(flat.mode, "RGB")
        self.assertEqual(flat.getpixel((10, 10)), (255, 255, 255))

    def test_extract_text_empty_and_mocked_image(self):
        with self.assertRaises(ocr.OCRError):
            ocr.extract_text(b"")

        fake_boxes = [
            ([[10, 10], [100, 10], [100, 40], [10, 40]], "Readable", 0.96),
            ([[110, 10], [180, 10], [180, 40], [110, 40]], "notice", 0.94),
            ([[190, 10], [250, 10], [250, 40], [190, 40]], "text", 0.95),
        ]
        with patch("ocr._run_easyocr", return_value=fake_boxes):
            res = ocr.extract_text(_png_bytes(), lang="auto")
        self.assertEqual(res.text, "Readable notice text")
        self.assertEqual(res.detected_locale, "en")
        self.assertEqual(res.words, 3)
        self.assertGreater(res.confidence, 90.0)


class TestFastAPIApp(unittest.TestCase):
    def test_health_voices_and_languages(self):
        health = asyncio.run(app.health())
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["ocr_engine"], "easyocr")
        self.assertTrue(health["ocr"])

        voices = asyncio.run(app.list_voices())
        self.assertEqual(len(voices["voices"]), 21)

        langs = asyncio.run(app.ocr_languages())
        codes = {item["code"] for item in langs["languages"]}
        self.assertIn("auto", codes)
        self.assertIn("en", codes)
        self.assertIn("en+hi", codes)

    def test_tts_validation_errors(self):
        with self.assertRaises(HTTPException) as ctx_empty:
            asyncio.run(app.generate_speech(app.SynthesisRequest(text="   ")))
        self.assertEqual(ctx_empty.exception.status_code, 422)

        with self.assertRaises(HTTPException) as ctx_voice:
            asyncio.run(app.generate_speech(app.SynthesisRequest(text="Hello", voice="invalid-voice")))
        self.assertEqual(ctx_voice.exception.status_code, 400)

    def test_tts_success_mocked(self):
        class FakeCommunicate:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

            async def save(self, out_path: str):
                Path(out_path).write_bytes(b"ID3fake-mp3-bytes")

        with patch("app.edge_tts.Communicate", FakeCommunicate):
            resp = asyncio.run(app.generate_speech(app.SynthesisRequest(text="Hello AccentVoice")))
        try:
            self.assertEqual(resp.media_type, "audio/mpeg")
            self.assertTrue(Path(resp.path).exists())
        finally:
            Path(resp.path).unlink(missing_ok=True)

    def test_ocr_endpoint_mocked(self):
        upload = UploadFile(filename="sample.png", file=io.BytesIO(_png_bytes()))
        fake_res = ocr.OCRResult(
            text="Sample text",
            confidence=94.2,
            words=2,
            pages=1,
            language="en",
            detected_locale="en",
            method="ocr",
            warnings=[],
        )
        with patch("ocr.extract_text", return_value=fake_res):
            out = asyncio.run(app.extract_text(file=upload, lang="auto", keep_lines=False))
        self.assertEqual(out["text"], "Sample text")
        self.assertEqual(out["detected_locale"], "en")


if __name__ == "__main__":
    unittest.main()
