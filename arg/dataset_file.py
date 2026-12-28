"""평가 케이스 JSONL 과 라벨 집합: 파싱, 검증, 지문. 표준 라이브러리만 쓴다(API 계층도 부른다).

`cases_digest` 의 계산 방식은 바꾸지 않는다. 바꾸면 기존 데이터셋의 승인이 모두 무효가 된다.
"""
from __future__ import annotations

import hashlib
import json

CONTENT_FIELDS = ("id", "category", "expected_root_cause", "evidence")
REQUIRED_FIELDS = ("id", "category", "evidence", "expected_root_cause")


class DatasetFileError(ValueError):
    """메시지에는 줄 번호와 필드 이름만 넣는다(케이스 본문을 넣지 않는다)."""


def parse_cases(text: str) -> list[dict]:
    rows = []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as e:
            raise DatasetFileError(f"{n}번째 줄이 JSON 이 아니다({getattr(e, 'msg', e)})") from None
        if not isinstance(row, dict):
            raise DatasetFileError(f"{n}번째 줄은 JSON 객체여야 한다")
        missing = [k for k in REQUIRED_FIELDS if k not in row]
        if missing:
            raise DatasetFileError(f"{n}번째 줄에 필드가 없다: {', '.join(missing)}")
        if not isinstance(row["evidence"], str) or not isinstance(row.get("accept") or [], list):
            raise DatasetFileError(f"{n}번째 줄의 evidence 는 문자열, accept 는 목록이어야 한다")
        rows.append(row)
    return rows


def digest_rows(rows: list[dict]) -> str:
    """'비교에 영향을 주는' 내용 필드만 해시. status·검수 메타데이터가 바뀌어도 같은 데이터셋으로 본다."""
    # accept(#209)는 정답의 정의이므로 지문에 넣되, 있는 케이스에서만 넣어 기존 데이터셋의 지문은 바뀌지 않는다.
    canon = json.dumps([{**{k: r[k] for k in CONTENT_FIELDS}, **({"accept": sorted(r["accept"])} if r.get("accept") else {})} for r in rows],
                       ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:16]


def check_labels(labels) -> list[str]:
    if (not isinstance(labels, list) or not labels or not all(isinstance(x, str) and x.strip() == x and x for x in labels)):
        raise DatasetFileError("라벨 집합은 비어 있지 않은 문자열 배열이어야 한다(앞뒤 공백 없이)")
    if len(set(labels)) != len(labels):
        raise DatasetFileError("라벨 집합에 같은 라벨이 두 번 있다")
    if len(labels) > 200 or any(len(x) > 100 for x in labels):
        raise DatasetFileError("라벨은 200개, 라벨 하나는 100자까지다")
    return list(labels)


def labels_digest(labels: list[str]) -> str:
    return hashlib.sha256(json.dumps(labels, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]


def check_answers(rows: list[dict], labels: list[str]) -> None:
    """정답(expected_root_cause, accept)이 모두 라벨 집합 안에 있어야 한다. 빈 정답은 '라벨 없음'이라 검사하지 않는다."""
    allowed = set(labels)
    bad = []
    for r in rows:
        for x in [str(r.get("expected_root_cause") or "").strip(), *[str(a).strip() for a in (r.get("accept") or [])]]:
            if x and x not in allowed:
                bad.append(f"{r.get('id')}: {x[:40]}")
    if bad:
        raise DatasetFileError("정답이 라벨 집합에 없다(오타이거나 라벨 집합을 먼저 고칠 것): " + ", ".join(bad[:5]))
