"""`s2v drive`: run the whole loop from Python, with each Claude role as one direct `claude -p` call.

Option B in `planning_docs/status.md` §3. There is no orchestrator session: Python decides every step (as
`s2v next` does) and launches each role itself, with the role's own prompt as the system prompt, only the
tools it needs, and only the validator commands pre-approved. A direct call carries about 5k tokens of fixed
overhead against about 20k for a subagent spawned from an orchestrator session, and no orchestrator tokens.

Usage comes from the CLI's JSON result, so tokens are recorded exactly (see `config.CACHE_READ_WEIGHT`).
When a call hits the Claude usage limit, the run pauses until the limit resets and then resumes
(`budgets.pause_on_usage_limit`), or stops with `STOP usage limit` so a later run continues from disk.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from . import config
from .util import S2VError

AGENTS_DIR = config.REPO_ROOT / ".claude" / "agents"

# The only commands a role may run. Write and Read are the file tools; nothing else is reachable, and
# `dontAsk` refuses (rather than prompts for) anything not listed, so a headless call never hangs.
ROLE_TOOLS = "Read,Write,Edit,Bash"
ROLE_ALLOWED = ["Read", "Write", "Edit", "Bash(s2v validate:*)", "Bash(s2v check-script:*)", "Bash(s2v lint:*)"]
CALL_TIMEOUT = 45 * 60
MAX_PAUSE_SECONDS = 6 * 3600
DEFAULT_PAUSE_SECONDS = 30 * 60

LIMIT_RE = re.compile(r"usage limit|limit reached|hit your (?:usage )?limit|out of (?:extra )?usage|rate.?limit",
                      re.I)


@dataclass
class AgentDef:
    name: str
    model: str
    effort: str | None
    prompt: str


@dataclass
class CallResult:
    unit: str
    model: str
    status: str = "failed"
    retries: int = 0
    note: str = ""
    tokens: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cache_read: int = 0
    seconds: float = 0.0
    limit_wait: float | None = None        # set when the call hit the usage limit (seconds until reset)
    error: str | None = None               # the call itself could not run (not a role failure)
    denials: list[str] = field(default_factory=list)


def agent_def(name: str) -> AgentDef:
    p = AGENTS_DIR / f"{name}.md"
    if not p.exists():
        raise S2VError(f"no agent definition {p}")
    text = p.read_text()
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if not m:
        raise S2VError(f"{p}: missing frontmatter")
    front = dict(re.findall(r"^(\w+):\s*(.*)$", m.group(1), re.M))
    return AgentDef(name, front.get("model", "sonnet").strip(), (front.get("effort") or "").strip() or None,
                    m.group(2).strip())


def role_prompt(brief: Path | str) -> str:
    """`Brief: <path>` plus the brief's text, which saves the role a turn spent reading the file."""
    p = Path(brief)
    if not p.exists():
        return f"Brief: {brief}"
    return (f"Brief: {brief}\n\nThe brief's full text follows, so you do not need to read that file.\n\n"
            + p.read_text())


def claude_argv(agent: AgentDef, brief: Path | str, model: str) -> list[str]:
    argv = ["claude", "-p", role_prompt(brief), "--model", model, "--system-prompt", agent.prompt,
            "--tools", ROLE_TOOLS, "--allowedTools", *ROLE_ALLOWED, "--permission-mode", "dontAsk",
            "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
            "--output-format", "json"]
    if agent.effort:
        argv += ["--effort", agent.effort]
    return argv


def role_env() -> dict:
    """This interpreter's bin dir first on PATH, so `s2v` resolves for the role without a venv."""
    bindir = str(Path(sys.executable).parent)
    return {**os.environ, "PATH": bindir + os.pathsep + os.environ.get("PATH", ""),
            "S2V_WORK": str(config.WORK_ROOT)}


def parse_return(text: str) -> tuple[str | None, int, str]:
    """The role's return block: STATUS / OUTPUT / RETRIES / NOTE."""
    st = re.search(r"STATUS:\s*(ok|failed|needs_operator)", text or "")
    rt = re.search(r"RETRIES:\s*(\d+)", text or "")
    nt = re.search(r"NOTE:\s*(.+)", text or "")
    return (st.group(1) if st else None, int(rt.group(1)) if rt else 0,
            nt.group(1).strip().strip("<>") if nt else "")


