"""게이트웨이 모델 반영(플랫폼 관리자)과 프로젝트 키·예산·사용량(#515, #519). 키 원문은 발급 응답에만 있다."""
from __future__ import annotations

import datetime as dt
import logging
import os
import secrets
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import gateway as gw
from ..adapters.litellm_admin import GatewayError, LiteLLMAdmin
from ..db.models import GatewayKey, GatewayModel, GatewayProject, LlmProvider, Role
from . import audit
from .auth import Principal
from .deps import Ctx, browser_guard, get_db, get_principal, project_access

router = APIRouter(prefix="/v1", tags=["gateway"])
_log = logging.getLogger("arg.gateway")


def client(request: Request) -> LiteLLMAdmin:
    """시험은 app.state.gateway_admin 을 바꿔 끼운다."""
    return request.app.state.gateway_admin


def _on(request: Request) -> LiteLLMAdmin:
    c = client(request)
    if not c.configured:
        raise HTTPException(409, "이 설치는 게이트웨이를 켜지 않았다(docs/model-gateway.md)")
    return c


def _bad(e: Exception) -> HTTPException:
    return HTTPException(502 if isinstance(e, GatewayError) else 422, str(e))


def _platform(principal: Principal) -> None:
    if not principal.platform_admin:
        raise HTTPException(403, "플랫폼 관리자만 사용할 수 있다")


def _model_out(r: GatewayModel, providers: dict) -> dict:
    return {"id": str(r.id), "model": r.model_name, "provider_id": str(r.provider_id), "provider": providers.get(r.provider_id),
            "input_per_1m": r.input_per_1m, "output_per_1m": r.output_per_1m, "status": r.status, "error": r.error}


# ------------------------------------------------------------------ 모델(플랫폼 관리자)
class ModelIn(BaseModel):
    provider_id: uuid.UUID
    model_id: str = Field(min_length=1, max_length=200)
    input_per_1m: float | None = Field(default=None, gt=0, le=10_000)
    output_per_1m: float | None = Field(default=None, gt=0, le=10_000)


@router.get("/llm/gateway")
def gateway_models(request: Request, principal=Depends(get_principal), db: Session = Depends(get_db)):
    _platform(principal)
    providers = {p.id: p.name for p in db.scalars(select(LlmProvider))}
    return {"configured": client(request).configured,
            "models": [_model_out(r, providers) for r in db.scalars(select(GatewayModel).order_by(GatewayModel.model_name))]}


def _one_model(db: Session, row_id: str) -> GatewayModel:
    try:
        row = db.get(GatewayModel, uuid.UUID(row_id))
    except ValueError:
        row = None
    if row is None:
        raise HTTPException(404, "등록한 모델을 찾을 수 없다")
    return row


@router.post("/llm/gateway/models")
def put_model(body: ModelIn, request: Request, principal=Depends(browser_guard), db: Session = Depends(get_db)):
    """고른 모델만 반영한다. 이미 있으면 단가를 바꾼다."""
    _platform(principal)
    c = _on(request)
    p = db.get(LlmProvider, body.provider_id)
    if p is None or not p.enabled or body.model_id not in (p.models_cache or []):
        raise HTTPException(422, "켜진 제공사의 조회된 모델 목록에 있는 모델만 반영할 수 있다")
    try:
        gw.check_name_free(db, c, body.model_id, p.id)
    except (gw.Rejected, GatewayError) as e:
        raise _bad(e) from None
    row = db.scalar(select(GatewayModel).where(GatewayModel.model_name == body.model_id))
    if row is None:
        row = GatewayModel(provider_id=p.id, model_name=body.model_id, status="pending")
        db.add(row)
    elif (body.input_per_1m, body.output_per_1m) == (None, None):
        held = gw.budgeted_models_of(db, body.model_id)
        if held and (row.input_per_1m or row.output_per_1m):
            raise HTTPException(422, "예산이 걸린 키가 이 모델을 써서 단가를 지울 수 없다: " + ", ".join(held))
    row.input_per_1m, row.output_per_1m = body.input_per_1m, body.output_per_1m
    db.flush()
    audit.record(db, principal.subject, "gateway.model.sync", "gateway_model", row.id, None,
                 {"model": row.model_name, "provider": p.name, "input_per_1m": row.input_per_1m, "output_per_1m": row.output_per_1m})
    gw.sync_model(db, row, c)
    return _model_out(row, {p.id: p.name})


@router.post("/llm/gateway/models/{row_id}/sync")
def retry_model(row_id: str, request: Request, principal=Depends(browser_guard), db: Session = Depends(get_db)):
    _platform(principal)
    c = _on(request)
    row = _one_model(db, row_id)
    gw.sync_model(db, row, c)
    return _model_out(row, {p.id: p.name for p in db.scalars(select(LlmProvider))})


