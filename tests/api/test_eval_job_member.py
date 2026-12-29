"""웹에서 만든 프로젝트에서도 평가 Job 이 데이터셋을 읽고 결과를 올린다(#505)."""
from __future__ import annotations

from .conftest import hdr


def _create(api, slug):
    r = api.post("/v1/projects", json={"slug": slug, "name": slug}, headers=hdr("admin"))
    assert r.status_code == 201, r.text


def test_new_project_grants_evaluator_to_the_eval_job_subject(api, monkeypatch):
    monkeypatch.setenv("ARG_EVAL_JOB_SUBJECT", "dave")
    _create(api, "p9")
    r = api.get("/v1/projects/p9", headers=hdr("dave"))
    assert r.status_code == 200 and r.json()["my_role"] == "evaluator", r.text
    audit = api.get("/v1/projects/p9/audit", headers=hdr("admin")).text
    assert "dave" in audit


def test_without_the_setting_no_extra_member_is_added(api, monkeypatch):
    monkeypatch.delenv("ARG_EVAL_JOB_SUBJECT", raising=False)
    _create(api, "p9")
    assert api.get("/v1/projects/p9", headers=hdr("dave")).status_code == 403


def test_creator_who_is_the_job_subject_stays_admin(api, monkeypatch):
    monkeypatch.setenv("ARG_EVAL_JOB_SUBJECT", "root")
    _create(api, "p9")
    assert api.get("/v1/projects/p9/audit", headers=hdr("admin")).status_code == 200
