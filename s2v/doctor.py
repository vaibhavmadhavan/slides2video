"""`s2v doctor` (M0): Manim renders MathTex, Kokoro speaks offline, LibreOffice converts, tools present."""
from __future__ import annotations

import importlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .util import which

LATEX_PACKAGES = ["standalone", "preview", "doublestroke", "relsize", "fundus-calligra", "wasysym", "physics",
                  "rsfs", "wasy", "cm-super", "jknapltx", "babel-english", "amsmath", "setspace", "tipa",
                  "dsfont", "ragged2e", "microtype", "mathrsfs", "calligra"]
STY = {"standalone": "standalone.cls", "preview": "preview.sty", "doublestroke": "dsfont.sty", "relsize": "relsize.sty",
       "fundus-calligra": "calligra.sty", "wasysym": "wasysym.sty", "physics": "physics.sty", "rsfs": "mathrsfs.sty",
       "jknapltx": "mathrsfs.sty", "setspace": "setspace.sty", "tipa": "tipa.sty", "ragged2e": "ragged2e.sty",
       "microtype": "microtype.sty", "amsmath": "amsmath.sty"}


class Report:
    def __init__(self):
        self.ok = True

    def line(self, status: str, what: str, detail: str = ""):
        mark = {"ok": "ok  ", "warn": "warn", "fail": "FAIL"}[status]
        if status == "fail":
            self.ok = False
        print(f"[{mark}] {what}" + (f": {detail}" if detail else ""))


def _ver(cmd: list[str]) -> str:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return (p.stdout or p.stderr).strip().splitlines()[0] if (p.stdout or p.stderr) else ""
    except Exception as e:
        return str(e)


def run_doctor(fetch: bool = False, render_test: bool = True) -> bool:
    r = Report()
    v = sys.version_info
    r.line("ok" if (3, 11) <= v[:2] <= (3, 12) else "fail", "python", platform.python_version()
           + ("" if (3, 11) <= v[:2] <= (3, 12) else " (need 3.11-3.12)"))
    r.line("ok" if platform.system() == "Darwin" else "warn", "platform", f"{platform.system()} {platform.machine()}")
    for mod in ["pydantic", "yaml", "jsonschema", "pptx", "fitz", "lxml", "numpy", "sympy", "PIL", "soundfile", "psutil"]:
        try:
            importlib.import_module(mod)
            r.line("ok", f"python package {mod}")
        except Exception as e:
            r.line("fail", f"python package {mod}", str(e)[:80])
    for name, cmd, need in [("ffmpeg", ["ffmpeg", "-version"], "fail"), ("pandoc", ["pandoc", "--version"], "fail"),
                            ("tesseract", ["tesseract", "--version"], "fail"),
                            ("espeak-ng", ["espeak-ng", "--version"], "warn"), ("say", None, "warn"),
                            ("latex", ["latex", "--version"], "fail"), ("dvisvgm", ["dvisvgm", "--version"], "fail")]:
        exe = which(name)
        r.line("ok" if exe else need, name, (_ver(cmd) if exe and cmd else exe or "not found"))
    from .ingest.render_slides import soffice_bin
    so = soffice_bin()
    r.line("ok" if so else "fail", "LibreOffice", so or "not found (brew install --cask libreoffice)")
    kpse = which("kpsewhich")
    if kpse:
        missing = []
        for pkg, f in STY.items():
            p = subprocess.run([kpse, f], capture_output=True, text=True)
            if not p.stdout.strip():
                missing.append(pkg)
        r.line("ok" if not missing else "fail", "LaTeX packages",
               "all present" if not missing else "missing: " + " ".join(sorted(set(missing))))
    else:
        r.line("fail", "LaTeX packages", "kpsewhich not found (install BasicTeX)")
    try:
        import manim
        r.line("ok", "manim", manim.__version__)
    except Exception as e:
        r.line("fail", "manim", str(e)[:120])
    try:
        import kokoro
        r.line("ok", "kokoro", getattr(kokoro, "__version__", "?"))
    except Exception as e:
        r.line("fail", "kokoro", str(e)[:120])
    total, used, free = shutil.disk_usage(Path.home())
    r.line("ok" if free > 20e9 else "warn", "free disk", f"{free / 1e9:.0f} GB")
    try:
        import psutil
        mem = psutil.virtual_memory().total
        r.line("ok" if mem >= 30e9 else "warn", "memory", f"{mem / 1e9:.0f} GB")
    except Exception:
        pass
    if fetch:
        os.environ["S2V_ALLOW_DOWNLOAD"] = "1"   # voice.set_hf_offline(False) is applied when Kokoro loads
    if render_test:
        _kokoro_test(r)
        _manim_test(r)
        _libreoffice_test(r, so)
    print("doctor: " + ("all required checks passed" if r.ok else "some required checks failed"))
    return r.ok


def _kokoro_test(r: Report):
    try:
        from .voice import synth_kokoro
        a = synth_kokoro("Kokoro speaks offline.", "a", "af_heart", 1.0)
        r.line("ok", "kokoro speaks", f"{len(a) / 24000:.2f} s of audio")
    except Exception as e:
        r.line("fail", "kokoro speaks", f"{str(e)[:160]} (first run: s2v doctor --fetch)")


def _manim_test(r: Report):
    code = (
        "from manim import *\n"
        "class T(Scene):\n"
        "    def construct(self):\n"
        "        self.add(MathTex(r'v_{i,t+1} = \\alpha v_{i,t}'), Text('ok', font='Helvetica Neue').shift(DOWN))\n"
    )
    with tempfile.TemporaryDirectory() as d:
        Path(d, "t.py").write_text(code)
        p = subprocess.run([sys.executable, "-m", "manim", "render", "-ql", "-s", "--media_dir", d, "t.py", "T"],
                           cwd=d, capture_output=True, text=True, timeout=300)
        pngs = list(Path(d).rglob("*.png"))
        r.line("ok" if p.returncode == 0 and pngs else "fail", "manim renders MathTex",
               "" if p.returncode == 0 else (p.stderr or p.stdout).strip().splitlines()[-1][:160])


def _libreoffice_test(r: Report, so: str | None):
    if not so:
        return
    try:
        from pptx import Presentation
        from .ingest.render_slides import pptx_to_pdf
        with tempfile.TemporaryDirectory() as d:
            prs = Presentation()
            s = prs.slides.add_slide(prs.slide_layouts[1])
            s.shapes.title.text = "doctor"
            prs.save(Path(d, "t.pptx"))
            pdf = pptx_to_pdf(Path(d, "t.pptx"), Path(d))
            r.line("ok", "LibreOffice converts PPTX", pdf.name)
    except Exception as e:
        r.line("fail", "LibreOffice converts PPTX", str(e)[:160])
