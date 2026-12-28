"""게이트웨이 모델 반영, 팀 키·예산·사용량, 알림(#508 #515 #519). 게이트웨이는 메모리 가짜다(실제 응답 모양은 docs/measurements)."""
from __future__ import annotations

import itertools

import pytest
from sqlalchemy import select

from arg import gateway as gw
from arg import secretbox
from arg.adapters.litellm_admin import GatewayError
from arg.db.models import AuditLog, GatewayKey, NotificationChannel, NotificationDelivery

from .conftest import hdr

SECRET = "sk-provider-secret-value-000"


class FakeGateway:
    configured = True

    def __init__(self):
        self.models, self.teams, self.keys, self.down, self._n = {}, {}, {}, False, itertools.count(1)
        self.spend = {}

    def _check(self):
        if self.down:
            raise GatewayError("게이트웨이에 연결할 수 없다(시험)")

    def add_model(self, name, params):
        self._check()
        mid = f"m{next(self._n)}"
        self.models[mid] = (name, params)
        return mid

    def delete_model(self, mid):
        self._check()
        self.models.pop(mid, None)

    def list_models(self):
        self._check()
        return [{"name": n, "id": i, "from_database": True, "priced": bool(p.get("input_cost_per_token"))}
                for i, (n, p) in self.models.items()]

    def create_team(self, alias, max_budget, duration):
        self._check()
        tid = f"t{next(self._n)}"
        self.teams[tid] = {"max_budget": max_budget, "budget_duration": duration}
        return tid

    def update_team(self, tid, max_budget, duration):
        self._check()
        self.teams[tid] = {"max_budget": max_budget, "budget_duration": duration}

    def team_info(self, tid):
        self._check()
        return {**self.teams[tid], "spend": self.spend.get(tid, 0.0), "budget_reset_at": "2027-01-01T00:00:00Z"}

    def create_key(self, *, team_id, models, alias, max_budget=None, duration=None):
        self._check()
        n = next(self._n)
        token = f"hash{n}"
        self.keys[token] = {"team_id": team_id, "models": models, "max_budget": max_budget, "budget_duration": duration}
        return f"sk-raw-{n}-never-stored", token

    def update_key(self, token, max_budget, duration):
        self._check()
        self.keys[token].update(max_budget=max_budget, budget_duration=duration)

    def delete_key(self, token):
        self._check()
        self.keys.pop(token, None)

    def key_info(self, token):
        self._check()
        return {**self.keys[token], "spend": self.spend.get(token, 0.0), "budget_reset_at": None}

    def team_usage(self, tid, start, end):
        self._check()
        m = {"spend": 0.5, "prompt_tokens": 10, "completion_tokens": 20, "api_requests": 2, "failed_requests": 1}
        return [{"date": start, "breakdown": {"model_groups": {"m-a": {"metrics": m}},
                                             "api_keys": {k: {"metrics": m} for k, v in self.keys.items() if v["team_id"] == tid}}}]


@pytest.fixture()
def gateway(api, monkeypatch):
    from cryptography.fernet import Fernet
    monkeypatch.setenv("ARG_SECRET_KEYS", Fernet.generate_key().decode())
    fake = FakeGateway()
    api.app.state.gateway_admin = fake
    return fake


def provider(api, models=("m-a", "m-b")):
    from arg.db.models import LlmProvider
    r = api.post("/v1/llm/providers", headers=hdr("admin"), json={"name": "up", "kind": "upstage", "api_key": SECRET})
    assert r.status_code == 201, r.text
    with api.app.state.session_factory() as db:
        p = db.scalar(select(LlmProvider))
        p.models_cache = list(models)
        db.commit()
    return r.json()["id"]


def add(api, pid, model="m-a", price=1.0):
    return api.post("/v1/llm/gateway/models", headers=hdr("admin"),
                       json={"provider_id": pid, "model_id": model, "input_per_1m": price, "output_per_1m": price})


def test_model_sync_sends_the_provider_key_to_the_gateway_only(api, gateway, project):
    pid = provider(api)
    r = add(api, pid)
    assert r.status_code == 200 and r.json()["status"] == "synced", r.text
    assert SECRET not in r.text
    (name, params), = gateway.models.values()
    assert name == "m-a" and params["api_key"] == SECRET and params["api_base"] == "https://api.upstage.ai/v1"
    assert params["input_cost_per_token"] == pytest.approx(1e-6)
    # 단가를 바꾸면 새 모델을 더하고 옛것을 지운다
    assert add(api, pid, price=2.0).json()["status"] == "synced"
    assert len(gateway.models) == 1
    with api.app.state.session_factory() as db:
        assert SECRET not in str([a.detail for a in db.scalars(select(AuditLog))])


def test_provider_stays_while_the_gateway_still_holds_its_key(api, gateway, project):
    pid = provider(api)
    add(api, pid)
    gateway.down = True
    assert api.delete(f"/v1/llm/providers/{pid}", headers=hdr("admin")).status_code == 502
    assert api.patch(f"/v1/llm/providers/{pid}", headers=hdr("admin"), json={"enabled": False}).status_code == 502
    assert gateway.models
    gateway.down = False
    assert api.delete(f"/v1/llm/providers/{pid}", headers=hdr("admin")).status_code == 200
    assert not gateway.models


def test_failed_sync_is_visible_and_can_be_retried(api, gateway, project):
    pid = provider(api)
    real_add, gateway.add_model = gateway.add_model, lambda *a: (_ for _ in ()).throw(GatewayError("거절(시험)", 500))
    r = add(api, pid)
    assert r.json()["status"] == "error" and r.json()["error"]
    gateway.add_model = real_add
    assert api.post(f"/v1/llm/gateway/models/{r.json()['id']}/sync", headers=hdr("admin")).json()["status"] == "synced"


