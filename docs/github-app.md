# GitHub App: PR 의 CI/CD 실패를 받아 원인을 분류한다

ARG GitHub App 을 저장소에 설치하면, PR 의 워크플로가 실패했을 때 ARG 서버가 실패 job 의 로그를 읽어 원인 라벨을 정하고 **PR 코멘트 1개를 갱신**한다. 사용자의 저장소에 워크플로 파일을 넣지 않고, PR 의 코드를 ARG 서버에서 실행하지 않는다(로그만 읽는다).

구현: `arg/github_app/`(웹훅·인증·클라이언트·로그·분류·코멘트·저장소·처리 흐름), 라우트 `POST /github/webhook`(`arg/api/github_routes.py`), 테이블 3개(마이그레이션 0017).

## 처리 흐름

1. GitHub 가 `workflow_run`(action `completed`) 웹훅을 보낸다.
2. 서명(`X-Hub-Signature-256`, HMAC-SHA256)을 검증한다. 틀리면 401 이고 아무것도 하지 않는다(통과하기 전에는 본문도 해석하지 않는다).
3. `X-GitHub-Delivery` 가 이미 처리한 값이면 무시한다(`github_deliveries`).
4. `conclusion` 이 `failure`·`timed_out` 이 아니면 종료한다. 연결된 PR 을 찾는다(없으면 커밋으로 조회, 그래도 없으면 분류·저장만 한다).
5. App 비공개 키로 JWT(RS256, 유효 9분)를 만들고 설치 토큰을 받는다. 토큰은 메모리에서만 쓴다.
6. 실패 job 목록(`filter=latest`)과 각 job 로그를 받는다. 로그 다운로드는 302 리다이렉트이고 주소는 1분 뒤 만료된다(GitHub 문서로 확인). 리다이렉트 주소는 **토큰 없이** 받는다.
7. 로그에서 비밀값처럼 보이는 문자열을 가리고(`arg/github_app/logs.py`), 실패 구간만 잘라 DB 에 저장한다. 가린 뒤에 자른다.
8. **모델 사전 검증**(`arg/preflight.py`)을 한다. 멈춤이면 분류하지 않고 코멘트에 "모델 검증 실패로 분류하지 않음"과 사유를 적는다.
9. 분류한다: `classify-p1` 프롬프트로 메인 모델 1회, 단계 판정(`arg/tiers.py`)이 교차를 요구하면 교차 모델 1회.
10. DB 에 저장하고 PR 코멘트를 만들거나 갱신한다(본문의 마커로 기존 코멘트를 찾아 갱신, 새로 쌓지 않는다).

## 설정(환경 변수, 값은 저장소·로그에 쓰지 않는다)

| 이름 | 용도 |
|---|---|
| `ARG_GITHUB_WEBHOOK_SECRET` | 웹훅 서명 검증 |
| `ARG_GITHUB_APP_ID` | App id |
| `ARG_GITHUB_APP_PRIVATE_KEY` 또는 `ARG_GITHUB_APP_PRIVATE_KEY_FILE` | 비공개 키(PEM). 서명에 `cryptography` 가 필요: `pip install "arg-gate[github-app]"` |
| `ARG_GITHUB_APP_MODEL`, `ARG_GITHUB_APP_CROSS_MODEL` | 메인·교차 모델(기본 `solar-pro4`, `gpt-6-luna`) |
| `ARG_GITHUB_APP_FORK_COMMENT=1` | fork PR 에도 코멘트(기본 끔, 아래 D-1) |
| `ARG_GITHUB_APP_MAX_JOBS` | 한 실행에서 분류할 실패 job 상한(기본 5) |
| `ARG_PUBLIC_ORIGIN` | 코멘트의 대시보드 링크 기준 |

## 권한

`deploy/github-app/manifest.json` 의 값이다. 웹훅 이벤트는 `workflow_run` 만 구독한다(`installation`, `installation_repositories` 는 App 이 항상 받는다).

