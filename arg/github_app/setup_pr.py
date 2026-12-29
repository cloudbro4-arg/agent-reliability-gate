"""저장소 연결 PR(#517). 평가 코드는 그 저장소의 Actions 에서만 돌고, 여기서는 파일을 담은 PR 만 만든다.

이미 있는 파일은 바꾸지 않는다. 워크플로가 이미 있으면 PR 을 만들지 않는다. 중간에 실패하면 이번에 만든 브랜치만 지운다.
"""
from __future__ import annotations

import json
import re
import secrets
from importlib import resources

from .. import init_cmd

WORKFLOW_PATH = ".github/workflows/arg-pr-eval.yml"
BRANCH_PREFIX = "arg/setup-"
PERMISSIONS = {"contents": "write", "workflows": "write", "pull_requests": "write", "metadata": "read"}
ENTRY = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*:[A-Za-z_][A-Za-z0-9_]*$")
_ORIGIN = re.compile(r"^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?$")


class SetupError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def workflow_text(origin: str, project: str, dataset_id: str, policy_id: str, entry: str, not_applicable: str, version: str) -> str:
    """배포하는 워크플로 템플릿에 서버 주소와 id 를 기본값으로 넣는다. 저장소 변수가 있으면 그 값을 쓴다."""
    if not _ORIGIN.fullmatch(origin):
        raise SetupError(409, "서버 주소(ARG_PUBLIC_ORIGIN)가 https 주소로 설정돼 있어야 한다")
    if not ENTRY.fullmatch(entry):
        raise SetupError(422, "진입점은 '모듈:함수' 형식이어야 한다")
    text = resources.files("arg.starter").joinpath("common/workflow.yml").read_text(encoding="utf-8")
    text = re.sub(r"@v\d+\.\d+\.\d+", lambda _m: f"@v{version}", text)
    replacements = {"ENTRY: myapp.classify:run": f"ENTRY: {entry}", 'NOT_APPLICABLE: ""': f'NOT_APPLICABLE: "{not_applicable}"'}
    for name, value in (("ARG_API_URL", origin), ("ARG_PROJECT", project), ("ARG_DATASET_ID", dataset_id), ("ARG_POLICY_ID", policy_id)):
        replacements[f"{name}: ${{{{ vars.{name} }}}}"] = f"{name}: ${{{{ vars.{name} || '{value}' }}}}"
    for old, new in replacements.items():
        if old not in text:
            raise SetupError(500, "워크플로 템플릿의 형식이 바뀌어 값을 넣지 못했다")
        text = text.replace(old, new)
    return text


def build_files(workflow: str, case_lines: list[str], labels: list[str]) -> dict[str, str]:
    return {WORKFLOW_PATH: workflow, "cases/cases.jsonl": "".join(line + "\n" for line in case_lines),
            "cases/labels.json": json.dumps(labels, ensure_ascii=False) + "\n"}


def starter_files(task: str, entry: str) -> dict[str, str]:
    """서버 데이터셋·정책 없이 시작하는 저장소용. `arg init` 이 만드는 파일 그대로다."""
    if not ENTRY.fullmatch(entry):
        raise SetupError(422, "진입점은 '모듈:함수' 형식이어야 한다")
    try:
        return dict(init_cmd.plan(task, entry, None))
    except init_cmd.InitError as e:
        raise SetupError(422, str(e)) from None


def pull_body(entry: str, kept: list[str], public: bool, starter: bool = False) -> str:
    first = (["- `cases/` 의 예제 케이스와 정답을 실제 값으로 바꾸기", "- `arg policy approve` 로 `policies/default.yaml` 승인(승인 전 판정은 NOT READY)"]
             if starter else ["- 저장소 시크릿 `ARG_API_TOKEN` 등록(ARG 웹의 API 키 화면에서 evaluator 권한으로 발급)"])
    lines = ["ARG 가 만든 연결 PR 이다. 평가는 이 저장소의 Actions 에서만 실행한다.", "", "## 병합 전에 할 일", *first,
             "- 함수가 모델을 부르면 시크릿 `ARG_GATEWAY_KEY` 와 변수 `ARG_GATEWAY_URL` 등록",
             f"- 진입점 `{entry}` 확인. 형식은 `def run(text: str) -> str`", "- 병합 뒤 Rules 에서 `ARG gate` 를 필수 검사로 지정"]
    if public:
        lines += ["", "이 저장소는 공개 저장소다. `cases/` 의 내용이 누구에게나 보인다."]
    if kept:
        lines += ["", "## 이미 있어 그대로 둔 파일"] + [f"- `{p}`" for p in kept]
    return "\n".join(lines) + "\n"


def create(client, token: str, repo: str, files: dict[str, str], entry: str, starter: bool = False) -> dict:
    """PR 을 만든다. 같은 저장소에 열린 연결 PR 이 있으면 그것을 돌려준다."""
    info = client.repository(repo, token)
    for pr in client.open_pulls(repo, token):
        # fork 에서 같은 브랜치 이름으로 연 PR 은 ARG 가 만든 것이 아니다
        if pr["head"].startswith(BRANCH_PREFIX) and pr["head_repo"] == repo:
            return {"number": pr["number"], "url": pr["url"], "created": False, "kept": []}
    base = info["default_branch"]
    existing = [p for p in files if client.file_exists(repo, p, base, token)]
    if WORKFLOW_PATH in existing:
        raise SetupError(409, f"{WORKFLOW_PATH} 가 이미 있다")
    branch = BRANCH_PREFIX + secrets.token_hex(4)
    client.create_branch(repo, branch, client.branch_sha(repo, base, token), token)
    try:
        for path, content in files.items():
            if path not in existing:
                client.create_file(repo, path, content, branch, f"chore: add {path} for ARG", token)
        number, url = client.create_pull(repo, "ARG PR 평가 연결", branch, base, pull_body(entry, existing, not info["private"], starter), token)
    except Exception:
        client.delete_branch(repo, branch, token)
        raise
    return {"number": number, "url": url, "created": True, "kept": existing}
