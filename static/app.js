"use strict";
const $ = (id) => document.getElementById(id);
const MAX_TEXT = 12000;
const NATIVE = { en: "English", hi: "हिन्दी · Hindi", bn: "বাংলা · Bengali", ta: "தமிழ் · Tamil", te: "తెలుగు · Telugu",
  mr: "मराठी · Marathi", gu: "ગુજરાતી · Gujarati", kn: "ಕನ್ನಡ · Kannada", ml: "മലയാളം · Malayalam" };
const SPEECH_LOCALE = { en: "en-IN", hi: "hi-IN", bn: "bn-IN", ta: "ta-IN", te: "te-IN", mr: "mr-IN", gu: "gu-IN", kn: "kn-IN", ml: "ml-IN" };

const state = {
  voices: [], voiceLang: "en", selectedVoice: "en-IN-NeerjaNeural",
  audioUrl: null, file: null, previewUrl: null, ocrAbort: null, ttsAbort: null,
  busyOcr: false, busyTts: false, deviceSpeaking: false, maxMb: 15,
};

/* ------------------------------------------------------------------ */
/* Storage-safe preferences                                            */
/* ------------------------------------------------------------------ */
const store = {
  get(k, d) { try { const v = localStorage.getItem("av:" + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem("av:" + k, JSON.stringify(v)); } catch {} },
};
const prefs = Object.assign({ textsize: "normal", contrast: false, readable: false, motion: false, announce: false, autoRead: true },
  store.get("prefs", {}));

function applyPrefs() {
  const root = document.documentElement;
  root.classList.toggle("ts-large", prefs.textsize === "large");
  root.classList.toggle("ts-xlarge", prefs.textsize === "xlarge");
  root.classList.toggle("hc", prefs.contrast);
  root.classList.toggle("readable", prefs.readable);
  root.classList.toggle("reduce-motion", prefs.motion);
  document.querySelectorAll('input[name="textsize"]').forEach(r => { r.checked = r.value === prefs.textsize; });
  $("pref-contrast").checked = prefs.contrast;
  $("pref-readable").checked = prefs.readable;
  $("pref-motion").checked = prefs.motion;
  $("pref-announce").checked = prefs.announce;
  $("auto-read").checked = prefs.autoRead;
  store.set("prefs", prefs);
}

/* ------------------------------------------------------------------ */
/* Announcements: screen reader + visible toast (+ optional voice cue) */
/* ------------------------------------------------------------------ */
function announce(message, { assertive = false, cue = false } = {}) {
  const region = assertive ? $("sr-alert") : $("sr-status");
  region.textContent = "";
  setTimeout(() => { region.textContent = message; }, 60);
  const node = $("toast");
  node.textContent = message;
  node.classList.toggle("error", assertive);
  node.classList.add("show");
  clearTimeout(announce.timer);
  announce.timer = setTimeout(() => node.classList.remove("show"), assertive ? 7000 : 4200);
  if (cue && prefs.announce && "speechSynthesis" in window && !state.deviceSpeaking) {
    const u = new SpeechSynthesisUtterance(message.split(".")[0]);
    u.rate = 1.1; speechSynthesis.cancel(); speechSynthesis.speak(u);
  }
}
const esc = (s) => String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtBytes = (n) => n > 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;
const initials = (name) => name.split(" ").map(x => x[0]).join("").slice(0, 2);

/* ------------------------------------------------------------------ */
/* Text box                                                            */
/* ------------------------------------------------------------------ */
function updateCount() {
  const n = $("text-input").value.length;
  $("char-count").textContent = `${n.toLocaleString()} / ${MAX_TEXT.toLocaleString()} characters`;
}
$("text-input").addEventListener("input", updateCount);
$("clear-text").addEventListener("click", () => { $("text-input").value = ""; updateCount(); $("text-input").focus(); announce("Text cleared."); });
$("copy-text").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText($("text-input").value); announce("Text copied."); }
  catch { $("text-input").select(); announce("Press Ctrl + C to copy the selected text."); }
});

