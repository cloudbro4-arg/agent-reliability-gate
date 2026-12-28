"""저장소·PR·커밋 기록(#516)."""
import json
import pathlib
import uuid

from sqlalchemy.orm import Session

from arg import ci_gate as cg
from arg.db.models import GithubRepository

from .conftest import hdr

FX = pathlib.Path(__file__).resolve().parents[1] / "fixtures"
P = "/v1/projects/p1"
SHA_A, SHA_B = "a" * 40, "b" * 40


def doc(name):
    return json.loads((FX / f"{name}.json").read_text(encoding="utf-8"))


def dataset(api):
    d = doc("base")["run"]["dataset"]
    r = api.post(f"{P}/datasets", json={"name": d["id"], "version": d["version"], "digest": d["digest"], "n_cases": d["n_cases"]}, headers=hdr("alice"))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def run(api, ds, name, source, expect=202):
    body = {"dataset_id": ds, "ref": name, "model": "m", "prompt_id": "p", "repeats": doc(name)["run"]["repeats"], "execute": False}
    if source:
        body["source"] = source
    r = api.post(f"{P}/runs", json=body, headers=hdr("alice"))
    assert r.status_code == expect, r.text
    if expect != 202:
        return None
    up = api.post(f"{P}/runs/{r.json()['id']}/result", json={"status": "succeeded", "result": doc(name)}, headers=hdr("alice"))
    assert up.status_code == 200, up.text
    return r.json()["id"]


def compare(api, base, head):
    return api.post(f"{P}/comparisons", json={"base_run_id": base, "head_run_id": head}, headers=hdr("alice"))


def test_records_by_repository_and_pull_request(api, project):
    ds = dataset(api)
    for pr in (1, 2):
        base = run(api, ds, "base", cg.source_of("o/r", pr, SHA_A))
        head = run(api, ds, "head", cg.source_of("o/r", pr, SHA_B))
        assert compare(api, base, head).status_code == 201
    repos = api.get(f"{P}/repositories", headers=hdr("bob")).json()
    assert [(r["repo"], r["linked"], r["pull_requests"]) for r in repos] == [("o/r", False, 2)]
    page = api.get(f"{P}/pull-requests?repo=o/r&limit=1", headers=hdr("bob")).json()
    assert len(page["items"]) == 1 and page["next_cursor"] == 1
    item = page["items"][0]
    assert (item["base_sha"], item["head_sha"], item["decision"]) == (SHA_A, SHA_B, None)
    assert item["metrics"]["cost"].keys() == {"base", "head", "change", "change_kind"}
    detail = api.get(f"{P}/pull-requests/detail?repo=o/r&pr=1", headers=hdr("bob")).json()
    assert len(detail["history"]) == 1
    trend = api.get(f"{P}/repository-trend?repo=o/r", headers=hdr("bob")).json()
    assert [p["pr_number"] for p in trend["points"]] == [1, 2]
    assert api.get(f"{P}/repositories", headers=hdr("dave")).status_code in (403, 404)


def test_different_pull_requests_and_foreign_repository_are_rejected(api, project, engine):
    ds = dataset(api)
    base = run(api, ds, "base", {"repo": "o/r", "pr_number": 1})
    head = run(api, ds, "head", {"repo": "o/r", "pr_number": 2})
    assert compare(api, base, head).status_code == 422
    plain = run(api, ds, "head", None)
    r = compare(api, base, plain)
    assert r.status_code == 201
    assert api.get(f"{P}/repositories", headers=hdr("bob")).json() == []

    other = api.post("/v1/projects", json={"slug": "other", "name": "other"}, headers=hdr("admin"))
    with Session(engine) as db:
        db.add(GithubRepository(installation_id=1, repo_id=7, full_name="o/taken", project_id=uuid.UUID(other.json()["id"])))
        db.commit()
    run(api, ds, "base", {"repo": "o/taken", "pr_number": 1}, expect=422)
    run(api, ds, "base", {"repo": "o/r", "commit_sha": "zz"}, expect=422)


def test_source_is_omitted_without_a_repository_and_bad_commit_is_dropped():
    assert cg.source_of(None, 3, SHA_A) is None
    assert cg.source_of("o/r", 3, "abc") == {"repo": "o/r", "pr_number": 3}
    assert "tab=repositories" in cg.repository_link("https://arg.example/", "p1", "o/r", 3)
