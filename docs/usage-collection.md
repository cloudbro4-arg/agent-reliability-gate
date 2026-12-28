# 평소 AI 호출 수집 (#512)

PR 평가 실행이 아닌, 평소에 쓰는 AI 호출의 모델·토큰·비용을 '사용량' 화면에 모은다. **설정한 도구만 보인다.**

## 무엇을 저장하는가

| 저장함 | 저장하지 않음 |
|---|---|
| 시각, 요청 모델, 응답 모델, 토큰 수(입력·출력·캐시), 비용, 지연, 성공 여부, 프롬프트 이름·버전·지문, 업로드에 쓴 API 키 | 입력·출력 본문, 오류 문장, 태그, 도구 인자, 이메일, 계정·조직 식별자, 세션 ID |

누구의 호출인지는 업로드에 쓴 API 키로만 구분한다. 평가 실행 사용량, 게이트웨이 지출과는 합치지 않는다(같은 호출이 겹쳐 셀 수 있다).

## 업로드 전용 키

웹 'API 키'에서 **업로드 전용**을 선택해 발급한다. 이 키로는 아래 두 업로드 경로만 부를 수 있고, 프로젝트의 평가자 이상 권한이 있어야 한다.
토큰은 환경 변수나 비밀 저장소에 두고 저장소에 커밋하지 않는다.

## SDK 기록 올리기

```bash
ARG_API_TOKEN=... arg calls upload --api https://<ARG 주소> --project <프로젝트>
```

`./.arg/records/calls.jsonl` 에서 위 표의 필드만 골라 보낸다. 다시 실행해도 같은 기록은 한 번만 저장된다.
주기적으로 올리려면 사용하는 작업 스케줄러에 이 명령을 등록한다.

## Claude Code

Claude Code 의 OpenTelemetry 지표를 ARG 로 보낸다. ARG 는 `claude_code.token.usage`, `claude_code.cost.usage` 만 읽는다.

```bash
export CLAUDE_CODE_ENABLE_TELEMETRY=1
export OTEL_METRICS_EXPORTER=otlp
export OTEL_EXPORTER_OTLP_PROTOCOL=http/json
export OTEL_EXPORTER_OTLP_ENDPOINT=https://<ARG 주소>/v1/projects/<프로젝트>/otlp
export OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer <업로드 전용 키>"
```

- 비용은 Claude Code 가 계산한 **추정값**(API 단가 환산)이며 실제 청구액이 아니다. 구독 사용자는 이 금액을 따로 내지 않는다.
- 지표는 호출 건수를 알려 주지 않아 '호출' 열이 비어 있다. 지연과 프롬프트도 없다.
- Claude Code 가 보내는 지표에는 이메일과 계정 식별자 속성이 들어 있다. ARG 는 읽지 않고 저장하지 않는다. 다만 **전송 요청 자체에는 포함되므로** HTTPS 주소만 쓴다.

## 확인 범위 (2026-12-28)

- 확인: 개발 컴퓨터의 Claude Code 2.1.346 에서 호출 1번을 로컬 수신기로 받아 `http/json`, delta 지표, 토큰 종류 4개(`input`, `output`, `cacheRead`, `cacheCreation`)와 비용 지표가 나오는 것을 확인했다. ARG 수신 API 는 같은 모양의 시험 데이터로 검사했다.
- 확인하지 않음: 실제 Claude Code 에서 배포된 ARG 로 직접 보내는 연결, 데스크톱 앱 밖의 순수 터미널 구독 로그인.
- 다른 코딩 도구의 지표는 받지 않는다.