/* ------------------------------------------------------------------ */
/* Voices                                                              */
/* ------------------------------------------------------------------ */
function voicesFor(lang) { return state.voices.filter(v => v.lang === lang); }

function renderVoiceLangs() {
  const langs = [...new Set(state.voices.map(v => v.lang))];
  $("voice-lang").innerHTML = langs.map(l => `<option value="${l}">${esc(NATIVE[l] || l)}</option>`).join("");
  $("voice-lang").value = state.voiceLang;
}

function setVoiceLang(lang, { quiet = true } = {}) {
  if (!voicesFor(lang).length) return false;
  state.voiceLang = lang;
  $("voice-lang").value = lang;
  const current = state.voices.find(v => v.id === state.selectedVoice);
  if (!current || current.lang !== lang) {
    const pick = voicesFor(lang).find(v => v.recommended) || voicesFor(lang)[0];
    state.selectedVoice = pick.id;
  }
  renderVoices();
  store.set("voice", { lang: state.voiceLang, id: state.selectedVoice });
  if (!quiet) announce(`Voice language set to ${NATIVE[lang] || lang}.`);
  return true;
}

function renderVoices() {
  const list = $("voice-list");
  const voices = voicesFor(state.voiceLang);
  list.innerHTML = voices.map(v => {
    const sel = v.id === state.selectedVoice;
    return `<div class="voice-card ${sel ? "selected" : ""}" role="radio" aria-checked="${sel}" tabindex="${sel ? 0 : -1}" data-voice="${esc(v.id)}"
      aria-label="${esc(`${v.name}, ${v.gender}, ${v.language}. ${v.style}`)}">
      <span class="voice-avatar" aria-hidden="true">${esc(initials(v.name))}</span>
      <span class="voice-main" aria-hidden="true"><span class="voice-name-row"><span class="voice-name">${esc(v.name)}</span>
      ${v.recommended ? '<span class="recommended">POPULAR</span>' : ""}</span>
      <span class="voice-sub">${esc(v.language)} · ${esc(v.gender)}</span><span class="voice-style">${esc(v.style)}</span></span>
      <span class="voice-radio" aria-hidden="true"></span></div>`;
  }).join("");
}

function selectVoice(id, focus) {
  state.selectedVoice = id;
  renderVoices();
  store.set("voice", { lang: state.voiceLang, id });
  if (focus) $("voice-list").querySelector(`[data-voice="${CSS.escape(id)}"]`)?.focus();
}
$("voice-list").addEventListener("click", (e) => {
  const card = e.target.closest("[data-voice]"); if (card) selectVoice(card.dataset.voice, true);
});
$("voice-list").addEventListener("keydown", (e) => {
  const cards = [...$("voice-list").querySelectorAll("[data-voice]")];
  const i = cards.findIndex(c => c.dataset.voice === state.selectedVoice);
  let next = null;
  if (["ArrowDown", "ArrowRight"].includes(e.key)) next = cards[(i + 1) % cards.length];
  else if (["ArrowUp", "ArrowLeft"].includes(e.key)) next = cards[(i - 1 + cards.length) % cards.length];
  else if (e.key === "Home") next = cards[0];
  else if (e.key === "End") next = cards[cards.length - 1];
  else if (e.key === " " || e.key === "Enter") { e.preventDefault(); return; }
  if (next) { e.preventDefault(); selectVoice(next.dataset.voice, true); }
});
$("voice-lang").addEventListener("change", (e) => setVoiceLang(e.target.value, { quiet: false }));

async function loadVoices() {
  try {
    const r = await fetch("/api/voices");
    if (!r.ok) throw new Error();
    state.voices = (await r.json()).voices;
    const saved = store.get("voice", null);
    if (saved && state.voices.some(v => v.id === saved.id)) { state.voiceLang = saved.lang; state.selectedVoice = saved.id; }
    renderVoiceLangs(); setVoiceLang(state.voiceLang);
  } catch {
    $("voice-list").innerHTML = '<p class="loading-voices">Could not load voices. You can still use the device voice.</p>';
  }
}

