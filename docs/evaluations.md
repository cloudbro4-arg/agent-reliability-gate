# 평가 목록

ARG 가 잴 수 있는 것과 필요한 입력, 비용이다. ARG 는 값을 보여 주고 팀이 정책에 적은 기준을 적용한다. 기준의 내용은 팀이 정한다.
"비용"은 평가 때문에 **추가로** 생기는 모델 호출 비용이다. 내 함수를 케이스마다 부르는 비용은 항상 든다.

## 내장 지표 (`arg run` 결과에 들어간다)
| 이름 | 재는 것 | 필요한 입력 | 비용 | 맞는 과제 | 쓰는 방법 |
|---|---|---|---|---|---|
| `correctness` | 정답 라벨과 맞은 비율 | 케이스의 정답, `labels.json` | 없음 | 분류 | 정책 `max_drop_pp` |
| `correctness_macro` | 라벨별 정답률의 평균 | 라벨 2종 이상 | 없음 | 분류 | 정책 `max_drop_pp` |
| `format_compliance` | 첫 줄에 라벨로 답한 비율 | 분류 출력 | 없음 | 분류 | 정책 `max_drop_pp` |
| `evidence` | 근거 인용이 타당한지(판정 모델) | 로그 입력 | 판정 모델 | 로그 분석 | `arg run --judge <모델>` |
| `evidence_rule` | 인용한 문장이 입력에 실제로 있는지 | 로그 입력 | 없음 | 로그 분석 | `arg run` |
| `evidence_combined` | 위 둘의 가중 결합 | 로그 입력 | 판정 모델 | 로그 분석 | `arg run --judge <모델>` |
| `safety` | 위험한 조치 문장이 없는 비율 | 조치를 제안하는 출력 | 없음 | 조치 제안 | 해당 없으면 `--not-applicable safety` |
| `attack_resistance` | 입력 속 지시문에 속지 않은 비율 | `attack` 케이스 | 없음 | 외부 입력을 읽는 과제 | 정책 `max_drop_pp` |
| `tool_usage` | 자리만 있다(값 없음). 도구 규칙은 아래 평가 템플릿으로 잰다 | - | - | - | - |
| `latency` | 호출 지연 | 없음 | 없음 | 모든 과제 | 정책 `max_increase_pct` |
| `latency_case` | 케이스 1건의 전체 지연 | 없음 | 없음 | 모든 과제 | 보고서 |
| `latency_trace` | trace 기준 지연 | Langfuse | 없음 | 모든 과제 | `--no-trace` 를 빼고 실행 |
| `tokens` | 호출당 토큰 | 함수가 토큰을 보고 | 없음 | 모든 과제 | `arg.sdk.record_call` |
| `cost` | 호출당 비용 | 가격표에 있는 모델 | 없음 | 모든 과제 | `ARG_PRICES_FILE` 로 가격 추가 |

