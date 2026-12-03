"""Subprocess entry: python -m s2v.templates.runner <context.json>

Renders one scene (or runs it in lint mode) with the settings in the context. On failure the last
stderr line is a JSON object {"s2v_error": {"kind": ..., "message": ...}} for the repair ladder.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import traceback
from pathlib import Path


def classify(exc: BaseException) -> str:
    from s2v.helpers import TimingError
    msg = str(exc).lower()
    if isinstance(exc, TimingError):
        return "timing"
    if "latex" in msg or "dvi" in msg or "tex_to_svg" in msg or ".tex" in msg:
        return "latex"
    return "exception"


def load_class(ctx: dict):
    spec = ctx["spec"]
    if spec["type"] == "custom":
        path = ctx["custom_module"]
        modspec = importlib.util.spec_from_file_location(f"s2v_custom_{ctx['scene']}", path)
        mod = importlib.util.module_from_spec(modspec)
        modspec.loader.exec_module(mod)
        return getattr(mod, spec["class"])
    from s2v.templates.spec_scene import SpecScene
    return SpecScene


def main(ctx_path: str) -> int:
    ctx = json.loads(Path(ctx_path).read_text())
    os.environ["S2V_SCENE_CONTEXT"] = ctx_path
    from manim import config, tempconfig
    mode = ctx["mode"]
    media = Path(ctx["media_dir"])
    opts = {
        "pixel_width": ctx["pixel_width"], "pixel_height": ctx["pixel_height"], "frame_rate": ctx["fps"],
        "media_dir": str(media), "disable_caching": True, "verbosity": "ERROR", "progress_bar": "none",
        "output_file": ctx["scene"], "write_to_movie": mode != "lint", "dry_run": mode == "lint",
        "background_color": ctx["style"]["palette"]["background"], "format": "mp4",
    }
    try:
        with tempconfig(opts):
            cls = load_class(ctx)
            scene = cls(skip_animations=(mode == "lint"))
            scene.render()
            if mode != "lint":
                src = Path(scene.renderer.file_writer.movie_file_path)
                out = Path(ctx["out"])
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(out))
    except BaseException as e:  # noqa: BLE001 - every failure is reported to the ladder
        traceback.print_exc()
        print(json.dumps({"s2v_error": {"kind": classify(e), "message": f"{type(e).__name__}: {str(e)[:600]}"}}),
              file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
