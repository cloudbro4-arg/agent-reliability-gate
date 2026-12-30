# 설치 후 첫 사용 (Getting Started)

웹·API 흐름입니다. **클러스터 없이 명령줄만으로 첫 결과를 보려면 [quickstart-cli.md](quickstart-cli.md)** 를 먼저 보세요(설치 → `arg compare` → `arg gate` → `arg pr-check`, 모델 호출 없음).

로컬 Helm 설치([local.md](local.md))를 마쳤다면 아래 순서로 진행합니다. 서버 1대에 올리려면 [cloud/quickstart.md](cloud/quickstart.md), 다른 클라우드는 [cloud/](cloud/README.md), 코드 없이 흐름만 보는 체험은 [demo.md](demo.md)를 보세요.

> **참고:** 웹에서 프로젝트 생성(플랫폼 관리자), 데이터셋 올리기(evaluator 이상)·승인(approver 이상), 프롬프트 등록, 정책, 실행, 비교, 결정까지 할 수 있습니다. 같은 일을 REST API 로도 합니다.

## 1. 토큰 발급

사람은 아이디·비밀번호로 로그인하고(2절), API·CI 는 토큰을 씁니다. OIDC 는 아직 없습니다. 개발용 토큰은 다음으로 생성합니다.

```bash
python scripts/make_dev_tokens.py
```

`scripts/secrets/tokens.env`(git 제외)에 아래 값이 기록됩니다.

- `ARG_E2E_TOKEN_ADMIN` (전체 권한)
- `ARG_E2E_TOKEN_APPROVER` (승인 권한)
- `ARG_E2E_TOKEN_EVAL` (평가 실행)
- `ARG_E2E_TOKEN_VIEWER` (읽기 전용)

역할 위계: `viewer < evaluator < approver < admin`. `platform_admin`은 모든 프로젝트의 admin.

## 2. 첫 로그인 (부트스트랩 관리자)

ARG 를 배포하면 **관리자 계정이 자동 생성**됩니다(기본 식별자 `admin`, 랜덤 비밀번호). 비밀번호는 환경에 따라 아래에서 1회 확인합니다.

**클라우드/k8s (기본: `bootstrapAdmin.revealPassword=secret`)** — 비밀번호는 Secret 에 저장됩니다:

```sh
kubectl -n <namespace> get secret <release>-admin-bootstrap -o jsonpath='{.data.password}' | base64 -d; echo
```

**로컬/개발 (`bootstrapAdmin.revealPassword=console`)** — 부트스트랩 Job 로그(stdout)에 1회 출력됩니다:

```sh
kubectl -n <namespace> logs job/<release>-bootstrap-admin
```

