"""Editable dashboards and alert rules (#565).

- Reads need a login (same as the fixed panels, #96). Writes need a platform admin on a browser session or file token
  (cookie writes pass the same-origin + JSON check). DB API keys are never platform admin.
- Specs carry a metric id, group-by label, exact filters and a window. The server builds PromQL (arg/obs_metrics.py).
- The built-in dashboard ("default") is the original panel set and cannot be edited; copy it to change it.
"""
from __future__ import annotations

import datetime as dt
import math
import uuid
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query as Q, Request
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import alerts as al
from .. import obs_metrics as om
from ..db.models import AlertEvent, AlertRule, Dashboard
from . import audit
from .auth import Principal
from .deps import browser_guard, get_db, get_principal
from .observability import DEFAULT_RANGE, RANGES

router = APIRouter(prefix="/v1/observability", tags=["observability"])
MAX_PANELS = 24
MAX_DASHBOARDS = 50
MAX_RULES = 100
DEFAULT_ID = "default"


class PanelSpec(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    metric: str = Field(max_length=40)
    group_by: str | None = Field(default=None, max_length=40)
    filters: dict[str, str] = Field(default_factory=dict)
    window: str | None = Field(default=None, max_length=8)

    @model_validator(mode="after")
    def _buildable(self):
        _check(self.metric, self.group_by, self.filters, self.window)
        return self


class DashboardIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    panels: list[PanelSpec] = Field(max_length=MAX_PANELS)


class AlertIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    metric: str = Field(max_length=40)
    group_by: str | None = Field(default=None, max_length=40)
    filters: dict[str, str] = Field(default_factory=dict)
    window: str | None = Field(default=None, max_length=8)
    op: Literal[">", ">=", "<", "<="]
    threshold: float
    for_minutes: int = Field(default=0, ge=0, le=1440)
    severity: Literal["critical", "warning", "info"] = "warning"
    no_data: Literal["ok", "firing"] = "ok"
    enabled: bool = True

    @field_validator("threshold")
    @classmethod
    def _finite(cls, v: float) -> float:
        if not math.isfinite(v):
            raise ValueError("기준값은 유한한 숫자여야 한다")
        return v

    @model_validator(mode="after")
    def _buildable(self):
        _check(self.metric, self.group_by, self.filters, self.window)
        return self


class AlertPatch(BaseModel):
    enabled: bool | None = None
    threshold: float | None = None
    for_minutes: int | None = Field(default=None, ge=0, le=1440)
    severity: Literal["critical", "warning", "info"] | None = None


def _check(metric, group_by, filters, window) -> None:
    try:
        om.build(metric, group_by, filters, window)
    except om.MetricError as e:
        raise ValueError(str(e)) from None


def _admin(principal: Principal = Depends(browser_guard)) -> Principal:
    if not principal.platform_admin or principal.via_db_key:
        raise HTTPException(403, "대시보드·알림 규칙은 플랫폼 관리자만 바꿀 수 있다")
    return principal


def _iso(t: dt.datetime | None) -> str | None:
    return t.isoformat() if t else None


def _uuid(v: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(v)
    except ValueError:
        raise HTTPException(404, f"{what}을(를) 찾을 수 없다") from None


def _prom(request: Request) -> str:
    base = getattr(request.app.state.settings, "prometheus_url", "")
    if not base:
        raise HTTPException(503, "관측이 구성되지 않았습니다")
    return base


def _filters(raw: list[str]) -> dict[str, str]:
    out = {}
    for item in raw:
        label, sep, value = item.partition(":")
        if not sep:
            raise HTTPException(422, "filter 는 label:value 형식이다")
        out[label] = value
    return out


# ----------------------------------------------------------------------------- catalog and query
@router.get("/metrics")
def metrics(request: Request, principal=Depends(get_principal)):
    return {"configured": bool(getattr(request.app.state.settings, "prometheus_url", "")), "metrics": om.catalog(),
            "windows": list(om.WINDOWS), "ranges": list(RANGES), "default_range": DEFAULT_RANGE}


@router.get("/query")
async def query(request: Request, metric: str, group_by: str | None = None, filter: list[str] = Q(default_factory=list),
                window: str | None = None, range: str = DEFAULT_RANGE, principal=Depends(get_principal)):
    """One panel's time series. Same server-side limits as the fixed panels: range and step come from RANGES."""
    base = _prom(request)
    if range not in RANGES:
        raise HTTPException(422, f"range 는 {list(RANGES)} 중 하나여야 합니다")
    try:
        promql = om.build(metric, group_by, _filters(filter), window)
    except om.MetricError as e:
        raise HTTPException(422, str(e)) from None
    span, step = RANGES[range]
    end = dt.datetime.now(dt.timezone.utc)
    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            r = await client.get(f"{base}/api/v1/query_range", params={"query": promql, "start": (end - dt.timedelta(seconds=span)).timestamp(),
                                                                       "end": end.timestamp(), "step": step})
        except httpx.HTTPError:
            raise HTTPException(502, "Prometheus 에 연결할 수 없습니다") from None
    if r.status_code != 200:
        raise HTTPException(502, "Prometheus 질의 실패")
    try:
        result = r.json().get("data", {}).get("result", [])
    except ValueError:
        raise HTTPException(502, "Prometheus 응답을 읽을 수 없습니다") from None
    m = om.metric(metric)
    series = [{"label": om.series_label(res.get("metric", {}), group_by, m.title),
               "points": [[float(ts), v] for ts, v in res.get("values", [])]} for res in result]
    return {"metric": metric, "unit": m.unit, "range": range, "step": step, "series": series}


# ----------------------------------------------------------------------------- dashboards
def _dash_out(d: Dashboard) -> dict:
    return {"id": str(d.id), "name": d.name, "panels": d.panels, "builtin": False, "updated_by": d.updated_by, "updated_at": _iso(d.updated_at)}


def _builtins() -> list[dict]:
    return [{"id": d["id"], "name": d["name"], "panels": [dict(p) for p in d["panels"]], "builtin": True, "updated_by": None,
             "updated_at": None} for d in om.DEFAULT_DASHBOARDS]


def _get_dash(db: Session, did: str) -> Dashboard:
    if did in {d["id"] for d in om.DEFAULT_DASHBOARDS}:
        raise HTTPException(409, "기본 대시보드는 바꿀 수 없다. 복사해서 편집하라")
    d = db.get(Dashboard, _uuid(did, "대시보드"))
    if d is None:
        raise HTTPException(404, "대시보드를 찾을 수 없다")
    return d


def _save(db: Session):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "같은 이름이 이미 있다") from None


@router.get("/dashboards")
def list_dashboards(principal=Depends(get_principal), db: Session = Depends(get_db)):
    return [*_builtins(), *(_dash_out(d) for d in db.scalars(select(Dashboard).order_by(Dashboard.name)))]


@router.post("/dashboards", status_code=201)
def create_dashboard(body: DashboardIn, principal: Principal = Depends(_admin), db: Session = Depends(get_db)):
    if (db.scalar(select(func.count()).select_from(Dashboard)) or 0) >= MAX_DASHBOARDS:
        raise HTTPException(409, f"대시보드는 {MAX_DASHBOARDS}개까지 만들 수 있다")
    d = Dashboard(name=body.name.strip(), panels=[p.model_dump() for p in body.panels], created_by=principal.subject, updated_by=principal.subject)
    db.add(d)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "같은 이름이 이미 있다") from None
    audit.record(db, principal.subject, "dashboard.create", "dashboard", d.id, detail={"name": d.name, "panels": len(d.panels)})
    _save(db)
    return _dash_out(d)


