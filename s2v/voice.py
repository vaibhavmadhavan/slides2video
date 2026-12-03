"""S5 voice: lexicon -> Kokoro (or macOS `say`) per beat -> trimmed WAV + durations.json."""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import config
from .contracts import Durations, Lexicon
from .contracts.runtime import BeatAudio, VoiceInfo
from .util import S2VError, atomic_write_json, canonical_json, sha256_text, which

SAMPLE_RATE = 24000


# ---------------------------------------------------------------- lexicon

def apply_lexicon(text: str, lex: Lexicon, engine: str = "kokoro") -> str:
    """Whole-word, case-sensitive replacement. `ipa` entries become Kokoro's [word](/ipa/) syntax;
    the `say` engine cannot use IPA, so those words are left as written."""
    if not lex.entries:
        return text
    keys = sorted(lex.entries, key=len, reverse=True)
    pat = re.compile(r"(?<![\w-])(" + "|".join(re.escape(k) for k in keys) + r")(?![\w-])")

    def rep(m: re.Match) -> str:
        e = lex.entries[m.group(1)]
        if e.say:
            return e.say
        return f"[{m.group(1)}](/{e.ipa}/)" if engine == "kokoro" else m.group(1)

    return pat.sub(rep, text)


def voice_check(texts: list[str], lex: Lexicon) -> list[str]:
    """`s2v voice --check`: all-caps tokens, non-dictionary words, numbers with units."""
    from .ingest.analysis import _dictionary
    d = _dictionary()
    found: dict[str, str] = {}
    for t in texts:
        for w in re.findall(r"\b[A-Z]{2,}[a-z]?s?\b", t):
            if w not in lex.entries:
                found.setdefault(w, "all caps: spell out or say as a word?")
        for w in re.findall(r"\b[A-Za-z][a-z]{3,}\b", t):
            if d and w.lower() not in d and w not in lex.entries and w.lower().rstrip("s") not in d:
                found.setdefault(w, "not in dictionary")
        for m in re.findall(r"\b\d+(?:\.\d+)?\s?(?:ms|s|kg|km|cm|mm|Hz|kHz|GB|MB|%)\b", t):
            found.setdefault(m, "number with unit")
    return [f"{w}: {why}" for w, why in sorted(found.items())]


# ---------------------------------------------------------------- engines

def kokoro_version() -> str:
    try:
        import kokoro
        return f"kokoro-{getattr(kokoro, '__version__', 'unknown')}"
    except Exception:
        return "kokoro-missing"


def downloads_allowed() -> bool:
    return bool(os.environ.get("S2V_ALLOW_DOWNLOAD"))


def set_hf_offline(offline: bool) -> None:
    """N10: no network at run time. huggingface_hub reads HF_HUB_OFFLINE once at import, so set both
    the variable and the loaded constant."""
    if offline:
        os.environ["HF_HUB_OFFLINE"] = "1"
    else:
        os.environ.pop("HF_HUB_OFFLINE", None)
    import sys
    consts = sys.modules.get("huggingface_hub.constants")
    if consts is not None:
        consts.HF_HUB_OFFLINE = offline


SPACY_MODEL = {"a": "en_core_web_sm", "b": "en_core_web_sm"}


@lru_cache(maxsize=2)
def _kokoro_pipeline(lang: str):
    allow = downloads_allowed()
    set_hf_offline(not allow)          # weights are pre-fetched by `s2v doctor --fetch`
    if not allow and lang in SPACY_MODEL:
        # Kokoro's English G2P pip-installs this spaCy model on first use; never do that silently
        try:
            import spacy.util
            if not spacy.util.is_package(SPACY_MODEL[lang]):
                raise S2VError(f"spaCy model {SPACY_MODEL[lang]} missing; run `s2v doctor --fetch` once")
        except ImportError:
            pass
    from kokoro import KPipeline
    return KPipeline(lang_code=lang, repo_id="hexgrad/Kokoro-82M")


def synth_kokoro(text: str, lang: str, voice: str, speed: float) -> np.ndarray:
    pipe = _kokoro_pipeline(lang)
    chunks = []
    for res in pipe(text, voice=voice, speed=speed):
        audio = getattr(res, "audio", None)
        if audio is None and isinstance(res, tuple):
            audio = res[-1]
        if audio is not None:
            chunks.append(np.asarray(audio.cpu().numpy() if hasattr(audio, "cpu") else audio, dtype=np.float32))
    if not chunks:
        raise S2VError("Kokoro returned no audio")
    return np.concatenate(chunks)


def synth_say(text: str, voice: str, speed: float) -> np.ndarray:
    import soundfile as sf
    exe = which("say")
    if not exe:
        raise S2VError("macOS `say` not available")
    rate = int(175 * speed)
    with tempfile.TemporaryDirectory() as d:
        out = Path(d, "x.wav")
        subprocess.run([exe, "-v", voice, "-r", str(rate), "-o", str(out), "--file-format=WAVE",
                        f"--data-format=LEI16@{SAMPLE_RATE}", text], check=True, capture_output=True, timeout=120)
        data, sr = sf.read(out, dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=1)
    if sr != SAMPLE_RATE:
        n = int(len(data) * SAMPLE_RATE / sr)
        data = np.interp(np.linspace(0, len(data) - 1, n), np.arange(len(data)), data).astype(np.float32)
    return data


