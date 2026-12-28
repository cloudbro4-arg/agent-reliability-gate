"""LiteLLM 전용 사용자와 데이터베이스를 만든다(#518). 여러 번 실행해도 된다.

`ARG_DATABASE_URL`(데이터베이스를 만들 수 있는 사용자)과 `ARG_LITELLM_DB_PASSWORD` 를 환경 변수로만 받고, 비밀번호는 출력하지 않는다.
LiteLLM 은 자기 테이블을 만들고 바꾸므로 ARG 데이터베이스에 접속하지 못하게 한다.
"""
from __future__ import annotations

import os
import sys

from sqlalchemy.engine import make_url

from .session import normalize_url

ROLE = DATABASE = "litellm"


def ensure(url: str, password: str) -> None:
    import psycopg
    from psycopg import sql

    u = make_url(normalize_url(url))
    args = {"host": u.host, "port": u.port or 5432, "user": u.username, "password": u.password, "dbname": u.database, **u.query}
    with psycopg.connect(**args, autocommit=True) as con:
        exists = con.execute("select 1 from pg_roles where rolname = %s", (ROLE,)).fetchone()
        verb = "alter" if exists else "create"
        con.execute(sql.SQL(verb + " role {} with login password {}").format(sql.Identifier(ROLE), sql.Literal(password)))
        if not con.execute("select 1 from pg_database where datname = %s", (DATABASE,)).fetchone():
            con.execute(sql.SQL("create database {} owner {}").format(sql.Identifier(DATABASE), sql.Identifier(ROLE)))
        own = sql.Identifier(u.database)
        con.execute(sql.SQL("revoke connect on database {} from public").format(own))
        con.execute(sql.SQL("grant connect on database {} to {}").format(own, sql.Identifier(u.username)))


def main() -> int:
    url, password = os.environ.get("ARG_DATABASE_URL", ""), os.environ.get("ARG_LITELLM_DB_PASSWORD", "")
    if not url or len(password) < 16:
        print("ARG_DATABASE_URL 과 16자 이상의 ARG_LITELLM_DB_PASSWORD 가 필요하다", file=sys.stderr)
        return 2
    try:
        ensure(url, password)
    except Exception as e:      # 메시지에 접속 문자열이 섞일 수 있어 종류만 남긴다
        print(f"LiteLLM 데이터베이스를 준비하지 못했다: {type(e).__name__}", file=sys.stderr)
        return 1
    print("LiteLLM 데이터베이스 준비 완료")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
