"""docs/evaluations.md 에 내장 지표와 평가 템플릿이 빠짐없이 있는지 확인한다(#513)."""
import pathlib

from arg import compare
from arg.api import policy_catalog as pc

ROOT = pathlib.Path(__file__).resolve().parents[1]
DOC = (ROOT / "docs" / "evaluations.md").read_text(encoding="utf-8")


def test_every_builtin_metric_and_template_is_listed():
    for name in set(compare.METRICS) | {m["metric"] for m in pc.METRICS} | {"tool_usage", "latency_case"}:
        assert f"`{name}`" in DOC, name
    for f in (ROOT / "examples" / "team-policies" / "checks").glob("*.yaml"):
        assert f"`{f.stem}`" in DOC, f.name


def test_catalog_says_what_each_item_needs():
    assert all(m["needs"] for m in pc.METRICS) and all(c["needs"] for c in pc.CHECKS)
