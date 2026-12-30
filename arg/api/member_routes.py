"""Team member management from the web (#558).

- Platform admins create login accounts for teammates and reset their passwords. The temporary password is returned
  once, never stored or logged, and the account must change it at first login (#313).
- Project admins remove members. The last explicit admin of a project cannot be removed or demoted (see routes.add_member).
"""
from __future__ import annotations

import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db.models import ApiKey, Member, OrgMember, Role, TeamMember, User
from ..db.models import Session as SessionRow
from . import audit
from . import passwords as pw
from .auth import Principal
from .deps import Ctx, browser_guard, check_browser_request, get_db, project_access

router = APIRouter(prefix="/v1", tags=["members"])

_IDENT = re.compile(r"^[^\s/]{3,200}$")       # same length cap as Member.subject; no whitespace or path separators


class UserIn(BaseModel):
    email: str = Field(min_length=3, max_length=200, description="로그인 식별자. 보통 이메일. subject 로도 쓴다")
    display_name: str | None = Field(default=None, max_length=200)


def _iso(x):
    return x.isoformat() if x else None


def _user_out(u: User) -> dict:
    return {"subject": u.subject, "email": u.email, "display_name": u.display_name, "platform_admin": bool(u.platform_admin),
            "must_change_password": bool(u.must_change_password), "last_login_at": _iso(u.last_login_at)}


def _platform_admin(principal: Principal = Depends(browser_guard)) -> Principal:
    if not principal.platform_admin:
        raise HTTPException(403, "계정 관리에는 플랫폼 관리자 권한이 필요하다")
    if principal.via_db_key:          # a leaked API key must not be able to mint or take over logins
        raise HTTPException(403, "계정 관리는 API 키로 할 수 없다. 웹에서 로그인해 하라")
    return principal


def _temp_password() -> str:
    return secrets.token_urlsafe(18)


def _no_store(body: dict, status: int = 200) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


def _subject_in_use(db: Session, subject: str) -> bool:
    """A new login must not inherit access granted to an existing non-human subject (e.g. a CI key's evaluator role)."""
    for model in (Member, OrgMember, TeamMember, ApiKey):
        if db.scalar(select(model.id).where(model.subject == subject).limit(1)) is not None:
            return True
    return False


@router.get("/users")
def list_users(principal: Principal = Depends(_platform_admin), db: Session = Depends(get_db)):
    return [_user_out(u) for u in db.scalars(select(User).order_by(User.email_normalized, User.subject))]


@router.post("/users", status_code=201)
def create_user(body: UserIn, principal: Principal = Depends(_platform_admin), db: Session = Depends(get_db)):
    ident = body.email.strip().lower()
    if not _IDENT.match(ident):
        raise HTTPException(422, "식별자는 공백이나 / 없이 3~200자여야 한다")
    if db.scalar(select(User.id).where((User.email_normalized == ident) | (User.subject == ident))) is not None:
        raise HTTPException(409, "이미 있는 계정이다")
    if _subject_in_use(db, ident):
        raise HTTPException(409, "이 식별자는 이미 다른 주체(CI 키 등)가 쓰고 있다. 다른 식별자를 쓰라")
    password = _temp_password()
    user = User(subject=ident, email=ident, email_normalized=ident, display_name=(body.display_name or "").strip() or None,
                password_hash=pw.hash_password(password), platform_admin=False, must_change_password=True)
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "이미 있는 계정이다")
    audit.record(db, principal.subject, "user.create", "user", user.id, detail={"subject": ident})
    db.commit()
    return _no_store(_user_out(user) | {"temporary_password": password}, 201)


@router.post("/users/{subject}/reset-password")
def reset_password(subject: str, principal: Principal = Depends(_platform_admin), db: Session = Depends(get_db)):
    if subject == principal.subject:
        raise HTTPException(409, "내 비밀번호는 비밀번호 변경 화면에서 바꾼다")
    user = db.scalar(select(User).where(User.subject == subject))
    if user is None:
        raise HTTPException(404, "계정을 찾을 수 없다")
    password = _temp_password()
    user.password_hash = pw.hash_password(password)
    user.must_change_password = True
    db.execute(delete(SessionRow).where(SessionRow.user_id == user.id))      # sign the old password's sessions out
    audit.record(db, principal.subject, "user.password_reset", "user", user.id, detail={"subject": subject})
    db.commit()
    return _no_store(_user_out(user) | {"temporary_password": password})


def admin_count(db: Session, project_id) -> int:
    """Explicit admins of a project. Locks those rows so two concurrent removals cannot both see "another admin is left"."""
    rows = db.scalars(select(Member.id).where(Member.project_id == project_id, Member.role == Role.admin).with_for_update()).all()
    return len(rows)


@router.delete("/projects/{slug}/members/{subject}")
def remove_member(subject: str, request: Request, ctx: Ctx = Depends(project_access(Role.admin))):
    check_browser_request(request)      # cookie sessions: same-origin + JSON (CSRF)
    m = ctx.db.scalar(select(Member).where(Member.project_id == ctx.project.id, Member.subject == subject))
    if m is None:
        raise HTTPException(404, "이 프로젝트의 멤버가 아니다")
    if m.role == Role.admin and admin_count(ctx.db, ctx.project.id) <= 1:
        raise HTTPException(409, "마지막 관리자는 제거할 수 없다. 다른 관리자를 먼저 지정하라")
    ctx.db.delete(m)
    audit.record(ctx.db, ctx.principal.subject, "member.remove", "member", subject, ctx.project.id, {"role": m.role.value})
    ctx.db.commit()
    return {"subject": subject, "removed": True}