| 저장소 권한 | 수준 | 쓰는 곳 | 없으면 |
|---|---|---|---|
| Metadata | 읽기 | 저장소 목록·조회 | App 을 쓸 수 없다 |
| Actions | 읽기 | 실패 job 목록·로그 | 분류가 안 된다 |
| Pull requests | 쓰기 | PR 코멘트, 커밋의 PR 조회, 연결 PR 만들기 | 코멘트·연결 PR 실패 |
| Contents | 쓰기 | 연결 PR 의 새 브랜치와 파일(`git/refs`, `contents`) | 연결 PR 만 실패 |
| Workflows | 쓰기 | `.github/workflows/arg-pr-eval.yml` 추가 | 연결 PR 만 실패 |

- 연결 PR 에 쓰는 토큰은 고른 저장소 1개와 Contents·Workflows·Pull requests 쓰기, Metadata 읽기로 좁혀서 그때마다 받는다. 분류에 쓰는 설치 토큰은 App 의 전체 권한을 가지며 메모리에만 둔다.
- App 은 새 브랜치(`arg/setup-*`)에만 쓰고 기본 브랜치에 push 하지 않는다. 있는 파일은 바꾸지 않는다.

**확인 상태(2026-12-29, 실제 App 설치):** 비공개 저장소 2개에 설치하고, 권한을 하나씩 좁힌 설치 토큰으로 확인했다.
- Actions 읽기만으로 실패 job 목록과 로그를 받는다. Metadata 만으로는 거부된다.
- Pull requests 쓰기만으로 PR 코멘트 작성·수정·삭제가 된다. Issues 쓰기만으로는 403 이다. 그래서 Issues 권한은 뺐다.
- 커밋의 PR 조회는 Pull requests 읽기로 된다.
- 연결 PR(브랜치·파일·워크플로·PR 만들기)은 Contents·Workflows·Pull requests 쓰기로 실제로 만들어졌다.
- 로그 다운로드는 302 리다이렉트이고, 토큰 없이 받는다. GitHub 쪽 로그 보관 기간과 웹훅 재전송 규칙은 **미확인**이다.

## 설치 절차 (사용자가 직접 해야 하는 부분)

GitHub App 만들기는 GitHub 웹에서 로그인한 사용자의 확인(저장소·계정 선택, 비공개 키 내려받기)이 필요해서 ARG 가 대신 하지 않는다.

1. `deploy/github-app/manifest.json` 의 `REPLACE-WITH-YOUR-ARG-HOST` 를 공개 HTTPS 주소(예: 운영 `https://<IP>.nip.io`)로 바꾼다. 웹훅 주소는 `<주소>/github/webhook` 이다.
2. GitHub -> Settings -> Developer settings -> GitHub Apps -> New GitHub App 에서 매니페스트 값대로 만든다(또는 매니페스트 흐름 사용). 웹훅 비밀값을 정한다.
3. App id 를 적어 두고 비공개 키(.pem)를 내려받는다. **키 파일은 저장소·채팅에 올리지 않는다.**
4. 서버에 환경 변수로 넣는다(K8s Secret): `ARG_GITHUB_WEBHOOK_SECRET`, `ARG_GITHUB_APP_ID`, `ARG_GITHUB_APP_PRIVATE_KEY_FILE`(Secret 마운트 경로), 모델 키는 기존 게이트웨이 설정을 따른다.
5. 대상 저장소에 App 을 설치하고, 일부러 실패하는 워크플로를 PR 에서 돌려 코멘트가 1개 붙는지 확인한다(완료 기준, 4.7).

## Kubernetes(Helm) 배포

차트(`deploy/helm/arg`)가 GitHub App 을 지원한다(기본 꺼짐). 켜면 API 파드에 환경 변수·비밀 마운트가 생기고 Ingress 에 `/github` 경로(API 로)가 추가된다. 웹훅 주소가 웹 앱이 아니라 API 로 가야 하기 때문이다.