@router.put("/dashboards/{did}")
def update_dashboard(did: str, body: DashboardIn, principal: Principal = Depends(_admin), db: Session = Depends(get_db)):
    d = _get_dash(db, did)
    d.name, d.panels, d.updated_by = body.name.strip(), [p.model_dump() for p in body.panels], principal.subject
    audit.record(db, principal.subject, "dashboard.update", "dashboard", d.id, detail={"name": d.name, "panels": len(d.panels)})
    _save(db)
    return _dash_out(d)


@router.delete("/dashboards/{did}")
def delete_dashboard(did: str, principal: Principal = Depends(_admin), db: Session = Depends(get_db)):
    d = _get_dash(db, did)
    audit.record(db, principal.subject, "dashboard.delete", "dashboard", d.id, detail={"name": d.name})
    db.delete(d)
    db.commit()
    return {"deleted": True}


# ----------------------------------------------------------------------------- alert rules
def _rule_out(r: AlertRule) -> dict:
    return {"id": str(r.id), "name": r.name, "metric": r.metric, "group_by": r.group_by, "filters": r.filters or {}, "window": r.window,
            "op": r.op, "threshold": r.threshold, "for_minutes": r.for_minutes, "severity": r.severity, "no_data": r.no_data,
            "enabled": r.enabled, "state": r.state if r.enabled else "disabled", "last_value": r.last_value,
            "last_labels": r.last_labels or [], "last_error": r.last_error, "last_evaluated_at": _iso(r.last_evaluated_at),
            "last_fired_at": _iso(r.last_fired_at)}