/* ------------------------------------------------------------------ */
/* OCR languages                                                       */
/* ------------------------------------------------------------------ */
async function loadOcrLanguages() {
  try {
    const r = await fetch("/api/ocr/languages");
    if (!r.ok) throw new Error();
    const data = await r.json();
    state.maxMb = data.max_upload_mb || 15; $("max-mb").textContent = state.maxMb;
    if (!data.languages.length) throw new Error("none");
    $("ocr-lang").innerHTML = data.languages.map(l => `<option value="${esc(l.code)}" data-locale="${esc(l.locale)}">${esc(l.label)}</option>`).join("");
    const saved = store.get("ocrLang", "auto");
    if (data.languages.some(l => l.code === saved)) $("ocr-lang").value = saved;
  } catch {
    $("ocr-lang").innerHTML = '<option value="en">English</option>';
    announce("Image reading is not available on this server right now. You can still type text.", { assertive: true });
  }
}
$("ocr-lang").addEventListener("change", () => {
  store.set("ocrLang", $("ocr-lang").value);
  const locale = $("ocr-lang").selectedOptions[0]?.dataset.locale;
  if (locale) setVoiceLang(locale);
  if (state.file && !state.busyOcr) runOcr();
});
$("keep-lines").addEventListener("change", () => { if (state.file && !state.busyOcr) runOcr(); });

/* ------------------------------------------------------------------ */
/* Choosing an image                                                   */
/* ------------------------------------------------------------------ */
function pick(kind) { (kind === "camera" ? $("camera-input") : $("file-input")).click(); }
document.querySelectorAll("[data-pick]").forEach(b => b.addEventListener("click", () => pick(b.dataset.pick)));
["file-input", "camera-input"].forEach(id => $(id).addEventListener("change", (e) => {
  const f = e.target.files?.[0]; e.target.value = ""; if (f) handleFile(f);
}));

const dz = $("dropzone");
["dragenter", "dragover"].forEach(t => document.addEventListener(t, (e) => {
  if ([...(e.dataTransfer?.types || [])].includes("Files")) { e.preventDefault(); dz.classList.add("dragging"); }
}));
["dragleave", "drop"].forEach(t => document.addEventListener(t, (e) => {
  if (t === "dragleave" && e.relatedTarget) return;
  dz.classList.remove("dragging");
}));
document.addEventListener("drop", (e) => {
  const f = e.dataTransfer?.files?.[0];
  if (f) { e.preventDefault(); handleFile(f); }
});
document.addEventListener("paste", (e) => {
  const item = [...(e.clipboardData?.items || [])].find(i => i.kind === "file" && (i.type.startsWith("image/") || i.type === "application/pdf"));
  if (item) { e.preventDefault(); const f = item.getAsFile(); if (f) handleFile(new File([f], f.name || "pasted-image.png", { type: f.type })); }
});

function isPdf(f) { return f.type === "application/pdf" || /\.pdf$/i.test(f.name); }

async function shrinkIfHuge(file) {
  // Big phone photos upload slowly on mobile data; 3000px is plenty for OCR.
  if (isPdf(file) || file.size < 4 * 1048576 || !("createImageBitmap" in window)) return file;
  try {
    const bmp = await createImageBitmap(file, { imageOrientation: "from-image" });
    const scale = Math.min(1, 3000 / Math.max(bmp.width, bmp.height));
    const c = document.createElement("canvas");
    c.width = Math.round(bmp.width * scale); c.height = Math.round(bmp.height * scale);
    c.getContext("2d").drawImage(bmp, 0, 0, c.width, c.height);
    const blob = await new Promise(res => c.toBlob(res, "image/jpeg", 0.92));
    return blob && blob.size < file.size ? new File([blob], file.name.replace(/\.\w+$/, "") + ".jpg", { type: "image/jpeg" }) : file;
  } catch { return file; }
}

