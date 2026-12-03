"""S9 assembly: clips -> video, beats placed at their scheduled offsets, chapters, sync measurement."""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from .cache import Manifest
from .contracts.runtime import Timeline, TimelineBeat, TimelineScene
from .util import S2VError, atomic_write_json, atomic_write_text, which
from .voice import SAMPLE_RATE


def _scene_title(sc, plan, deck) -> str:
    if sc.type == "section_card":
        sec = next((s for s in plan.sections if s.id == sc.section), None)
        if sec:
            return sec.title
    for n in sc.slides:
        t = deck.slide(n).title
        if t:
            return t
    return sc.goal


def build_timeline(ws, mode: str = "final") -> Timeline:
    plan = ws.plan()
    deck = ws.deck_data()
    d = ws.durations()
    man = Manifest(ws)
    fps = ws.style().video.fps if mode == "final" else 15
    t = 0.0
    scenes = []
    for sc in plan.ordered_scenes():
        e = man.get(f"{'S9' if mode == 'final' else 'S7'}/{sc.id}")
        if not e or "timing" not in e:
            raise S2VError(f"scene {sc.id} has no {mode} render; run `s2v {'final' if mode == 'final' else 'render'}`")
        tm = e["timing"]
        length = tm["frames"] / tm["fps"]
        beats = []
        for bl in tm["beats"]:
            secs = d.beats[bl["beat"]].seconds
            start = t + bl["start"]
            vis = t + bl["first_action"] if bl.get("first_action") is not None else None
            beats.append(TimelineBeat(id=bl["beat"], audio_start=round(start, 3), audio_end=round(start + secs, 3),
                                      visual_start=None if vis is None else round(vis, 3)))
        scenes.append(TimelineScene(id=sc.id, start=round(t, 3), end=round(t + length, 3), slides=sc.slides,
                                    fallback=bool(sc.fallback), title=_scene_title(sc, plan, deck), beats=beats))
        t += length
    return Timeline(fps=fps, scenes=scenes)


def mix_audio(ws, tl: Timeline, out_wav: Path) -> Path:
    import soundfile as sf
    total = tl.scenes[-1].end if tl.scenes else 0.0
    buf = np.zeros(int(np.ceil(total * SAMPLE_RATE)) + SAMPLE_RATE, dtype=np.float32)
    d = ws.durations()
    for sc in tl.scenes:
        for b in sc.beats:
            data, sr = sf.read(str(ws.p(d.beats[b.id].audio)), dtype="float32")
            if data.ndim > 1:
                data = data.mean(axis=1)
            i = int(round(b.audio_start * SAMPLE_RATE))
            buf[i:i + len(data)] += data[: max(0, len(buf) - i)]
    style = ws.style()
    if style.audio.music:
        buf = _duck_music(buf, Path(style.audio.music), style.audio.music_db)
    buf = buf[: int(np.ceil(total * SAMPLE_RATE))]
    np.clip(buf, -1.0, 1.0, out=buf)
    sf.write(str(out_wav), buf, SAMPLE_RATE, subtype="PCM_16")
    return out_wav


def _duck_music(voice: np.ndarray, music_path: Path, music_db: float) -> np.ndarray:
    """F37 (Could): loop a music bed under the voice, ducked a further 12 dB while speech is present."""
    import soundfile as sf
    m, sr = sf.read(str(music_path), dtype="float32")
    if m.ndim > 1:
        m = m.mean(axis=1)
    if sr != SAMPLE_RATE:
        n = int(len(m) * SAMPLE_RATE / sr)
        m = np.interp(np.linspace(0, len(m) - 1, n), np.arange(len(m)), m).astype(np.float32)
    reps = int(np.ceil(len(voice) / max(1, len(m))))
    m = np.tile(m, reps)[: len(voice)]
    win = int(0.2 * SAMPLE_RATE)
    env = np.convolve(np.abs(voice), np.ones(win) / win, mode="same")
    speech = np.clip(env / (env.max() + 1e-9) * 20, 0, 1)
    gain_db = music_db - 12 * speech
    return voice + m * (10 ** (gain_db / 20)).astype(np.float32)


def assemble(ws, mode: str = "final", log=print) -> dict:
    ffmpeg = which("ffmpeg")
    if not ffmpeg:
        raise S2VError("ffmpeg not found (brew install ffmpeg)")
    tl = build_timeline(ws, mode)
    out_dir = ws.final_dir if mode == "final" else ws.draft_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(out_dir / "timeline.json", tl.model_dump(mode="json"))
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        lst = tmp / "clips.txt"
        lst.write_text("".join(f"file '{(out_dir / (s.id + '.mp4')).resolve()}'\n" for s in tl.scenes))
        video = tmp / "video.mp4"
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                        "-an", "-c", "copy", str(video)], check=True)
        mix = out_dir / "mix.wav"
        mix_audio(ws, tl, mix)
        audio = mix
        ln = ws.style().audio.loudnorm
        if ln:
            normed = tmp / "norm.wav"
            subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(mix), "-af", f"loudnorm={ln}",
                            "-ar", str(SAMPLE_RATE), str(normed)], check=True)
            audio = normed
        out = out_dir / "video.mp4"
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(video), "-i", str(audio), "-map", "0:v",
                        "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                        str(out)], check=True)
    write_chapters(ws, tl, out_dir / "chapters.txt")
    return {"video": ws.rel(out), "timeline": ws.rel(out_dir / "timeline.json"),
            "chapters": ws.rel(out_dir / "chapters.txt"), "seconds": tl.scenes[-1].end if tl.scenes else 0}


