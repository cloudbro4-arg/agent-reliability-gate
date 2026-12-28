"""LiteLLM 프록시 관리 API 클라이언트(#515, #519). `litellm` 패키지는 import 하지 않는다.

주소와 마스터 키는 환경 변수로만 받는다(`ARG_GATEWAY_ADMIN_URL`, `ARG_GATEWAY_MASTER_KEY`). 리디렉션과 프록시를 쓰지 않는다.
**응답 원문과 요청 본문은 오류에 넣지 않는다.** `/model/new` 는 제공사 키가 담긴 `litellm_params` 를 돌려주고, 거절 사유에는 키 별칭이 들어 있다.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request


class GatewayError(RuntimeError):
    """화면에 그대로 보여도 되는 문장. status 는 게이트웨이 HTTP 코드(연결 실패는 None)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class LiteLLMAdmin:
    def __init__(self, url: str | None = None, master_key: str | None = None, timeout: float = 15.0):
        self.url = (url if url is not None else os.environ.get("ARG_GATEWAY_ADMIN_URL", "")).rstrip("/")
        self._key = master_key if master_key is not None else os.environ.get("ARG_GATEWAY_MASTER_KEY", "")
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    @property
    def configured(self) -> bool:
        return bool(self.url and self._key)

    def _call(self, method: str, path: str, body: dict | None = None, query: dict | None = None) -> dict:
        if not self.configured:
            raise GatewayError("게이트웨이가 설정되지 않았다(docs/model-gateway.md)")
        target = self.url + path + ("?" + urllib.parse.urlencode(query) if query else "")
        req = urllib.request.Request(target, method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": "Bearer " + self._key, "Content-Type": "application/json"})
        try:
            with self._opener.open(req, timeout=self.timeout) as res:
                return json.loads(res.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise GatewayError(f"게이트웨이가 요청을 거절했다(HTTP {e.code}, {path})", e.code) from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            raise GatewayError(f"게이트웨이에 연결할 수 없다({path})") from None

    # ----- 모델
    def add_model(self, name: str, params: dict) -> str:
        return self._call("POST", "/model/new", {"model_name": name, "litellm_params": params})["model_id"]

    def delete_model(self, model_id: str) -> None:
        try:
            self._call("POST", "/model/delete", {"id": model_id})
        except GatewayError as e:
            # 이미 없는 모델은 400 을 준다. 목록에서 없는 것을 확인했을 때만 성공으로 본다
            if e.status != 400 or any(m["id"] == model_id for m in self.list_models()):
                raise

    def list_models(self) -> list[dict]:
        """[{name, id, from_database, priced}]. priced 는 게이트웨이가 지출 계산에 쓰는 단가가 0 보다 큰지다."""
        out = []
        for m in self._call("GET", "/model/info").get("data", []):
            info = m.get("model_info") or {}
            out.append({"name": m.get("model_name"), "id": info.get("id"), "from_database": bool(info.get("db_model")),
                        "priced": bool((info.get("input_cost_per_token") or 0) > 0 or (info.get("output_cost_per_token") or 0) > 0)})
        return out

    # ----- 팀(프로젝트 예산)
    def create_team(self, alias: str, max_budget: float | None, duration: str | None) -> str:
        return self._call("POST", "/team/new", {"team_alias": alias, "max_budget": max_budget, "budget_duration": duration})["team_id"]

    def update_team(self, team_id: str, max_budget: float | None, duration: str | None) -> None:
        self._call("POST", "/team/update", {"team_id": team_id, "max_budget": max_budget, "budget_duration": duration})

    def team_info(self, team_id: str) -> dict:
        t = self._call("GET", "/team/info", query={"team_id": team_id}).get("team_info") or {}
        return {k: t.get(k) for k in ("spend", "max_budget", "budget_duration", "budget_reset_at")}

    # ----- 키
    def create_key(self, *, team_id: str | None, models: list[str], alias: str, max_budget: float | None = None,
                   duration: str | None = None) -> tuple[str, str]:
        """(원문, token_id). 원문은 저장하지 않는다."""
        body = {"models": models, "key_alias": alias, "max_budget": max_budget, "budget_duration": duration}
        if team_id:
            body["team_id"] = team_id
        r = self._call("POST", "/key/generate", body)
        return r["key"], r["token_id"]

    def update_key(self, token_id: str, max_budget: float | None, duration: str | None) -> None:
        self._call("POST", "/key/update", {"key": token_id, "max_budget": max_budget, "budget_duration": duration})

    def delete_key(self, token_id: str) -> None:
        self._call("POST", "/key/delete", {"keys": [token_id]})

    def key_info(self, token_id: str) -> dict:
        i = self._call("GET", "/key/info", query={"key": token_id}).get("info") or {}
        return {k: i.get(k) for k in ("spend", "max_budget", "budget_duration", "budget_reset_at", "models")}

    # ----- 사용량
    def team_usage(self, team_id: str, start: str, end: str) -> list[dict]:
        """일자별 결과(results). 페이지를 모두 읽는다."""
        out, page = [], 1
        while True:
            r = self._call("GET", "/team/daily/activity",
                           query={"team_ids": team_id, "start_date": start, "end_date": end, "page": page, "page_size": 100})
            out += r.get("results", [])
            if not (r.get("metadata") or {}).get("has_more") or page >= 50:
                return out
            page += 1
