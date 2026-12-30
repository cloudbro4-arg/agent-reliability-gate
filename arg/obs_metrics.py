"""Metric catalog and query builder for editable dashboards and alert rules (#565).

Users never send PromQL. They pick a metric id from METRICS, optionally one group-by label and up to three exact-match
filters from that metric's allow-lists, and (for counting metrics) a window. The server builds the PromQL here, so a
dashboard or alert rule cannot run an expensive or arbitrary query against Prometheus (same trust boundary as #96).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

OPS_ROUTES = '/metrics|/healthz|/readyz'          # scrape and probe traffic is excluded from request metrics
WINDOWS = ("5m", "15m", "1h", "6h", "24h")
DEFAULT_WINDOW = "1h"
MAX_FILTERS = 3
MAX_VALUE_CHARS = 200


class MetricError(ValueError):
    """The panel or rule spec is not allowed. The message is safe to return to the client."""


@dataclass(frozen=True)
class Q:
    """Pieces the builder fills in: ` by (route)`, `, route`, the label matchers, and the window."""
    by: str
    by_comma: str
    f: str
    w: str

    def sel(self, extra: str = "") -> str:
        inner = ",".join(x for x in (extra, self.f) if x)
        return "{" + inner + "}" if inner else ""


@dataclass(frozen=True)
class Metric:
    id: str
    title: str
    unit: str                                    # rps | s | ratio | count | bool
    expr: Callable[[Q], str]
    group_by: tuple[str, ...] = ()
    filters: tuple[str, ...] = ()
    windowed: bool = False
    fixed: tuple[tuple[str, str, str], ...] = ()     # (label, op, pattern) always applied unless the user filters that label
    description: str = ""


_NO_OPS = (("route", "!~", OPS_ROUTES),)
_FIVE_XX = 'status=~"5.."'


def _quantile(q: str) -> Callable[[Q], str]:
    return lambda x: f"histogram_quantile({q}, sum by (le{x.by_comma}) (rate(arg_api_request_seconds_bucket{x.sel()}[5m])))"


METRICS: tuple[Metric, ...] = (
    Metric("request_rate", "요청률", "rps", lambda x: f"sum{x.by} (rate(arg_api_requests_total{x.sel()}[5m]))",
           ("route", "status", "method"), ("route", "status", "method"), fixed=_NO_OPS, description="초당 API 요청 수(운영 경로 제외)"),
    Metric("error_ratio", "5xx 에러 비율", "ratio",
           lambda x: (f'sum{x.by} (rate(arg_api_requests_total{x.sel(_FIVE_XX)}[5m]))'
                      f" / clamp_min(sum{x.by} (rate(arg_api_requests_total{x.sel()}[5m])), 0.0001)"),
           ("route",), ("route", "method"), fixed=_NO_OPS, description="전체 요청 중 5xx 비율"),
    Metric("latency_p50", "지연 p50", "s", _quantile("0.5"), ("route", "method"), ("route", "method"), fixed=_NO_OPS),
    Metric("latency_p95", "지연 p95", "s", _quantile("0.95"), ("route", "method"), ("route", "method"), fixed=_NO_OPS),
    Metric("latency_p99", "지연 p99", "s", _quantile("0.99"), ("route", "method"), ("route", "method"), fixed=_NO_OPS),
    Metric("gate_decisions", "release 결정 수", "count", lambda x: f"sum{x.by} (increase(arg_gate_decisions_total{x.sel()}[{x.w}]))",
           ("decision", "mode"), ("decision", "mode"), windowed=True, description="기간 안에 내려진 결정 수"),
    Metric("gate_blocked", "차단된 결정 수", "count", lambda x: f"sum (increase(arg_gate_decisions_total{x.sel()}[{x.w}]))",
           windowed=True, fixed=(("decision", "=~", "fail|not_ready"), ("mode", "=", "enforce")),
           description="enforce 모드의 fail·not_ready 수(관찰 모드 제외)"),
    Metric("eval_runs", "평가 실행 수", "count", lambda x: f"sum{x.by} (increase(arg_eval_runs_total{x.sel()}[{x.w}]))",
           ("status",), ("status",), windowed=True),
    Metric("eval_duration_p95", "평가 실행 시간 p95", "s",
           lambda x: f"histogram_quantile(0.95, sum by (le{x.by_comma}) (rate(arg_eval_run_seconds_bucket{x.sel()}[{x.w}])))",
           ("status",), ("status",), windowed=True),
    Metric("api_up", "API 수집 상태", "bool", lambda x: 'max(up{job="arg-api"})',
           description="1=수집됨. 0 이거나 데이터가 없으면 Prometheus 가 API 에 닿지 못한 것"),
)
_BY_ID = {m.id: m for m in METRICS}


def metric(metric_id: str) -> Metric:
    m = _BY_ID.get(metric_id)
    if m is None:
        raise MetricError("알 수 없는 지표다")
    return m


def catalog() -> list[dict]:
    return [{"id": m.id, "title": m.title, "unit": m.unit, "group_by": list(m.group_by), "filters": list(m.filters),
             "windowed": m.windowed, "description": m.description} for m in METRICS]


def _literal(value: str) -> str:
    """A PromQL double-quoted string literal. Escaping backslash and quote is enough to keep the value inside it."""
    if not isinstance(value, str) or not value or len(value) > MAX_VALUE_CHARS or any(ord(c) < 32 for c in value):
        raise MetricError(f"필터 값은 제어 문자 없이 1~{MAX_VALUE_CHARS}자여야 한다")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _matchers(m: Metric, filters: dict[str, str] | None) -> str:
    filters = dict(filters or {})
    if len(filters) > MAX_FILTERS:
        raise MetricError(f"필터는 {MAX_FILTERS}개까지다")
    parts = []
    for label, value in sorted(filters.items()):
        if label not in m.filters:
            raise MetricError(f"이 지표로 거를 수 있는 항목은 {', '.join(m.filters) or '없음'} 이다")
        parts.append(f"{label}={_literal(value)}")
    parts += [f'{label}{op}"{pattern}"' for label, op, pattern in m.fixed if label not in filters]
    return ",".join(parts)


def build(metric_id: str, group_by: str | None = None, filters: dict[str, str] | None = None, window: str | None = None) -> str:
    m = metric(metric_id)
    if group_by and group_by not in m.group_by:
        raise MetricError(f"이 지표로 묶을 수 있는 항목은 {', '.join(m.group_by) or '없음'} 이다")
    w = window or DEFAULT_WINDOW
    if m.windowed and w not in WINDOWS:
        raise MetricError(f"기간은 {', '.join(WINDOWS)} 중 하나다")
    q = Q(by=f" by ({group_by})" if group_by else "", by_comma=f", {group_by}" if group_by else "", f=_matchers(m, filters), w=w)
    return m.expr(q)


def series_label(metric_labels: dict, group_by: str | None, fallback: str) -> str:
    return str(metric_labels.get(group_by) or fallback) if group_by else fallback


def _p(title, metric, group_by=None, window=None, filters=None):
    return {"title": title, "metric": metric, "group_by": group_by, "filters": filters or {}, "window": window}


# Built-in dashboards: read-only, shown on every install, copied to make an editable one. "default" is the original panel set.
DEFAULT_DASHBOARDS = (
    {"id": "default", "name": "개요", "panels": (
        _p("요청률(경로별)", "request_rate", "route"), _p("p95 지연(경로별)", "latency_p95", "route"),
        _p("5xx 에러 비율", "error_ratio"), _p("release 결정(1h, 결정별)", "gate_decisions", "decision", "1h"),
        _p("평가 실행(1h, 상태별)", "eval_runs", "status", "1h"))},
    {"id": "default-api", "name": "API 상태", "panels": (
        _p("API 수집 상태", "api_up"), _p("요청률(상태 코드별)", "request_rate", "status"),
        _p("5xx 에러 비율(경로별)", "error_ratio", "route"), _p("지연 p50", "latency_p50"),
        _p("지연 p95", "latency_p95"), _p("지연 p99", "latency_p99"))},
    {"id": "default-gate", "name": "게이트·평가", "panels": (
        _p("release 결정(24h, 결정별)", "gate_decisions", "decision", "24h"),
        _p("release 결정(24h, 모드별)", "gate_decisions", "mode", "24h"),
        _p("차단된 결정(24h)", "gate_blocked", window="24h"),
        _p("평가 실행(24h, 상태별)", "eval_runs", "status", "24h"),
        _p("평가 실행 시간 p95(24h)", "eval_duration_p95", window="24h"))},
)
DEFAULT_PANELS = DEFAULT_DASHBOARDS[0]["panels"]


def _r(name, metric, op, threshold, for_minutes, severity, group_by=None, window=None, filters=None, no_data="ok"):
    return {"name": name, "metric": metric, "group_by": group_by, "filters": filters or {}, "window": window, "op": op,
            "threshold": threshold, "for_minutes": for_minutes, "severity": severity, "no_data": no_data}


# Default alert rules, added once on a new install (arg/alerts.seed_defaults). Thresholds are starting points, not tuned values.
DEFAULT_RULES = (
    _r("API 수집 끊김", "api_up", "<", 1, 2, "critical", no_data="firing"),
    _r("5xx 에러 많음", "error_ratio", ">", 0.05, 5, "critical"),
    _r("API 응답 느림(p95)", "latency_p95", ">", 2.0, 10, "warning", group_by="route"),
    _r("PR 차단 급증", "gate_blocked", ">", 5, 0, "warning", window="1h"),
    _r("평가 실행 실패", "eval_runs", ">", 2, 0, "warning", window="1h", filters={"status": "failed"}),
    _r("평가 실행 느림(p95)", "eval_duration_p95", ">", 900, 0, "warning", window="1h"),
)
