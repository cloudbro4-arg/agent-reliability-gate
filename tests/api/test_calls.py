"""평소 AI 호출 수집(#512): 본문·신원이 남지 않는지, 업로드 전용 키, 중복, OTLP."""
from __future__ import annotations

import datetime as dt
import json

from sqlalchemy import select

from arg.api.auth import ChainAuthBackend, DbTokenBackend
from arg.db.models import UsageCall
from arg.sdk import upload

from .conftest import hdr

P = "/v1/projects/p1"
NOW = dt.datetime.now(dt.timezone.utc)
RECORD = {"ts": NOW.strftime("%Y-%m-%dT%H:%M:%SZ"), "kind": "complete", "model_requested": "m-a", "model_response": "m-a-1",
          "prompt": {"name": "p", "version": 2, "digest": "abc"}, "status": "ok", "prompt_tokens": 10, "completion_tokens": 5,
          "cost": 0.001, "latency_ms": 120.0, "input": "비밀 본문", "output": "응답 본문", "tags": ["x"], "error": "e"}


def upload_key(api, subject="alice"):
    if not isinstance(api.app.state.auth, ChainAuthBackend):      # 운영처럼 DB 발급 키도 인증한다
        api.app.state.auth = ChainAuthBackend([api.app.state.auth, DbTokenBackend(api.app.state.session_factory)])
    r = api.post("/v1/keys", headers=hdr("admin"), json={"name": "dev", "subject": subject, "scope": "calls:upload"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_client_sends_no_bodies_and_identical_lines_stay_distinct():
    items = upload.to_items([RECORD, RECORD])
    assert len({i["record_id"] for i in items}) == 2
    assert "비밀" not in json.dumps(items, ensure_ascii=False) and "tags" not in items[0] and "error" not in items[0]
    assert upload.to_items([RECORD])[0]["record_id"] == items[0]["record_id"]      # 다시 올려도 같은 id


def test_upload_only_key_uploads_once_and_can_do_nothing_else(api, project):
    key = upload_key(api)
    body = {"calls": upload.to_items([RECORD])}
    assert api.post(f"{P}/calls", headers=key, json=body).json() == {"received": 1, "stored": 1}
    assert api.post(f"{P}/calls", headers=key, json=body).json()["stored"] == 0
    assert api.get(P, headers=key).status_code == 403
    assert api.get(f"{P}/calls/summary", headers=key).status_code == 403
    assert api.post(f"{P}/datasets", headers=key, json={}).status_code == 403
    s = api.get(f"{P}/calls/summary", headers=hdr("bob")).json()
    assert s["models"][0]["name"] == "m-a-1" and s["models"][0]["calls"] == 1 and s["prompts"][0]["name"] == "p@v2"
    assert s["keys"][0]["name"].startswith("alice …")


def test_bodies_are_refused_and_outsiders_cannot_upload(api, project):
    item = upload.to_items([RECORD])[0]
    assert api.post(f"{P}/calls", headers=hdr("alice"), json={"calls": [{**item, "input": "x"}]}).status_code == 422
    assert api.post(f"{P}/calls", headers=hdr("bob"), json={"calls": [item]}).status_code == 403        # viewer
    assert api.post(f"{P}/calls", headers=upload_key(api, "dave"), json={"calls": [item]}).status_code == 403   # 비멤버


def metrics(temporality=1):
    def point(value, **attrs):
        return {"startTimeUnixNano": "1", "timeUnixNano": str(int(NOW.timestamp() * 1e9)), "asDouble": value,
                "attributes": [{"key": k.replace("__", "."), "value": {"stringValue": v}} for k, v in attrs.items()]}
    ident = {"user__email": "someone@example.com", "user__account_uuid": "uuid-1", "session__id": "s-1", "model": "claude-x"}
    return {"resourceMetrics": [{"scopeMetrics": [{"metrics": [
        {"name": "claude_code.token.usage", "sum": {"aggregationTemporality": temporality,
                                                    "dataPoints": [point(100, type="input", **ident), point(7, type="output", **ident)]}},
        {"name": "claude_code.cost.usage", "sum": {"aggregationTemporality": temporality, "dataPoints": [point(0.02, **ident)]}},
        {"name": "claude_code.session.count", "sum": {"aggregationTemporality": temporality, "dataPoints": [point(1, **ident)]}},
    ]}]}]}


def test_otlp_keeps_model_tokens_cost_and_drops_identity(api, project):
    key = upload_key(api)
    url = f"{P}/otlp/v1/metrics"
    assert api.post(url, headers=key, json=metrics()).status_code == 200
    assert api.post(url, headers=key, json=metrics()).status_code == 200          # 같은 배치 재전송
    with api.app.state.session_factory() as db:
        rows = list(db.scalars(select(UsageCall)))
    assert len(rows) == 3
    stored = " ".join(str([getattr(r, c.name) for c in UsageCall.__table__.columns]) for r in rows)
    assert "someone@example.com" not in stored and "uuid-1" not in stored and "s-1" not in stored
    s = api.get(f"{P}/calls/summary", headers=hdr("bob")).json()
    g = s["models"][0]
    assert (g["source"], g["calls"], g["input_tokens"], g["output_tokens"], g["cost"]) == ("claude_code", None, 100, 7, 0.02)
    assert s["prompts"] == []
    assert api.post(url, headers=key, json=metrics(2)).status_code == 422
    assert api.post(url, headers={**key, "Content-Type": "application/x-protobuf"}, content=b"\x00").status_code == 415
