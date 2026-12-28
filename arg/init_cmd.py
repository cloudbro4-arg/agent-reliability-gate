"""`arg init`: 처음 쓰는 저장소에 케이스, 시작 정책, PR 평가 워크플로를 만든다(#502 #503 #513 #514). 있는 파일은 덮어쓰지 않는다."""
from __future__ import annotations

import pathlib
import re
import sys

TASKS = ("classification", "summary", "tool-agent")
ENTRY_RE = re.compile(r"^[A-Za-z_][\w.]*:[A-Za-z_]\w*$")
NOT_APPLICABLE = {"classification": "safety,evidence", "summary": "safety,evidence,correctness", "tool-agent": "evidence"}
_STARTER = pathlib.Path(__file__).with_name("starter")
WORKFLOW = ".github/workflows/arg-pr-eval.yml"


class InitError(ValueError):
    pass


def package_version() -> str:
    """워크플로가 고정해 설치할 태그의 버전. 설치 정보가 없으면 템플릿의 값을 그대로 둔다."""
    from importlib import metadata
    try:
        return metadata.version("arg-gate")
    except metadata.PackageNotFoundError:
        m = re.search(r"agent-reliability-gate\.git@v([0-9][0-9.]*)", (_STARTER / "common" / "workflow.yml").read_text(encoding="utf-8"))
        return m.group(1)


def plan(task: str, entry: str | None, max_run_tokens: int | None) -> list[tuple[str, str]]:
    """만들 (상대 경로, 내용) 목록. 파일을 쓰지 않는다."""
    if task not in TASKS:
        raise InitError(f"--task 는 {', '.join(TASKS)} 중 하나다")
    if entry is not None and not ENTRY_RE.match(entry):
        raise InitError("--entry 는 `모듈:함수` 형식이다(예: myapp.classify:run)")
    if max_run_tokens is not None and max_run_tokens <= 0:
        raise InitError("--max-run-tokens 는 1 이상의 정수다")

    def read(p: pathlib.Path) -> str:
        return p.read_text(encoding="utf-8")

    src = _STARTER / task
    policy = read(src / "policy.yaml")
    if max_run_tokens is not None:
        policy = policy.replace("# budget:\n#   max_run_tokens: 200000\n#   severity: fail\n",
                                f"budget:\n  max_run_tokens: {max_run_tokens}\n  severity: fail\n")
    workflow = read(_STARTER / "common" / "workflow.yml")
    workflow = re.sub(r"(agent-reliability-gate\.git@)v[0-9][0-9.]*", lambda m: m.group(1) + "v" + package_version(), workflow)
    if entry:
        workflow = workflow.replace("ENTRY: myapp.classify:run", f"ENTRY: {entry}")
    workflow = workflow.replace('NOT_APPLICABLE: ""', f'NOT_APPLICABLE: "{NOT_APPLICABLE[task]}"')
    out = [("cases/cases.jsonl", read(src / "cases.jsonl")), ("cases/labels.json", read(src / "labels.json")),
           ("policies/default.yaml", policy), (WORKFLOW, workflow)]
    for sub in ("checks", "rubrics"):
        out += [(f"{sub}/{p.name}", read(p)) for p in sorted((src / sub).glob("*.yaml"))]
    return out


def write(root: pathlib.Path, files: list[tuple[str, str]]) -> tuple[list[str], list[str]]:
    """(만든 파일, 이미 있어 그대로 둔 파일). 모든 대상이 root 안인지 먼저 확인한 뒤에 쓴다."""
    root = root.resolve()
    for rel, _ in files:
        target = (root / rel)
        real = target.resolve()      # 심볼릭 링크를 따라간 실제 위치
        if real != root and root not in real.parents:
            raise InitError(f"{rel}: 심볼릭 링크가 대상 폴더 밖을 가리켜 만들지 않는다")
    made, kept = [], []
    for rel, text in files:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(target, "x", encoding="utf-8", newline="\n") as f:
                f.write(text)
            made.append(rel)
        except FileExistsError:
            kept.append(rel)
    return made, kept


def next_steps(task: str, entry: str | None) -> str:
    fn = entry or "myapp.classify:run"
    extra = {"summary": "   요약 과제는 판정 모델을 부른다: 저장소 변수 ARG_JUDGE_MODEL 과 rubrics/summary_rules.yaml 을 채운다\n",
             "tool-agent": "   도구를 부를 때마다 arg.sdk.record_tool_call(\"도구 이름\") 를 호출하고 checks/tool_order.yaml 의 이름을 바꾼다\n"}.get(task, "")
    local = (f'arg run --ref base --entry {fn} --cases cases/cases.jsonl --judge none --cross-judge none --no-trace '
             f'--not-applicable {NOT_APPLICABLE[task]} --out out/base.json')
    return ("다음에 할 일\n"
            f"1. 함수 연결: {WORKFLOW} 의 ENTRY 를 내 함수로 바꾼다(지금: {fn}). 형식: def run(text: str) -> str\n"
            "   다른 SDK 를 쓰면 함수 안에서 arg.sdk.record_call(...) 로 토큰을 보고한다\n" + extra +
            "2. 케이스 작성: cases/cases.jsonl 과 cases/labels.json 을 실제 입력과 정답으로 바꾼다\n"
            f"3. 로컬 확인: {local}\n"
            "   head 도 같은 명령으로 만든 뒤: arg compare out/base.json out/head.json --out-dir out --name comparison\n"
            "   arg gate out/comparison.json --policy policies/default.yaml   (승인 전에는 NOT READY 가 정상)\n"
            "4. 승인: arg policy approve policies/default.yaml --by <이름> --evidence <근거> --thresholds --cases cases/cases.jsonl --yes\n"
            "5. 커밋하고 기본 브랜치에 병합한다\n"
            "6. 마지막으로 GitHub 브랜치 규칙에서 \"ARG gate\" 를 필수 검사로 지정한다. 지정하지 않으면 실패해도 병합이 막히지 않는다")


def run(a) -> int:
    root = pathlib.Path(a.dir)
    try:
        files = plan(a.task, a.entry, a.max_run_tokens)
        if a.dry_run:
            for rel, _ in files:
                print(("이미 있음(그대로 둠) " if (root / rel).exists() else "만들 파일 ") + rel)
            return 0
        made, kept = write(root, files)
    except (InitError, OSError) as e:
        print(f"arg init: {e}", file=sys.stderr)
        return 2
    for rel in made:
        print(f"만듦 {rel}")
    for rel in kept:
        print(f"그대로 둠 {rel}")
    if "policies/default.yaml" in kept:
        import yaml
        try:
            old = yaml.safe_load((root / "policies/default.yaml").read_text(encoding="utf-8")) or {}
            digest = (old.get("approval") or {}).get("dataset_digest")
        except (OSError, yaml.YAMLError, AttributeError):
            digest = None
        if digest:
            print(f"경고: 이미 있는 policies/default.yaml 에 데이터셋 {digest} 의 승인이 들어 있다. "
                  "새 케이스와 다르면 판정이 not_ready 가 된다. 새 케이스로 다시 승인한다.", file=sys.stderr)
    print()
    print(next_steps(a.task, a.entry))
    return 0
