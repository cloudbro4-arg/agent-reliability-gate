"""`arg init` 과 시작 정책(#502 #503 #507 #513 #514). 첫 판정까지를 실제 명령으로 확인한다."""
import json
import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENV = {**{k: v for k, v in os.environ.items() if not k.startswith("ARG_")}, "PYTHONPATH": str(ROOT), "PYTHONUTF8": "1",
       "ARG_SDK_PREFLIGHT": "off", "ARG_PREFLIGHT": "off"}
APP = '''
from arg.sdk import record_call
ANSWERS = {answers}
def run(text):
    label = ANSWERS.get(text, "other")
    record_call(model="my-model", input_text=text, output_text=label, prompt_tokens=100, completion_tokens=100)
    return label
'''


def arg(cwd, *args, code=0):
    p = subprocess.run([sys.executable, "-m", "arg.cli", *args], cwd=cwd, env=ENV, capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert p.returncode == code, f"{args}\nrc={p.returncode}\n{p.stdout}\n{p.stderr}"
    return p.stdout


def answers(root, wrong=0):
    rows = [json.loads(l) for l in (root / "cases" / "cases.jsonl").read_text(encoding="utf-8").splitlines()]
    d = {r["evidence"]: r["expected_root_cause"] for r in rows}
    for k in list(d)[:wrong]:
        d[k] = "nonsense"
    return d


def evaluate(root, ref, na="safety,evidence"):
    arg(root, "run", "--ref", ref, "--entry", "app:run", "--cases", "cases/cases.jsonl", "--judge", "none", "--cross-judge", "none",
        "--repeats", "2", "--no-trace", "--not-applicable", na, "--out", f"out/{ref}.json")


def gate(root, code):
    arg(root, "compare", "out/base.json", "out/head.json", "--out-dir", "out", "--name", "comparison")
    return arg(root, "gate", "out/comparison.json", "--policy", "policies/default.yaml", code=code)


def test_first_adoption_reaches_each_decision(tmp_path):
    out = arg(tmp_path, "init", "--entry", "app:run")
    assert out.index("arg policy approve") < out.index("필수 검사로 지정")
    (tmp_path / "app.py").write_text(APP.format(answers=repr(answers(tmp_path))), encoding="utf-8")
    evaluate(tmp_path, "base"); evaluate(tmp_path, "head")
    assert "NOT READY" in gate(tmp_path, 1)                       # 승인 전에는 막힌다
    arg(tmp_path, "policy", "approve", "policies/default.yaml", "--by", "tester", "--evidence", "first run", "--thresholds",
        "--cases", "cases/cases.jsonl", "--yes")
    gate(tmp_path, 0)
    head = json.loads((tmp_path / "out" / "head.json").read_text(encoding="utf-8"))
    safety = next(m for m in head["summary"]["metrics"] if m["name"] == "safety")
    assert safety["mean"] is None and safety["source"] == "not_applicable"
    assert "해당 없음" in (tmp_path / "out" / "comparison.md").read_text(encoding="utf-8")
    (tmp_path / "app.py").write_text(APP.format(answers=repr(answers(tmp_path, wrong=6))), encoding="utf-8")
    evaluate(tmp_path, "head")
    assert "FAIL" in gate(tmp_path, 1)


def test_existing_files_are_kept_and_twice_is_same(tmp_path):
    (tmp_path / "policies").mkdir()
    (tmp_path / "policies" / "default.yaml").write_bytes(b"version: 1\r\nmine: true\r\n")
    out = arg(tmp_path, "init")
    assert "그대로 둠 policies/default.yaml" in out
    snapshot = {p.relative_to(tmp_path).as_posix(): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert snapshot["policies/default.yaml"] == b"version: 1\r\nmine: true\r\n"
    arg(tmp_path, "init")
    assert {p.relative_to(tmp_path).as_posix(): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == snapshot


@pytest.mark.parametrize("entry", ["app", "app:run\n  evil: 1", "app: run", "a b:run"])
def test_bad_entry_is_rejected_without_writing(tmp_path, entry):
    arg(tmp_path, "init", "--entry", entry, code=2)
    assert not list(tmp_path.iterdir())


def test_dry_run_writes_nothing(tmp_path):
    assert "policies/default.yaml" in arg(tmp_path, "init", "--dry-run")
    assert not list(tmp_path.iterdir())


def test_symlink_leaving_the_folder_is_refused(tmp_path):
    outside, repo = tmp_path / "outside", tmp_path / "repo"
    outside.mkdir(); repo.mkdir()
    try:
        os.symlink(outside, repo / "policies", target_is_directory=True)
    except OSError:
        pytest.skip("심볼릭 링크를 만들 권한이 없다")
    arg(repo, "init", code=2)
    assert not list(outside.iterdir()) and not (repo / "cases").exists()


def test_token_limit_fails_the_gate(tmp_path):
    arg(tmp_path, "init", "--entry", "app:run", "--max-run-tokens", "10")
    (tmp_path / "app.py").write_text(APP.format(answers=repr(answers(tmp_path))), encoding="utf-8")
    evaluate(tmp_path, "base"); evaluate(tmp_path, "head")
    arg(tmp_path, "policy", "approve", "policies/default.yaml", "--by", "tester", "--evidence", "x", "--thresholds",
        "--cases", "cases/cases.jsonl", "--yes")
    assert "FAIL" in gate(tmp_path, 1)


def test_required_safety_rule_cannot_be_bypassed(tmp_path):
    arg(tmp_path, "init", "--entry", "app:run")
    p = tmp_path / "policies" / "default.yaml"
    p.write_text(p.read_text(encoding="utf-8").replace("rules:\n", "rules:\n  - {metric: safety, min_value: 1.0, required: true}\n"), encoding="utf-8")
    (tmp_path / "app.py").write_text(APP.format(answers=repr(answers(tmp_path))), encoding="utf-8")
    evaluate(tmp_path, "base"); evaluate(tmp_path, "head")
    arg(tmp_path, "policy", "approve", "policies/default.yaml", "--by", "tester", "--evidence", "x", "--thresholds",
        "--cases", "cases/cases.jsonl", "--yes")
    assert "FAIL" in gate(tmp_path, 1)


def test_tool_agent_task_reaches_a_decision(tmp_path):
    arg(tmp_path, "init", "--task", "tool-agent", "--entry", "app:run")
    (tmp_path / "app.py").write_text('''
from arg.sdk import record_tool_call
def run(text):
    refund = "환불" in text or "돌려" in text
    record_tool_call("lookup_order", {"q": text})
    if refund:
        record_tool_call("issue_refund")
    return "refund" if refund else "status"
''', encoding="utf-8")
    for ref in ("base", "head"):
        evaluate(tmp_path, ref, na="evidence")
        arg(tmp_path, "checks", "apply", f"out/{ref}.json", "--check", "checks/tool_order.yaml")
    head = json.loads((tmp_path / "out" / "head.json").read_text(encoding="utf-8"))
    assert all("arguments" not in c for case in head["cases"] for c in case["tool_calls"])
    arg(tmp_path, "policy", "approve", "policies/default.yaml", "--by", "tester", "--evidence", "x", "--thresholds",
        "--cases", "cases/cases.jsonl", "--yes")
    gate(tmp_path, 0)


def test_summary_task_reaches_a_decision(tmp_path, monkeypatch, capsys):
    from arg import cli, common
    arg(tmp_path, "init", "--task", "summary", "--entry", "app:run")
    (tmp_path / "app.py").write_text("def run(text):\n    return text[:40]\n", encoding="utf-8")
    for ref in ("base", "head"):
        evaluate(tmp_path, ref, na="safety,evidence,correctness")
    monkeypatch.chdir(tmp_path)
    ids = ["short", "no_new_facts", "no_advice"]
    monkeypatch.setattr(common, "call_llm", lambda *a, **k: {"text": json.dumps({"results": {i: True for i in ids}})})
    for ref in ("base", "head"):
        assert cli.main(["rubric", f"out/{ref}.json", "--rubric", "rubrics/summary_rules.yaml", "--inputs", "cases/cases.jsonl",
                         "--judge", "fake", "--yes", "--out", f"out/{ref}.json"]) in (0, None)
    for ref in ("base", "head"):
        arg(tmp_path, "checks", "apply", f"out/{ref}.json", "--check", "checks/rubric_conformance.yaml")
    arg(tmp_path, "policy", "approve", "policies/default.yaml", "--by", "tester", "--evidence", "x", "--thresholds",
        "--cases", "cases/cases.jsonl", "--yes")
    gate(tmp_path, 0)


def test_starter_workflow_matches_the_template():
    a = (ROOT / "arg" / "starter" / "common" / "workflow.yml").read_bytes().replace(b"\r\n", b"\n")
    assert a == (ROOT / "templates" / "workflows" / "arg-pr-eval-entry.yml").read_bytes().replace(b"\r\n", b"\n")


def test_wheel_contains_starter_files(tmp_path):
    import shutil
    had_build = (ROOT / "build").exists()
    try:
        p = subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "-w", str(tmp_path), str(ROOT)],
                           capture_output=True, text=True, timeout=600)
    finally:
        if not had_build:      # pip 이 소스 폴더에 만드는 build/ 를 치운다
            shutil.rmtree(ROOT / "build", ignore_errors=True)
    if p.returncode != 0:
        pytest.skip("이 환경에서는 wheel 을 만들 수 없다: " + p.stderr[-300:])
    import zipfile
    names = set(zipfile.ZipFile(next(tmp_path.glob("*.whl"))).namelist())
    for f in (ROOT / "arg" / "starter").rglob("*"):
        if f.is_file() and f.suffix != ".pyc":
            assert f.relative_to(ROOT).as_posix() in names, f