def _get_rule(db: Session, rid: str) -> AlertRule:
    r = db.get(AlertRule, _uuid(rid, "알림 규칙"))
    if r is None:
        raise HTTPException(404, "알림 규칙을 찾을 수 없다")
    return r


@router.get("/alerts")
def list_alerts(principal=Depends(get_principal), db: Session = Depends(get_db)):
    return [_rule_out(r) for r in db.scalars(select(AlertRule).order_by(AlertRule.name))]


@router.post("/alerts", status_code=201)
def create_alert(body: AlertIn, principal: Principal = Depends(_admin), db: Session = Depends(get_db)):
    if (db.scalar(select(func.count()).select_from(AlertRule)) or 0) >= MAX_RULES:
        raise HTTPException(409, f"알림 규칙은 {MAX_RULES}개까지 만들 수 있다")
    r = AlertRule(**{**body.model_dump(), "name": body.name.strip()}, created_by=principal.subject, last_labels=[])
    db.add(r)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "같은 이름이 이미 있다") from None
    audit.record(db, principal.subject, "alert_rule.create", "alert_rule", r.id,
                 detail={"name": r.name, "metric": r.metric, "op": r.op, "threshold": r.threshold})
    _save(db)
    return _rule_out(r)


@router.patch("/alerts/{rid}")
def update_alert(rid: str, body: AlertPatch, request: Request, principal: Principal = Depends(_admin), db: Session = Depends(get_db)):
    r = _get_rule(db, rid)
    changes = body.model_dump(exclude_none=True)
    if "threshold" in changes and not math.isfinite(changes["threshold"]):
        raise HTTPException(422, "기준값은 유한한 숫자여야 한다")
    for k, v in changes.items():
        setattr(r, k, v)
    if changes.get("enabled") is False:
        origin = getattr(request.app.state.settings, "public_origin", "")
        al.resolve(db, r, link=f"{origin}/?tab=observability" if origin else None)    # close an open alert on the channels
        r.state, r.pending_since = "ok", None        # a disabled rule starts fresh when enabled again
    audit.record(db, principal.subject, "alert_rule.update", "alert_rule", r.id, detail={"name": r.name, **changes})
    db.commit()
    return _rule_out(r)


@router.delete("/alerts/{rid}")
def delete_alert(rid: str, principal: Principal = Depends(_admin), db: Session = Depends(get_db)):
    r = _get_rule(db, rid)
    audit.record(db, principal.subject, "alert_rule.delete", "alert_rule", r.id, detail={"name": r.name})
    db.delete(r)
    db.commit()
    return {"deleted": True}


@router.post("/alerts/defaults")
def restore_default_alerts(principal: Principal = Depends(_admin), db: Session = Depends(get_db)):
    """Add the default rules that are missing by name (an admin deleted them and wants them back)."""
    return {"added": al.seed_defaults(db, actor=principal.subject, force=True)}


@router.get("/alerts/{rid}/events")
def alert_events(rid: str, principal=Depends(get_principal), db: Session = Depends(get_db)):
    r = _get_rule(db, rid)
    rows = db.scalars(select(AlertEvent).where(AlertEvent.rule_id == r.id).order_by(AlertEvent.created_at.desc()).limit(50))
    return [{"kind": e.kind, "value": e.value, "labels": e.labels or [], "at": _iso(e.created_at)} for e in rows]


@router.post("/alerts/preview")
def preview_alert(body: AlertIn, request: Request, principal: Principal = Depends(_admin)):
    """Current value and whether the condition holds now, without saving. Lets an admin pick a sensible threshold."""
    base = _prom(request)
    rule = AlertRule(**body.model_dump(), last_labels=[])
    try:
        met, value, labels = al.check(rule, al.http_query(base))
    except al.QueryError as e:
        raise HTTPException(502, str(e)) from None
    return {"met": met, "value": value, "labels": labels}