def usage_tokens(usage: dict) -> tuple[int, int, int, int]:
    """(tokens_in, tokens_out, cache_read, budget tokens) from the CLI's summed usage."""
    tin = int(usage.get("input_tokens") or 0) + int(usage.get("cache_creation_input_tokens") or 0)
    tout = int(usage.get("output_tokens") or 0)
    cr = int(usage.get("cache_read_input_tokens") or 0)
    return tin, tout, cr, tin + tout + round(cr * config.CACHE_READ_WEIGHT)


def limit_wait_seconds(text: str, now: datetime | None = None) -> float | None:
    """Seconds until the usage limit resets, if `text` reports a usage limit; None otherwise.
    Understands `…|<epoch>` and `resets 3pm` / `resets at 3:30 pm`; otherwise waits DEFAULT_PAUSE_SECONDS."""
    if not text or not LIMIT_RE.search(text):
        return None
    now = now or datetime.now()
    m = re.search(r"\|(\d{10})\b", text)
    if m:
        return max(60.0, int(m.group(1)) - now.timestamp() + 60)
    m = re.search(r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*([ap]m)?", text, re.I)
    if m:
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        ap = (m.group(3) or "").lower()
        if ap == "pm" and h < 12:
            h += 12
        if ap == "am" and h == 12:
            h = 0
        if h < 24 and mi < 60:
            t = now.replace(hour=h, minute=mi, second=0, microsecond=0)
            if t <= now:
                t += timedelta(days=1)
            return (t - now).total_seconds() + 60
    return float(DEFAULT_PAUSE_SECONDS)


def run_role(agent_name: str, brief: str, unit: str, model: str | None, runner=subprocess.run) -> CallResult:
    """One direct role call. `runner` is injectable for tests."""
    agent = agent_def(agent_name)
    model = model or agent.model
    res = CallResult(unit=unit, model=model)
    if not shutil.which("claude") and runner is subprocess.run:
        res.error = "the `claude` CLI is not on PATH"
        return res
    t0 = time.time()
    try:
        p = runner(claude_argv(agent, brief, model), cwd=config.REPO_ROOT, capture_output=True, text=True,
                   env=role_env(), timeout=CALL_TIMEOUT)
    except subprocess.TimeoutExpired:
        res.error = f"timed out after {CALL_TIMEOUT // 60} min"
        return res
    res.seconds = time.time() - t0
    out, err = p.stdout or "", p.stderr or ""
    try:
        data = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
    except (json.JSONDecodeError, IndexError):
        data = {}
    text = str(data.get("result") or "")
    if data.get("usage"):
        res.tokens_in, res.tokens_out, res.cache_read, res.tokens = usage_tokens(data["usage"])
    if data.get("is_error") or p.returncode != 0 or not data:
        wait = limit_wait_seconds(" ".join([text, out[-2000:], err[-2000:]]))
        if wait is not None:
            res.limit_wait = wait
            return res
        res.error = (text or err or out or f"exit code {p.returncode}").strip()[:400]
        return res
    res.denials = sorted({str(d.get("tool_input", {}).get("command") or d.get("tool_name"))
                          for d in data.get("permission_denials") or []})
    status, retries, note = parse_return(text)
    res.status = status or "failed"
    res.retries = retries
    parts = [note] if note else []
    if status is None:
        parts.append("no return block: " + text.strip()[-160:])
    if res.denials:
        parts.append("refused: " + ", ".join(res.denials)[:160])
    parts.append(f"turns={data.get('num_turns')} cache_read={res.cache_read}")
    res.note = "; ".join(parts)
    return res


def _spawn_items(lines: list[str]) -> list[tuple[str, str, str, str | None]]:
    out = []
    for line in lines:
        parts = line.split()
        kv = dict(p.split("=", 1) for p in parts[3:] if "=" in p)
        out.append((parts[1], parts[2], kv["unit"], kv.get("model")))
    return out


def drive(ws, wait_on_limit: bool | None = None, log=print, runner=subprocess.run, sleep=time.sleep,
          auto_approve: bool = False) -> int:
    """Runs RUN steps and role calls until a GATE, STOP or DONE. Returns 0 at a gate or DONE, 1 otherwise.

    With auto_approve, each gate is approved as-is (Gate 2 keeps the original narration) and the run goes on to
    DONE. A gate that comes back after it was auto-approved stops the run, so nothing loops."""
    from .cli import _dispatch, approve_gate
    from .orchestrator import next_step, record
    style = ws.style()
    if wait_on_limit is None:
        wait_on_limit = style.budgets.pause_on_usage_limit
    paused = 0.0
    seen: dict[tuple, int] = {}
    approved: set[str] = set()
    for _ in range(500):
        step = next_step(ws)
        if step.kind == "RUN":
            log(step.render())
            rc = _dispatch(step.command)
            if rc not in (0, None) and step.command[2] not in ("render",):
                log(f"STOP command failed: s2v {' '.join(step.command)}")
                return 1
            continue
        if step.kind == "GATE" and auto_approve:
            n = step.lines[0].split()[1]
            if n not in approved:
                approved.add(n)
                log(step.lines[0] + " (auto-approve)")
                if approve_gate(ws, f"gate{n}") != 0:
                    log(f"STOP auto-approve failed at gate {n}")
                    return 1
                continue
            log(f"STOP gate {n} came back after auto-approval; look at it by hand")
            log(Path(step.lines[0].split()[2]).read_text())
            return 1
        if step.kind != "SPAWN":
            log(step.render())
            if step.kind == "GATE":
                log(Path(step.lines[0].split()[2]).read_text())
            return 0 if step.kind in ("GATE", "DONE") else 1
        items = _spawn_items(step.lines)
        key = tuple(sorted((u, m or "") for _, _, u, m in items))
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 3:
            log(f"STOP no progress: the same role calls came back {seen[key]} times: {', '.join(k[0] for k in key)}")
            return 1
        for line in step.lines:
            log(line)
        with ThreadPoolExecutor(max_workers=max(1, len(items))) as ex:
            results = list(ex.map(lambda it: run_role(it[0], it[1], it[2], it[3], runner=runner), items))
        limit = None
        for r in results:
            if r.limit_wait is not None:
                limit = max(limit or 0, r.limit_wait)
                log(f"  {r.unit}: usage limit reached")
                continue
            if r.error:
                log(f"  {r.unit}: call failed: {r.error}")
                continue
            msg = record(ws, r.unit, r.status, r.retries, r.tokens, model=r.model, tokens_in=r.tokens_in,
                         tokens_out=r.tokens_out, note=r.note or None)
            log(f"  {r.unit} ({r.model}, {r.tokens} tokens, {r.seconds:.0f} s): {msg}")
        errors = [r for r in results if r.error]
        if errors:
            log(f"STOP claude call failed for {errors[0].unit}: {errors[0].error}")
            return 1
        if limit is not None:
            if not wait_on_limit or paused + limit > MAX_PAUSE_SECONDS:
                log("STOP usage limit: the Claude usage limit was reached. All state is on disk; run "
                    f"`s2v drive --deck {ws.deck}` again after it resets.")
                return 1
            until = datetime.now() + timedelta(seconds=limit)
            log(f"PAUSE usage limit: waiting until {until:%H:%M} ({limit / 60:.0f} min), then resuming")
            sleep(limit)
            paused += limit
            seen.pop(key, None)
    log("STOP too many steps")
    return 1


def revise_plan(ws, notes: str, log=print, runner=subprocess.run) -> int:
    """Gate 1 planner revision as one direct call; the plan goes back to Gate 1."""
    from .brief import brief_planner
    from .contracts.runtime import Unit
    from .orchestrator import record
    brief = brief_planner(ws, notes=notes)
    st = ws.state()
    st.units["plan"] = Unit(status="spawned", brief=str(brief), spawned_at=time.time())
    ws.save_state(st)
    r = run_role("s2v-planner", str(brief), "plan", None, runner=runner)
    if r.limit_wait is not None:
        log("STOP usage limit: try the revision again after the limit resets")
        return 1
    if r.error:
        log(f"STOP claude call failed: {r.error}")
        return 1
    log(f"plan ({r.model}, {r.tokens} tokens): " + record(ws, "plan", r.status, r.retries, r.tokens, model=r.model,
                                                          tokens_in=r.tokens_in, tokens_out=r.tokens_out,
                                                          note=r.note or None))
    return 0