async function handleFile(file) {
  const okType = file.type.startsWith("image/") || isPdf(file) || /\.(jpe?g|png|webp|bmp|tiff?|gif)$/i.test(file.name);
  if (!okType) { announce("Please choose an image (JPG, PNG, WEBP) or a PDF.", { assertive: true }); return; }
  if (/hei[cf]/i.test(file.type) || /\.hei[cf]$/i.test(file.name)) {
    announce("HEIC photos aren't supported. On iPhone, set Camera → Formats → Most Compatible, or take the photo from this page.", { assertive: true });
    return;
  }
  if (file.size > state.maxMb * 1048576 && isPdf(file)) { announce(`This file is larger than ${state.maxMb} MB.`, { assertive: true }); return; }
  stopAll();
  state.file = await shrinkIfHuge(file);
  if (state.file.size > state.maxMb * 1048576) { announce(`This file is larger than ${state.maxMb} MB.`, { assertive: true }); state.file = null; return; }

  if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
  state.previewUrl = null;
  const img = $("preview-img");
  if (isPdf(file)) { img.hidden = true; $("preview-pdf").classList.remove("hidden"); }
  else {
    state.previewUrl = URL.createObjectURL(state.file);
    img.src = state.previewUrl; img.hidden = false; img.alt = "Your image";
    $("preview-pdf").classList.add("hidden");
  }
  $("preview-name").textContent = file.name || "Pasted image";
  $("preview-size").textContent = fmtBytes(file.size);
  $("drop-idle").classList.add("hidden");
  $("drop-preview").classList.remove("hidden");
  runOcr();
}

$("remove-image").addEventListener("click", () => {
  state.ocrAbort?.abort(); state.file = null;
  if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
  $("drop-preview").classList.add("hidden"); $("drop-idle").classList.remove("hidden");
  $("ocr-result").hidden = true;
  announce("Image removed.");
  document.querySelector('#drop-idle [data-pick="file"]').focus();
});
$("rescan-btn").addEventListener("click", () => { if (state.file) runOcr(); });

/* ------------------------------------------------------------------ */
/* OCR                                                                 */
/* ------------------------------------------------------------------ */
async function runOcr() {
  if (!state.file) return;
  state.ocrAbort?.abort();
  const ctrl = new AbortController(); state.ocrAbort = ctrl;
  state.busyOcr = true;
  $("ocr-result").hidden = true;
  $("ocr-progress").hidden = false;
  $("ocr-progress-text").textContent = isPdf(state.file) ? "Reading the PDF… this can take a little longer." : "Finding text in your image…";
  $("rescan-btn").disabled = true;
  announce("Reading text from your image. Please wait.", { cue: true });

  const form = new FormData();
  form.append("file", state.file, state.file.name || "image.png");
  form.append("lang", $("ocr-lang").value || "auto");
  form.append("keep_lines", $("keep-lines").checked ? "true" : "false");
  try {
    const r = await fetch("/api/ocr", { method: "POST", body: form, signal: ctrl.signal });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.detail || "Could not read this image. Please try another one.");
    showOcrResult(data);
  } catch (err) {
    if (err.name === "AbortError") return;
    const msg = err.message === "Failed to fetch" ? "Couldn't reach the server. Check your connection." : err.message;
    $("ocr-result").innerHTML = `<p class="result-error">${esc(msg)}</p>`;
    $("ocr-result").hidden = false;
    announce(msg, { assertive: true, cue: true });
  } finally {
    if (state.ocrAbort === ctrl) {
      state.busyOcr = false; $("ocr-progress").hidden = true; $("rescan-btn").disabled = false;
    }
  }
}

