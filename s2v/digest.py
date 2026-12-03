"""S2 digest: deck.json -> digest.md (data_contracts.md §3.3). Code only, no summarising."""
from __future__ import annotations

from . import config
from .cache import Manifest
from .contracts.deck import Deck, Slide
from .util import atomic_write_text, estimate_tokens, hash_obj, truncate_words


def slide_entry(s: Slide) -> str:
    flags = ", ".join(s.flags) if s.flags else "-"
    group = s.step_group or s.repeat_group
    head = f"## {s.idx} {s.title or '(untitled)'}   [flags: {flags}]" + (f" [group: {group}]" if group else "")
    lines = [head]
    top = [t for t in s.text if t.level == 0] or s.text
    for t in top[:config.DIGEST_BULLETS]:
        mark = " (vision)" if t.source == "vision" else ""
        lines.append(f"- {truncate_words(t.text, config.DIGEST_BULLET_WORDS)}{mark}")
    extra = len(s.text) - min(len(top), config.DIGEST_BULLETS)
    if extra > 0:
        lines.append(f"- (+{extra} more lines)")
    for e in s.equations:
        tex = e.latex if len(e.latex) <= config.DIGEST_EQ_CHARS else e.latex[:config.DIGEST_EQ_CHARS] + " …"
        mark = " (vision)" if e.source == "vision" else ""
        bad = " (does not compile)" if e.compiles is False else ""
        lines.append(f"eq {e.id}: {tex}{mark}{bad}")
    for t in s.tables:
        cols = len(t.rows[0]) if t.rows else 0
        head_row = " | ".join(t.rows[0])[:80] if t.rows else ""
        lines.append(f"table {t.id}: {len(t.rows)}x{cols}: {head_row}")
    for im in s.images:
        if im.description:
            lines.append(f"figure {im.id}: {truncate_words(im.description, 25)} (vision)")
        elif im.kind != "picture":
            lines.append(f"{im.kind} {im.id}")
    if s.notes:
        lines.append(f"notes: {truncate_words(s.notes, config.DIGEST_NOTES_WORDS)}")
    return "\n".join(lines)


def build_digest(deck: Deck) -> tuple[str, list[tuple[int, int]]]:
    vis = deck.visible()
    hidden = len(deck.slides) - len(vis)
    parts = [f"# {deck.title} ({len(deck.slides)} slides, {hidden} hidden)"]
    over = []
    for s in vis:
        e = slide_entry(s)
        tok = estimate_tokens(e)
        if tok > config.DIGEST_SLIDE_TOKENS:
            over.append((s.idx, tok))
        parts.append(e)
    return "\n\n".join(parts) + "\n", over


def digest_key(deck: Deck) -> str:
    return Manifest.key(config.DIGEST_VERSION, [s.model_dump(mode="json") for s in deck.slides] + [deck.title])


def run_digest(ws, force: bool = False) -> tuple[str, list[tuple[int, int]]]:
    deck = ws.deck_data()
    man = Manifest(ws)
    key = digest_key(deck)
    if not force and man.fresh("S2/digest", key):
        return "cached", []
    text, over = build_digest(deck)
    atomic_write_text(ws.digest_md, text)
    man.put("S2/digest", key, [ws.rel(ws.digest_md)], digest_hash=hash_obj(text))
    man.save()
    return "ok", over


def digest_slice(ws, slides: list[int]) -> str:
    deck = ws.deck_data()
    out = []
    for idx in slides:
        try:
            s = deck.slide(idx)
        except KeyError:
            continue
        if not s.hidden:
            out.append(slide_entry(s))
    return "\n\n".join(out)
