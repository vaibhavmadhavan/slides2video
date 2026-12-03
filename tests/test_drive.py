"""Option B: `s2v drive` launches roles directly; batching; record trusts validators over claims."""
import json
import subprocess
from datetime import datetime

import yaml

from conftest import PLAN, SCRIPTS
from s2v import config
from s2v.drive import (agent_def, claude_argv, drive, limit_wait_seconds, parse_return, run_role,
                       usage_tokens)
from s2v.orchestrator import chunk_by_cost, next_step, record
from s2v.util import atomic_write_yaml


def fake_claude(result: str, usage=None, is_error=False, rc=0, write=None, denials=()):
    """A stand-in for subprocess.run(["claude", ...]) that optionally writes files first."""
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        if write:
            write(argv)
        out = {"type": "result", "is_error": is_error, "result": result, "num_turns": 3,
               "usage": usage or {"input_tokens": 10, "cache_creation_input_tokens": 5000,
                                  "cache_read_input_tokens": 20000, "output_tokens": 800},
               "permission_denials": [{"tool_name": "Bash", "tool_input": {"command": c}} for c in denials]}
        return subprocess.CompletedProcess(argv, rc, json.dumps(out), "")
    run.calls = calls
    return run


OK = "STATUS: ok\nOUTPUT: x\nRETRIES: 1"


def test_agent_def_and_argv():
    a = agent_def("s2v-scriptwriter")
    assert a.model == "sonnet" and a.effort == "medium" and "return protocol" in a.prompt.lower()
    argv = claude_argv(a, "/w/b.md", "opus")
    assert argv[:3] == ["claude", "-p", "Brief: /w/b.md"]          # missing file: the path alone
    assert argv[argv.index("--model") + 1] == "opus"
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
    assert "Bash(s2v check-script:*)" in argv and "Agent" not in argv[argv.index("--tools") + 1]
    assert agent_def("s2v-planner").model == "sonnet"


def test_parse_return_and_usage():
    assert parse_return("STATUS: needs_operator\nRETRIES: 2\nNOTE: refused") == ("needs_operator", 2, "refused")
    assert parse_return("nothing") == (None, 0, "")
    tin, tout, cr, total = usage_tokens({"input_tokens": 10, "cache_creation_input_tokens": 5000,
                                         "cache_read_input_tokens": 20000, "output_tokens": 800})
    assert (tin, tout, cr) == (5010, 800, 20000)
    assert total == 5010 + 800 + round(20000 * config.CACHE_READ_WEIGHT)


def test_limit_wait_parsing():
    now = datetime(2026, 12, 2, 13, 0)
    assert limit_wait_seconds("all good", now) is None
    assert limit_wait_seconds(f"Claude AI usage limit reached|{int(now.timestamp()) + 3600}", now) == 3660
    assert abs(limit_wait_seconds("You've hit your limit · resets 3pm", now) - 7260) < 1
    assert limit_wait_seconds("usage limit reached", now) == 30 * 60


def test_chunk_by_cost():
    cost = {"a": 5, "b": 5, "c": 5, "d": 5}
    assert chunk_by_cost(list(cost), cost, 100) == [["a", "b", "c", "d"]]
    assert chunk_by_cost(list(cost), cost, 12) == [["a", "b"], ["c", "d"]]
    assert chunk_by_cost(["a"], {"a": 500}, 10) == [["a"]]


def test_scripts_batched_in_one_call(ws):
    from s2v.plan import approve_gate1
    atomic_write_yaml(ws.plan_path, PLAN)
    approve_gate1(ws)
    st = ws.state()
    st.extra["plan_digest_hash"] = None
    ws.save_state(st)
    step = next_step(ws)
    assert step.kind == "SPAWN" and len(step.lines) == 1, step.render()
    assert "unit=script/sec01+sec02" in step.lines[0]
    brief = step.lines[0].split()[2]
    text = open(brief).read()
    assert "Section sec01" in text and "Section sec02" in text and "--section sec01,sec02" in text


def _planned_for_script(ws):
    from s2v.plan import approve_gate1
    atomic_write_yaml(ws.plan_path, PLAN)
    approve_gate1(ws)
    step = next_step(ws)
    return step.lines[0].split()[2]


def test_record_promotes_valid_outputs_and_splits_batches(ws):
    _planned_for_script(ws)
    ws.script_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_yaml(ws.script_path("sec01"), SCRIPTS["sec01"])
    bad = json.loads(json.dumps(SCRIPTS["sec02"]))
    bad["scenes"]["parameter_table"]["beats"][0]["text"] = "Too short."
    atomic_write_yaml(ws.script_path("sec02"), bad)
    # the role said needs_operator (say a validator was refused), but it wrote both files in this attempt
    res = record(ws, "script/sec01+sec02", "needs_operator", 0, 1000)
    st = ws.state()
    assert res.startswith("failed")
    assert st.units["script/sec01"].status == "ok"            # its own check passed
    assert st.units["script/sec02"].status == "failed"        # escalates on its own next time
    assert "script/sec01+sec02" not in st.units
    step = next_step(ws)
    assert step.kind == "SPAWN" and "unit=script/sec02 model=opus" in step.lines[0], step.render()