그런 다음 웹을 열고 **아이디(`admin`)와 위 비밀번호**로 로그인합니다. **처음 로그인하면 비밀번호 변경 화면만 열립니다.** 임시 비밀번호를 현재 비밀번호로 입력하고 새 비밀번호(최소 8자)로 바꾼 뒤에 사용할 수 있습니다(#313, `docs/adr/0003-bootstrap-admin.md`). 이미 설치된 환경은 강제되지 않습니다. 재배포(helm upgrade)해도 계정이 이미 있으면 비밀번호는 **바뀌지 않습니다**(멱등). 이후 추가 계정은 웹 안에서 초대로 만듭니다.

- 식별자를 바꾸려면: `--set bootstrapAdmin.identifier=<원하는 값>`.
- 자동 생성을 끄려면: `--set bootstrapAdmin.enabled=false` 후 `arg user create-admin` 으로 직접 생성.
- CI·자동화용 **API 토큰**은 로그인 후 웹의 **API 키** 탭에서 발급합니다(로그인 화면에서 토큰을 입력하지 않습니다).

로그인 직후에는 프로젝트가 없습니다. 플랫폼 관리자는 첫 화면에서 이름과 식별자를 넣어 만듭니다. 그다음 **대시보드**의 `첫 결정까지` 단계가 다음에 할 일을 보여 줍니다.

팀원은 프로젝트의 **멤버** 화면(프로젝트 관리자에게만 보임)에서 넣습니다(#558).
- 플랫폼 관리자는 이메일로 팀원 로그인 계정을 함께 만듭니다. 임시 비밀번호가 한 번만 보이고, 팀원은 첫 로그인 때 바꿉니다. 비밀번호를 잊은 팀원은 같은 화면의 **비밀번호 초기화**로 새 임시 비밀번호를 받습니다.
- 역할: 보기(viewer), 평가 실행(evaluator), 승인(approver), 관리(admin). 마지막 관리자는 빼거나 낮출 수 없습니다.
- 계정 관리는 웹 로그인에서만 됩니다. API 키로는 계정을 만들거나 초기화할 수 없습니다.

새 프로젝트에는 평가 Job 주체(`api.evalJobSubject`, 기본 `arg-eval-job`)가 evaluator 로 함께 등록됩니다. 그래야 웹에서 요청한 실행이 데이터셋을 읽고 결과를 올릴 수 있습니다. 이 기능 전에 만든 프로젝트에는 `POST /v1/projects/{slug}/members` 로 넣습니다.

## 3. 첫 결정까지

| 순서 | 웹 화면 | API |
|---|---|---|
| 프로젝트 | 첫 화면 | `POST /v1/projects` |
| 데이터셋 올리기 | 데이터셋 | `POST /v1/projects/{slug}/datasets/import` |
| 데이터셋 승인 | 데이터셋 | `POST /v1/projects/{slug}/datasets/{id}/approve` |
| 프롬프트 | 프롬프트 | `POST /v1/projects/{slug}/prompts` |
| 정책·기준값 승인 | 정책 | `POST /v1/projects/{slug}/policies`, `.../approve-thresholds` |
| 실행 2회(base·head) | 실행 | `POST /v1/projects/{slug}/runs` |
| 비교·결정 | 비교·결정 | `POST /v1/projects/{slug}/comparisons`, `.../decision` |

케이스 파일은 한 줄에 케이스 하나인 JSONL 입니다(필수 필드 `id`, `category`, `evidence`, `expected_root_cause`. 예: `{"id": "c1", "category": "refund", "evidence": "환불해 주세요", "expected_root_cause": "refund"}`). `category` 는 케이스를 묶는 이름이고 분류 과제에서는 정답과 같게 써도 됩니다. 최대 5MB, 2,000건입니다. 라벨 집합은 데이터셋을 만들 때 정하고 바꿀 수 없습니다. 라벨이 없는 데이터셋은 서버가 실행하는 평가를 만들 수 없습니다(CI 결과 업로드용 실행은 가능합니다). 업로드한 사람이 approver 이상이면 같은 사람이 승인할 수 있습니다.

## REST API로 데이터 시드

API 호스트의 `/docs`(OpenAPI)에서 직접 호출하거나 curl을 사용합니다. 인증은 `Authorization: Bearer <토큰>` 헤더입니다.

요청 본문 스키마는 `/docs`에서 확인하세요. 예시 데이터로 한 바퀴를 먼저 보려면 `python scripts/demo_seed.py --api <주소> --email admin --password <비밀번호>` 를 씁니다(pyyaml 필요, 모델 호출 없음).

> `arg` CLI(`run`/`convert`/`compare`/`report`/`review`/`gate`/`push-scores`/`publish`, 그리고 `pr-check`·`scan`·`web-check`)는 **파일 기반**(또는 대상 URL 점검)으로 동작하며, API 쪽 프로젝트·데이터셋·정책을 생성하지 않습니다. 로컬 파일 워크플로(실행→비교→게이트)에 쓰입니다.

## 4. 웹에서 확인

페이지를 새로고침하고 프로젝트를 선택하면 비교(comparisons)·결정(decisions)·승인(approvals)·리뷰 큐(review-queue)가 표시됩니다. 데이터셋/정책 승인과 결정 override는 승인자(approver) 이상 계정으로 수행합니다(데이터셋·기준값이 승인되기 전에는 결정이 `not_ready`로 막힘).

> **대시보드 탭**: 프로젝트의 최근 실행 상태, release 결정 분포·통과율·추이, 자주 위반된 규칙, 예외 승인 건수를 한눈에 봅니다(`GET /v1/projects/{slug}/decisions` 와 실행 목록 API 만 사용). 서버 지표(CPU·지연 등)는 보여 주지 않으며 그것은 `/metrics` 를 수집하는 관측 스택의 몫입니다([모니터링](monitoring.md)).

## 내 저장소 PR 병합을 막으려면

워크플로가 실패해도 **필수 검사로 지정하지 않으면 병합이 막히지 않는다.** 순서를 지킨다.

1. `arg init` 이 만든 파일을 추가하는 PR 을 병합한다.
2. `policies/default.yaml` 승인(`arg policy approve`)을 병합하고, PR 에서 판정이 나오는지 확인한다.
3. **마지막으로** 저장소 Settings 의 Rules(또는 Branches)에서 `ARG gate` 를 필수 검사로 지정한다. 검사 이름은 워크플로가 한 번 실행된 뒤에 목록에 보일 수 있다.

자세한 순서는 [quickstart-cli.md](quickstart-cli.md#pr-평가를-처음-붙이는-순서).

## 관련 자료
- [로컬 배포](local.md) · [클라우드 배포](cloud/README.md) · [체험(배포 아님)](demo.md)
- [운영 레퍼런스(결정 의미·흔한 실패)](runbook.md)

## 저장소·PR 별 기록

`arg ci-gate` 에 `--repo owner/name --pr <번호>` 를 넘기면(배포된 워크플로 템플릿은 넘깁니다) 비교에 저장소·PR·커밋이 남고 **저장소** 탭에서 PR 별 결정과 추세를 봅니다. 이 값은 업로드한 쪽이 보낸 그대로이며, 다른 프로젝트에 연결된 저장소 이름은 거절합니다. 데이터셋이나 정책이 바뀐 지점은 추세선을 잇지 않습니다.
