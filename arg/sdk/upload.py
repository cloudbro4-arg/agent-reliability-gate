"""`calls.jsonl` 을 ARG 서버에 올린다(#512). **입력·출력 본문, 오류 문장, 태그, 도구 인자는 보내지 않는다** — 아래에서 고른 필드만 보낸다."""
from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter

FIELDS = ("model_requested", "model_response", "prompt_tokens", "completion_tokens", "cost", "cost_estimated", "latency_ms")
BATCH = 500


class UploadError(RuntimeError):
    pass


def to_items(records: list[dict]) -> list[dict]:
    """record_id 는 기록 한 줄의 해시다. 내용이 완전히 같은 줄은 순번을 더해 구분한다."""
    seen: Counter = Counter()
    out = []
    for r in records:
        if not r.get("ts"):
            continue
        base = hashlib.sha256(json.dumps(r, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
        seen[base] += 1
        item = {"record_id": hashlib.sha256(f"{base}:{seen[base]}".encode()).hexdigest(), "occurred_at": r["ts"]}
        item.update({k: r[k] for k in FIELDS if r.get(k) is not None})
        prompt = r.get("prompt") or {}
        for src, dst in (("name", "prompt_name"), ("version", "prompt_version"), ("digest", "prompt_digest")):
            if prompt.get(src) is not None:
                item[dst] = prompt[src]
        if r.get("status"):
            item["status"] = str(r["status"])[:10]
        out.append(item)
    return out


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def upload(api: str, project: str, token: str, records: list[dict]) -> tuple[int, int]:
    """(보낸 수, 새로 저장한 수). 토큰은 https 이거나 로컬 주소일 때만 보낸다."""
    u = urllib.parse.urlsplit(api)
    if u.scheme != "https" and u.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise UploadError("--api 는 https 주소여야 한다(로컬 주소만 http 허용)")
    url = f"{api.rstrip('/')}/v1/projects/{urllib.parse.quote(project, safe='')}/calls"
    opener = urllib.request.build_opener(_NoRedirect())
    items = to_items(records)
    stored = 0
    for i in range(0, len(items), BATCH):
        req = urllib.request.Request(url, data=json.dumps({"calls": items[i:i + BATCH]}).encode(), method="POST",
                                     headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        try:
            with opener.open(req, timeout=30) as res:
                stored += json.loads(res.read())["stored"]
        except urllib.error.HTTPError as e:
            raise UploadError(f"업로드 실패: HTTP {e.code}. {i}건까지는 저장됐다") from None
        except (urllib.error.URLError, OSError, ValueError):
            raise UploadError(f"업로드 실패: 서버에 연결할 수 없다. {i}건까지는 저장됐다") from None
    return len(items), stored
