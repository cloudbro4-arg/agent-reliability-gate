"""저장소 동기화·연결·연결 PR(#506, #517). GitHub 는 가짜 http 로 대신한다."""
import base64
import json
import uuid

import pytest
from sqlalchemy.orm import Session

from arg import init_cmd
from arg.db.models import GithubFailure, GithubInstallation, GithubRepository, Policy
from arg.github_app import setup_pr as sp
from arg.github_app.auth import TokenProvider
from arg.github_app.client import GitHubClient
from arg.github_app.store import SqlStore

from .conftest import hdr

P = "/v1/projects/p1"
LABELS = ["refund", "other"]
CASES = "".join(json.dumps({"id": f"c{i}", "category": l, "evidence": f"{l} 문의", "expected_root_cause": l}, ensure_ascii=False) + "\n"
                for i, l in enumerate(LABELS))


class FakeGitHub:
    def __init__(self, existing=(), private=False, fail_on=None, open_pulls=()):
        self.existing, self.private, self.fail_on, self.open = set(existing), private, fail_on, list(open_pulls)
        self.calls, self.files, self.head_repo = [], {}, "o/r"

    def __call__(self, method, url, headers, data):
        path = url.split("api.github.com", 1)[1]
        self.calls.append((method, path))
        body = json.loads(data) if data else None
        ok = lambda d, status=200: (status, {}, json.dumps(d).encode())
        if path.endswith("/access_tokens"):
            self.scope = body
            return ok({"token": "scoped-token"}, 201)
        if path.startswith("/installation/repositories"):
            return ok({"repositories": [{"id": 1, "full_name": "o/r", "private": True}, {"id": 2, "full_name": "o/s", "private": False}]})
        if self.fail_on and self.fail_on in path and method in ("PUT", "POST"):
            return ok({}, 500)
        if method == "GET" and path == "/repos/o/r":
            return ok({"default_branch": "main", "private": self.private})
        if method == "GET" and path.startswith("/repos/o/r/pulls"):
            return ok([{"number": n, "html_url": f"u{n}", "head": {"ref": "arg/setup-x", "repo": {"full_name": self.head_repo}}} for n in self.open])
        if method == "GET" and "/contents/" in path:
            return ok({}, 200 if path.split("/contents/")[1].split("?")[0] in self.existing else 404)
        if method == "GET" and "/git/ref/" in path:
            return ok({"object": {"sha": "a" * 40}})
        if method == "PUT" and "/contents/" in path:
            self.files[path.split("/contents/")[1]] = base64.b64decode(body["content"]).decode()
            return ok({}, 201)
        if method == "POST" and path == "/repos/o/r/pulls":
            self.pull = body
            return ok({"number": 5, "html_url": "https://github.com/o/r/pull/5"}, 201)
        return ok({}, 201 if method == "POST" else 204)


def wire(api, gh):
    api.app.state.github_app_factory = lambda: (TokenProvider("1", lambda b: b"sig", gh), GitHubClient(gh))
    api.app.state.settings = api.app.state.settings.__class__(**{**api.app.state.settings.__dict__, "public_origin": "https://arg.example"})


@pytest.fixture
def linked(api, project, engine):
    """설치 1건, 저장소 2개 동기화, o/r 을 p1 에 연결."""
    gh = FakeGitHub()
    wire(api, gh)
    with Session(engine) as db:
        db.add(GithubInstallation(installation_id=9, account_login="o"))
        db.commit()
    r = api.post("/v1/github/repositories/sync", headers=hdr("admin"))
    assert r.status_code == 200 and r.json() == {"count": 2, "errors": []}, r.text
    repo = next(x for x in api.get("/v1/github/repositories", headers=hdr("admin")).json()["repositories"] if x["full_name"] == "o/r")
    assert api.put(f"/v1/github/repositories/{repo['id']}/project", json={"project": "p1"}, headers=hdr("admin")).status_code == 200
    return repo["id"]