@router.delete("/llm/gateway/models/{row_id}")
def delete_model(row_id: str, request: Request, principal=Depends(browser_guard), db: Session = Depends(get_db)):
    _platform(principal)
    c = _on(request)
    row = _one_model(db, row_id)
    name = row.model_name
    try:
        gw.remove_models(db, c, [row])
    except GatewayError as e:
        raise _bad(e) from None
    audit.record(db, principal.subject, "gateway.model.delete", "gateway_model", row_id, None, {"model": name})
    db.commit()
    return {"deleted": True}


# ------------------------------------------------------------------ 프로젝트 키·예산·사용량
def _key_out(k: GatewayKey) -> dict:
    return {"id": str(k.id), "alias": k.alias, "models": k.models, "max_budget_usd": k.max_budget_usd,
            "budget_duration": k.budget_duration, "created_by": k.created_by, "created_at": k.created_at.isoformat(),
            "revoked_at": k.revoked_at.isoformat() if k.revoked_at else None, "revoked_by": k.revoked_by}


def _row(db: Session, ctx: Ctx) -> GatewayProject | None:
    return db.scalar(select(GatewayProject).where(GatewayProject.project_id == ctx.project.id))


@router.get("/projects/{slug}/gateway")
def status(request: Request, ctx: Ctx = Depends(project_access(Role.viewer))):
    c = client(request)
    row = _row(ctx.db, ctx)
    out = {"enabled": c.configured, "public_url": os.environ.get("ARG_GATEWAY_PUBLIC_URL") or None, "models": [],
           "max_budget_usd": row.max_budget_usd if row else None, "budget_duration": row.budget_duration if row else None,
           "spend_usd": None, "budget_reset_at": None, "reachable": None}
    if not c.configured:
        return out
    try:
        out["models"] = sorted(({"model": m["name"], "priced": m["priced"]} for m in c.list_models()), key=lambda m: m["model"])
        if row:
            info = c.team_info(row.team_id)
            out["spend_usd"], out["budget_reset_at"] = info["spend"], info["budget_reset_at"]
        else:
            out["spend_usd"] = 0.0          # 키를 만든 적이 없어 지출이 없다
        out["reachable"] = True
    except GatewayError:
        out["reachable"] = False            # 지출을 0 으로 보이지 않는다
    return out


class BudgetIn(BaseModel):
    max_budget_usd: float | None = None
    budget_duration: str | None = None


@router.put("/projects/{slug}/gateway/budget")
def put_budget(body: BudgetIn, request: Request, ctx: Ctx = Depends(project_access(Role.admin))):
    c, db = _on(request), ctx.db
    try:
        row = gw.set_budget(db, ctx.project, c, body.max_budget_usd, body.budget_duration)
    except (gw.Rejected, GatewayError) as e:
        raise _bad(e) from None
    audit.record(db, ctx.principal.subject, "gateway.budget.update", "project", ctx.project.id, ctx.project.id,
                 {"max_budget_usd": row.max_budget_usd, "budget_duration": row.budget_duration})
    db.commit()
    return {"max_budget_usd": row.max_budget_usd, "budget_duration": row.budget_duration}


@router.get("/projects/{slug}/gateway/keys")
def list_keys(ctx: Ctx = Depends(project_access(Role.admin))):
    return [_key_out(k) for k in ctx.db.scalars(select(GatewayKey).where(GatewayKey.project_id == ctx.project.id)
                                                .order_by(GatewayKey.created_at.desc()))]


class KeyIn(BaseModel):
    alias: str = Field(min_length=1, max_length=60, pattern=r"^[\w .@-]+$")
    models: list[str] = Field(min_length=1, max_length=50)
    max_budget_usd: float | None = None
    budget_duration: str | None = None


@router.post("/projects/{slug}/gateway/keys", status_code=201)
def create_key(body: KeyIn, request: Request, response: Response, ctx: Ctx = Depends(project_access(Role.admin))):
    c, db = _on(request), ctx.db
    try:
        gw.check_budget(body.max_budget_usd, body.budget_duration)
        row = _row(db, ctx)
        budgeted = body.max_budget_usd is not None or bool(row and row.max_budget_usd is not None)
        gw.check_models(c, body.models, budgeted)
        team = gw.ensure_team(db, ctx.project, c)
        secret, token_id = c.create_key(team_id=team.team_id, models=body.models,
                                        alias=f"{ctx.project.slug}-{body.alias}-{secrets.token_hex(4)}",
                                        max_budget=body.max_budget_usd, duration=body.budget_duration)
    except (gw.Rejected, GatewayError) as e:
        raise _bad(e) from None
    k = GatewayKey(project_id=ctx.project.id, token_id=token_id, alias=body.alias, models=body.models,
                   max_budget_usd=body.max_budget_usd, budget_duration=body.budget_duration, created_by=ctx.principal.subject)
    try:
        db.add(k)
        db.flush()
        audit.record(db, ctx.principal.subject, "gateway.key.create", "gateway_key", k.id, ctx.project.id,
                     {"alias": body.alias, "token_id": token_id, "max_budget_usd": body.max_budget_usd})
        db.commit()
    except Exception:
        db.rollback()
        try:
            c.delete_key(token_id)          # 기록이 없는 키를 남기지 않는다
        except GatewayError:
            _log.error("저장하지 못한 게이트웨이 키를 폐기하지 못했다. token_id=%s", token_id)
        raise HTTPException(500, "키 기록을 저장하지 못해 발급을 취소했다") from None
    response.headers["Cache-Control"] = "no-store"
    return {**_key_out(k), "key": secret}


