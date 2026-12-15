from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
from pathlib import Path

import edge_tts
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

import ocr

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("accentvoice")
BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
MAX_TEXT_LENGTH = int(os.getenv("MAX_TEXT_LENGTH", "12000"))
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "15"))
OCR_CONCURRENCY = int(os.getenv("OCR_CONCURRENCY", "2"))
TTS_TIMEOUT = int(os.getenv("TTS_TIMEOUT_SECONDS", "120"))

def _v(id, name, lang, language, gender, style, description, accent=None, recommended=False):
    return {"id": id, "name": name, "lang": lang, "locale": id[:5], "language": language,
            "gender": gender, "accent": accent or language, "style": style,
            "description": description, "recommended": recommended}

VOICES = [
    # English
    _v("en-IN-PrabhatNeural", "Prabhat", "en", "Indian English", "Male", "Natural · Friendly · Steady",
       "An Indian English voice suited to tutorials, study notes, and daily listening.", "Indian", True),
    _v("en-IN-NeerjaNeural", "Neerja", "en", "Indian English", "Female", "Bright · Natural · Expressive",
       "A natural Indian English voice for accessible, conversational speech.", "Indian", True),
    _v("en-IN-NeerjaExpressiveNeural", "Neerja Expressive", "en", "Indian English", "Female", "Expressive · Lively",
       "A more expressive option when available from the voice service.", "Indian"),
    _v("en-GB-SoniaNeural", "Sonia", "en", "British English", "Female", "Warm · Clear · Polished",
       "A composed, clear voice for narration, learning, and everyday listening.", "British", True),
    _v("en-GB-RyanNeural", "Ryan", "en", "British English", "Male", "Confident · Smooth",
       "A confident British voice for presentations and long-form content.", "British"),
    # Indian languages — so text read from images in these scripts can be spoken.
    _v("hi-IN-SwaraNeural", "Swara", "hi", "Hindi", "Female", "Clear · Warm", "Natural Hindi voice.", recommended=True),
    _v("hi-IN-MadhurNeural", "Madhur", "hi", "Hindi", "Male", "Calm · Steady", "Natural Hindi voice."),
    _v("bn-IN-TanishaaNeural", "Tanishaa", "bn", "Bengali", "Female", "Clear · Warm", "Bengali (India) voice.", recommended=True),
    _v("bn-IN-BashkarNeural", "Bashkar", "bn", "Bengali", "Male", "Calm · Steady", "Bengali (India) voice."),
    _v("ta-IN-PallaviNeural", "Pallavi", "ta", "Tamil", "Female", "Clear · Warm", "Tamil voice.", recommended=True),
    _v("ta-IN-ValluvarNeural", "Valluvar", "ta", "Tamil", "Male", "Calm · Steady", "Tamil voice."),
    _v("te-IN-ShrutiNeural", "Shruti", "te", "Telugu", "Female", "Clear · Warm", "Telugu voice.", recommended=True),
    _v("te-IN-MohanNeural", "Mohan", "te", "Telugu", "Male", "Calm · Steady", "Telugu voice."),
    _v("mr-IN-AarohiNeural", "Aarohi", "mr", "Marathi", "Female", "Clear · Warm", "Marathi voice.", recommended=True),
    _v("mr-IN-ManoharNeural", "Manohar", "mr", "Marathi", "Male", "Calm · Steady", "Marathi voice."),
    _v("gu-IN-DhwaniNeural", "Dhwani", "gu", "Gujarati", "Female", "Clear · Warm", "Gujarati voice.", recommended=True),
    _v("gu-IN-NiranjanNeural", "Niranjan", "gu", "Gujarati", "Male", "Calm · Steady", "Gujarati voice."),
    _v("kn-IN-SapnaNeural", "Sapna", "kn", "Kannada", "Female", "Clear · Warm", "Kannada voice.", recommended=True),
    _v("kn-IN-GaganNeural", "Gagan", "kn", "Kannada", "Male", "Calm · Steady", "Kannada voice."),
    _v("ml-IN-SobhanaNeural", "Sobhana", "ml", "Malayalam", "Female", "Clear · Warm", "Malayalam voice.", recommended=True),
    _v("ml-IN-MidhunNeural", "Midhun", "ml", "Malayalam", "Male", "Calm · Steady", "Malayalam voice."),
]
VOICE_IDS = {v["id"] for v in VOICES}


class SynthesisRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TEXT_LENGTH)
    voice: str = "en-IN-PrabhatNeural"
    rate: int = Field(default=0, ge=-50, le=50)
    pitch: int = Field(default=0, ge=-20, le=20)
    volume: int = Field(default=0, ge=-50, le=50)


app = FastAPI(title="AccentVoice API",
              description="Read text from images and PDFs and turn it into speech. OCR by EasyOCR + PDFium, voices by edge-tts.",
              version="2.1.0")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
_ocr_slots = asyncio.Semaphore(OCR_CONCURRENCY)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def home():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse(STATIC_DIR / "favicon.svg", media_type="image/svg+xml")


@app.get("/api/health")
async def health():
    return {"status": "ok", "service": "AccentVoice", "max_text_length": MAX_TEXT_LENGTH,
            "max_upload_mb": MAX_UPLOAD_MB, "ocr": ocr.ocr_available(),
            "ocr_engine": "easyocr",
            "ocr_languages": list(ocr.installed_languages())}


@app.get("/api/voices")
async def list_voices():
    return {"voices": VOICES}


@app.get("/api/ocr/languages")
async def ocr_languages():
    return {"languages": ocr.available_language_options(), "max_upload_mb": MAX_UPLOAD_MB}


@app.post("/api/ocr")
async def extract_text(
    file: UploadFile = File(..., description="Image (JPG, PNG, WEBP, BMP, TIFF, GIF) or PDF"),
    lang: str = Form("auto", description="auto (detect), or language code e.g. en, hi, en+hi"),
    keep_lines: bool = Form(False, description="Keep original line breaks instead of joining into paragraphs"),
):
    limit = MAX_UPLOAD_MB * 1024 * 1024
    data = bytearray()
    while chunk := await file.read(1024 * 1024):
        data.extend(chunk)
        if len(data) > limit:
            raise HTTPException(413, f"File is too large. The limit is {MAX_UPLOAD_MB} MB.")
    try:
        async with _ocr_slots:
            result = await run_in_threadpool(ocr.extract_text, bytes(data), lang, keep_lines)
    except ocr.OCRError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logger.exception("OCR failed")
        raise HTTPException(500, "Reading the image failed. Please try another image.") from exc
    payload = result.as_dict()
    if len(payload["text"]) > MAX_TEXT_LENGTH:
        payload["text"] = payload["text"][:MAX_TEXT_LENGTH]
        payload["warnings"].append(f"The text was shortened to {MAX_TEXT_LENGTH:,} characters.")
    return payload


@app.post("/api/tts")
async def generate_speech(payload: SynthesisRequest):
    text = payload.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="Please enter some text.")
    if payload.voice not in VOICE_IDS:
        raise HTTPException(status_code=400, detail="Choose a supported voice.")
    fd, output_name = tempfile.mkstemp(prefix="accentvoice_", suffix=".mp3")
    os.close(fd)
    output_path = Path(output_name)
    try:
        tts = edge_tts.Communicate(
            text=text, voice=payload.voice,
            rate=f"{payload.rate:+d}%", pitch=f"{payload.pitch:+d}Hz", volume=f"{payload.volume:+d}%",
        )
        await asyncio.wait_for(tts.save(str(output_path)), timeout=TTS_TIMEOUT)
        if not output_path.exists() or output_path.stat().st_size == 0:
            raise RuntimeError("The voice service returned an empty audio file.")
        safe_voice = re.sub(r"[^A-Za-z0-9_-]", "", payload.voice)
        return FileResponse(
            output_path, media_type="audio/mpeg", filename=f"accentvoice-{safe_voice}.mp3",
            headers={"Cache-Control": "no-store"},
            background=BackgroundTask(output_path.unlink, missing_ok=True),
        )
    except Exception as exc:
        output_path.unlink(missing_ok=True)
        if isinstance(exc, HTTPException):
            raise
        logger.exception("Speech synthesis failed")
        if isinstance(exc, asyncio.TimeoutError):
            detail = "The voice service took too long. Try shorter text."
        else:
            detail = "Online voice failed. Check your internet connection or try another voice."
        raise HTTPException(status_code=502, detail=detail) from exc


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