1. Secret 을 릴리스 네임스페이스에 만든다. 값은 셸 기록·채팅에 남기지 않는다(파일에서 읽는다):

```bash
kubectl -n <릴리스 네임스페이스> create secret generic arg-github-app   --from-file=private-key.pem=<App 비공개 키 파일>   --from-file=webhook-secret=<웹훅 비밀값을 담은 파일>   --from-file=gateway-key=<모델 게이트웨이 키를 담은 파일>
```

2. values 로 켠다:

```yaml
api:
  githubApp:
    enabled: true
    appId: "<App id>"
    gatewayUrl: "https://api.upstage.ai"   # 또는 api.upstage.ai 와 다른 분류용 게이트웨이. api.upstream.litellmBaseUrl 이 있으면 그 값을 쓴다
    model: solar-pro4
    crossModel: ""        # 같은 게이트웨이에서 쓸 수 있는 교차 모델. luna 는 OpenAI 라 Upstage 게이트웨이에서는 못 쓴다 -> 비우면 교차 없이 분류한다
```

3. 외부 HTTPS(GitHub API, 모델 게이트웨이) egress 는 기존 `networkPolicy.externalEgressPorts`(기본 443, 사설 대역 제외) 규칙이 이미 연다. 이 값을 비우거나 좁혔다면 GitHub API 와 게이트웨이 주소가 허용되는지 확인한다.
4. 웹훅 주소는 `https://<ingress.host>/github/webhook` 이고, `api.publicOrigin`·TLS 가 설정돼 있어야 GitHub 가 호출할 수 있다.

서버 1대 설치(`scripts/install_server.sh`)에서는 Secret 을 만든 뒤 `ENABLE_GITHUB_APP=1 GITHUB_APP_ID=<숫자>` 로 켠다(선택: `GITHUB_APP_GATEWAY_URL`, `GITHUB_APP_CROSS_MODEL`). 비밀값은 Helm 값으로 넘기지 않는다.

확인(2026-12-29): AWS EC2 1대(K3s)에 설치해 GitHub 웹훅 수신, 실패 로그 분류, PR 코멘트를 확인했다. 비루트 API 가 비공개 키를 읽도록 App 을 켠 경우에만 `fsGroup: 10001` 과 파일 모드 `0440` 을 준다(이전 `0400` 은 모든 웹훅에 500 을 냈다).

## 보안

- 서명이 틀린 요청은 거부한다. 비밀값이 설정되지 않았으면 503 이다(서명 없이 받지 않는다).
- 로그는 신뢰할 수 없는 입력이다. 로그 속 지시문이 판정 모델에 영향을 주는지는 기존 `attack_resistance` 지표 체계로 따로 본다(이 처리 흐름에서 측정하지 않았다).
- 마스킹 순서 주의: 기존 `checklist.mask` 를 먼저 적용하면 PEM 헤더가 바뀌어 비공개 키 본문이 남는 결함이 시험에서 발견되어, 이 모듈의 패턴을 먼저 적용하도록 고정했다.
- 분류 결과는 저장소에 연결한 프로젝트에서만 보인다. 연결 전에 저장한 결과는 어느 프로젝트에서도 보이지 않는다. 저장소가 다른 설치(계정)로 옮겨가면 연결을 해제한다.

## 한계와 결정 대기

