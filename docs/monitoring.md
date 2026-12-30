# 모니터링: 내보내는 것과 기존 관측 서비스에 붙이는 방법

ARG 는 **표준 형식으로 내보내기만 합니다.** 수집·저장·시각화는 이미 쓰는 관측 서비스(또는 직접 구성한 스택)가 맡습니다. 특정 벤더 SDK 에 의존하지 않습니다.

> 검증 범위(2026-12-30): `/metrics` 형식·라벨·민감정보 부재는 자동 시험(`tests/api/test_telemetry.py`)으로 확인했습니다. Zadara 에서는 번들 Prometheus(`observability.prometheus.enabled=true`)가 `arg-api` 를 수집하고(target up), 웹 '관측' 탭이 API 프록시로 같은 Prometheus 를 읽습니다(#49). OTLP trace 는 OpenTelemetry Collector 0.167(OTLP/HTTP receiver)로 실제 수신해 `service.name=arg-api`, `http.route`, `http.response.status_code`, `arg.project` 속성을 확인했고 토큰·본문이 없는 것도 확인했습니다. 벤더 SaaS(Grafana Cloud, Datadog 등)로의 전송은 확인하지 않았습니다.

## 1. 내보내는 것
| 신호 | 형식 | 켜는 방법 | 내용 |
|---|---|---|---|
| 지표 | Prometheus 텍스트 (`GET /metrics`) | 항상 켜짐. `ARG_METRICS_TOKEN` 을 주면 Bearer 필요 | 요청 수·지연(라우트 템플릿 라벨), 평가 실행 수·시간, release 결정 수 |
| 로그 | stdout JSON 한 줄 | 항상 | 시각, 수준, 메서드, 라우트, 상태, 지연, project, run_id, request_id, trace_id |
| trace | OTLP/HTTP | `OTEL_EXPORTER_OTLP_ENDPOINT` 를 주면 켜짐(기본 꺼짐) | 요청마다 span(메서드, 라우트 템플릿, 상태, project, run_id) |

넣지 않는 것: 프롬프트·응답 본문, 토큰, 쿼리 문자열, 사용자 식별자(subject). `/metrics` 는 **클러스터 내부 scrape 전용**이며 Ingress 로 노출하지 않습니다.

## 2. 외부 관측 서비스에 trace 보내기 (OTLP)
엔드포인트는 일반 값이고, **인증 헤더는 Secret** 으로 넣습니다(차트 기본값은 모두 꺼짐).

1. 헤더 Secret 만들기 — 값은 `key=value` 쌍(여러 개면 쉼표). 예(형식만 보여 줍니다):
   ```
   authorization=Bearer <토큰>
   ```
   파일에 한 줄로 저장한 뒤 `kubectl -n <ns> create secret generic arg-otlp-headers --from-file=headers=./headers.txt`, 사용 후 파일 삭제(셸 기록에 남기지 않기: [시크릿 가이드](secret-handling.md)).
2. 차트 값:
   ```bash
   helm upgrade --install arg deploy/helm/arg -n <ns> ... \
     --set api.otlpEndpoint=https://<수집기 또는 서비스의 OTLP/HTTP 주소> \
     --set api.secrets.otlpHeaders.name=arg-otlp-headers
   ```
   `api.secrets.otlpHeaders` 만 주고 `api.otlpEndpoint` 를 비우면 설치가 실패합니다(조용히 무시되는 것 방지).
3. 서비스 이름은 `arg-api`(`OTEL_SERVICE_NAME` 으로 바꿀 수 있음, `api.env` 에 추가).

### 서비스별 연결 요령 (일반 안내 — 각 서비스에서 실제 확인하지 않았습니다)
| 대상 | 방법 |
|---|---|
| 자체 OpenTelemetry Collector | 수집기에서 OTLP/HTTP(4318) receiver 를 켜고 `api.otlpEndpoint=http://<collector>:4318`. 수집기에서 원하는 백엔드(Tempo, Jaeger, 벤더)로 export |
| Grafana Cloud · Datadog 등 SaaS | 각 서비스가 안내하는 **OTLP/HTTP 엔드포인트와 인증 헤더**를 위 값으로 넣기. 서비스별 헤더 형식은 해당 문서를 따를 것 |
| 아무 것도 없음 | 비워 두기(기본). 지표는 `/metrics` 를 직접 확인 |

주의: OTLP/HTTP 는 SDK 기본 경로 `/v1/traces` 를 엔드포인트에 자동으로 덧붙입니다. 서비스가 다른 경로를 요구하면 `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` 를 `api.env` 로 넣으세요.

## 3. 지표 scrape
- Prometheus Operator 가 있는 클러스터: `serviceMonitor.enabled=true`(CRD 가 없으면 매니페스트가 거부됩니다). `/metrics` 인증을 켰다면 `api.secrets.metricsToken` 이름을 함께 주면 같은 Secret 을 씁니다.
- 일반 Prometheus: `deploy/monitoring/prometheus-scrape.example.yml` 참고.
- 네트워크 정책을 켠 경우 `networkPolicy.monitoringNamespace` 에 Prometheus 가 있는 네임스페이스를 넣어야 scrape 가 허용됩니다.

## 4. 웹 관측 화면: 대시보드와 알림 규칙 (#565)
웹 **관측** 탭은 API 를 거쳐 Prometheus 를 읽습니다(`ARG_PROMETHEUS_URL`). **번들 Prometheus 는 기본으로 켜져 있어** 로컬(`install_local.sh`), 서버 1대(`install_server.sh`, AWS 포함), Helm 직접 설치 모두 설치 직후 관측 탭·기본 대시보드·기본 알림 규칙이 동작합니다. 기존 Prometheus 를 쓰려면 `observability.prometheus.enabled=false` 와 `externalUrl`, 아예 끄려면 `enabled=false` 만 둡니다. 번들은 메모리 256~512Mi, 디스크 2Gi(3일 보관)를 씁니다. 알림 메시지 시각은 차트 기본 `api.notifyTimezone: Asia/Seoul` 입니다.

- **대시보드**: 기본 대시보드 3개가 들어 있습니다. **개요**(요청률, p95 지연, 5xx 비율, 결정 수, 평가 실행 수), **API 상태**(수집 상태, 상태 코드별 요청률, 경로별 5xx, 지연 p50·p95·p99), **게이트·평가**(결정·모드별 결정, 차단 수, 평가 실행 수·시간, 24h). 기본 대시보드는 바꿀 수 없고, 플랫폼 관리자가 복사해 새 대시보드를 만듭니다. 패널마다 지표, 묶음(경로·상태·결정 등), 필터 하나, 집계 기간을 고르고 순서를 바꿉니다. 로그인한 사람은 모두 봅니다.
- **지표 목록**: 요청률, 5xx 에러 비율, 지연 p50·p95·p99, release 결정 수, 차단된 결정 수(enforce 의 fail·not_ready), 평가 실행 수, 평가 실행 시간 p95, API 수집 상태(`up`).
- **임의 PromQL 은 받지 않습니다.** 화면은 지표 id·묶음·필터만 보내고 쿼리는 서버가 만듭니다(`arg/obs_metrics.py`). 필터 값은 문자열로만 들어갑니다.
- **알림 규칙**: 지표, 조건(`>` `>=` `<` `<=`), 기준값, 지속 시간(분), 심각도를 정합니다. API 가 1분마다 평가하고, 묶음을 고르면 그중 하나라도 조건을 넘으면 발생합니다. 상태는 정상·대기·발생·데이터 없음·평가 오류이고, 규칙마다 발생·해소 이력이 남습니다. "데이터가 없으면 발생으로 보기"를 켜면 API 가 수집되지 않을 때도 알립니다.
- **기본 알림 규칙**: 새 설치에서 처음 한 번 6개가 들어갑니다. API 수집 끊김(2분, 심각, 데이터 없으면 발생), 5xx 에러 많음(> 5%, 5분, 심각), API 응답 느림(경로별 p95 > 2초, 10분), PR 차단 급증(1시간 > 5건), 평가 실행 실패(1시간 > 2건), 평가 실행 느림(p95 > 15분). 기준값은 출발점이니 팀에 맞게 바꾸세요. 지운 규칙은 재시작해도 다시 생기지 않고, **기본 규칙 다시 추가** 버튼으로 빠진 것만 되돌립니다.
- **메시지 모양**: 심각도 색 막대와 아이콘(🔴 심각, 🟠 주의, 🔵 정보, ✅ 해소), 한 줄 요약, 조건·현재 값·대상 칸, 대시보드 열기 버튼이 붙습니다. 시각은 `ARG_NOTIFY_TZ`(예: `Asia/Seoul`, Helm `api.env`) 시간대로 보이고 기본은 UTC 입니다. 버튼 링크는 `ARG_PUBLIC_ORIGIN` 이 있을 때만 붙습니다.
- **전송**: 발생·해소는 **알림** 화면에서 `관측 알림 발생`·`관측 알림 해소` 를 구독한 채널(Slack·Discord·Google Chat)로 갑니다. Prometheus 가 응답하지 않으면 이미 발생한 규칙은 발생 상태를 유지합니다(잘못된 해소 알림 방지).
- 규칙 추가 전에 **지금 값 확인**으로 현재 값과 조건 충족 여부를 봅니다.

검증(2026-12-30): 지표 목록의 모든 조합(68개 쿼리)이 실제 Prometheus 3.1 에서 문법 오류 없이 실행됨을 확인했습니다. 로컬 API 를 실제 Prometheus 가 수집하는 환경에서 규칙이 1분 안에 발생하고 이력이 남는 것, 웹에서 대시보드 복사·편집·저장과 규칙 추가가 되는 것을 브라우저로 확인했습니다.

## 5. 한계
- 로그를 어디로 보낼지는 ARG 가 정하지 않습니다(stdout → 클러스터 로그 수집기).
- 알림 평가는 API 프로세스 안에서 돕니다. API 가 꺼지면 평가도 멈추므로, API 가 꺼졌을 때의 알림은 Prometheus·Alertmanager 같은 외부 감시가 더 확실합니다.
- 대시보드는 플랫폼 공용입니다. 프로젝트별 대시보드와 패널 크기 조절은 없습니다.

## 결정 지표의 `mode` 라벨 (#348)

`arg_gate_decisions_total{decision, mode}`: `mode` 는 `enforce` 또는 `observe` 다. 관찰 모드의 `fail` 은 병합을 막지 않았으므로 차단 알람에는 `mode="enforce"` 만 쓴다.

```promql
sum(increase(arg_gate_decisions_total{decision=~"fail|not_ready", mode="enforce"}[1h]))
```

결정 통계 API(`/v1/projects/{slug}/decisions/stats`)의 `enforced_blocked` 는 enforce 결정 중 fail·not_ready 비율이고, `awaiting_approval` 은 팀 정책으로 승인 대기가 된 warn 건수다. `blocked_ratio` 는 결정 값 기준이라 관찰 기간에는 실제 차단 비율이 아니다.
