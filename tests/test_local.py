"""Local models (agentic_plan.md §10): the evaluation gate, the Ollama client, and where they join the loop."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import yaml

from s2v import config, local
from s2v.specs.validate import validate_spec_data


@pytest.fixture
def results(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOCAL_EVAL_RESULTS", tmp_path / "local_eval.json")
    return tmp_path / "local_eval.json"


@pytest.fixture
def ollama():
    """A fake Ollama: /api/ps lists one loaded model; /api/generate answers with `reply`."""
    state = {"reply": "", "requests": [], "loaded": ["other:7b"]}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, obj):
            b = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            self._send({"models": [{"name": m} for m in state["loaded"]]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["requests"].append(body)
            if body.get("keep_alive") == 0:
                state["loaded"] = [m for m in state["loaded"] if m != body["model"]]
                return self._send({"done": True})
            self._send({"response": state["reply"]})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    state["host"] = f"http://127.0.0.1:{srv.server_address[1]}"
    yield state
    srv.shutdown()


def test_repair_set_is_ten_broken_specs():
    tasks = local.repair_tasks()
    assert len(tasks) == config.LOCAL_EVAL_TASKS
    for t in tasks:
        assert validate_spec_data(t["spec"])[0], t["id"]


def test_gate_needs_ten_tasks_at_seventy_percent(results):
    assert not local.eval_passed("repair", "m")
    local.save_eval("repair", "m", 10, 6, [])
    assert not local.eval_passed("repair", "m")
    local.save_eval("repair", "m", 10, 7, [])
    assert local.eval_passed("repair", "m")
    local.save_eval("vision", "v", 5, 5, [])
    assert not local.eval_passed("vision", "v")          # too few tasks


def test_generate_unloads_other_models(ollama):
    ollama["reply"] = "hello"
    assert local.generate(ollama["host"], "coder:7b", "hi") == "hello"
    assert ollama["loaded"] == []                        # other:7b was unloaded first
    gen = [r for r in ollama["requests"] if "prompt" in r]
    assert gen[0]["model"] == "coder:7b" and gen[0]["options"]["temperature"] == 0


def test_eval_repair_scores_a_model_that_changes_nothing(ollama, results):
    task = local.repair_tasks()[0]
    ollama["reply"] = "```yaml\n" + yaml.safe_dump(task["spec"]) + "```"
    rec = local.eval_repair("lazy:1b", ollama["host"], log=lambda *a: None)
    assert rec["tasks"] == 10 and rec["passed"] == 0
    assert not local.eval_passed("repair", "lazy:1b")


def test_keeps_structure_and_extract_yaml():
    before = {"objects": [{"id": "a"}, {"id": "b"}], "beats": [{"id": "s.b00"}]}
    assert local.keeps_structure(before, {"objects": [{"id": "a"}, {"id": "b"}], "beats": [{"id": "s.b00"}]})
    assert not local.keeps_structure(before, {"objects": [{"id": "a"}], "beats": [{"id": "s.b00"}]})
    assert local.extract_yaml("text\n```yaml\na: 1\n```\n") == {"a": 1}


def test_look_parses_verdicts(ollama, tmp_path):
    img = tmp_path / "x.png"
    img.write_bytes(b"\x89PNG")
    ollama["reply"] = '{"ok": true}'
    assert local.look(ollama["host"], "vl", img, "goal", ["b"])["kind"] == "ok"
    ollama["reply"] = '{"ok": false, "kind": "overlap", "note": "label covers axis"}'
    assert local.look(ollama["host"], "vl", img, "goal", ["b"]) == {"kind": "overlap", "note": "label covers axis"}
    ollama["reply"] = "not json"
    assert local.look(ollama["host"], "vl", img, "goal", ["b"])["kind"] == "confusing"   # unsure: Claude looks


def test_local_repair_runs_first_in_the_ladder(planned, results, monkeypatch, ollama):
    """With a passing model configured, the first repair is a RUN step (no Claude tokens)."""
    from s2v.orchestrator import _ladder_step
    from s2v.util import atomic_write_yaml
    style = yaml.safe_load(planned.style_path.read_text()) or {}
    style.setdefault("local", {}).update({"repair_model": "coder:7b", "host": ollama["host"]})
    atomic_write_yaml(planned.style_path, style)
    st = planned.state()
    step = _ladder_step(planned, st, "parameter_table", "mechanical", None, "err")
    assert isinstance(step, tuple) and step[3] == "haiku"           # not evaluated: Claude ladder as before
    local.save_eval("repair", "coder:7b", 10, 9, [])
    step = _ladder_step(planned, st, "parameter_table", "mechanical", None, "err")
    assert step.kind == "RUN" and step.command[2:] == ["local-repair", "--scene", "parameter_table"]
    st.extra["local_repair"] = {"parameter_table": {"ok": False}}
    step = _ladder_step(planned, st, "parameter_table", "mechanical", None, "err")
    assert isinstance(step, tuple)                                  # local tried once: Claude next


def test_local_visual_never_loops_when_ollama_is_down(planned, results, monkeypatch):
    from s2v.util import atomic_write_yaml
    style = yaml.safe_load(planned.style_path.read_text()) or {}
    style.setdefault("local", {}).update({"vision_model": "vl:7b", "host": "http://127.0.0.1:9"})
    atomic_write_yaml(planned.style_path, style)
    local.save_eval("vision", "vl:7b", 10, 10, [])
    monkeypatch.setattr("s2v.review.visual_status", lambda ws: ["why_swarms", "parameter_table"])
    planned.contact_dir.mkdir(parents=True, exist_ok=True)
    for sid in ("why_swarms", "parameter_table"):
        (planned.contact_dir / f"{sid}.png").write_bytes(b"\x89PNG")
    items = local.local_visual(planned, log=lambda *a: None)
    assert [i["kind"] for i in items] == ["confusing", "confusing"]
    assert local.local_visual_targets(planned) == []
