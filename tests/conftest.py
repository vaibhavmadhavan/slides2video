import shutil
import sys
import warnings
from pathlib import Path

import pytest
import yaml

warnings.filterwarnings("ignore", category=FutureWarning)
sys.path.insert(0, str(Path(__file__).parent / "fixtures"))

from s2v import config  # noqa: E402
from s2v.contracts.style import Style  # noqa: E402

PLAN = {
    "schema_version": 1, "deck": "pso-demo", "approved": None,
    "sections": [
        {"id": "sec01", "title": "Why swarms", "scenes": ["deck_title", "why_swarms"]},
        {"id": "sec02", "title": "How the swarm moves",
         "scenes": ["position_update", "parameter_table", "one_iteration", "swarm_figure"]},
    ],
    "scenes": [
        {"id": "deck_title", "section": "sec01", "slides": [1], "type": "title", "goal": "Know what the lecture covers.",
         "diagram": "none", "custom": False, "camera": [{"move": "WIDE"}]},
        {"id": "why_swarms", "section": "sec01", "slides": [2], "type": "bullet_build",
         "goal": "See why many simple agents can search well.", "diagram": "none", "custom": False},
        {"id": "position_update", "section": "sec02", "slides": [3], "type": "equation_derivation",
         "goal": "See that a particle moves by adding its velocity.", "diagram": "none", "custom": False},
        {"id": "parameter_table", "section": "sec02", "slides": [5], "type": "table_build",
         "goal": "Know the typical parameter values.", "diagram": "none", "custom": False},
        {"id": "one_iteration", "section": "sec02", "slides": [6, 7, 8], "type": "stepper",
         "goal": "Follow one iteration of the algorithm step by step.", "diagram": "none", "custom": False},
        {"id": "swarm_figure", "section": "sec02", "slides": [10], "type": "image_reveal",
         "goal": "See the swarm gather around the best point.", "diagram": "reuse", "custom": False,
         "camera": [{"move": "WIDE"}, {"move": "PUSH IN", "target_hint": "the star"}]},
    ],
    "skipped": [{"slide": 9, "reason": "Reading list"}],
    "lexicon_suggestions": [],
}

SCRIPTS = {
    "sec01": {"schema_version": 1, "section": "sec01", "scenes": {
        "deck_title": {"beats": [{"text": "This lecture is about particle swarm optimisation and swarm intelligence.",
                                  "source": "slide", "slides": [1]}]},
        "why_swarms": {"beats": [
            {"text": "Think of birds searching a field for food.", "source": "slide", "slides": [2]},
            {"text": "Many simple agents share what they find.", "source": "slide", "slides": [2]},
            {"text": "Each particle remembers the best position it has found itself.", "source": "slide", "slides": [2]},
            {"text": "The swarm shares the best position anyone has found so far.", "source": "slide", "slides": [2]},
            {"text": "And none of this needs a gradient.", "source": "slide", "slides": [2]}]}},
        "lexicon_suggestions": [], "notes_to_operator": []},
    "sec02": {"schema_version": 1, "section": "sec02", "scenes": {
        "position_update": {"beats": [
            {"text": "Moving a particle is the simple part of the algorithm.", "source": "added", "why": "bridge", "slides": [3]},
            {"text": "The new position is the old position plus the new velocity.", "source": "slide", "slides": [3]},
            {"text": "So x at the next step is x now, plus v at the next step.", "source": "slide", "slides": [3]},
            {"text": "Each particle moves by its new velocity at every step.", "source": "slide", "slides": [3]}]},
        "parameter_table": {"beats": [
            {"text": "Three settings control how a particle behaves.", "source": "slide", "slides": [5]},
            {"text": "The inertia weight w is usually about zero point seven.", "source": "slide", "slides": [5]},
            {"text": "The cognitive weight c one is usually about one point five.", "source": "slide", "slides": [5]}]},
        "one_iteration": {"beats": [
            {"text": "One iteration of the algorithm has four steps.", "source": "slide", "slides": [6]},
            {"text": "First we evaluate every particle, then update each personal best.", "source": "slide", "slides": [6]},
            {"text": "Next the swarm updates its global best.", "source": "slide", "slides": [7]},
            {"text": "Finally every particle moves to its new position.", "source": "slide", "slides": [8]}]},
        "swarm_figure": {"beats": [
            {"text": "Here is a swarm in motion, shown as two groups of particles.", "source": "slide", "slides": [10]},
            {"text": "The particles gather around the best point found so far.", "source": "slide", "slides": [10]},
            {"text": "That best point is what every particle is pulled towards.", "source": "slide", "slides": [10]}]}},
        "lexicon_suggestions": [{"word": "c1", "say": "c one"}], "notes_to_operator": []},
}


@pytest.fixture
def style() -> Style:
    return Style.model_validate(yaml.safe_load((config.CONFIG_DIR / "style.yaml").read_text()))


@pytest.fixture(scope="session")
def decks(tmp_path_factory):
    from make_decks import make_pdf, make_pptx
    d = tmp_path_factory.mktemp("decks")
    return {"pptx": make_pptx(d / "pso-demo.pptx"), "pdf": make_pdf(d / "gd-demo.pdf")}


@pytest.fixture(scope="session")
def ingested(tmp_path_factory, decks):
    """A workspace with the synthetic PPTX ingested and digested (built once per session)."""
    from s2v.digest import run_digest
    from s2v.ingest import run_ingest
    from s2v.workspace import Workspace
    root = tmp_path_factory.mktemp("work")
    ws = Workspace("pso-demo", root=root)
    ws.init(decks["pptx"])
    run_ingest(ws)
    run_digest(ws)
    return ws


@pytest.fixture
def ws(ingested, tmp_path):
    """A private copy of the ingested workspace, so tests may change it."""
    from s2v.workspace import Workspace
    shutil.copytree(ingested.root, tmp_path / "pso-demo")
    return Workspace("pso-demo", root=tmp_path)


@pytest.fixture
def planned(ws):
    """Workspace with plan approved and scripts merged into plan.yaml."""
    from s2v.plan import approve_gate1
    from s2v.script import merge_scripts
    from s2v.util import atomic_write_yaml
    atomic_write_yaml(ws.plan_path, PLAN)
    approve_gate1(ws)
    ws.script_dir.mkdir(parents=True, exist_ok=True)
    for sec, data in SCRIPTS.items():
        atomic_write_yaml(ws.script_dir / f"{sec}.yaml", data)
    merge_scripts(ws)
    return ws


def has_manim() -> bool:
    try:
        import manim  # noqa: F401
        return True
    except Exception:
        return False


def has_latex() -> bool:
    return shutil.which("latex") is not None
