"""저장소·PR 단위 조회(#516). 값은 업로드한 쪽이 보낸 저장소 정보 위에서 집계하며, 프로젝트 경계는 project_access 가 지킨다."""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select

from ..db.models import Comparison, GithubRepository, ReleaseDecision, Role
from .deps import Ctx, project_access

router = APIRouter(prefix="/v1", tags=["repositories"])
_METRICS = ("correctness", "tokens", "cost")


def _iso(x):
    return x.isoformat() if x else None


def _blocked(d: ReleaseDecision) -> bool:
    """병합을 막은 결정. 관찰 모드와 승인(override)된 결정은 세지 않는다."""
    if d.mode == "observe" or d.overridden_by:
        return False
    return d.decision.value in ("fail", "not_ready") or (d.decision.value == "warn" and bool((d.detail or {}).get("requires_approval")))


def _metrics(c: Comparison) -> dict:
    rows = {r.get("name"): r for r in ((c.result or {}).get("comparison") or {}).get("delta") or []}
    return {name: {k: (rows.get(name) or {}).get(k) for k in ("base", "head", "change", "change_kind")} for name in _METRICS}


def _decision(d: ReleaseDecision | None) -> dict | None:
    if d is None:
        return None
    return {"id": str(d.id), "decision": d.decision.value, "effective_decision": "pass" if d.overridden_by else d.decision.value,
            "mode": d.mode, "blocked": _blocked(d), "created_at": _iso(d.created_at)}


def _rows(ctx: Ctx, repo: str | None = None, pr: int | None = None, since: dt.datetime | None = None) -> list[Comparison]:
    q = select(Comparison).where(Comparison.project_id == ctx.project.id, Comparison.repo_full_name.is_not(None))
    if repo is not None:
        q = q.where(Comparison.repo_full_name == repo)
    if pr is not None:
        q = q.where(Comparison.pr_number == pr)
    if since is not None:
        q = q.where(Comparison.created_at >= since)
    return list(ctx.db.scalars(q.order_by(Comparison.created_at.desc()).limit(2000)))


def _latest_decisions(ctx: Ctx, comparisons: list[Comparison]) -> dict:
    ids = [c.id for c in comparisons]
    out: dict = {}
    if ids:
        for d in ctx.db.scalars(select(ReleaseDecision).where(ReleaseDecision.comparison_id.in_(ids)).order_by(ReleaseDecision.created_at)):
            out[d.comparison_id] = d
    return out


def _item(c: Comparison, d: ReleaseDecision | None) -> dict:
    return {"comparison_id": str(c.id), "repo": c.repo_full_name, "pr_number": c.pr_number, "base_sha": c.base_sha, "head_sha": c.head_sha,
            "created_at": _iso(c.created_at), "decision": _decision(d), "metrics": _metrics(c)}


def _per_pr(rows: list[Comparison]) -> list[Comparison]:
    """PR 마다 가장 최근 비교 하나(rows 는 최신 먼저). PR 번호가 없는 비교는 각각 남긴다."""
    seen: set = set()
    out = []
    for c in rows:
        key = (c.repo_full_name, c.pr_number if c.pr_number is not None else c.id)
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out


@router.get("/projects/{slug}/repositories")
def repositories(ctx: Ctx = Depends(project_access(Role.viewer))):
    rows = _rows(ctx)
    latest = _latest_decisions(ctx, rows)
    linked = {r.full_name for r in ctx.db.scalars(select(GithubRepository).where(GithubRepository.project_id == ctx.project.id, GithubRepository.active))}
    out = []
    for name in sorted({c.repo_full_name for c in rows} | linked):
        prs = _per_pr([c for c in rows if c.repo_full_name == name])
        decisions = [latest.get(c.id) for c in prs]
        newest = next((d for d in decisions if d is not None), None)
        out.append({"repo": name, "linked": name in linked, "pull_requests": sum(1 for c in prs if c.pr_number is not None),
                    "blocked": sum(1 for d in decisions if d is not None and _blocked(d)), "latest": _decision(newest),
                    "latest_correctness": _metrics(prs[0])["correctness"]["head"] if prs else None})
    return out


@router.get("/projects/{slug}/pull-requests")
def pull_requests(repo: str, cursor: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100),
                  ctx: Ctx = Depends(project_access(Role.viewer))):
    prs = _per_pr(_rows(ctx, repo))
    page = prs[cursor:cursor + limit]
    latest = _latest_decisions(ctx, page)
    return {"items": [_item(c, latest.get(c.id)) for c in page], "next_cursor": cursor + limit if cursor + limit < len(prs) else None}


@router.get("/projects/{slug}/pull-requests/detail")
def pull_request_detail(repo: str, pr: int = Query(ge=1), ctx: Ctx = Depends(project_access(Role.viewer))):
    rows = _rows(ctx, repo, pr)
    if not rows:
        raise HTTPException(404, "이 PR 의 기록이 없다")
    latest = _latest_decisions(ctx, rows)
    return {"repo": repo, "pr_number": pr, "history": [_item(c, latest.get(c.id)) for c in rows]}


@router.get("/projects/{slug}/repository-trend")
def repository_trend(repo: str, days: int = Query(90, ge=1, le=365), ctx: Ctx = Depends(project_access(Role.viewer))):
    """head 값의 시간순 추세. dataset_digest·policy_version 이 바뀐 지점은 앞 값과 이어서 비교하면 안 된다."""
    rows = list(reversed(_rows(ctx, repo, since=dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days))))
    latest = _latest_decisions(ctx, rows)
    points = []
    for c in rows:
        d, m = latest.get(c.id), _metrics(c)
        points.append({"at": _iso(c.created_at), "pr_number": c.pr_number, "decision": d.decision.value if d else None,
                       "correctness": m["correctness"]["head"], "tokens": m["tokens"]["head"], "cost": m["cost"]["head"],
                       "dataset_digest": (((c.result or {}).get("head") or {}).get("dataset") or {}).get("digest"),
                       "policy_version": ((d.detail or {}).get("policy") or {}).get("version") if d else None})
    return {"repo": repo, "days": days, "points": points}
