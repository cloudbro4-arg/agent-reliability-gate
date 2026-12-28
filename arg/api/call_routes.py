"""평소 AI 호출 수집(#512): SDK 기록 업로드, Claude Code 의 OTLP 지표 수신, 요약.

**본문과 신원은 받지 않는다.** 업로드 항목에 정의에 없는 필드(입력·출력 등)가 있으면 거절한다. OTLP 에서는 모델·종류·값·시각만 읽고
`user.email`, `user.account_uuid`, `organization.id` 같은 속성은 읽지도 저장하지도 않는다. 누구의 호출인지는 업로드에 쓴 API 키로 구분한다.
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import io
import json
import math
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import ApiKey, Role, UsageCall
from .deps import Ctx, project_access

router = APIRouter(prefix="/v1", tags=["calls"])

MAX_ITEMS = 500
MAX_OTLP_BYTES = 1_000_000


class CallIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record_id: str = Field(min_length=8, max_length=64, pattern=r"^[0-9a-zA-Z_-]+$")
    occurred_at: dt.datetime
    model_requested: str | None = Field(default=None, max_length=200)
    model_response: str | None = Field(default=None, max_length=200)
    prompt_name: str | None = Field(default=None, max_length=200)
    prompt_version: int | None = Field(default=None, ge=0, le=1_000_000)
    prompt_digest: str | None = Field(default=None, max_length=64)
    prompt_tokens: int | None = Field(default=None, ge=0, le=10**9)
    completion_tokens: int | None = Field(default=None, ge=0, le=10**9)
    cost: float | None = Field(default=None, ge=0, le=10**6)
    cost_estimated: bool = False
    latency_ms: float | None = Field(default=None, ge=0, le=10**9)
    status: str | None = Field(default=None, max_length=10)


class CallsIn(BaseModel):
    calls: list[CallIn] = Field(min_length=1, max_length=MAX_ITEMS)


def _store(ctx: Ctx, source: str, rows: list[dict]) -> int:
    """같은 record_id 는 한 번만 저장한다."""
    db = ctx.db
    ids = [r["record_id"] for r in rows]
    have = set(db.scalars(select(UsageCall.record_id).where(UsageCall.project_id == ctx.project.id, UsageCall.record_id.in_(ids))))
    key_id = uuid.UUID(ctx.principal.api_key_id) if ctx.principal.api_key_id else None
    added = 0
    for r in rows:
        if r["record_id"] in have:
            continue
        have.add(r["record_id"])
        db.add(UsageCall(project_id=ctx.project.id, api_key_id=key_id, source=source, **r))
        added += 1
    db.commit()
    return added


@router.post("/projects/{slug}/calls")
def upload_calls(body: CallsIn, ctx: Ctx = Depends(project_access(Role.evaluator))):
    stored = _store(ctx, "sdk", [c.model_dump() for c in body.calls])
    return {"received": len(body.calls), "stored": stored}


# ------------------------------------------------------------------ OTLP (http/json)
_TOKEN_COLUMN = {"input": "prompt_tokens", "output": "completion_tokens", "cacheRead": "cache_read_tokens",
                 "cacheCreation": "cache_write_tokens"}


def _attr(point: dict, key: str) -> str | None:
    for a in point.get("attributes") or []:
        if a.get("key") == key:
            v = (a.get("value") or {}).get("stringValue")
            return v if isinstance(v, str) else None
    return None


def parse_metrics(doc: dict) -> list[dict]:
    """claude_code.token.usage · claude_code.cost.usage 의 delta 점만 읽는다. 누적(cumulative) 지표는 합치면 중복되므로 거절한다."""
    out = []
    for rm in doc.get("resourceMetrics") or []:
        for sm in rm.get("scopeMetrics") or []:
            for m in sm.get("metrics") or []:
                name = m.get("name")
                if name not in ("claude_code.token.usage", "claude_code.cost.usage"):
                    continue
                agg = m.get("sum") or {}
                if agg.get("aggregationTemporality") not in (1, "AGGREGATION_TEMPORALITY_DELTA"):
                    raise HTTPException(422, "delta 지표만 받는다. OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE=delta 로 설정한다")
                for p in agg.get("dataPoints") or []:
                    value = float(p.get("asDouble", p.get("asInt", 0)) or 0)
                    if not (math.isfinite(value) and 0 <= value < 10**10):
                        continue
                    at = int(p.get("timeUnixNano") or 0)
                    if not at:
                        continue
                    model = (_attr(p, "model") or "")[:200] or None
                    kind = _attr(p, "type") if name.endswith("token.usage") else "cost"
                    # 같은 배치를 다시 보내도 한 번만 저장되게 점의 내용으로 id 를 만든다. 세션 id 는 해시에만 쓴다
                    seed = json.dumps([name, _attr(p, "session.id"), model, kind, _attr(p, "query_source"), _attr(p, "effort"),
                                       p.get("startTimeUnixNano"), p.get("timeUnixNano"), value])
                    row = {"record_id": hashlib.sha256(seed.encode()).hexdigest(), "model_requested": model,
                           "occurred_at": dt.datetime.fromtimestamp(at / 1e9, dt.timezone.utc)}
                    if kind == "cost":
                        row.update(cost=value, cost_estimated=True)
                    elif kind in _TOKEN_COLUMN:
                        row[_TOKEN_COLUMN[kind]] = int(value)
                    else:
                        continue
                    out.append(row)
    return out


@router.post("/projects/{slug}/otlp/v1/metrics")
async def otlp_metrics(request: Request, ctx: Ctx = Depends(project_access(Role.evaluator))):
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, "OTLP http/json 만 받는다(OTEL_EXPORTER_OTLP_PROTOCOL=http/json)")
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_OTLP_BYTES:
            raise HTTPException(413, "요청이 너무 크다")
    try:
        if request.headers.get("content-encoding") == "gzip":
            raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read(MAX_OTLP_BYTES * 10)
        rows = parse_metrics(json.loads(raw))
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "OTLP JSON 을 읽을 수 없다") from None
    if rows:
        _store(ctx, "claude_code", rows[:5000])
    return {}


# ------------------------------------------------------------------ 요약
def _pct(values: list[float], q: float) -> float | None:
    return values[min(len(values) - 1, int(len(values) * q))] if values else None


def _group(rows, key) -> list[dict]:
    groups: dict = {}
    for r in rows:
        groups.setdefault((r.source, key(r)), []).append(r)
    out = []
    for (source, name), rs in groups.items():
        lat = sorted(r.latency_ms for r in rs if r.latency_ms is not None)
        costs = [r.cost for r in rs if r.cost is not None]
        total = lambda col: sum(getattr(r, col) or 0 for r in rs)
        out.append({"source": source, "name": name,
                    "calls": len(rs) if source == "sdk" else None,      # 지표의 점은 호출 건수가 아니다
                    "errors": sum(1 for r in rs if r.status == "error") if source == "sdk" else None,
                    "input_tokens": total("prompt_tokens"), "output_tokens": total("completion_tokens"),
                    "cache_read_tokens": total("cache_read_tokens"), "cache_write_tokens": total("cache_write_tokens"),
                    "cost": sum(costs) if costs else None,
                    "cost_unknown_calls": sum(1 for r in rs if r.cost is None) if source == "sdk" else None,
                    "latency_p50_ms": _pct(lat, 0.5), "latency_p90_ms": _pct(lat, 0.9)})
    return sorted(out, key=lambda g: -(g["cost"] or 0))


@router.get("/projects/{slug}/calls/summary")
def summary(days: int = Query(default=30, ge=1, le=366), ctx: Ctx = Depends(project_access(Role.viewer))):
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
    rows = list(ctx.db.scalars(select(UsageCall).where(UsageCall.project_id == ctx.project.id, UsageCall.occurred_at >= since)
                               .order_by(UsageCall.occurred_at.desc()).limit(100_000)))
    labels = {k.id: f"{k.subject} …{k.display_suffix}" for k in
              ctx.db.scalars(select(ApiKey).where(ApiKey.id.in_({r.api_key_id for r in rows if r.api_key_id})))} if rows else {}
    return {"days": days, "truncated": len(rows) == 100_000,
            "models": _group(rows, lambda r: r.model_response or r.model_requested or "(모델 없음)"),
            "prompts": _group([r for r in rows if r.source == "sdk"],
                              lambda r: f"{r.prompt_name}@v{r.prompt_version}" if r.prompt_name and r.prompt_version is not None
                              else r.prompt_name or (f"이름 없음 {r.prompt_digest[:8]}" if r.prompt_digest else "(프롬프트 없음)")),
            "keys": _group(rows, lambda r: labels.get(r.api_key_id, "(웹·파일 토큰)"))}