def ready(api, engine):
    d = api.post(f"{P}/datasets/import", json={"name": "cs", "version": "1", "cases_jsonl": CASES, "labels": LABELS}, headers=hdr("alice")).json()
    api.post(f"{P}/datasets/{d['id']}/approve", json={"evidence": "확인함"}, headers=hdr("carol"))
    with Session(engine) as db:
        pid = uuid.UUID(api.get(P, headers=hdr("admin")).json()["id"])
        policy = Policy(project_id=pid, name="p", version="1", spec={}, thresholds_approved=True)
        db.add(policy)
        db.commit()
        return d["id"], str(policy.id)


def body(repo_id, ds, po, **over):
    return {"repository_id": repo_id, "dataset_id": ds, "policy_id": po, "entry": "app.classify:run", **over}


def test_only_platform_admin_links_and_others_see_only_their_projects(api, linked):
    assert api.post("/v1/github/repositories/sync", headers=hdr("alice")).status_code == 403
    assert api.put(f"/v1/github/repositories/{linked}/project", json={"project": None}, headers=hdr("carol")).status_code == 403
    mine = api.get("/v1/github/repositories", headers=hdr("alice")).json()["repositories"]
    assert [r["full_name"] for r in mine] == ["o/r"]
    assert api.get("/v1/github/repositories", headers=hdr("dave")).json()["repositories"] == []


def test_failures_are_scoped_and_the_log_needs_evaluator(api, linked, engine):
    with Session(engine) as db:
        pid = db.query(GithubRepository).filter_by(full_name="o/r").one().project_id
        db.add(GithubFailure(installation_id=9, project_id=pid, repo_full_name="o/r", pr_number=3, run_id=1, job_id=2, job_name="t",
                             label="x", status="ok", classification={"evidence": "e"}, log_masked="LOG"))
        db.commit()
    rows = api.get(f"{P}/github/failures?repo=o/r&pr=3", headers=hdr("bob")).json()
    assert len(rows) == 1 and "log_masked" not in rows[0] and rows[0]["evidence"] == "e"
    assert api.get(f"{P}/github/failures/{rows[0]['id']}/log", headers=hdr("bob")).status_code == 403
    assert api.get(f"{P}/github/failures/{rows[0]['id']}/log", headers=hdr("alice")).json()["log_masked"] == "LOG"


def test_setup_pr_preview_writes_nothing_and_public_repo_needs_confirmation(api, linked, engine):
    ds, po = ready(api, engine)
    gh = FakeGitHub(private=False)
    wire(api, gh)
    r = api.post(f"{P}/github/setup-pr/preview", json=body(linked, ds, po), headers=hdr("admin"))
    assert r.status_code == 200 and not gh.calls, r.text
    files = {f["path"]: f["content"] for f in r.json()["files"]}
    wf = files[sp.WORKFLOW_PATH]
    assert "ENTRY: app.classify:run" in wf and f"vars.ARG_DATASET_ID || '{ds}'" in wf and "vars.ARG_API_URL || 'https://arg.example'" in wf
    assert api.post(f"{P}/github/setup-pr", json=body(linked, ds, po), headers=hdr("alice")).status_code == 403
    r = api.post(f"{P}/github/setup-pr", json=body(linked, ds, po), headers=hdr("admin"))
    assert r.status_code == 422 and not gh.files


def test_setup_pr_keeps_existing_files_and_reuses_an_open_pr(api, linked, engine):
    ds, po = ready(api, engine)
    gh = FakeGitHub(existing={"cases/labels.json"}, private=True)
    wire(api, gh)
    r = api.post(f"{P}/github/setup-pr", json=body(linked, ds, po), headers=hdr("admin"))
    assert r.status_code == 200 and r.json()["number"] == 5 and r.json()["kept"] == ["cases/labels.json"], r.text
    assert set(gh.files) == {sp.WORKFLOW_PATH, "cases/cases.jsonl"} and "cases/labels.json" in gh.pull["body"]
    assert gh.scope["repository_ids"] == [1] and gh.scope["permissions"]["workflows"] == "write"
    assert "scoped-token" not in r.text

    again = FakeGitHub(private=True, open_pulls=[5])
    wire(api, again)
    r = api.post(f"{P}/github/setup-pr", json=body(linked, ds, po), headers=hdr("admin"))
    assert r.json()["created"] is False and not again.files

    exists = FakeGitHub(existing={sp.WORKFLOW_PATH}, private=True)
    wire(api, exists)
    assert api.post(f"{P}/github/setup-pr", json=body(linked, ds, po), headers=hdr("admin")).status_code == 409
    assert not exists.files