function showOcrResult(data) {
  $("text-input").value = data.text; updateCount();
  const conf = Math.round(data.confidence);
  const level = conf >= 85 ? "good" : conf >= 65 ? "ok" : "low";
  const words = data.words.toLocaleString();
  const pages = data.pages > 1 ? ` · ${data.pages} pages` : "";
  $("ocr-result").innerHTML = `<p class="result-ok"><span class="conf conf-${level}">${conf}% sure</span> Found ${words} words${pages}.</p>` +
    (data.warnings || []).map(w => `<p class="result-warn">${esc(w)}</p>`).join("");
  $("ocr-result").hidden = false;
  const snippet = data.text.replace(/\s+/g, " ").slice(0, 140);
  $("preview-img").alt = `Image containing text: ${snippet}${data.text.length > 140 ? "…" : ""}`;

  // Match the voice to the language that was actually found.
  let switched = "";
  if (data.detected_locale && data.detected_locale !== state.voiceLang && setVoiceLang(data.detected_locale)) {
    switched = ` Voice switched to ${NATIVE[data.detected_locale] || data.detected_locale}.`;
  }
  const lowNote = level === "low" ? " Some words may be wrong, please check them." : "";
  if (prefs.autoRead) {
    announce(`Text found: ${words} words.${switched}${lowNote} Reading aloud now.`, { cue: true });
    generateSpeech({ auto: true });
  } else {
    announce(`Text found: ${words} words.${switched}${lowNote} Press Read aloud to listen.`, { cue: true });
    $("text-input").focus();
  }
}

/* ------------------------------------------------------------------ */
/* Online speech                                                       */
/* ------------------------------------------------------------------ */
function setSliderValues() {
  const sign = (v) => (Number(v) > 0 ? "+" : "") + v;
  $("rate-value").textContent = `${sign($("rate").value)}%`;
  $("pitch-value").textContent = `${sign($("pitch").value)} Hz`;
  $("volume-value").textContent = `${sign($("volume").value)}%`;
  store.set("delivery", { rate: $("rate").value, pitch: $("pitch").value, volume: $("volume").value });
}
["rate", "pitch", "volume"].forEach(id => $(id).addEventListener("input", setSliderValues));
$("reset-controls").addEventListener("click", () => { ["rate", "pitch", "volume"].forEach(id => { $(id).value = 0; }); setSliderValues(); announce("Speed, pitch and volume reset."); });

function setGenerateBusy(busy) {
  state.busyTts = busy;
  const btn = $("generate-btn");
  btn.setAttribute("aria-busy", String(busy));
  btn.querySelector(".button-label").textContent = busy ? "Creating audio… (press to cancel)" : "Read aloud";
  btn.querySelector(".button-icon").textContent = busy ? "◌" : "▶";
  btn.classList.toggle("busy", busy);
}

async function generateSpeech({ auto = false } = {}) {
  if (state.busyTts) { state.ttsAbort?.abort(); return; }
  const text = $("text-input").value.trim();
  if (!text) { announce("There is no text to read yet. Add an image or type some text.", { assertive: true }); $("text-input").focus(); return; }
  stopAll();
  const ctrl = new AbortController(); state.ttsAbort = ctrl;
  setGenerateBusy(true);
  try {
    const r = await fetch("/api/tts", {
      method: "POST", headers: { "Content-Type": "application/json" }, signal: ctrl.signal,
      body: JSON.stringify({ text, voice: state.selectedVoice, rate: +$("rate").value, pitch: +$("pitch").value, volume: +$("volume").value }),
    });
    if (!r.ok) { const b = await r.json().catch(() => ({})); throw new Error(b.detail || "Speech generation failed."); }
    const blob = await r.blob();
    if (!blob.size) throw new Error("The voice service returned empty audio.");
    if (state.audioUrl) URL.revokeObjectURL(state.audioUrl);
    state.audioUrl = URL.createObjectURL(blob);
    const voice = state.voices.find(v => v.id === state.selectedVoice);
    const player = $("audio-player");
    player.src = state.audioUrl;
    player.playbackRate = Number(document.querySelector(".speed-chip.active")?.dataset.speed || 1);
    $("download-btn").href = state.audioUrl;
    $("download-btn").download = `accentvoice-${state.selectedVoice}.mp3`;
    $("output-avatar").textContent = voice ? initials(voice.name) : "AV";
    $("output-title").textContent = voice ? `${voice.name} · ${voice.language}` : "Your audio";
    $("output-description").textContent = `MP3 audio · ${text.length.toLocaleString()} characters`;
    $("output-section").classList.remove("hidden");
    $("output-section").scrollIntoView({ behavior: prefs.motion ? "auto" : "smooth", block: "nearest" });
    try {
      await player.play();
      announce("Playing. Press Alt + P to pause.");
    } catch {
      announce("Your audio is ready. Press the play button to listen.");
      player.focus();
    }
  } catch (err) {
    if (err.name === "AbortError") { announce("Cancelled."); return; }
    const offline = err.message === "Failed to fetch";
    const msg = offline ? "Couldn't reach the server." : err.message;
    if (auto || offline) {
      announce(`${msg} Reading with the device voice instead.`, { assertive: true });
      speakWithDevice();
    } else {
      announce(`${msg} You can press "Use device voice" instead.`, { assertive: true });
    }
  } finally {
    if (state.ttsAbort === ctrl) setGenerateBusy(false);
  }
}
$("generate-btn").addEventListener("click", () => generateSpeech());