def _mmss(t: float) -> str:
    t = int(round(t))
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def write_chapters(ws, tl: Timeline, path: Path) -> None:
    from .util import fmt_slides
    lines = []
    for i, s in enumerate(tl.scenes):
        start = 0.0 if i == 0 else s.start
        sl = f" ({fmt_slides(s.slides)})" if s.slides else ""
        lines.append(f"{_mmss(start)} {s.title}{sl}")
    atomic_write_text(path, "\n".join(lines) + "\n")


# ---------------------------------------------------------------- AC2 sync measurement

def _visual_windows(tl: Timeline, after: float = 1.0) -> list[tuple[float, float, str]]:
    return sorted((b.visual_start - 0.15, b.visual_start + after, b.id)
                  for sc in tl.scenes for b in sc.beats if b.visual_start is not None)


def _first_change(frames: list[tuple[float, np.ndarray]], t0: float, pix_thr: int = 10,
                  min_pixels: int = 6) -> float | None:
    """First frame at or after t0 that differs from the last frame before t0 in at least
    `min_pixels` pixels by more than `pix_thr` levels (robust to H.264 noise on static frames)."""
    ref = None
    for t, img in frames:
        if t < t0 - 1e-6:
            ref = img
            continue
        if ref is None:
            ref = img
            continue
        d = np.abs(img.astype(np.int16) - ref.astype(np.int16)).max(axis=-1)   # colour changes count too
        if int(np.count_nonzero(d > pix_thr)) >= min_pixels:
            return t
    return None


def measure_sync(ws, mode: str = "final", tol: float = 0.2, audio_tol: float = 0.05) -> dict:
    """AC2: each beat's audio starts on time and its first visual change lands within `tol` of it."""
    import av
    import soundfile as sf
    out_dir = ws.final_dir if mode == "final" else ws.draft_dir
    tl = Timeline.model_validate(json.loads((out_dir / "timeline.json").read_text()))
    audio, sr = sf.read(str(out_dir / "mix.wav"), dtype="float32")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    win = int(0.01 * sr)
    # speech onset uses the same threshold as silence trimming (the voice stage trims to it);
    # the mix is loudness-normalised afterwards, but mix.wav is the pre-loudnorm mix
    onset_amp = 10 ** (ws.style().audio.trim_silence_db / 20)
    windows = _visual_windows(tl)
    kept: dict[str, list[tuple[float, np.ndarray]]] = {w[2]: [] for w in windows}
    with av.open(str(out_dir / "video.mp4")) as c:
        st = c.streams.video[0]
        lo = 0
        for f in c.decode(st):
            t = float(f.pts * st.time_base)
            while lo < len(windows) and windows[lo][1] < t:
                lo += 1
            if lo >= len(windows):
                break
            img = None
            k = lo
            while k < len(windows) and windows[k][0] <= t:
                if t <= windows[k][1]:
                    if img is None:
                        img = np.asarray(f.to_image().convert("RGB").resize((320, 180)), dtype=np.uint8)
                    kept[windows[k][2]].append((t, img))
                k += 1
    results, worst = [], {}
    for sc in tl.scenes:
        prev_end = sc.start
        for b in sc.beats:
            a0 = int(max(prev_end, b.audio_start - 0.1) * sr)
            prev_end = b.audio_end
            seg = audio[a0:a0 + int(0.6 * sr)]
            onset = None
            for k in range(0, max(0, len(seg) - win), win // 2):
                if np.sqrt(np.mean(seg[k:k + win] ** 2)) > onset_amp:
                    onset = (a0 + k) / sr
                    break
            a_err = None if onset is None else round(onset - b.audio_start, 3)
            if b.visual_start is None:          # hold beat: audio only
                ok = a_err is not None and abs(a_err) <= audio_tol
                results.append({"beat": b.id, "audio_err": a_err, "visual_err": None, "ok": ok})
                continue
            vis = _first_change(kept.get(b.id, []), b.visual_start)
            v_err = None if vis is None else round(vis - b.audio_start, 3)
            ok = a_err is not None and abs(a_err) <= audio_tol and v_err is not None and abs(v_err) <= tol
            results.append({"beat": b.id, "audio_err": a_err, "visual_err": v_err, "ok": ok})
            err = abs(v_err) if v_err is not None else 99.0
            w = worst.get(sc.id)
            if w is None or err > w[1]:
                worst[sc.id] = (b.id, err)
    passed = sum(r["ok"] for r in results)
    report = {"beats": len(results), "passed": passed, "pass": passed == len(results),
              "worst_per_scene": {k: {"beat": v[0], "error": v[1]} for k, v in worst.items()},
              "failures": [r for r in results if not r["ok"]][:20]}
    atomic_write_json(out_dir / "sync.json", report)
    return report
