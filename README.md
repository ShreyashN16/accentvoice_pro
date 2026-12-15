<div align="center">

# 〰 AccentVoice

**Snap it. Hear it.**  
An accessibility-first **Image / PDF → Text → Speech** studio built for people with low vision, dyslexia, reading difficulties, older users, and anyone who prefers listening over reading.

[![CI](https://github.com/ShreyashN16/accentvoice_pro/actions/workflows/ci.yml/badge.svg)](https://github.com/ShreyashN16/accentvoice_pro/actions/workflows/ci.yml)
[![Python 3.12](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![EasyOCR](https://img.shields.io/badge/OCR-EasyOCR%20+%20PDFium-FF6F00)](https://github.com/JaidedAI/EasyOCR)
[![Edge TTS](https://img.shields.io/badge/TTS-Edge--TTS%20Neural-6C5CE7)](https://github.com/rany2/edge-tts)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

[Architecture](#-system-architecture) • [Pipeline Flowcharts](#-ocr--speech-pipeline) • [Voices & Languages](#-supported-voices--languages) • [Accessibility](#-accessibility--shortcuts) • [Quickstart](#-quickstart) • [API](#-rest-api-reference)

</div>

---

## ✨ Why AccentVoice?

Reading printed medicine labels, bank notices, letters, receipts, or textbooks is a daily barrier for millions of users. **AccentVoice** turns any camera photo, pasted screenshot, or PDF into clean, natural speech in seconds — with **zero external OCR binaries** to install and automatic voice matching across English and Indian languages.

### Key Highlights
- **📷 Multi-Input Capture:** Take a photo with a mobile camera, drag & drop a file, paste with `Ctrl + V`, or upload multi-page PDFs (up to 15 pages / 15 MB).
- **🧠 Zero-Binary Pure-Python OCR (`EasyOCR` + `PyPDFium2`):** Digital PDFs extract instantaneously from their text layer; scanned PDFs and photos are processed automatically via EasyOCR — no Tesseract binary setup required.
- **🛠 Smart Image Restoration:** Automatically handles EXIF orientation, flattens transparency, downscales/upscales for optimal speed & legibility, inverts dark-mode screenshots, and deskews tilted pages (±15°) via OpenCV.
- **🗣 Automatic Script → Voice Matching:** Inspects Unicode script ranges of extracted text and switches the speech engine to the matching English or Indian-language voice automatically.
- **🔊 21 Neural Voices + Offline Fallback:** Online natural neural voices via `edge-tts` with speed (`-50%` to `+50%`), pitch, volume, MP3 download, and automatic fallback to the browser's built-in **Web Speech API** (`speechSynthesis`) when offline.
- **♿ Accessibility First:** Normal / Large / Extra-Large text scaling, high-contrast theme, dyslexia-friendly spacing (`Atkinson Hyperlegible`), reduced-motion support, ARIA live announcements, radio-group keyboard navigation, and global keyboard shortcuts.
- **🔒 Privacy-Friendly:** Uploaded images and PDFs are processed strictly in memory and never stored on disk; generated temporary audio files are deleted immediately after streaming.

---

## 🏗 System Architecture

```mermaid
flowchart TB
    subgraph Client["🌐 Accessible Web Studio (static/index.html + app.js)"]
        UI["Camera / File Drop / Ctrl+V / Text Editor"]
        A11Y["Display & Reading Preferences<br/>(Font Size, High Contrast, Dyslexia Mode, ARIA)"]
        Player["HTML5 Audio Player + Speed Chips (0.75x–1.5x)<br/>+ MP3 Download"]
        WebSpeech["Offline Device Voice<br/>(Browser Web Speech API Fallback)"]
    end

    subgraph API["⚡ FastAPI Backend (app.py)"]
        Router["REST Endpoints<br/>/api/health · /api/voices · /api/ocr/languages · /api/ocr · /api/tts"]
        Limiter["Semaphore Concurrency Guard<br/>(OCR_CONCURRENCY=2) & Upload Limit"]
    end

    subgraph OCR["🔍 Extraction Engine (ocr.py)"]
        PDF["PyPDFium2<br/>Embedded Text Layer or Bitmap Render"]
        Pre["Image Normalizer<br/>EXIF · Flatten · Rescale · Dark-Invert · OpenCV Deskew"]
        Easy["EasyOCR Neural Reader<br/>(Cached per Language Tuple)"]
        Script["Unicode Script Detector<br/>& Text Cleaner"]
    end

    subgraph TTS["🎙 Speech Synthesis"]
        Edge["Microsoft Edge TTS<br/>(21 Neural Voices -> Temp MP3)"]
    end

    UI -->|Multipart Image/PDF| Router
    Router --> Limiter --> PDF
    PDF -->|Image / Scanned Page| Pre --> Easy --> Script
    PDF -->|Digital Text Layer >= 25 chars| Script
    Script -->|JSON: text, confidence, detected_locale| UI
    UI -->|JSON: text, voice, rate, pitch, volume| Router
    Router --> Edge -->|audio/mpeg stream + auto-cleanup| Player
    UI -.->|Offline or Error Fallback| WebSpeech
    A11Y --- UI
```

---

## 🔄 OCR & Speech Pipeline

```mermaid
flowchart TD
    Start(["📥 Input: Photo / Screenshot / PDF"]) --> CheckType{"Is file a PDF?"}

    CheckType -- "Yes (%PDF-)" --> OpenPDF["Open with PyPDFium2<br/>(max 15 pages)"]
    OpenPDF --> HasText{"Embedded text >= 25 chars?"}
    HasText -- "Yes (Digital PDF)" --> CleanPDF["Clean soft hyphens & control chars<br/>(Confidence = 99%)"]
    HasText -- "No (Scanned PDF)" --> RenderPage["Render page bitmap (200 DPI)"] --> Prep

    CheckType -- "No (JPG/PNG/WEBP/TIFF/GIF/BMP)" --> LoadImg["Decode & apply EXIF orientation"] --> Prep

    subgraph Prep["🖼 Image Preprocessing"]
        P1["Flatten alpha onto white"] --> P2["Rescale long side (1400–2000 px)"]
        P2 --> P3{"Mean brightness < 105?"}
        P3 -- "Yes (Dark mode)" --> P4["Invert colours"]
        P3 -- "No" --> P5["OpenCV adaptive deskew (±15°)"]
        P4 --> P5
    end

    Prep --> LangMode{"Language == 'auto'?"}
    LangMode -- "Yes" --> TryEn["Run EasyOCR ('en')"]
    TryEn --> GoodEn{"Words >= 3 & Conf >= 55%?"}
    GoodEn -- "Yes" --> SortWords
    GoodEn -- "No" --> TryEnHi["Fallback EasyOCR ('en+hi') & compare score"] --> SortWords
    LangMode -- "Selected (e.g. en+ta)" --> RunSel["Run EasyOCR(lang)"] --> SortWords

    SortWords["Sort boxes top-to-bottom & left-to-right<br/>Filter low-confidence noise"] --> Reconstruct["Join lines / preserve breaks<br/>De-hyphenate & fix Indic danda (।)"]
    CleanPDF --> DetectScript
    Reconstruct --> DetectScript

    DetectScript["Count Unicode script blocks<br/>-> detected_locale"] --> AutoSwitch["Auto-select matching Voice Language"]
    AutoSwitch --> AutoRead{"Auto-read enabled?"}
    AutoRead -- "Yes" --> Synthesize["POST /api/tts -> Edge-TTS MP3"]
    AutoRead -- "No" --> Ready(["✅ Ready in Editor"])
    Synthesize -- "Success" --> Play(["🔊 Play Audio & Enable MP3 Download"])
    Synthesize -- "Offline / Error" --> Fallback(["🔈 Web Speech API Device Voice"])
```

---

## 🔁 Request Lifecycle (Sequence)

```mermaid
sequenceDiagram
    actor User
    participant Browser as Web Studio (app.js)
    participant API as FastAPI (app.py)
    participant OCR as OCR Engine (ocr.py)
    participant TTS as Edge-TTS Service

    User->>Browser: Drop / snap / paste image
    Browser->>Browser: Shrink >4 MB photos client-side (max 3000 px)
    Browser->>API: POST /api/ocr (file, lang="auto", keep_lines)
    API->>OCR: run_in_threadpool(extract_text) under Semaphore
    OCR-->>API: OCRResult(text, confidence, words, detected_locale)
    API-->>Browser: 200 JSON payload
    Browser->>Browser: Populate editor & auto-switch voice locale
    alt Auto-read ON
        Browser->>API: POST /api/tts {text, voice, rate, pitch, volume}
        API->>TTS: Stream neural audio to temp .mp3
        TTS-->>API: Audio bytes saved
        API-->>Browser: FileResponse(audio/mpeg) + BackgroundTask unlink
        Browser->>User: Autoplay MP3 + Download button
    end
```

---

## 🗣 Supported Voices & Languages

AccentVoice includes **21 Microsoft Neural voices** across **10 language locales**, plus **EasyOCR** recognition for English and major Indian scripts:

| Language | Locale | Neural Voices (`edge-tts`) | Image OCR (`EasyOCR`) | Digital PDF Text |
|---|---|---|---|---|
| **Indian English** | `en-IN` | Prabhat (`Male`), Neerja (`Female`), Neerja Expressive (`Female`) | ✅ `en` | ✅ |
| **British English** | `en-GB` | Sonia (`Female`), Ryan (`Male`) | ✅ `en` | ✅ |
| **Hindi** | `hi-IN` | Swara (`Female`), Madhur (`Male`) | ✅ `hi` / `en+hi` | ✅ |
| **Bengali** | `bn-IN` | Tanishaa (`Female`), Bashkar (`Male`) | ✅ `bn` / `en+bn` | ✅ |
| **Tamil** | `ta-IN` | Pallavi (`Female`), Valluvar (`Male`) | ✅ `ta` / `en+ta` | ✅ |
| **Telugu** | `te-IN` | Shruti (`Female`), Mohan (`Male`) | ✅ `te` / `en+te` | ✅ |
| **Marathi** | `mr-IN` | Aarohi (`Female`), Manohar (`Male`) | ✅ `mr` / `en+mr` | ✅ |
| **Kannada** | `kn-IN` | Sapna (`Female`), Gagan (`Male`) | ✅ `kn` / `en+kn` | ✅ |
| **Gujarati** | `gu-IN` | Dhwani (`Female`), Niranjan (`Male`) | — *(Paste / Digital PDF)* | ✅ |
| **Malayalam** | `ml-IN` | Sobhana (`Female`), Midhun (`Male`) | — *(Paste / Digital PDF)* | ✅ |

---

## ♿ Accessibility & Shortcuts

All display & reading settings are persisted in `localStorage` and respect `prefers-reduced-motion`:

- **Text Sizing:** `Normal`, `Large`, and `Extra large` scaling across all controls and textareas.
- **High Contrast Mode:** High-contrast dark palette with crisp focus rings (`:focus-visible`).
- **Easy-Reading Mode:** Switches typography to **Atkinson Hyperlegible** with expanded line-height and letter/word spacing.
- **Spoken Status Cues:** Optional voice announcements (`"Text found"`, `"Playing"`) via `speechSynthesis` + ARIA live regions (`role="status"` & `role="alert"`).

| Shortcut | Action |
|---|---|
| `Alt + O` | Open an image or PDF file |
| `Ctrl + V` | Paste an image from clipboard |
| `Ctrl + Enter` | Generate speech and read text aloud |
| `Alt + P` | Play or pause generated audio |
| `Alt + S` | Stop all speech (online & offline) |
| `Alt + T` | Focus the text editor |

---

## 🚀 Quickstart

### 1. Run Locally (Python 3.10+)

No external OCR binaries (like Tesseract) are required — `easyocr` and `pypdfium2` install cleanly via `pip`:

```bash
git clone https://github.com/ShreyashN16/accentvoice_pro.git
cd accentvoice_pro

python -m venv .venv
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
python app.py
```

Open **[http://localhost:8000](http://localhost:8000)** (interactive Swagger docs at `/docs`).

> **Note:** On the very first OCR request for a language, EasyOCR downloads and caches the neural model weights automatically (`~/.EasyOCR/` or `EASYOCR_MODULE_PATH`). Subsequent requests run directly from cache.

---

### 2. Run with Docker

```bash
docker build -t accentvoice .
docker run --rm -p 8000:8000 accentvoice
```

---

### 3. Deploy on Render

Push this repository to GitHub and select **New + → Blueprint** in Render. The included [`render.yaml`](render.yaml) and [`Dockerfile`](Dockerfile) configure the Docker web service and `/api/health` check automatically.

---

## 📡 REST API Reference

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/` | Serves the accessible web studio (`static/index.html`) |
| `GET` | `/api/health` | Service status, limits, OCR engine availability & supported languages |
| `GET` | `/api/voices` | List of all 21 supported neural TTS voices |
| `GET` | `/api/ocr/languages` | Supported OCR language options & upload limit |
| `POST` | `/api/ocr` | Extract & clean text from an image or PDF (`multipart/form-data`) |
| `POST` | `/api/tts` | Synthesize text to an MP3 audio stream (`application/json`) |

### Examples

```bash
# Check health
curl http://localhost:8000/api/health

# Extract text from an image (auto language detection)
curl -F "file=@notice.jpg" -F "lang=auto" -F "keep_lines=false" http://localhost:8000/api/ocr

# Generate speech MP3
curl -X POST http://localhost:8000/api/tts \
  -H "Content-Type: application/json" \
  -d '{"text":"Welcome to AccentVoice.","voice":"en-IN-NeerjaNeural","rate":0,"pitch":0,"volume":0}' \
  --output speech.mp3
```

---

## ⚙ Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `PORT` | `8000` | Server listening port |
| `MAX_UPLOAD_MB` | `15` | Maximum uploaded image or PDF size in MB |
| `MAX_TEXT_LENGTH` | `12000` | Maximum characters accepted for TTS / returned by OCR |
| `OCR_CONCURRENCY` | `2` | Maximum simultaneous OCR jobs (`asyncio.Semaphore`) |
| `TTS_TIMEOUT_SECONDS` | `120` | Timeout in seconds for Edge-TTS synthesis |
| `LOG_LEVEL` | `INFO` | Python logging level |
| `EASYOCR_MODULE_PATH` | `~/.EasyOCR` | Custom cache directory for EasyOCR models (set to `/app/.easyocr` in Docker) |

---

## 📁 Project Structure

```text
accentvoice_pro/
├── app.py                     # FastAPI application, voice catalog & REST endpoints
├── ocr.py                     # Image/PDF preprocessing, EasyOCR integration & script detection
├── requirements.txt           # Python dependencies
├── Dockerfile                 # Slim Python 3.12 container with healthcheck
├── render.yaml                # Render Blueprint deployment config
├── LICENSE                    # MIT License
├── .github/workflows/ci.yml   # GitHub Actions CI (py_compile + unit/API tests)
├── tests/
│   └── test_accentvoice.py    # Unit & endpoint tests
└── static/
    ├── index.html             # Accessible single-page reader studio
    ├── styles.css             # Responsive, high-contrast & dyslexia-friendly styling
    ├── app.js                 # Capture, OCR upload, voice matching, TTS & Web Speech fallback
    └── favicon.svg            # Brand waveform icon
```

---

## 🧪 Running Tests

```bash
python -m unittest discover -s tests -v
```

---

## 📝 Notes & Credits

- **OCR:** Powered by [EasyOCR](https://github.com/JaidedAI/EasyOCR) and [PyPDFium2](https://github.com/pypdfium2-team/pypdfium2) with OpenCV-assisted deskewing.
- **TTS:** Online neural voices powered by Microsoft Edge TTS via [`edge-tts`](https://github.com/rany2/edge-tts) (requires outbound internet). Offline fallback uses the browser's Web Speech API.
- **Privacy:** Images are never persisted to disk.

<div align="center">
Made with ♥ for accessible reading — <a href="https://github.com/ShreyashN16/accentvoice_pro">ShreyashN16/accentvoice_pro</a>
</div>