def _key(db: Session, ctx: Ctx, key_id: str) -> GatewayKey:
    try:
        k = db.get(GatewayKey, uuid.UUID(key_id))
    except ValueError:
        k = None
    if k is None or k.project_id != ctx.project.id:     # 다른 프로젝트의 키는 없는 것으로 답한다
        raise HTTPException(404, "키를 찾을 수 없다")
    return k


@router.patch("/projects/{slug}/gateway/keys/{key_id}")
def update_key(key_id: str, body: BudgetIn, request: Request, ctx: Ctx = Depends(project_access(Role.admin))):
    c, db = _on(request), ctx.db
    k = _key(db, ctx, key_id)
    if k.revoked_at:
        raise HTTPException(409, "폐기한 키는 바꿀 수 없다")
    try:
        gw.check_budget(body.max_budget_usd, body.budget_duration)
        if body.max_budget_usd is not None:
            gw.check_models(c, k.models, True)
        c.update_key(k.token_id, body.max_budget_usd, body.budget_duration)
    except (gw.Rejected, GatewayError) as e:
        raise _bad(e) from None
    k.max_budget_usd, k.budget_duration = body.max_budget_usd, body.budget_duration
    k.near_sent_for = k.over_sent_for = None
    audit.record(db, ctx.principal.subject, "gateway.key.update", "gateway_key", k.id, ctx.project.id,
                 {"alias": k.alias, "max_budget_usd": k.max_budget_usd, "budget_duration": k.budget_duration})
    db.commit()
    return _key_out(k)


@router.delete("/projects/{slug}/gateway/keys/{key_id}")
def revoke_key(key_id: str, request: Request, ctx: Ctx = Depends(project_access(Role.admin))):
    c, db = _on(request), ctx.db
    k = _key(db, ctx, key_id)
    if not k.revoked_at:
        try:
            c.delete_key(k.token_id)
        except GatewayError as e:
            raise _bad(e) from None          # 게이트웨이에서 지우지 못했으면 폐기로 표시하지 않는다
        k.revoked_at, k.revoked_by = gw.now(), ctx.principal.subject
        audit.record(db, ctx.principal.subject, "gateway.key.revoke", "gateway_key", k.id, ctx.project.id,
                     {"alias": k.alias, "token_id": k.token_id})
        db.commit()
    return _key_out(k)


_SUMS = ("spend", "prompt_tokens", "completion_tokens", "api_requests", "failed_requests")


def _add(into: dict, name: str, metrics: dict) -> None:
    row = into.setdefault(name, dict.fromkeys(_SUMS, 0))
    for f in _SUMS:
        row[f] += metrics.get(f) or 0


@router.get("/projects/{slug}/gateway/usage")
def usage(request: Request, ctx: Ctx = Depends(project_access(Role.viewer)),
          start: dt.date | None = Query(default=None, alias="from"), end: dt.date | None = Query(default=None, alias="to")):
    c = _on(request)
    end = end or gw.now().date()
    start = start or end - dt.timedelta(days=29)
    if start > end or (end - start).days > 366:
        raise HTTPException(422, "기간은 366일 이내여야 한다")
    row = _row(ctx.db, ctx)
    try:
        days = c.team_usage(row.team_id, start.isoformat(), end.isoformat()) if row else []
    except GatewayError as e:
        raise _bad(e) from None
    names = {k.token_id: k.alias for k in ctx.db.scalars(select(GatewayKey).where(GatewayKey.project_id == ctx.project.id))}
    models: dict = {}
    keys: dict = {}
    for day in days:
        b = day.get("breakdown") or {}
        for name, v in (b.get("model_groups") or {}).items():
            _add(models, name, v.get("metrics") or {})
        for token, v in (b.get("api_keys") or {}).items():
            _add(keys, names.get(token, "알 수 없는 키"), v.get("metrics") or {})
    return {"from": start.isoformat(), "to": end.isoformat(),
            "models": [{"name": n, **v} for n, v in sorted(models.items(), key=lambda i: -i[1]["spend"])],
            "keys": [{"name": n, **v} for n, v in sorted(keys.items(), key=lambda i: -i[1]["spend"])]}
