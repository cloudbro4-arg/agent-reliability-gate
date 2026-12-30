"""GitHub App 저장소 목록·프로젝트 연결·CI 실패 분류 조회·연결 PR(#506, #517).

저장소를 프로젝트에 연결하는 것은 플랫폼 관리자만 한다: 프로젝트 관리자가 다른 팀의 비공개 저장소를 자기 프로젝트에 붙여 결과를 보지 못하게 한다.
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import Dataset, GithubFailure, GithubInstallation, GithubRepository, Policy, Project, Role
from ..github_app import auth as _auth
from ..github_app import setup_pr as sp
from ..github_app.client import GitHubClient
from ..github_app.store import SqlStore
from . import audit
from .deps import Ctx, get_db, get_principal, project_access
from .rolecomp import accessible_projects_clause
from .routes import _current_items, _get, _uuid, case_lines, dataset_out

router = APIRouter(prefix="/v1", tags=["github-app"])


def _app(request: Request):
    """(token provider, client). 시험은 app.state.github_app_factory 로 바꿔 끼운다."""
    factory = getattr(request.app.state, "github_app_factory", None)
    if factory:
        return factory()
    app_id, pem = os.environ.get("ARG_GITHUB_APP_ID"), _auth.load_private_key()
    if not app_id or not pem:
        raise HTTPException(503, "GitHub App 설정이 없다(ARG_GITHUB_APP_ID, ARG_GITHUB_APP_PRIVATE_KEY[_FILE])")
    client = GitHubClient()
    return _auth.TokenProvider(app_id, _auth.rs256_signer(pem), client.http), client


def _configured(request: Request) -> bool:
    return bool(getattr(request.app.state, "github_app_factory", None) or os.environ.get("ARG_GITHUB_APP_ID"))


def _platform_admin(principal) -> None:
    if not principal.platform_admin:
        raise HTTPException(403, "플랫폼 관리자 권한이 필요하다")


def _repo_out(r: GithubRepository, slugs: dict) -> dict:
    return {"id": str(r.id), "full_name": r.full_name, "private": r.private, "active": r.active, "project": slugs.get(r.project_id),
            "setup_pr_number": r.setup_pr_number}


@router.get("/github/repositories")
def list_repositories(request: Request, principal=Depends(get_principal), db: Session = Depends(get_db)):
    q = select(Project)
    if not principal.platform_admin:
        q = q.where(accessible_projects_clause(principal))
    slugs = {p.id: p.slug for p in db.scalars(q)}
    repos = db.scalars(select(GithubRepository).order_by(GithubRepository.full_name))
    return {"configured": _configured(request),
            "repositories": [_repo_out(r, slugs) for r in repos if principal.platform_admin or r.project_id in slugs]}


class LinkIn(BaseModel):
    project: str | None = Field(default=None, max_length=63)


@router.put("/github/repositories/{repository_id}/project")
def link_repository(repository_id: str, body: LinkIn, principal=Depends(get_principal), db: Session = Depends(get_db)):
    """연결을 바꿔도 이미 저장한 분류 결과의 프로젝트는 그대로다(이후 결과부터 적용)."""
    _platform_admin(principal)
    r = db.get(GithubRepository, _uuid(repository_id, "repository_id"))
    if r is None:
        raise HTTPException(404, "저장소를 찾을 수 없다")
    p = db.scalar(select(Project).where(Project.slug == body.project)) if body.project else None
    if body.project and p is None:
        raise HTTPException(404, "프로젝트를 찾을 수 없다")
    r.project_id = p.id if p else None
    audit.record(db, principal.subject, "github.repository.link", "github_repository", r.id, p.id if p else None,
                 {"repo": r.full_name, "project": body.project})
    db.commit()
    return _repo_out(r, {p.id: p.slug} if p else {})


@router.post("/github/repositories/sync")
def sync_repositories(request: Request, principal=Depends(get_principal), db: Session = Depends(get_db)):
    """웹훅이 빠졌을 때 설치 저장소 목록을 다시 읽어 맞춘다."""
    _platform_admin(principal)
    tokens, client = _app(request)
    store, count, errors = SqlStore(db), 0, []
    for inst in db.scalars(select(GithubInstallation).where(GithubInstallation.suspended.is_(False))):
        try:
            repos = client.installation_repositories(tokens.token(inst.installation_id))
        except (PermissionError, RuntimeError) as e:
            errors.append(f"{inst.account_login}: {e}")
            continue
        store.deactivate_repositories(inst.installation_id)
        for r in repos:
            store.upsert_repository(inst.installation_id, int(r["id"]), r["full_name"], bool(r.get("private")))
            count += 1
    audit.record(db, principal.subject, "github.repository.sync", "github_repository", None, None, {"count": count, "errors": len(errors)})
    db.commit()
    return {"count": count, "errors": errors}


def _failure_out(f: GithubFailure) -> dict:
    c = f.classification or {}
    return {"id": str(f.id), "repo": f.repo_full_name, "pr_number": f.pr_number, "job_name": f.job_name, "label": f.label, "status": f.status,
            "evidence": str(c.get("evidence") or "")[:600], "evidence_in_log": c.get("evidence_in_log"), "human_review_needed": f.human_review_needed, "head_sha": f.head_sha,
            "created_at": f.created_at.isoformat() if f.created_at else None}


@router.get("/projects/{slug}/github/failures")
def failures(repo: str | None = None, pr: int | None = Query(None, ge=1), limit: int = Query(50, ge=1, le=200),
             ctx: Ctx = Depends(project_access(Role.viewer))):
    q = select(GithubFailure).where(GithubFailure.project_id == ctx.project.id)
    if repo:
        q = q.where(GithubFailure.repo_full_name == repo)
    if pr:
        q = q.where(GithubFailure.pr_number == pr)
    return [_failure_out(f) for f in ctx.db.scalars(q.order_by(GithubFailure.created_at.desc()).limit(limit))]


@router.get("/projects/{slug}/github/failures/{failure_id}/log")
def failure_log(failure_id: str, ctx: Ctx = Depends(project_access(Role.evaluator))):
    f = _get(ctx.db, GithubFailure, _uuid(failure_id, "failure_id"), ctx.project, "실패 기록")
    if f.project_id != ctx.project.id:
        raise HTTPException(404, "실패 기록 를 찾을 수 없다")
    return {"id": str(f.id), "log_masked": f.log_masked or ""}


class SetupIn(BaseModel):
    repository_id: str
    dataset_id: str | None = None       # 둘 다 없으면 task 의 시작 파일(`arg init`)을 담는다
    policy_id: str | None = None
    task: str = Field(default="classification", max_length=30)
    entry: str = Field(min_length=3, max_length=200)
    confirm_public_cases: bool = False


def _plan(body: SetupIn, request: Request, ctx: Ctx):
    repo = ctx.db.get(GithubRepository, _uuid(body.repository_id, "repository_id"))
    if repo is None or repo.project_id != ctx.project.id or not repo.active:
        raise HTTPException(404, "이 프로젝트에 연결된 저장소가 아니다")
    if not body.dataset_id and not body.policy_id:
        try:
            return repo, sp.starter_files(body.task, body.entry)
        except sp.SetupError as e:
            raise HTTPException(e.status, e.message) from None
    if not body.dataset_id or not body.policy_id:
        raise HTTPException(422, "dataset_id 와 policy_id 는 함께 넣거나 함께 뺀다")
    d = _get(ctx.db, Dataset, _uuid(body.dataset_id, "dataset_id"), ctx.project, "데이터셋")
    out = dataset_out(d)
    if not out.get("approved_valid", out.get("approved")) or not d.labels:
        raise HTTPException(409, "라벨 집합이 있고 승인된 데이터셋이어야 한다")
    policy = _get(ctx.db, Policy, _uuid(body.policy_id, "policy_id"), ctx.project, "정책")
    if not policy.thresholds_approved:
        raise HTTPException(409, "정책 기준값이 승인돼 있어야 한다")
    items = _current_items(ctx.db, d.id)
    if not items:
        raise HTTPException(409, "데이터셋에 저장된 케이스가 없다(파일로 올린 데이터셋을 쓴다)")
    na = "safety,evidence" if d.eval_profile == "classification" else ""
    try:
        workflow = sp.workflow_text(request.app.state.settings.public_origin, ctx.project.slug, str(d.id), str(policy.id), body.entry, na,
                                    request.app.version)
    except sp.SetupError as e:
        raise HTTPException(e.status, e.message) from None
    return repo, sp.build_files(workflow, case_lines(items), d.labels)


@router.post("/projects/{slug}/github/setup-pr/preview")
def preview_setup_pr(body: SetupIn, request: Request, ctx: Ctx = Depends(project_access(Role.admin))):
    """만들 파일을 보여 준다. GitHub 에는 아무것도 쓰지 않는다."""
    repo, files = _plan(body, request, ctx)
    return {"repo": repo.full_name, "public": not repo.private,
            "files": [{"path": p, "content": c[:20_000], "truncated": len(c) > 20_000} for p, c in files.items()]}


@router.post("/projects/{slug}/github/setup-pr")
def create_setup_pr(body: SetupIn, request: Request, ctx: Ctx = Depends(project_access(Role.admin))):
    repo, files = _plan(body, request, ctx)
    tokens, client = _app(request)
    try:
        token = tokens.scoped_token(repo.installation_id, repo.repo_id, sp.PERMISSIONS)
        live = client.repository(repo.full_name, token)        # 공개 여부는 저장해 둔 값이 아니라 지금 값을 본다
        if not live["private"] and not body.confirm_public_cases:
            raise HTTPException(422, "공개 저장소에는 케이스 내용이 그대로 올라간다. confirm_public_cases 로 확인한다")
        out = sp.create(client, token, repo.full_name, files, body.entry, starter=not body.dataset_id)
    except sp.SetupError as e:
        raise HTTPException(e.status, e.message) from None
    except PermissionError as e:
        raise HTTPException(403, str(e)) from None
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from None
    repo.setup_pr_number = out["number"]
    audit.record(ctx.db, ctx.principal.subject, "github.setup_pr.create", "github_repository", repo.id, ctx.project.id,
                 {"repo": repo.full_name, "pr": out["number"], "created": out["created"]})
    ctx.db.commit()
    return out