def base(project):
    return f"/v1/projects/{project}/gateway"


def test_key_issue_revoke_and_no_raw_value_left_behind(api, gateway, project):
    add(api, provider(api))
    r = api.post(f"{base(project)}/keys", headers=hdr("admin"), json={"alias": "ci", "models": ["m-a"]})
    assert r.status_code == 201, r.text
    raw = r.json()["key"]
    assert r.headers["cache-control"] == "no-store"
    listed = api.get(f"{base(project)}/keys", headers=hdr("admin")).text
    assert raw not in listed and "hash" not in listed
    with api.app.state.session_factory() as db:
        row = db.scalar(select(GatewayKey))
        assert raw not in str([row.token_id, row.alias, row.models]) + str([a.detail for a in db.scalars(select(AuditLog))])
    assert api.get(f"{base(project)}/keys", headers=hdr("alice")).status_code == 403
    assert api.post(f"{base(project)}/keys", headers=hdr("dave"), json={"alias": "x", "models": ["m-a"]}).status_code == 403
    gateway.down = True
    assert api.delete(f"{base(project)}/keys/{r.json()['id']}", headers=hdr("admin")).status_code == 502
    gateway.down = False
    assert api.delete(f"{base(project)}/keys/{r.json()['id']}", headers=hdr("admin")).json()["revoked_at"]
    assert not gateway.keys


def test_budget_requires_priced_models_in_both_directions(api, gateway, project):
    pid = provider(api)
    add(api, pid)
    add(api, pid, "m-b", None)
    keys = f"{base(project)}/keys"
    assert api.post(keys, headers=hdr("admin"), json={"alias": "a", "models": []}).status_code == 422
    assert api.post(keys, headers=hdr("admin"), json={"alias": "a", "models": ["nope"]}).status_code == 422
    assert api.post(keys, headers=hdr("admin"), json={"alias": "a", "models": ["m-b"], "max_budget_usd": 1}).status_code == 422
    assert api.post(keys, headers=hdr("admin"), json={"alias": "free", "models": ["m-b"]}).status_code == 201
    r = api.put(f"{base(project)}/budget", headers=hdr("admin"), json={"max_budget_usd": 5, "budget_duration": "30d"})
    assert r.status_code == 422 and "free" in r.text
    assert api.put(f"{base(project)}/budget", headers=hdr("admin"), json={"max_budget_usd": 5, "budget_duration": "2d"}).status_code == 422


def test_unreachable_gateway_is_not_shown_as_zero_spend_and_usage_is_grouped(api, gateway, project):
    add(api, provider(api))
    api.post(f"{base(project)}/keys", headers=hdr("admin"), json={"alias": "ci", "models": ["m-a"]})
    u = api.get(f"{base(project)}/usage", headers=hdr("bob")).json()
    assert u["models"][0]["name"] == "m-a" and u["keys"][0]["name"] == "ci" and u["keys"][0]["spend"] == 0.5
    gateway.down = True
    s = api.get(base(project), headers=hdr("bob")).json()
    assert s["reachable"] is False and s["spend_usd"] is None
    assert api.get(f"{base(project)}/usage", headers=hdr("bob")).status_code == 502


def test_gateway_off_says_so(api, project):
    assert api.get(base(project), headers=hdr("bob")).json()["enabled"] is False
    assert api.post(f"{base(project)}/keys", headers=hdr("admin"), json={"alias": "a", "models": ["m"]}).status_code == 409


def test_budget_alert_is_queued_once_per_period(api, gateway, project):
    add(api, provider(api))
    api.put(f"{base(project)}/budget", headers=hdr("admin"), json={"max_budget_usd": 1.0, "budget_duration": "30d"})
    with api.app.state.session_factory() as db:
        db.add(NotificationChannel(kind="slack", name="n", secret_ciphertext=secretbox.encrypt("https://hooks.slack.com/services/x"),
                                   url_masked="x", url_fingerprint="x", events=["budget.near_limit", "budget.exceeded"],
                                   enabled=True, created_by="root"))
        db.commit()
    team = next(iter(gateway.teams))
    for spend, expected in ((0.5, 0), (0.85, 1), (0.9, 0), (1.2, 1), (1.3, 0)):
        gateway.spend[team] = spend
        with api.app.state.session_factory() as db:
            assert gw.check_budgets(db, gateway) == expected, spend
    with api.app.state.session_factory() as db:
        assert [d.event for d in db.scalars(select(NotificationDelivery).order_by(NotificationDelivery.created_at))] == [
            "budget.near_limit", "budget.exceeded"]


def test_run_uses_assigned_default_model_and_never_adds_a_judge_on_its_own(api, gateway, project):
    add(api, provider(api))
    assert api.put("/v1/llm/roles/default_agent", headers=hdr("admin"), json={"model_id": "m-a"}).status_code == 200
    assert api.put("/v1/llm/roles/main_judge", headers=hdr("admin"), json={"model_id": "m-b"}).status_code == 200
    ds = api.post(f"/v1/projects/{project}/datasets", headers=hdr("alice"),
                  json={"name": "d", "version": "1", "digest": "34eb73a8222d0f9f", "n_cases": 24, "labels": ["other"]})
    assert ds.status_code == 201, ds.text
    body = {"dataset_id": ds.json()["id"], "prompt_id": "ci_full", "execute": False}
    r = api.post(f"/v1/projects/{project}/runs", headers=hdr("alice"), json=body)
    assert r.status_code == 202, r.text
    assert r.json()["model"] == "m-a" and r.json()["judge"] is None
    assert api.post(f"/v1/projects/{project}/runs", headers=hdr("alice"), json={**body, "judge": "default"}).json()["judge"] == "m-b"

