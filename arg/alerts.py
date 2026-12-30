"""Alert rule evaluation (#565).

The API worker calls `evaluate_all` every minute. Each enabled rule's metric is built by arg/obs_metrics.py (no user
PromQL) and run as an instant query. A rule fires when any returned series meets the condition for `for_minutes`.
Firing and resolving are sent through the notification outbox (`alert.firing`, `alert.resolved`) and kept as AlertEvents.

States: ok, pending (condition met, waiting for `for_minutes`), firing, nodata (no series and no_data=ok), error
(Prometheus failed; a firing rule stays firing so a Prometheus outage does not send a false "resolved").
"""
from __future__ import annotations

import datetime as dt
import logging
import math
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import notify
from . import obs_metrics as om
from .db.models import AlertEvent, AlertRule

_log = logging.getLogger("arg.alerts")
OPS = {">": lambda v, t: v > t, ">=": lambda v, t: v >= t, "<": lambda v, t: v < t, "<=": lambda v, t: v <= t}
SEVERITIES = ("critical", "warning", "info")
MAX_LABELS = 5

# query(promql) -> [(labels, value)]; raises QueryError when Prometheus cannot answer
Query = Callable[[str], list[tuple[dict, float]]]


class QueryError(RuntimeError):
    pass


def http_query(base_url: str, timeout: float = 5.0) -> Query:
    import httpx

    def run(promql: str) -> list[tuple[dict, float]]:
        try:
            r = httpx.get(f"{base_url}/api/v1/query", params={"query": promql}, timeout=timeout)
        except httpx.HTTPError as e:
            raise QueryError("Prometheus 에 연결할 수 없다") from e
        if r.status_code != 200:
            raise QueryError(f"Prometheus 질의 실패(HTTP {r.status_code})")
        try:
            result = r.json().get("data", {}).get("result", [])
        except ValueError as e:
            raise QueryError("Prometheus 응답을 읽을 수 없다") from e
        out = []
        for res in result:
            try:
                v = float(res.get("value", [None, "nan"])[1])
            except (TypeError, ValueError):
                continue
            if math.isfinite(v):
                out.append((res.get("metric", {}), v))
        return out
    return run


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _aware(t: dt.datetime | None) -> dt.datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def check(rule: AlertRule, query: Query) -> tuple[bool | None, float | None, list[str]]:
    """(condition met, worst value, offending series labels). Condition None means no data."""
    rows = query(om.build(rule.metric, rule.group_by, rule.filters, rule.window))
    if not rows:
        return None, None, []
    hits = [(lab, v) for lab, v in rows if OPS[rule.op](v, rule.threshold)]
    pick = max if rule.op in (">", ">=") else min
    if not hits:
        return False, pick(v for _, v in rows), []
    labels = [om.series_label(lab, rule.group_by, "전체") for lab, _ in sorted(hits, key=lambda h: h[1], reverse=pick is max)]
    return True, pick(v for _, v in hits), labels[:MAX_LABELS]


def _fmt(rule: AlertRule, v: float | None) -> str:
    if v is None:
        return "데이터 없음"
    unit = om.metric(rule.metric).unit
    return f"{v * 100:.1f}%" if unit == "ratio" else f"{v:.3f}s" if unit == "s" else f"{v:.2f}/s" if unit == "rps" else f"{v:g}"


def _send(db: Session, rule: AlertRule, kind: str, now: dt.datetime, link: str | None) -> None:
    db.add(AlertEvent(rule_id=rule.id, kind=kind, value=rule.last_value, labels=list(rule.last_labels or []), created_at=now))
    m = om.metric(rule.metric)
    cond = f"{m.title} {rule.op} {_fmt(rule, rule.threshold)}"
    where = f" · {', '.join(rule.last_labels)}" if rule.last_labels else ""
    if kind == "firing":
        title = f"알림 발생: {rule.name} ({cond}, 현재 {_fmt(rule, rule.last_value)}{where})"
        severity = rule.severity
    else:
        title = f"알림 해소: {rule.name} ({cond}, 현재 {_fmt(rule, rule.last_value)})"
        severity = "info"
    fired = _aware(rule.last_fired_at) or now
    notify.notify(db, f"alert.{kind}", {"title": title, "severity": severity, "project": None, "link": link},
                  dedup_key=f"alert:{rule.id}:{kind}:{fired.isoformat()}", now=now)


def step(db: Session, rule: AlertRule, query: Query, now: dt.datetime, link: str | None = None) -> str:
    """Evaluate one rule and move its state. Returns the new state. Does not commit."""
    rule.last_evaluated_at = now
    was_firing = rule.state == "firing"
    try:
        met, value, labels = check(rule, query)
    except (QueryError, om.MetricError) as e:
        rule.last_error = str(e)[:200]
        if not was_firing:
            rule.state, rule.pending_since = "error", None
        return rule.state
    rule.last_error = None
    if met is None and rule.no_data == "firing":
        met, labels = True, ["데이터 없음"]
    if met is None and was_firing:
        # series vanished (API restart, scrape gap): stay firing instead of sending a false "resolved"
        rule.last_labels = ["데이터 없음"]
        return "firing"
    rule.last_value, rule.last_labels = value, labels
    if met:
        if was_firing:
            return "firing"
        since = _aware(rule.pending_since) if rule.state == "pending" else None
        since = since or now
        if now - since >= dt.timedelta(minutes=rule.for_minutes):
            rule.state, rule.pending_since, rule.last_fired_at = "firing", None, now
            _send(db, rule, "firing", now, link)
        else:
            rule.state, rule.pending_since = "pending", since
        return rule.state
    rule.pending_since = None
    rule.state = "nodata" if met is None else "ok"
    if was_firing:
        _send(db, rule, "resolved", now, link)
    return rule.state


BUDGET_SECONDS = 40.0      # one cycle runs every 60 s; stop early so notification delivery on the same thread keeps up


def resolve(db: Session, rule: AlertRule, now: dt.datetime | None = None, link: str | None = None) -> None:
    """Send "resolved" for a firing rule that is being disabled, so the channel does not keep an open alert."""
    if rule.state == "firing":
        _send(db, rule, "resolved", now or _now(), link)


def evaluate_all(db: Session, query: Query, now: dt.datetime | None = None, link: str | None = None,
                 budget: float = BUDGET_SECONDS, clock=None) -> int:
    """Evaluate enabled rules, least recently evaluated first, within `budget` seconds. Rows are locked (skipped if another
    replica holds them) and committed per rule. Rules left over run first in the next cycle."""
    import time
    clock = clock or time.monotonic
    start = clock()
    now = now or _now()
    ids = list(db.scalars(select(AlertRule.id).where(AlertRule.enabled.is_(True))
                          .order_by(AlertRule.last_evaluated_at.asc().nulls_first(), AlertRule.name)))
    done = 0
    for rid in ids:
        if clock() - start > budget:
            _log.warning("알림 규칙 평가 시간 초과: %d개 중 %d개만 평가", len(ids), done)
            break
        rule = db.scalar(select(AlertRule).where(AlertRule.id == rid).with_for_update(skip_locked=True))
        if rule is None:
            continue
        try:
            step(db, rule, query, now, link)
            db.commit()
            done += 1
        except Exception as e:            # one broken rule must not stop the rest; type only, no query text
            db.rollback()
            _log.warning("알림 규칙 평가 오류: %s", type(e).__name__)
    return done
