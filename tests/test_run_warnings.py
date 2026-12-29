"""실행 시작 경고(가격 없는 모델, 1건짜리 라벨)와 워크플로가 쓰는 모델의 단가 존재."""
import pathlib
import re

from arg import prices, runner

ROOT = pathlib.Path(__file__).resolve().parents[1]


def cases(*labels):
    return [{"expected_root_cause": x} for x in labels]


def test_warns_when_price_is_unknown():
    w = runner.start_warnings("no-such-model", cases("a", "a"), priced=False)
    assert len(w) == 1 and "no-such-model" in w[0] and "미측정" in w[0]


def test_warns_about_labels_with_one_case():
    w = runner.start_warnings("m", cases("a", "a", "rare", "solo"), priced=True)
    assert len(w) == 1 and "rare, solo" in w[0]
    assert not runner.start_warnings("m", cases("a", "a", "b", "b"), priced=True)


def test_every_model_in_shipped_workflows_has_a_price():
    files = [*ROOT.glob(".github/workflows/*.yml"), *ROOT.glob("templates/workflows/*.yml"), *ROOT.glob("arg/starter/**/*.yml")]
    used = {m for f in files for m in re.findall(r"^\s*(?:MODEL|JUDGE|CROSS_JUDGE):\s*([\w.\-]+)\s*$", f.read_text(encoding="utf-8"), re.M)} - {"none"}
    assert "solar-mini-4-5" in used
    assert not used - set(prices.configured_prices())
