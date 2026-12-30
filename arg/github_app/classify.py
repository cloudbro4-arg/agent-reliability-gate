"""실패 로그 분류: 현재 분류 경로(classify-p1 프롬프트)를 쓰고, 트리가 있으면 트리 경로를 쓴다. 단계 판정(R -> M -> X -> H)을 적용한다.

모델 호출은 주입한 `llm(model, prompt) -> text` 로만 한다. 분류 전에 모델 사전 검증을 하는 것은 호출하는 쪽(handler)이다.
사람 검토가 필요한 경우(`human_review_needed`): 교차 결과가 갈림, 교차가 필요한데 쓸 수 없는 고위험 라벨, 라벨을 읽지 못함.
"""
from __future__ import annotations

import re
from typing import Callable

from .. import common as ac
from .. import evidence as ev
from .. import labels as L
from .. import tiers

LLM = Callable[[str, str], str]


def classify_prompt(log: str) -> str:
    from .. import prompts
    return prompts.fill_log(prompts.render(prompts.resolve("classify-p1")), log)


_EVIDENCE_PREFIX = re.compile(r"^\s*evidence\s*:\s*", re.I)


def _ask(llm: LLM, model: str, log: str, labels: list[str]) -> dict:
    text = llm(model, classify_prompt(log))
    # classify-p1 answers with one JSON line {"label", "evidence", ...}. Reading only lines after the first lost the evidence (#559)
    label, evidence, mode = ac.parse_label_ex(ev.answer_text(text), labels)
    if label not in labels:          # parse_label_ex 는 읽지 못한 첫 줄을 'unparsed' 로 돌려준다. 후보 이름이 아니면 라벨 없음으로 본다
        label = None
    evidence = _EVIDENCE_PREFIX.sub("", evidence or "").strip()
    score, _, _ = ev.presence(text, log)
    # True: every quoted piece is in the (masked) log. False: the model quoted something the log does not contain. None: no quote
    found = None if score is None else score >= 1.0
    return {"label": label, "evidence": evidence, "evidence_in_log": found, "format_error": label is None, "mode": mode, "model": model}


def classify(log: str, llm: LLM, model: str, cross_model: str | None = None, labels: list[str] | None = None,
             tree=None, cfg: tiers.TierConfig | None = None, same_provider: bool = False) -> dict:
    """반환: {label, evidence, status, made_by, cross_reasons, human_review_needed, main_label, cross_label, model, cross_model, ...}."""
    labels = list(labels or L.ALL)
    main = _ask(llm, model, log, labels)
    cross = None
    reasons = tiers.cross_reasons(main, cfg or tiers.TierConfig())
    if reasons and cross_model:
        cross = _ask(llm, cross_model, log, labels)
    res = tiers.decide("job", main=main, cross=cross, cfg=cfg, tree=tree, same_provider=same_provider)
    unavailable_cross = bool(reasons) and cross is None
    needs_human = res.human_candidate or main["label"] is None or (unavailable_cross and "high_risk" in reasons)
    return {"label": main["label"], "evidence": main["evidence"], "evidence_in_log": main["evidence_in_log"], "status": res.status, "made_by": res.made_by,
            "cross_reasons": reasons, "human_review_needed": needs_human, "main_label": main["label"],
            "cross_label": cross["label"] if cross else None, "model": model, "cross_model": cross_model if cross else None,
            "same_provider": same_provider and cross is not None, "reached": res.reached}