document.querySelectorAll(".speed-chip").forEach(chip => chip.addEventListener("click", () => {
  document.querySelectorAll(".speed-chip").forEach(c => { c.classList.toggle("active", c === chip); c.setAttribute("aria-pressed", String(c === chip)); });
  $("audio-player").playbackRate = Number(chip.dataset.speed);
  store.set("speed", chip.dataset.speed);
  announce(`Playback speed ${chip.textContent}.`);
}));
$("audio-player").addEventListener("ended", () => announce("Finished reading."));

/* ------------------------------------------------------------------ */
/* Device (offline) speech via Web Speech API                          */
/* ------------------------------------------------------------------ */
function splitForSpeech(text) {
  // Chrome stops long utterances after ~15 s, so speak sentence-sized chunks.
  const parts = text.replace(/\s+/g, " ").match(/[^.!?।]+[.!?।]+["')\]]*\s*|[^.!?।]+$/g) || [text];
  const chunks = []; let cur = "";
  for (const p of parts) {
    if ((cur + p).length > 220 && cur) { chunks.push(cur.trim()); cur = ""; }
    if (p.length > 220) { p.match(/.{1,200}(\s|$)/g)?.forEach(s => chunks.push(s.trim())); continue; }
    cur += p;
  }
  if (cur.trim()) chunks.push(cur.trim());
  return chunks.filter(Boolean);
}

function pickDeviceVoice(locale) {
  const all = speechSynthesis.getVoices();
  const lang = locale.split("-")[0];
  return all.find(v => v.lang.replace("_", "-") === locale) || all.find(v => v.lang.toLowerCase().startsWith(lang)) || null;
}

function setDeviceBtn(speaking) {
  state.deviceSpeaking = speaking;
  $("device-voice-btn").querySelector(".device-label").textContent = speaking ? "Stop device voice" : "Use device voice (works offline)";
  $("device-voice-btn").classList.toggle("active", speaking);
}

function speakWithDevice() {
  if (!("speechSynthesis" in window)) { announce("This browser has no built-in voice.", { assertive: true }); return; }
  const text = $("text-input").value.trim();
  if (!text) { announce("There is no text to read yet.", { assertive: true }); return; }
  $("audio-player").pause();
  speechSynthesis.cancel();
  const locale = SPEECH_LOCALE[state.voiceLang] || "en-IN";
  const voice = pickDeviceVoice(locale);
  if (!voice && state.voiceLang !== "en") announce(`Your device may not have a ${NATIVE[state.voiceLang] || ""} voice installed.`);
  const rate = Math.min(2, Math.max(0.5, 1 + Number($("rate").value) / 100));
  const chunks = splitForSpeech(text);
  setDeviceBtn(true);
  chunks.forEach((chunk, i) => {
    const u = new SpeechSynthesisUtterance(chunk);
    u.lang = locale; if (voice) u.voice = voice; u.rate = rate;
    if (i === chunks.length - 1) { u.onend = () => setDeviceBtn(false); }
    u.onerror = (e) => { if (e.error !== "interrupted" && e.error !== "canceled") announce("The device voice stopped unexpectedly."); setDeviceBtn(false); };
    speechSynthesis.speak(u);
  });
}
function stopDeviceVoice() { if ("speechSynthesis" in window) speechSynthesis.cancel(); setDeviceBtn(false); }
$("device-voice-btn").addEventListener("click", () => (state.deviceSpeaking ? (stopDeviceVoice(), announce("Stopped.")) : speakWithDevice()));
if ("speechSynthesis" in window) speechSynthesis.onvoiceschanged = () => {};

function stopAll() {
  stopDeviceVoice();
  const p = $("audio-player"); if (!p.paused) p.pause();
}

/* ------------------------------------------------------------------ */
/* Settings dialog + keyboard shortcuts                                */
/* ------------------------------------------------------------------ */
const dialog = $("settings-dialog");
function openSettings(focusShortcuts) {
  if (typeof dialog.showModal === "function") dialog.showModal(); else dialog.setAttribute("open", "");
  if (focusShortcuts) $("shortcuts-heading").scrollIntoView();
}
$("settings-toggle").addEventListener("click", () => openSettings(false));
document.querySelectorAll("[data-open-settings]").forEach(a => a.addEventListener("click", (e) => { e.preventDefault(); openSettings(true); }));
dialog.addEventListener("close", () => $("settings-toggle").focus());
dialog.addEventListener("change", (e) => {
  const t = e.target;
  if (t.name === "textsize") prefs.textsize = t.value;
  if (t.id === "pref-contrast") prefs.contrast = t.checked;
  if (t.id === "pref-readable") prefs.readable = t.checked;
  if (t.id === "pref-motion") prefs.motion = t.checked;
  if (t.id === "pref-announce") prefs.announce = t.checked;
  applyPrefs();
});
$("auto-read").addEventListener("change", (e) => {
  prefs.autoRead = e.target.checked; applyPrefs();
  announce(prefs.autoRead ? "Images will be read aloud automatically." : "Images will only be turned into text.");
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); generateSpeech(); return; }
  if (!e.altKey || e.ctrlKey || e.metaKey) return;
  const k = e.key.toLowerCase();
  const code = e.code; // Alt+letter yields special chars on macOS, so also check code.
  if (k === "o" || code === "KeyO") { e.preventDefault(); pick("file"); }
  else if (k === "p" || code === "KeyP") {
    e.preventDefault();
    const p = $("audio-player");
    if (!p.src) { generateSpeech(); return; }
    if (p.paused) { p.play(); announce("Playing."); } else { p.pause(); announce("Paused."); }
  } else if (k === "s" || code === "KeyS") { e.preventDefault(); stopAll(); state.ttsAbort?.abort(); announce("Stopped."); }
  else if (k === "t" || code === "KeyT") { e.preventDefault(); $("text-input").focus(); }
});

/* ------------------------------------------------------------------ */
/* Start                                                               */
/* ------------------------------------------------------------------ */
(function init() {
  if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches && store.get("prefs", null) === null) prefs.motion = true;
  applyPrefs();
  const d = store.get("delivery", null);
  if (d) ["rate", "pitch", "volume"].forEach(id => { if (d[id] !== undefined) $(id).value = d[id]; });
  const sp = store.get("speed", "1");
  document.querySelectorAll(".speed-chip").forEach(c => { c.classList.toggle("active", c.dataset.speed === sp); c.setAttribute("aria-pressed", String(c.dataset.speed === sp)); });
  updateCount(); setSliderValues();
  loadVoices(); loadOcrLanguages();
})();
