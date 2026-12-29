"""GitHub REST 호출(필요한 것만). 네트워크는 주입한 `http(method, url, headers, data) -> (status, headers, body)` 로만 한다.

기본 `urllib_http` 는 리다이렉트를 따라가지 않는다: job 로그는 `Location`(유효 1분)으로 한 번 더 받아야 하는데, 그 주소는 다른 호스트라
**Authorization 헤더를 붙이지 않고** 받는다(토큰이 저장소 호스트 밖으로 새지 않게).
"""
from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.request
from urllib.parse import quote

API = "https://api.github.com"
MARKER = "<!-- arg-github-app:failure -->"
_REPO_NAME = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+")


def valid_repo_name(name) -> bool:
    """API 경로에 그대로 넣는 값이라 `owner/name` 형식만 받는다."""
    return isinstance(name, str) and len(name) <= 300 and bool(_REPO_NAME.fullmatch(name)) and name.split("/")[1] not in (".", "..")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def urllib_http(method: str, url: str, headers: dict, data: bytes | None, timeout: float = 20.0):
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read()


class GitHubClient:
    def __init__(self, http=urllib_http, api_base: str = API):
        self.http, self.api = http, api_base.rstrip("/")

    def _h(self, token: str, accept: str = "application/vnd.github+json") -> dict:
        return {"Authorization": f"Bearer {token}", "Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "arg-github-app"}

    def _json(self, method: str, path: str, token: str, body: dict | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = self._h(token)
        if data is not None:
            headers["Content-Type"] = "application/json"
        try:
            status, _, resp = self.http(method, self.api + path, headers, data)
            return status, (json.loads(resp) if resp else None)
        except (OSError, ValueError) as e:
            raise RuntimeError(f"GitHub 응답을 읽지 못했다({type(e).__name__})") from None

    def failed_jobs(self, repo: str, run_id: int, token: str) -> list[dict]:
        status, d = self._json("GET", f"/repos/{repo}/actions/runs/{run_id}/jobs?filter=latest&per_page=100", token)
        if status != 200:
            raise PermissionError(f"job 목록을 읽지 못했다(HTTP {status}); Actions 읽기 권한을 확인한다")
        return [j for j in d.get("jobs", []) if j.get("conclusion") in ("failure", "timed_out")]

    def job_log(self, repo: str, job_id: int, token: str) -> str:
        status, headers, body = self.http("GET", f"{self.api}/repos/{repo}/actions/jobs/{job_id}/logs", self._h(token), None)
        if status in (301, 302, 307):
            loc = {k.lower(): v for k, v in headers.items()}.get("location")
            if not loc:
                raise RuntimeError("로그 리다이렉트 주소가 없다")
            status, _, body = self.http("GET", loc, {"User-Agent": "arg-github-app"}, None)      # 토큰 없이 받는다
        if status != 200:
            raise RuntimeError(f"job 로그를 받지 못했다(HTTP {status}); 보관 기간이 지났을 수 있다")
        return body.decode("utf-8", "replace")

    def pulls_for_commit(self, repo: str, sha: str, token: str) -> list[int]:
        status, d = self._json("GET", f"/repos/{repo}/commits/{sha}/pulls", token)
        return [p["number"] for p in (d or [])] if status == 200 else []

    def upsert_comment(self, repo: str, pr: int, body: str, token: str, existing_id: int | None = None) -> int:
        """마커가 든 코멘트가 있으면 갱신하고 없으면 만든다(새로 쌓지 않는다). 코멘트 id 를 돌려준다."""
        if existing_id is None:
            status, items = self._json("GET", f"/repos/{repo}/issues/{pr}/comments?per_page=100", token)
            if status == 200:
                for c in items or []:
                    if MARKER in (c.get("body") or "") and (c.get("user") or {}).get("type") == "Bot":      # 사람이 심어 둔 마커는 건드리지 않는다
                        existing_id = c["id"]
                        break
        if existing_id is not None:
            status, d = self._json("PATCH", f"/repos/{repo}/issues/comments/{existing_id}", token, {"body": body})
        else:
            status, d = self._json("POST", f"/repos/{repo}/issues/{pr}/comments", token, {"body": body})
        if status not in (200, 201):
            raise PermissionError(f"PR 코멘트를 쓰지 못했다(HTTP {status}); Pull requests 쓰기 권한을 확인한다")
        return d["id"]

    # ------------------------------------------------------------------ 저장소 목록·연결 PR(#506, #517)
    def _expect(self, status: int, what: str, ok=(200, 201)) -> None:
        if status == 403:
            raise PermissionError(f"{what}: 권한이 없다(Contents·Workflows·Pull requests 쓰기 권한을 확인한다)")
        if status not in ok:
            raise RuntimeError(f"{what} 실패(HTTP {status})")

    def installation_repositories(self, token: str) -> list[dict]:
        out: list[dict] = []
        for page in range(1, 101):
            status, d = self._json("GET", f"/installation/repositories?per_page=100&page={page}", token)
            self._expect(status, "저장소 목록")
            batch = d.get("repositories") if isinstance(d, dict) else None
            if not isinstance(batch, list):
                raise RuntimeError("저장소 목록의 형식이 다르다")
            out += [r for r in batch if isinstance(r, dict) and type(r.get("id")) is int and valid_repo_name(r.get("full_name"))]
            if len(batch) < 100:
                return out
        return out

    def repository(self, repo: str, token: str) -> dict:
        status, d = self._json("GET", f"/repos/{repo}", token)
        self._expect(status, "저장소 조회")
        return {"default_branch": d["default_branch"], "private": bool(d.get("private"))}

    def open_pulls(self, repo: str, token: str) -> list[dict]:
        status, d = self._json("GET", f"/repos/{repo}/pulls?state=open&per_page=100", token)
        self._expect(status, "PR 목록")
        return [{"number": p["number"], "url": p.get("html_url", ""), "head": (p.get("head") or {}).get("ref", ""),
                 "head_repo": ((p.get("head") or {}).get("repo") or {}).get("full_name", "")} for p in d or []]

    def file_exists(self, repo: str, path: str, ref: str, token: str) -> bool:
        status, _ = self._json("GET", f"/repos/{repo}/contents/{quote(path)}?ref={quote(ref, safe='')}", token)
        if status == 404:
            return False
        self._expect(status, "파일 확인")
        return True

    def branch_sha(self, repo: str, branch: str, token: str) -> str:
        status, d = self._json("GET", f"/repos/{repo}/git/ref/heads/{quote(branch)}", token)
        self._expect(status, "기본 브랜치 조회")
        return d["object"]["sha"]

    def create_branch(self, repo: str, branch: str, sha: str, token: str) -> None:
        status, _ = self._json("POST", f"/repos/{repo}/git/refs", token, {"ref": f"refs/heads/{branch}", "sha": sha})
        self._expect(status, "브랜치 만들기")

    def delete_branch(self, repo: str, branch: str, token: str) -> None:
        self._json("DELETE", f"/repos/{repo}/git/refs/heads/{quote(branch)}", token)

    def create_file(self, repo: str, path: str, content: str, branch: str, message: str, token: str) -> None:
        body = {"message": message, "branch": branch, "content": base64.b64encode(content.encode("utf-8")).decode("ascii")}
        status, _ = self._json("PUT", f"/repos/{repo}/contents/{quote(path)}", token, body)
        self._expect(status, "파일 쓰기")

    def create_pull(self, repo: str, title: str, head: str, base: str, body: str, token: str) -> tuple[int, str]:
        status, d = self._json("POST", f"/repos/{repo}/pulls", token, {"title": title, "head": head, "base": base, "body": body})
        self._expect(status, "PR 만들기")
        return d["number"], d.get("html_url", "")
