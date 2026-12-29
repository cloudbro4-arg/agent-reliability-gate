"""게이트 판정을 함께 싣는 PR 코멘트는 '차단하지 않는다'고 말하지 않는다(#504)."""
from __future__ import annotations

import json
import pathlib

from arg import compare

FIX = pathlib.Path(__file__).resolve().parents[1] / "ci" / "fixtures"


def _markdown(decision):
    b, h = (json.loads((FIX / n).read_text(encoding="utf-8")) for n in ("base.json", "head.json"))
    return compare.markdown(b, h, compare.build(b, h), decision=decision)


def test_report_alone_says_it_does_not_block():
    md = _markdown(None)
    assert "report-only" in md and "차단하지 않고" in md


def test_report_with_gate_decision_does_not_claim_report_only():
    md = _markdown("fail")
    assert "report-only" not in md and "차단하지 않고" not in md
    assert "허용 오차" in md and "판정 FAIL" in md