def test_record_promotes_when_all_valid(ws):
    _planned_for_script(ws)
    ws.script_dir.mkdir(parents=True, exist_ok=True)
    for sec in ("sec01", "sec02"):
        atomic_write_yaml(ws.script_path(sec), SCRIPTS[sec])
    res = record(ws, "script/sec01+sec02", "needs_operator", 0, 1000, note="validator refused")
    assert res == "ok"
    st = ws.state()
    assert st.units["script/sec01"].status == st.units["script/sec02"].status == "ok"
    assert "outputs pass validation" in st.units["script/sec01"].note


def test_record_keeps_needs_operator_without_fresh_outputs(ws):
    _planned_for_script(ws)
    res = record(ws, "script/sec01+sec02", "needs_operator", 0, 1000, note="slides contradict")
    assert res == "needs_operator"
    assert next_step(ws).kind == "STOP"


def test_drive_runs_roles_and_stops_at_gate(ws):
    def write(argv):
        brief = argv[2].splitlines()[0].split(" ", 1)[1]
        assert "## Task" in argv[2]                                 # the brief text is inline
        if "planner" in brief:
            ws.plan_path.write_text(yaml.safe_dump(PLAN, sort_keys=False))
    run = fake_claude(OK, write=write)
    logs = []
    rc = drive(ws, wait_on_limit=False, log=logs.append, runner=run)
    assert rc == 0 and any(l.startswith("GATE 1") for l in logs), logs
    assert len(run.calls) == 1 and run.calls[0][run.calls[0].index("--model") + 1] == "sonnet"
    st = ws.state()
    assert st.units["plan"].status == "ok"
    assert st.budget.deck_tokens_used == 5010 + 800 + 2000
    rows = (ws.metrics_csv).read_text()
    assert "planner" in rows and "cache_read=20000" in rows


def test_drive_stops_on_usage_limit_without_recording(ws):
    run = fake_claude("Claude AI usage limit reached|9999999999", is_error=True, rc=1)
    logs = []
    assert drive(ws, wait_on_limit=False, log=logs.append, runner=run) == 1
    assert any("STOP usage limit" in l for l in logs)
    assert ws.state().budget.deck_tokens_used == 0


def test_drive_pauses_then_resumes(ws):
    state = {"n": 0}

    def run(argv, **kw):
        state["n"] += 1
        if state["n"] == 1:
            return fake_claude("usage limit reached · resets 3pm", is_error=True, rc=1)(argv)
        ws.plan_path.write_text(yaml.safe_dump(PLAN, sort_keys=False))
        return fake_claude(OK)(argv)
    slept = []
    logs = []
    rc = drive(ws, wait_on_limit=True, log=logs.append, runner=run, sleep=slept.append)
    assert rc == 0 and len(slept) == 1 and state["n"] == 2
    assert any(l.startswith("PAUSE usage limit") for l in logs)


def test_run_role_reports_refused_commands(ws):
    run = fake_claude("STATUS: needs_operator\nRETRIES: 0\nNOTE: validator refused", denials=["cd x && s2v"])
    r = run_role("s2v-scriptwriter", "/b.md", "script/sec01", None, runner=run)
    assert r.status == "needs_operator" and "refused: cd x && s2v" in r.note


def test_drive_auto_approve_passes_gate1(ws):
    def write(argv):
        if "planner" in argv[2].splitlines()[0]:
            ws.plan_path.write_text(yaml.safe_dump(PLAN, sort_keys=False))
    run = fake_claude(OK, write=write)
    logs = []
    drive(ws, wait_on_limit=False, log=logs.append, runner=run, auto_approve=True)
    assert any(l.startswith("GATE 1") and l.endswith("(auto-approve)") for l in logs), logs
    assert ws.state().gates["gate1"].approved
    assert any("scriptwriter" in c[2].splitlines()[0] for c in run.calls)   # went on past the gate


def test_drive_auto_approve_stops_if_gate_returns(ws, monkeypatch, tmp_path):
    from s2v import cli, orchestrator
    summary = tmp_path / "gate1.md"
    summary.write_text("summary")
    monkeypatch.setattr(orchestrator, "next_step",
                        lambda w: orchestrator.Step("GATE", lines=[f"GATE 1 {summary}"]))
    approvals = []
    monkeypatch.setattr(cli, "approve_gate", lambda w, gate: approvals.append(gate) or 0)
    logs = []
    assert drive(ws, wait_on_limit=False, log=logs.append, auto_approve=True) == 1
    assert len(approvals) == 1 and any("came back after auto-approval" in l for l in logs)