def trim_silence(audio: np.ndarray, db: float, sr: int = SAMPLE_RATE, pad: float = 0.02) -> np.ndarray:
    """Removes leading/trailing audio below `db` dBFS (20 ms windows), keeping `pad` seconds."""
    if audio.size == 0:
        return audio
    win = max(1, int(0.02 * sr))
    n = len(audio) // win
    if n == 0:
        return audio
    frames = audio[: n * win].reshape(n, win)
    rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
    level = 20 * np.log10(rms + 1e-12)
    loud = np.nonzero(level > db)[0]
    if loud.size == 0:
        return audio[:0]
    p = int(pad * sr)
    start = max(0, loud[0] * win - p)
    end = min(len(audio), (loud[-1] + 1) * win + p)
    return audio[start:end]


def peak_normalize(audio: np.ndarray, peak_db: float = -1.5) -> np.ndarray:
    m = float(np.max(np.abs(audio))) if audio.size else 0.0
    if m <= 0:
        return audio
    return (audio * (10 ** (peak_db / 20) / m)).astype(np.float32)


# ---------------------------------------------------------------- stage

def voice_block(style) -> dict:
    v = style.voice
    return {"engine": v.engine, "lang": v.lang, "voice": v.voice, "speed": v.speed}


def audio_hash(spoken: str, vblock: dict, model: str) -> str:
    return sha256_text(spoken + canonical_json(vblock) + model)[:12]


def run_voice(ws, only_scenes: set[str] | None = None, log=print) -> dict:
    import soundfile as sf
    style = ws.style()
    lex = ws.lexicon()
    plan = ws.plan()
    vblock = voice_block(style)
    model = kokoro_version() if style.voice.engine == "kokoro" else "say"
    old = ws.durations()
    beats_out: dict[str, BeatAudio] = {}
    stats = {"synth": 0, "cached": 0, "fallback": 0}
    ws.audio_dir.mkdir(parents=True, exist_ok=True)
    kokoro_ok = style.voice.engine == "kokoro"
    for sc in plan.ordered_scenes():
        for b in sc.beats:
            primary = style.voice.engine if kokoro_ok or style.voice.engine == "say" else "say"
            spoken = apply_lexicon(b.text, lex, primary)
            h = audio_hash(spoken, vblock, model)
            wav = ws.audio_dir / f"{h}.wav"
            prev = old.beats.get(b.id) if old else None
            if wav.exists():
                if prev and prev.audio == ws.rel(wav):
                    beats_out[b.id] = prev
                else:
                    info = sf.info(str(wav))
                    beats_out[b.id] = BeatAudio(audio=ws.rel(wav), seconds=round(info.frames / info.samplerate, 3),
                                                spoken=spoken, engine=primary)
                stats["cached"] += 1
                continue
            if only_scenes is not None and sc.id not in only_scenes:
                continue
            engine = primary
            try:
                if primary == "kokoro":
                    audio = synth_kokoro(spoken, style.voice.lang, style.voice.voice, style.voice.speed)
                else:
                    audio = synth_say(spoken, style.voice.voice if style.voice.engine == "say" else style.voice.fallback.voice,
                                      style.voice.speed)
            except Exception as e:
                if primary != "kokoro":
                    raise
                log(f"kokoro failed ({str(e)[:120]}); falling back to say")
                kokoro_ok = False
                engine = "say"
                spoken_fb = apply_lexicon(b.text, lex, "say")
                audio = synth_say(spoken_fb, style.voice.fallback.voice, style.voice.speed)
                spoken = spoken_fb
                stats["fallback"] += 1
            audio = peak_normalize(trim_silence(audio, style.audio.trim_silence_db))
            sf.write(str(wav), audio, SAMPLE_RATE, subtype="PCM_16")
            beats_out[b.id] = BeatAudio(audio=ws.rel(wav), seconds=round(len(audio) / SAMPLE_RATE, 3),
                                        spoken=spoken, engine=engine)
            stats["synth"] += 1
    d = Durations(voice=VoiceInfo(engine=style.voice.engine, voice=style.voice.voice, speed=style.voice.speed,
                                  model=model), beats=beats_out)
    atomic_write_json(ws.durations_path, d.model_dump(mode="json"))
    return stats


def beat_seconds(ws, scene) -> list[float]:
    d = ws.durations()
    if d is None:
        raise S2VError("durations.json missing; run `s2v voice`")
    out = []
    for b in scene.beats:
        if b.id not in d.beats:
            raise S2VError(f"no audio for beat {b.id}; run `s2v voice`")
        out.append(d.beats[b.id].seconds)
    return out
