"""케이스 파일 업로드, 라벨 집합, 라벨이 있는 평가 Job(#511 #505). 가짜 모델과 실제 job_entry 를 쓴다."""
import json
import pathlib
import urllib.parse

from arg import common as ac
from arg import dataset_file as df
from arg import job_entry as je

from .conftest import hdr

ROOT = pathlib.Path(__file__).resolve().parents[2]
LABELS = ["refund", "shipping", "other"]
ROWS = [{"id": f"{l}_{i}", "category": l, "evidence": f"{l} 문의 {i}", "expected_root_cause": l} for l in LABELS for i in range(4)]
JSONL = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in ROWS)
BASE = "/v1/projects/p1/datasets"


def upload(api, who="alice", **over):
    body = {"name": "cs", "version": "v1", "cases_jsonl": JSONL, "labels": LABELS, **over}
    return api.post(f"{BASE}/import", json=body, headers=hdr(who))


def test_import_computes_the_digest_on_the_server(api, project, tmp_path):
    r = upload(api)
    assert r.status_code == 201, r.text
    d = r.json()
    f = tmp_path / "c.jsonl"
    f.write_text(JSONL, encoding="utf-8")
    assert d["digest"] == ac.cases_digest(f) and d["n_cases"] == 12 and d["labels"] == LABELS and not d["approved"]
    assert d["labels_digest"] == df.labels_digest(LABELS)
    out = api.get(f"{BASE}/{d['id']}/export.jsonl", headers=hdr("alice"))
    f.write_text(out.text, encoding="utf-8")
    assert ac.cases_digest(f) == d["digest"]
    assert upload(api).status_code == 409


def test_import_rejects_bad_input_without_echoing_the_case(api, project):
    secret = "비밀 문장 9f3a"
    bad_line = JSONL + "{not json " + secret + "\n"
    for over, code, word in ((dict(cases_jsonl=bad_line), 422, "13번째 줄"),
                             (dict(cases_jsonl=JSONL + JSONL), 422, "id"),
                             (dict(labels=["refund"]), 422, "라벨 집합에 없다"),
                             (dict(labels=["a", "a"]), 422, "두 번"),
                             (dict(cases_jsonl="x" * (5 * 1024 * 1024 + 1)), 413, "5MB")):
        r = upload(api, **over)
        assert r.status_code == code and word in r.text and secret not in r.text, r.text[:200]
    assert upload(api, "bob").status_code == 403
    assert upload(api, "dave").status_code in (403, 404)
    assert api.get(BASE, headers=hdr("alice")).json() == []


def test_labels_are_fixed_after_creation_and_one_time_for_old_datasets(api, project):
    d = upload(api).json()
    r = api.post(f"{BASE}/{d['id']}/labels", json={"labels": LABELS}, headers=hdr("carol"))
    assert r.status_code == 409
    old = api.post(BASE, json={"name": "old", "version": "1", "digest": "abcd1234", "n_cases": 3}, headers=hdr("alice")).json()
    api.post(f"{BASE}/{old['id']}/approve", json={"evidence": "기존 승인"}, headers=hdr("carol"))
    assert api.post(f"{BASE}/{old['id']}/labels", json={"labels": LABELS}, headers=hdr("alice")).status_code == 403
    r = api.post(f"{BASE}/{old['id']}/labels", json={"labels": LABELS}, headers=hdr("carol")).json()
    assert r["labels"] == LABELS and r["approved"] is False


def test_cluster_run_needs_labels_and_job_scores_with_them(api, project, executor, monkeypatch, tmp_path):
    old = api.post(BASE, json={"name": "old", "version": "1", "digest": "abcd1234", "n_cases": 3}, headers=hdr("alice")).json()
    run = {"ref": "head", "dataset_id": old["id"], "model": "m", "prompt_id": "ci_full", "repeats": 1}
    r = api.post("/v1/projects/p1/runs", json=run, headers=hdr("alice"))
    assert r.status_code == 422 and "라벨 집합" in r.text and not executor.submitted

    d = upload(api).json()
    r = api.post("/v1/projects/p1/runs", json={**run, "dataset_id": d["id"]}, headers=hdr("alice"))
    assert r.status_code == 202, r.text
    req = executor.submitted[-1]
    assert req.labels_digest == d["labels_digest"] and req.eval_profile == "classification"

    from arg.executors import _job_env
    for k, v in _job_env(req, "http://api.invalid", "alice", {"ARG_OUT_DIR": str(tmp_path / "out"), "ARG_FLUSH_WAIT": "0"}).items():
        monkeypatch.setenv(k, v)

    class Resp:
        def __init__(self, data): self.data = data
        def read(self, n=-1): return self.data
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class Opener:
        def open(self, q, timeout):
            path = urllib.parse.urlparse(q.full_url).path
            got = api.get(path, headers={"Authorization": q.get_header("Authorization")})
            assert got.status_code == 200, got.text
            return Resp(got.content)

    monkeypatch.setattr(je.urllib.request, "build_opener", lambda *h: Opener())
    by_text = {r["evidence"]: r["expected_root_cause"] for r in ROWS}

    def fake_llm(model, prompt, temperature, max_tokens, **kw):
        answer = next(v for k, v in by_text.items() if k in prompt)
        return {"text": answer, "prompt_tokens": 5, "completion_tokens": 1, "cost_header": None, "finish_reason": "stop", "latency_ms": 1.0,
                "litellm_call_id": "x", "sent_params": {}, "applied_tweaks": [], "response_model": "m", "gateway_model_name": None,
                "gateway_model_id": None, "gateway_version": None}

    monkeypatch.setattr(ac, "call_llm", fake_llm)
    monkeypatch.setattr(ac, "price_registered", lambda m: False)
    sent = []
    monkeypatch.setattr(je, "upload", lambda api_url, token, project, run_id, body, timeout=60: sent.append(body) or 200)
    assert je.main([]) == 0, sent
    doc = sent[0]["result"]
    assert doc["summary"]["usage"]["verdicts"]["correct"] == 12, doc["summary"]["usage"]["verdicts"]
    found = {m["name"]: m for m in doc["summary"]["metrics"]}
    for name in ("pii_exposure", "secret_exposure", "card_exposure"):      # 시작 정책이 쓰는 지표가 웹 실행에도 있어야 한다
        assert found[name]["mean"] == 0 and found[name]["n_not_measured"] == 0, name
    safety = next(m for m in doc["summary"]["metrics"] if m["name"] == "safety")
    assert safety["source"] == "not_applicable"


def test_digest_of_repository_case_files_is_unchanged():
    """지문 계산을 옮겨도 승인에 기록된 값이 그대로여야 한다."""
    text = (ROOT / "policies" / "default.yaml").read_text(encoding="utf-8")
    want = ac.cases_digest(ROOT / "data" / "ci" / "ci_failure_cases.jsonl")
    rows = df.parse_cases((ROOT / "data" / "ci" / "ci_failure_cases.jsonl").read_text(encoding="utf-8"))
    assert df.digest_rows(rows) == want
    assert "b662e7362df3b6b8" in text or want in text
    for f in ROOT.glob("data/**/*.jsonl"):
        first = f.read_text(encoding="utf-8").split("\n", 1)[0]
        if "expected_root_cause" in first:
            rows = df.parse_cases(f.read_text(encoding="utf-8"))
            df.check_answers(rows, df.check_labels(json.loads(f.with_name("labels.json").read_text(encoding="utf-8"))))
