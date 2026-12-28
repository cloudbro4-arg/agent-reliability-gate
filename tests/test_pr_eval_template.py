"""사용자 PR 평가 템플릿(#504 #502 #514): 권한 분리, 고정, 단계 스크립트 실행, 코멘트 갱신."""
import json
import pathlib
import re
import shutil
import subprocess
import sys

import pytest
import yaml

from arg import github_status as gs

ROOT = pathlib.Path(__file__).resolve().parents[1]
TEXT = (ROOT / "templates" / "workflows" / "arg-pr-eval-entry.yml").read_text(encoding="utf-8")
WF = yaml.safe_load(TEXT)
EVAL, GATE = WF["jobs"]["eval"], WF["jobs"]["gate"]
BASH = shutil.which("bash")


def test_pr_code_job_has_no_write_permission_or_arg_token():
    assert WF["permissions"] == {} and EVAL["permissions"] == {"contents": "read"}
    assert "ARG_API_TOKEN" not in yaml.safe_dump(EVAL)
    assert "pull_request_target" not in yaml.safe_dump(WF.get("on", WF.get(True)))
    assert GATE["permissions"] == {"contents": "read", "pull-requests": "write"} and GATE["if"] == "always()"
    checkouts = [s["with"] for s in GATE["steps"] if "checkout" in s.get("uses", "")]
    assert checkouts and all("base.sha" in c["ref"] and c["persist-credentials"] is False for c in checkouts)


def test_actions_and_install_are_pinned():
    uses = [s["uses"] for j in (EVAL, GATE) for s in j["steps"] if "uses" in s]
    assert uses and all(re.fullmatch(r"actions/[\w-]+@[0-9a-f]{40}", u) for u in uses)
    specs = {EVAL["env"]["ARG_SPEC"], GATE["env"]["ARG_SPEC"]}
    assert len(specs) == 1 and re.search(r"\.git@v\d+\.\d+\.\d+$", specs.pop())


def run_step(tmp_path, name, env=None):
    step = next(s for s in GATE["steps"] if s.get("name") == name)
    script = f'arg() {{ "{pathlib.Path(sys.executable).as_posix()}" -m arg.cli "$@"; }}\n' + step["run"]
    r = subprocess.run([BASH, "-e", "-c", script], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8",
                       env={"PYTHONPATH": str(ROOT), "PYTHONUTF8": "1", "PATH": "/usr/bin:/bin", **(env or {})})
    body = tmp_path / "out" / "comment.md"
    return r, body.read_text(encoding="utf-8") if body.exists() else ""


def results(tmp_path, policy="default"):
    (tmp_path / "out").mkdir()
    (tmp_path / "base" / "policies").mkdir(parents=True)
    for ref in ("base", "head"):
        shutil.copy(ROOT / f"tests/fixtures/{ref}.json", tmp_path / f"out/{ref}.json")
    if policy == "default":
        shutil.copy(ROOT / "policies/default.yaml", tmp_path / "base/policies/default.yaml")
    elif policy == "starter":
        shutil.copy(ROOT / "arg/starter/classification/policy.yaml", tmp_path / "base/policies/default.yaml")


needs_bash = pytest.mark.skipif(BASH is None, reason="bash 가 없다")


@needs_bash
def test_regression_fails_and_the_comment_says_so(tmp_path):
    results(tmp_path)
    r, body = run_step(tmp_path, "compare and gate")
    assert r.returncode == 1 and "FAIL" in body, r.stdout[-800:] + r.stderr[-800:]


@needs_bash
def test_unapproved_starter_policy_is_not_ready(tmp_path):
    results(tmp_path, "starter")
    shutil.copy(ROOT / "tests/fixtures/base.json", tmp_path / "out/head.json")      # 변화 없음: 남는 사유는 승인뿐
    r, body = run_step(tmp_path, "compare and gate")
    assert r.returncode == 1 and "NOT READY" in body, body[-800:]


@needs_bash
def test_first_adoption_without_policy_fails_with_explanation(tmp_path):
    results(tmp_path, None)
    r, body = run_step(tmp_path, "compare and gate")
    assert r.returncode == 1 and "처음 추가하는 PR" in body


@needs_bash
def test_partial_server_settings_fail_instead_of_falling_back(tmp_path):
    results(tmp_path)
    r, body = run_step(tmp_path, "compare and gate", {"ARG_API_URL": "https://arg.example", "ARG_PROJECT": "p"})
    assert r.returncode == 1 and all(x in body for x in ("ARG_DATASET_ID", "ARG_POLICY_ID", "ARG_API_TOKEN"))
    assert not (tmp_path / "out" / "gate.json").exists()


@needs_bash
def test_missing_result_file_fails(tmp_path):
    (tmp_path / "out").mkdir()
    r, body = run_step(tmp_path, "compare and gate")
    assert r.returncode == 1 and "결과 파일이 없다" in body


@needs_bash
@pytest.mark.parametrize("env,ok,word", [({"IS_FORK": "false", "EVAL_RESULT": "success"}, True, ""),
                                         ({"IS_FORK": "true", "EVAL_RESULT": "skipped"}, False, "fork"),
                                         ({"IS_FORK": "false", "EVAL_RESULT": "failure"}, False, "failure")])
def test_eval_status_step(tmp_path, env, ok, word):
    r, body = run_step(tmp_path, "eval status", env)
    assert (r.returncode == 0) is ok and word in body


class FakeApi:
    def __init__(self, comments, fail=None):
        self.comments, self.fail, self.calls = comments, fail, []

    def __call__(self, args, stdin=None):
        self.calls.append((args, stdin))
        if self.fail:
            raise gs.GhError("forbidden", self.fail)
        return json.dumps([self.comments]) if "--slurp" in args else "{}"


def test_comment_created_then_updated_and_human_marker_left_alone():
    marker = "<!-- arg-pr-eval -->"
    human = {"id": 1, "body": f"{marker} mine", "user": {"type": "User"}}
    api = FakeApi([human])
    assert gs.post_comment("o/r", 3, "body", marker, api) == 0 and "POST" in api.calls[-1][0]
    api = FakeApi([human, {"id": 2, "body": f"{marker}\nold", "user": {"type": "Bot"}}])
    assert gs.post_comment("o/r", 3, "x" * 100_000, marker, api) == 0
    args, stdin = api.calls[-1]
    assert "PATCH" in args and args[2].endswith("/2") and len(json.loads(stdin)["body"]) < 65_536


def test_comment_permission_error_keeps_the_decision():
    assert gs.post_comment("o/r", 3, "body", "<!-- m -->", FakeApi([], fail=403)) == 0
    assert gs.post_comment("o/r", 3, "body", "<!-- m -->", FakeApi([], fail=403), strict=True) == 1