def test_setup_pr_removes_its_branch_when_a_step_fails(api, linked, engine):
    ds, po = ready(api, engine)
    gh = FakeGitHub(private=True, fail_on="/repos/o/r/pulls")
    wire(api, gh)
    r = api.post(f"{P}/github/setup-pr", json=body(linked, ds, po), headers=hdr("admin"))
    assert r.status_code == 502
    assert any(m == "DELETE" and "/git/refs/heads/arg/setup-" in p for m, p in gh.calls)


def test_entry_must_be_module_colon_function():
    with pytest.raises(sp.SetupError):
        sp.workflow_text("https://a.example", "p1", "d", "p", "x; rm -rf /:run", "", "0.1.2")
    with pytest.raises(sp.SetupError):
        sp.workflow_text("http://a.example'\n", "p1", "d", "p", "a:b", "", "0.1.2")


def test_setup_pr_without_dataset_adds_the_arg_init_starter_files(api, linked):
    gh = FakeGitHub(existing={"policies/default.yaml"}, private=True)
    wire(api, gh)
    req = {"repository_id": linked, "entry": "app.classify:run", "task": "classification"}
    preview = api.post(f"{P}/github/setup-pr/preview", json=req, headers=hdr("admin"))
    assert preview.status_code == 200, preview.text
    expected = dict(init_cmd.plan("classification", "app.classify:run", None))
    assert {f["path"]: f["content"] for f in preview.json()["files"]} == expected
    r = api.post(f"{P}/github/setup-pr", json=req, headers=hdr("admin"))
    assert r.status_code == 200 and r.json()["kept"] == ["policies/default.yaml"], r.text
    assert gh.files == {k: v for k, v in expected.items() if k != "policies/default.yaml"}
    assert "arg policy approve" in gh.pull["body"] and "ARG_API_TOKEN" not in gh.pull["body"]


@pytest.mark.parametrize("over", [{"dataset_id": str(uuid.uuid4())}, {"policy_id": str(uuid.uuid4())}, {"task": "nope"},
                                  {"entry": "x; rm -rf /:run"}])
def test_starter_setup_pr_rejects_bad_input(api, linked, over):
    req = {"repository_id": linked, "entry": "app.classify:run", **over}
    assert api.post(f"{P}/github/setup-pr/preview", json=req, headers=hdr("admin")).status_code == 422


def test_setup_pr_does_not_reuse_a_pr_opened_from_a_fork(api, linked):
    gh = FakeGitHub(private=True, open_pulls=[7])
    gh.head_repo = "attacker/r"
    wire(api, gh)
    r = api.post(f"{P}/github/setup-pr", json={"repository_id": linked, "entry": "a:run"}, headers=hdr("admin"))
    assert r.status_code == 200 and r.json()["created"] is True and r.json()["number"] == 5, r.text


def test_a_repository_that_moves_to_another_installation_loses_its_link(api, linked, engine):
    with Session(engine) as db:
        SqlStore(db).upsert_repository(9, 1, "o/r", True)
        assert db.query(GithubRepository).filter_by(repo_id=1).one().project_id is not None
        SqlStore(db).upsert_repository(10, 1, "other/r", True)
        assert db.query(GithubRepository).filter_by(repo_id=1).one().project_id is None


@pytest.mark.parametrize("reply", [b"<html>", b"[]", b'{"repositories": [{"id": "x"}, null, {"id": 3, "full_name": "o/../x"}]}'])
def test_sync_survives_a_malformed_github_reply(api, linked, reply):
    gh = FakeGitHub()
    wire(api, lambda m, u, h, d: (200, {}, reply) if "/installation/repositories" in u else gh(m, u, h, d))
    r = api.post("/v1/github/repositories/sync", headers=hdr("admin"))
    assert r.status_code == 200 and r.json()["count"] == 0, r.text
    names = [x["full_name"] for x in api.get("/v1/github/repositories", headers=hdr("admin")).json()["repositories"]]
    assert names == ["o/r", "o/s"]
