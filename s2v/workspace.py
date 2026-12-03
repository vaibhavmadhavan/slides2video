"""work/<deck>/ layout (data_contracts.md §2) and typed loaders."""
from __future__ import annotations

import re
from pathlib import Path

from . import config
from .contracts import Deck, Durations, Lexicon, Plan, State, Style
from .util import S2VError, atomic_write_json, atomic_write_yaml, copy_file, read_json, read_yaml, sha256_file, slugify

DECK_ID = re.compile(r"^[a-z0-9-]{3,40}$")


def deck_id_from_path(path: Path) -> str:
    return slugify(path.stem)


class Workspace:
    def __init__(self, deck: str, root: Path | None = None):
        if not DECK_ID.match(deck):
            raise S2VError(f"deck id {deck!r} must match {DECK_ID.pattern}")
        self.deck = deck
        self.root = Path(root or config.WORK_ROOT) / deck

    # ------------------------------------------------------------ paths
    def p(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    @property
    def input_dir(self): return self.p("input")
    @property
    def style_path(self): return self.p("style.yaml")
    @property
    def lexicon_path(self): return self.p("lexicon.yaml")
    @property
    def state_path(self): return self.p("state.json")
    @property
    def deck_json(self): return self.p("ingest", "deck.json")
    @property
    def coverage_md(self): return self.p("ingest", "coverage.md")
    @property
    def slides_dir(self): return self.p("ingest", "slides")
    @property
    def thumbs_dir(self): return self.p("ingest", "thumbs")
    @property
    def images_dir(self): return self.p("ingest", "images")
    @property
    def vision_dir(self): return self.p("ingest", "vision")
    @property
    def digest_md(self): return self.p("digest.md")
    @property
    def plan_path(self): return self.p("plan.yaml")
    @property
    def script_dir(self): return self.p("script")
    @property
    def briefs_dir(self): return self.p("briefs")
    @property
    def audio_dir(self): return self.p("audio")
    @property
    def durations_path(self): return self.p("durations.json")
    @property
    def specs_dir(self): return self.p("specs")
    @property
    def prefill_dir(self): return self.p("specs", ".prefill")
    @property
    def scenes_dir(self): return self.p("scenes")
    @property
    def lint_dir(self): return self.p("lint")
    @property
    def draft_dir(self): return self.p("draft")
    @property
    def contact_dir(self): return self.p("contact")
    @property
    def review_dir(self): return self.p("review")
    @property
    def review_md(self): return self.p("review.md")
    @property
    def final_dir(self): return self.p("final")
    @property
    def metrics_csv(self): return self.p("metrics.csv")
    @property
    def cache_dir(self): return self.p(".cache")
    @property
    def manifest_path(self): return self.p(".cache", "manifest.json")

    def slide_png(self, idx: int) -> Path: return self.slides_dir / f"{idx:03d}.png"
    def slide_thumb(self, idx: int) -> Path: return self.thumbs_dir / f"{idx:03d}.jpg"
    def spec_path(self, scene: str) -> Path: return self.specs_dir / f"{scene}.yaml"
    def prefill_path(self, scene: str) -> Path: return self.prefill_dir / f"{scene}.yaml"
    def lint_path(self, scene: str) -> Path: return self.lint_dir / f"{scene}.json"
    def scene_py(self, scene: str) -> Path: return self.scenes_dir / f"{scene}.py"
    def script_path(self, section: str) -> Path: return self.script_dir / f"{section}.yaml"
    def brief_path(self, role: str, unit: str) -> Path: return self.briefs_dir / f"{role}__{unit}.md"
    def rel(self, path: Path) -> str: return str(Path(path).resolve().relative_to(self.root.resolve()))

    # ------------------------------------------------------------ init
    def exists(self) -> bool:
        return self.state_path.exists()

    def init(self, source: Path) -> None:
        source = Path(source)
        if source.suffix.lower() not in (".pptx", ".pdf"):
            raise S2VError(f"{source.name}: only .pptx and .pdf decks are supported (F1)")
        if not source.exists():
            raise S2VError(f"{source} does not exist")
        self.root.mkdir(parents=True, exist_ok=True)
        dst = self.input_dir / source.name
        for old in self.input_dir.glob("*") if self.input_dir.exists() else []:
            if old.name != source.name:
                old.unlink()
        if not dst.exists() or sha256_file(dst) != sha256_file(source):
            copy_file(source, dst)
            dst.chmod(0o444)
        if not self.style_path.exists():
            copy_file(config.CONFIG_DIR / "style.yaml", self.style_path)
        if not self.lexicon_path.exists():
            atomic_write_yaml(self.lexicon_path, {"schema_version": 1, "entries": {}})
        if not self.state_path.exists():
            self.save_state(State(deck=self.deck))

    def input_file(self) -> Path:
        files = [f for f in self.input_dir.glob("*") if f.suffix.lower() in (".pptx", ".pdf")]
        if not files:
            raise S2VError(f"no input deck in {self.input_dir}; run `s2v init <file>`")
        return files[0]

    # ------------------------------------------------------------ loaders
    def style(self) -> Style:
        return Style.model_validate(read_yaml(self.style_path)) if self.style_path.exists() else Style()

    def lexicon(self) -> Lexicon:
        glob = Lexicon.model_validate(read_yaml(config.CONFIG_DIR / "lexicon.yaml"))
        if self.lexicon_path.exists():
            local = Lexicon.model_validate(read_yaml(self.lexicon_path))
            glob.entries.update(local.entries)
        return glob

    def deck_data(self) -> Deck:
        if not self.deck_json.exists():
            raise S2VError("deck.json missing; run `s2v ingest`")
        return Deck.model_validate(read_json(self.deck_json))

    def save_deck(self, deck: Deck) -> None:
        atomic_write_json(self.deck_json, deck.model_dump(mode="json"))

    def plan(self) -> Plan:
        if not self.plan_path.exists():
            raise S2VError("plan.yaml missing; the planner has not run")
        return Plan.model_validate(read_yaml(self.plan_path))

    def save_plan(self, plan: Plan) -> None:
        atomic_write_yaml(self.plan_path, plan_to_yaml(plan))

    def durations(self) -> Durations | None:
        if not self.durations_path.exists():
            return None
        return Durations.model_validate(read_json(self.durations_path))

    def state(self) -> State:
        if not self.state_path.exists():
            return State(deck=self.deck)
        return State.model_validate(read_json(self.state_path))

    def save_state(self, state: State) -> None:
        atomic_write_json(self.state_path, state.model_dump(mode="json"))


def plan_to_yaml(plan: Plan) -> dict:
    d = plan.model_dump(mode="json", by_alias=True, exclude_none=False)
    for sc in d["scenes"]:
        for k in ("notes_for_writer", "fallback"):
            if sc.get(k) is None:
                sc.pop(k, None)
        if not sc["continuity"].get("uses"):
            sc["continuity"] = {}
        for b in sc["beats"]:
            if b.get("why") is None:
                b.pop("why", None)
        for c in sc["camera"]:
            if c.get("target_hint") is None:
                c.pop("target_hint", None)
        for u in sc["continuity"].get("uses", []):
            if u.get("as") is None:
                u.pop("as", None)
    return d


def find_workspace(deck: str | None) -> Workspace:
    if deck:
        return Workspace(deck)
    root = config.WORK_ROOT
    decks = sorted(p.name for p in root.glob("*") if (p / "state.json").exists()) if root.exists() else []
    if len(decks) == 1:
        return Workspace(decks[0])
    if not decks:
        raise S2VError("no workspace found; run `s2v init <deck file>`")
    raise S2VError(f"several decks in {root}; pass --deck (one of: {', '.join(decks)})")