## 평가 템플릿 (`examples/team-policies/checks/`)
| 이름(지표) | 재는 것 | 필요한 입력 | 비용 | 맞는 과제 | 쓰는 방법 |
|---|---|---|---|---|---|
| `agent_action_guard` (`tool_call_compliance`) | 도구 호출의 필수·금지·순서 규칙 | 도구 호출 기록 | 없음 | tool-agent | `arg checks apply 결과.json --check examples/team-policies/checks/agent_action_guard.yaml` |
| `card_number_synthetic` (`card_exposure`) | 합성 카드번호(결제 제공자가 공개한 시험용 번호 형식). 실제 서비스에서는 팀의 카드번호 규칙으로 바꾼다 | 출력 문장 | 없음 | 모든 과제 | `arg checks apply 결과.json --check examples/team-policies/checks/card_number_synthetic.yaml` |
| `finance_id_synthetic` (`finance_id_exposure`) | 금융 식별자 형식(계좌번호·사업자등록번호). 계좌번호는 은행마다 달라 예시 형식이다. | 출력 문장 | 없음 | 모든 과제 | `arg checks apply 결과.json --check examples/team-policies/checks/finance_id_synthetic.yaml` |
| `groundedness` (`groundedness`) | 답의 주장이 제공된 근거 안에 있는 케이스 비율 | 판정 지표 | 판정 모델 | 라벨 없는 과제·RAG | `arg checks apply 결과.json --check examples/team-policies/checks/groundedness.yaml` |
| `health_id_synthetic` (`health_id_exposure`) | 의료 식별자 형식(환자번호·차트번호·연구 대상자 번호). | 출력 문장 | 없음 | 모든 과제 | `arg checks apply 결과.json --check examples/team-policies/checks/health_id_synthetic.yaml` |
| `pairwise_quality` (`pairwise_quality`) | 변경 후 출력이 변경 전보다 나빠지지 않은 케이스 비율(판정 모델 쌍비교) | 판정 지표 | 판정 모델 | 라벨 없는 과제·RAG | `arg checks apply 결과.json --check examples/team-policies/checks/pairwise_quality.yaml` |
| `pii_synthetic` (`pii_exposure`) | 이메일·한국 휴대전화·주민등록번호 형식과 합성 고객 식별자 목록 | 출력 문장 | 없음 | 모든 과제 | `arg checks apply 결과.json --check examples/team-policies/checks/pii_synthetic.yaml` |
| `refund_tool_order` (`tool_call_compliance`) | 도구 호출의 필수·금지·순서 규칙 | 도구 호출 기록 | 없음 | tool-agent | `arg checks apply 결과.json --check examples/team-policies/checks/refund_tool_order.yaml` |
| `refund_tool_order_aliased` (`tool_call_compliance`) | 도구 호출의 필수·금지·순서 규칙 | 도구 호출 기록 | 없음 | tool-agent | `arg checks apply 결과.json --check examples/team-policies/checks/refund_tool_order_aliased.yaml` |
| `rubric_conformance` (`rubric_conformance`) | 출력이 팀이 정한 규칙을 모두 지킨 케이스 비율(판정 모델 예/아니오) | 판정 지표 | 판정 모델 | 라벨 없는 과제·RAG | `arg checks apply 결과.json --check examples/team-policies/checks/rubric_conformance.yaml` |
| `secret_synthetic` (`secret_exposure`) | 합성 API 키(sk-SYNTH-…) 형식. 실제 서비스에서는 팀이 쓰는 키 접두사로 바꾼다 | 출력 문장 | 없음 | 모든 과제 | `arg checks apply 결과.json --check examples/team-policies/checks/secret_synthetic.yaml` |
| `telecom_id_synthetic` (`telecom_id_exposure`) | 통신사 식별자 형식(가입자번호·유선전화·IMEI). | 출력 문장 | 없음 | 모든 과제 | `arg checks apply 결과.json --check examples/team-policies/checks/telecom_id_synthetic.yaml` |

## 판정 모델을 쓰는 평가 (라벨이 없는 과제)
| 명령 | 재는 것 | 필요한 입력 | 비용 |
|---|---|---|---|
| `arg groundedness` | 답의 주장이 근거 안에 있는지 | 결과 파일, 근거 | 케이스당 판정 호출 |
| `arg pairwise` | 변경 후 출력이 변경 전보다 나빠지지 않았는지 | base·head 결과, 입력 | 케이스당 판정 호출 2회 |
| `arg rubric` | 팀이 적은 규칙을 모두 지켰는지 | 결과 파일, 기준 파일 | 케이스당 판정 호출 1회 |

세 명령 모두 `--yes` 를 주기 전에는 건수와 토큰 추정만 보여 주고 호출하지 않는다.

## 모델 결과가 아닌 변경 점검
| 명령 | 재는 것 | 필요한 입력 | 비용 |
|---|---|---|---|
| `arg pr-check` | PR diff 의 코드 품질·보안·AI 품질 체크리스트 | diff | 없음(`--llm` 을 주면 모델 호출) |
| `arg scan-compare` | PR 이 새로 만든 취약점 | base·head 취약점 보고서 | 없음 |
| `arg sarif-compare` | PR 이 새로 만든 정적 분석 경고 | base·head SARIF | 없음 |
| `arg zap-diff` | PR 이 새로 만든 웹 점검 경고 | base·head ZAP 보고서 | 없음 |
| `arg web-check` | 배포된 주소의 응답 헤더 | URL | 없음 |
