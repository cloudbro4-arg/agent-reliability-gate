"""게이트웨이 반영과 팀 키·예산·알림의 업무 규칙(#508, #515, #519). HTTP 라우트는 arg/api/gateway_routes.py."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import uuid

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from . import notify, secretbox
from .adapters.litellm_admin import GatewayError, LiteLLMAdmin
from .db.models import GatewayKey, GatewayModel, GatewayProject, LlmProvider, Project
from .llm import kinds

PERIODS = ("1d", "7d", "30d", "1mo")
NEAR = 0.8

_log = logging.getLogger("arg.gateway")


class Rejected(ValueError):
    """422 로 보여 줄 문장."""


# ------------------------------------------------------------------ 모델 반영(#515)
def _params(p: LlmProvider, row: GatewayModel) -> tuple[dict, str]:
    """(litellm_params, 설정 요약). 요약에는 키 대신 지문을 넣는다."""
    kind = kinds.get(p.kind)
    params: dict = {"model": kind.litellm_prefix + row.model_name}
    if p.base_url or kind.needs_api_base:
        base = (p.base_url or kind.default_base_url or "").rstrip("/")
        params["api_base"] = base if base.endswith("/v1") or p.kind == "anthropic" else base + "/v1"
    for field, value in (("input_cost_per_token", row.input_per_1m), ("output_cost_per_token", row.output_per_1m)):
        if value is not None:
            params[field] = value / 1_000_000
    digest = hashlib.sha256(json.dumps([params, p.key_fingerprint], sort_keys=True).encode()).hexdigest()
    try:
        params["api_key"] = secretbox.decrypt(p.secret_ciphertext)
    except secretbox.SecretBoxError as e:
        raise GatewayError(str(e)) from None
    return params, digest


def sync_model(db: Session, row: GatewayModel, client: LiteLLMAdmin) -> None:
    """저장된 `pending` 행을 게이트웨이에 반영한다. 새 모델을 더하고 성공한 뒤 옛것을 지운다. 실패는 행에 남긴다."""
    p = db.get(LlmProvider, row.provider_id)
    row.status, row.error = "pending", None
    db.commit()
    try:
        params, digest = _params(p, row)
        if row.gateway_model_id and row.config_digest == digest and any(m["id"] == row.gateway_model_id for m in client.list_models()):
            row.status = "synced"
        else:
            old = row.gateway_model_id
            new = client.add_model(row.model_name, params)
            if old:
                try:
                    client.delete_model(old)
                except GatewayError:
                    client.delete_model(new)      # 옛 설정이 남으면 두 설정이 번갈아 쓰인다. 새것을 거두고 실패로 둔다
                    raise
            row.gateway_model_id, row.config_digest = new, digest
            row.status = "synced" if any(m["id"] == new for m in client.list_models()) else "pending"
    except GatewayError as e:
        row.status, row.error = "error", str(e)[:300]
    db.commit()


def check_name_free(db: Session, client: LiteLLMAdmin, name: str, provider_id: uuid.UUID) -> None:
    other = db.scalar(select(GatewayModel).where(GatewayModel.model_name == name))
    if other is not None and other.provider_id != provider_id:
        raise Rejected("같은 이름의 모델이 다른 제공사로 이미 등록돼 있다")
    if other is None and any(m["name"] == name for m in client.list_models()):
        raise Rejected("게이트웨이 설정 파일이나 다른 곳에 같은 이름의 모델이 이미 있다")


def remove_models(db: Session, client: LiteLLMAdmin, rows: list[GatewayModel]) -> None:
    """게이트웨이에서 지운 것을 확인한 행만 지운다. 실패하면 GatewayError 를 올려 호출자가 '삭제 완료'로 표시하지 않게 한다."""
    for row in rows:
        if row.gateway_model_id:
            client.delete_model(row.gateway_model_id)
        db.delete(row)
        db.commit()


def provider_models(db: Session, provider_id) -> list[GatewayModel]:
    return list(db.scalars(select(GatewayModel).where(GatewayModel.provider_id == provider_id)))


# ------------------------------------------------------------------ 팀 키와 예산(#519)
def check_budget(max_budget: float | None, duration: str | None) -> None:
    if max_budget is not None and max_budget <= 0:
        raise Rejected("예산은 0 보다 커야 한다")
    if duration is not None and duration not in PERIODS:
        raise Rejected(f"기간은 {', '.join(PERIODS)} 중 하나여야 한다")
    if duration and max_budget is None:
        raise Rejected("기간은 예산과 함께 지정한다")


def check_models(client: LiteLLMAdmin, models: list[str], budgeted: bool) -> None:
    """빈 목록은 게이트웨이에서 '모든 모델 허용'으로 읽힌다. 예산이 있으면 단가 없는 모델은 지출이 0 으로 남아 예산이 걸리지 않는다."""
    if not models:
        raise Rejected("부를 수 있는 모델을 하나 이상 고른다")
    known = {m["name"]: m for m in client.list_models()}
    missing = sorted(set(models) - set(known))
    if missing:
        raise Rejected("게이트웨이에 없는 모델: " + ", ".join(missing))
    unpriced = sorted(m for m in set(models) if not known[m]["priced"])
    if budgeted and unpriced:
        raise Rejected("예산을 걸 수 없는 모델(단가 없음): " + ", ".join(unpriced) + ". 모델에 단가를 등록한다")


def active_keys(db: Session, project_id) -> list[GatewayKey]:
    return list(db.scalars(select(GatewayKey).where(GatewayKey.project_id == project_id, GatewayKey.revoked_at.is_(None))
                           .order_by(GatewayKey.created_at)))


def ensure_team(db: Session, project: Project, client: LiteLLMAdmin) -> GatewayProject:
    row = db.scalar(select(GatewayProject).where(GatewayProject.project_id == project.id))
    if row is None:
        row = GatewayProject(project_id=project.id, team_id=client.create_team("arg-" + project.slug, None, None))
        db.add(row)
        db.commit()
    return row


def set_budget(db: Session, project: Project, client: LiteLLMAdmin, max_budget: float | None, duration: str | None) -> GatewayProject:
    check_budget(max_budget, duration)
    if max_budget is not None:
        known = {m["name"]: m["priced"] for m in client.list_models()}
        bad = [k.alias for k in active_keys(db, project.id) if not all(known.get(m) for m in k.models)]
        if bad:
            raise Rejected("단가 없는 모델을 허용하는 키가 있어 예산을 걸 수 없다: " + ", ".join(bad))
    row = ensure_team(db, project, client)
    client.update_team(row.team_id, max_budget, duration)
    row.max_budget_usd, row.budget_duration = max_budget, duration
    row.near_sent_for = row.over_sent_for = None
    return row


def budgeted_models_of(db: Session, model_name: str) -> list[str]:
    """이 모델을 허용하는 키 중 예산(키 또는 프로젝트)이 걸린 것의 이름."""
    budget_projects = set(db.scalars(select(GatewayProject.project_id).where(GatewayProject.max_budget_usd.is_not(None))))
    return [k.alias for k in db.scalars(select(GatewayKey).where(GatewayKey.revoked_at.is_(None)))
            if model_name in k.models and (k.max_budget_usd is not None or k.project_id in budget_projects)]


# ------------------------------------------------------------------ 한도 근접 알림(#508)
def _claim(db: Session, table, row_id, column: str, period: str) -> bool:
    """같은 기간에 한 번만 참. 여러 API 파드가 함께 확인해도 UPDATE 한 곳만 성공한다."""
    col = getattr(table, column)
    done = db.execute(update(table).where(table.id == row_id, or_(col.is_(None), col != period)).values({column: period}))
    return done.rowcount == 1


def _alert(db: Session, table, row, info: dict, label: str) -> int:
    limit, spend = info.get("max_budget"), info.get("spend")
    if not limit or spend is None or spend < limit * NEAR:
        return 0
    event, column = ("budget.exceeded", "over_sent_for") if spend >= limit else ("budget.near_limit", "near_sent_for")
    period = str(info.get("budget_reset_at") or "no-reset")[:40] + f":{limit:g}"
    if not _claim(db, table, row.id, column, period[:64]):
        return 0
    pct = spend / limit * 100
    notify.notify(db, event, {"title": notify.EVENTS[event], "project": label, "link": None,
                              "summary": "한도를 넘은 키·프로젝트의 호출은 게이트웨이가 거절합니다." if event == "budget.exceeded" else "",
                              "fields": [["지출", f"${spend:.4f}"], ["한도", f"${limit:.4f}"], ["사용률", f"{pct:.0f}%"]],
                              "severity": "critical" if event == "budget.exceeded" else "warning"},
                  dedup_key=f"{event}:{row.id}:{period}"[:200])
    return 1


def check_budgets(db: Session, client: LiteLLMAdmin) -> int:
    """예산이 있는 프로젝트와 키의 지출을 읽어 80%·초과 알림을 만든다. 돌려주는 값은 만든 알림 수."""
    if not client.configured:
        return 0
    sent = 0
    slugs = {p.id: p.slug for p in db.scalars(select(Project))}
    for row in list(db.scalars(select(GatewayProject).where(GatewayProject.max_budget_usd.is_not(None)))):
        try:
            sent += _alert(db, GatewayProject, row, client.team_info(row.team_id), f"프로젝트 {slugs.get(row.project_id)}")
        except GatewayError as e:
            _log.warning("budget check failed: %s", e)
    for k in list(db.scalars(select(GatewayKey).where(GatewayKey.revoked_at.is_(None), GatewayKey.max_budget_usd.is_not(None)))):
        try:
            sent += _alert(db, GatewayKey, k, client.key_info(k.token_id), f"프로젝트 {slugs.get(k.project_id)} 키 {k.alias}")
        except GatewayError as e:
            _log.warning("budget check failed: %s", e)
    db.commit()
    return sent


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)
