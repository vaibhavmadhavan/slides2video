"""Acceptance (requirements.md §8, agentic_plan.md M5/M6): the PSO deck and the Ch7 PDF each produce a complete
video with real Claude roles, within the deck budget.

These use real Claude usage and the private decks in tests/corpus/ (gitignored, listed in corpus.yaml), so
they run only when asked:  S2V_ACCEPTANCE=1 .venv/bin/pytest -m acceptance
The test acts as the operator and approves both gates as they come; review the outputs by hand afterwards.
"""
import os
import shutil
from pathlib import Path

import pytest
import yaml

from conftest import has_manim

CORPUS = Path(__file__).parent / "corpus.yaml"
DECKS = {d["id"]: d for d in yaml.safe_load(CORPUS.read_text())["decks"]}

pytestmark = [pytest.mark.acceptance,
              pytest.mark.skipif(os.environ.get("S2V_ACCEPTANCE") != "1", reason="set S2V_ACCEPTANCE=1 to run"),
              pytest.mark.skipif(not shutil.which("claude"), reason="needs the claude CLI"),
              pytest.mark.skipif(not has_manim(), reason="needs manim")]


@pytest.mark.parametrize("deck_id", ["P01", "D01"])
def test_deck_produces_complete_video(deck_id, tmp_path, monkeypatch):
    from s2v import cli, config
    from s2v.assemble import measure_sync
    from s2v.drive import drive
    from s2v.workspace import Workspace
    src = Path(__file__).parent.parent / DECKS[deck_id]["file"]
    if not src.exists():
        pytest.skip(f"{src} is not in tests/corpus/")
    root = Path(os.environ.get("S2V_ACCEPTANCE_WORK") or tmp_path)
    monkeypatch.setattr(config, "WORK_ROOT", root)
    ws = Workspace(f"acc-{deck_id.lower()}", root=root)
    if not ws.exists():
        ws.init(src)
    logs: list[str] = []
    for _ in range(6):
        rc = drive(ws, wait_on_limit=True, log=logs.append)
        last = [l for l in logs if l.split(" ", 1)[0] in ("GATE", "DONE", "STOP")][-1]
        if last.startswith("GATE"):
            n = last.split()[1]
            assert cli.main(["--deck", ws.deck, "approve", f"gate{n}"]) == 0, "\n".join(logs[-20:])
            continue
        assert rc == 0 and last.startswith("DONE"), "\n".join(logs[-30:])
        break
    assert ws.p("final", "video.mp4").exists()
    assert ws.p("final", "chapters.txt").read_text().strip()
    assert ws.review_md.exists()
    assert measure_sync(ws)["pass"]
    st = ws.state()
    assert st.budget.deck_tokens_used <= ws.style().budgets.deck_tokens