- **D-1(fork PR 코멘트):** 기본은 분류·저장만 하고 코멘트를 게시하지 않는다(임시 기본값, 테스트 때 확정).
- 웹훅을 요청 안에서 동기로 처리한다. 모델 호출이 길어 GitHub 의 응답 제한(10초)을 넘기면 GitHub 가 실패로 표시하고 재전송할 수 있다. 중복은 전달 기록과 (run, job) 고유 제약으로 막는다. 큐·백그라운드 처리는 아직 없다.
- 실제 GitHub 에서 확인한 범위(2026-12-29): 설치·저장소 동기화, 저장소별 프로젝트 연결, 연결 PR 2종(서버 데이터셋, 시작 파일), PR 점수 코멘트와 서버 업로드(무해한 변경 WARN, 분류기 결함 FAIL -25%p), 웹의 저장소·PR 이력, CI 실패 분류(`test_failure`)와 코멘트.
- 처음 설치에서 실패 로그가 160자(러너 머리말)만 저장돼 분류가 늘 `unspecified_failure` 였다. 체크리스트 근거용 마스킹 함수를 재사용한 결함이었고 고쳤다.
- 분류의 근거(evidence) 칸이 비어 있었다. 프롬프트는 JSON 한 줄로 근거를 돌려주는데 분류기가 둘째 줄부터만 읽었다. 고친 뒤에는 근거 인용을 가린 로그와 대조해, 로그에 없는 인용이면 PR 코멘트와 웹에 "로그에서 찾지 못한 인용" 으로 표시한다(#559).
- 무료 조직 플랜의 비공개 저장소에서는 필수 검사(브랜치 보호)를 켤 수 없다. 머지 차단에는 공개 저장소이거나 유료 플랜이 필요하다.
- 웹의 **저장소** 화면은 CI 실패 분류를 저장소·PR 별로 좁혀 보여 준다(PR 코멘트의 링크도 여기로 온다). 평가 결과와 분류 결과를 한 표로 묶지는 않는다.
- 경로 1(프롬프트 출력 평가)과 경로 2 결과를 하나의 코멘트로 합치는 것(S-8)은 아직 없다. 각각 별도 코멘트다.

## 저장소 연결과 연결 PR

- App 설치·저장소 추가·제거 이벤트로 저장소 목록을 맞춘다. 웹훅이 빠졌으면 **저장소** 화면의 "다시 불러오기"를 누른다(플랫폼 관리자).
- 웹훅을 한 번도 받지 못한 설치는 "다시 불러오기"로도 나타나지 않는다(이미 아는 설치만 다시 읽는다).
- 저장소를 프로젝트에 연결하는 것은 플랫폼 관리자만 한다. 연결을 바꾸면 이후 결과부터 적용한다.
- ARG 자신의 `.github/workflows/arg-pr-eval.yml` 실패는 분류하지 않는다. 사유는 `ARG gate` 의 PR 코멘트에 있다.
- 승인된 데이터셋이 아직 없으면 **시작 파일**(classification·summary·tool-agent)을 고른다. `arg init` 이 만드는 케이스·정책·워크플로를 그대로 담으며, 병합 전에 케이스를 바꾸고 `arg policy approve` 로 승인한다. 이 방식은 ARG 서버에 기록하지 않는다.
- 프로젝트 관리자는 승인된 데이터셋(파일로 올려 라벨 집합이 있는 것)과 승인된 정책으로 **연결 PR** 을 만든다. 먼저 파일 미리보기를 보고, 공개 저장소면 케이스가 공개된다는 확인을 한다. 이미 있는 파일은 바꾸지 않는다.
- 연결 PR 에는 App 의 **Contents·Workflows·Pull requests 쓰기 권한**이 필요하다. 이 권한이 없으면 연결 PR 만 실패하고 나머지는 동작한다. 이미 설치한 App 은 권한을 늘린 뒤 설치한 쪽이 GitHub 화면에서 새 권한을 수락해야 한다.
- 시크릿은 App 이 등록하지 않는다. 서버 데이터셋 방식은 병합 전에 `ARG_API_TOKEN` 을 저장소 시크릿에 넣는다. 연결 PR 을 만든 뒤 같은 화면의 **CI 키 발급**(플랫폼 관리자)을 누르면 `ci-<저장소>` 멤버를 이 프로젝트의 evaluator 로 만들고 그 멤버의 90일 키를 한 번 보여 준다. 관리자 자신의 키를 넣지 않는다.
