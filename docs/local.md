# 로컬 Kubernetes 배포 가이드

> **상태: ✅ 검증 완료(macOS Apple Silicon).** `scripts/install_local.sh` 로 빈 상태에서 k3d 에 설치하고 HTTP 로그인·비밀번호 변경·프로젝트 생성, 재실행 뒤 데이터·비밀값 유지를 확인했다(2026-12-29, OrbStack Docker + k3d v5.9.0). Linux 는 새 Ubuntu 24.04(amd64, 2 vCPU·8 GB) 에서 같은 스크립트로 설치하고, 웹 API 로 Upstage 키 등록 → 모델 반영 → 평가 실행 성공까지 확인했다(2026-12-29). 화면 클릭 확인은 macOS 만 했다. **로컬이 ARG의 기본(local-first) 배포 대상이며, 클라우드 provider는 같은 절차를 각 환경에서 밟는 것이다.**

이 문서는 개발자 소유 로컬 Kubernetes(k3d, kind, minikube, OrbStack 등)에 ARG를 배포하는 방법이다. 코드를 몰라도 되는 **체험**은 배포가 아니라 [demo.md](demo.md)를 보라 — 그건 단일 컨테이너 데모다. 이 문서는 실제 Helm 배포 경로의 로컬 버전이다.

공통 절차는 [core 런북](runbook.md)을 따른다. 이 문서는 **로컬에서만 다른 점**만 적는다.

## 한 줄 설치 (macOS Apple Silicon · Linux)

필요한 것: 실행 중인 Docker, [k3d](https://k3d.io), kubectl, helm, openssl, curl. 스크립트는 이 도구들을 대신 설치하지 않는다.

```sh
scripts/install_local.sh
```

하는 일: k3d 클러스터 `arg-local` 생성(있으면 재사용) → 지금 받은 소스로 이미지 3개 빌드·적재 → 비밀값 생성(처음 한 번) → helm 설치 → 주소 응답 대기.
끝나면 주소(기본 `http://localhost:8080`)와 임시 비밀번호를 확인하는 명령이 나온다. 아이디 `admin` 으로 로그인하고 새 비밀번호로 바꾼다.

- **다시 실행**하면 업그레이드한다. DB 데이터·토큰·비밀번호는 그대로다.
- **포트**: `PORT=9090 scripts/install_local.sh`. 클러스터를 처음 만들 때만 적용된다.
- **안전 장치**: 컨텍스트 `k3d-arg-local` 만 명시해 쓰고 현재 kubectl 컨텍스트는 바꾸지 않는다. Docker 나 API 서버가 이 컴퓨터가 아니면 멈춘다.
- **비밀값**: `~/.arg-local/`(본인만 읽음)에 DB 비밀번호와 API 관리자 토큰을 둔다. 화면에 값을 찍지 않는다. 클러스터에는 토큰 해시만 저장한다.
- **삭제(데이터까지)**: `k3d cluster delete arg-local && rm -rf ~/.arg-local`
- **모델 평가**: 모델 게이트웨이(LiteLLM)를 함께 올리고 평가용 키까지 만든다. 웹 '모델 설정'에 제공사 키를 넣고 모델을 게이트웨이에 반영하면 실행할 수 있다([model-gateway.md](model-gateway.md)). `salt-key`(Secret `arg/arg-litellm`)를 잃으면 저장한 제공사 키를 복호화할 수 없다. 게이트웨이가 필요 없으면 `ENABLE_GATEWAY=0`(메모리 약 1GB 절약).

설치 후 **처음 뭘 해야 하는지**는 [getting-started.md](getting-started.md)를 보세요. 예시 데이터 한 바퀴(모델 호출 없음):
```sh
pip install pyyaml
python scripts/demo_seed.py --api http://localhost:8080 --email admin --password '<새 비밀번호>'
```

## 다른 로컬 클러스터 (kind · minikube · OrbStack, 수동)

스크립트는 k3d 만 다룬다. 다른 클러스터에는 아래처럼 직접 설치한다. 명령마다 `--context`/`--kube-context` 로 로컬 컨텍스트를 지정한다.

```sh
docker build -f deploy/docker/Dockerfile --target api -t arg-api:dev .
docker build -f deploy/docker/Dockerfile --target eval -t arg-eval:dev .
docker build -f deploy/docker/Dockerfile.web -t arg-web:dev .
kind load docker-image arg-api:dev arg-eval:dev arg-web:dev     # OrbStack·Docker Desktop 은 필요 없다

python scripts/make_dev_tokens.py   # scripts/secrets/tokens.{json,env} (git 제외)
kubectl --context <ctx> create namespace arg-eval
kubectl --context <ctx> create secret generic arg-api-tokens --from-file=tokens.json=scripts/secrets/tokens.json
grep ARG_E2E_TOKEN_EVAL scripts/secrets/tokens.env | cut -d= -f2 | tr -d '\n' |
  kubectl --context <ctx> -n arg-eval create secret generic arg-eval-job-token --from-file=token=/dev/stdin
helm --kube-context <ctx> install arg deploy/helm/arg -f deploy/providers/local/values.yaml

kubectl --context <ctx> port-forward svc/arg-web 8080:8080      # 화면: http://127.0.0.1:8080
kubectl --context <ctx> get secret arg-admin-bootstrap -o jsonpath='{.data.password}' | base64 -d; echo
```

`deploy/providers/local/values.yaml`은 로컬 전용이다: `localPostgres.enabled=true`(PostgreSQL + arg-db Secret 자동 생성), `image.allowTag=true`, `networkPolicy.enabled=false`, `web.proxyApi=true`(웹 주소 하나로 로그인), `api.insecureCookies=true`(http 전용).

전체 E2E(개발자용, 수동 설치의 토큰 4개를 쓴다):
```sh
kubectl --context <ctx> port-forward svc/arg-api 18000:8000 &
pip install pyyaml
set -a; . scripts/secrets/tokens.env; set +a
python scripts/e2e.py --api http://127.0.0.1:18000    # 38/38 통과 기대(2026-12-10, OrbStack K8s + 번들 PostgreSQL)
```

## 로컬 vs 클라우드 차이 요약
| 항목 | 로컬 | 클라우드(provider) |
|---|---|---|
| 클러스터 | k3d/kind/OrbStack(개발자 소유) | IaaS 노드 + K3s 또는 관리형 K8s |
| arch | 워크스테이션 네이티브(보통 arm64) | 노드 arch(amd64/arm64). 불일치 주의(#37) |
| 이미지 로드 | 스크립트가 `k3d image import` / 수동은 `kind load` | 레지스트리 push 또는 노드 containerd import |
| DB | `localPostgres`(PVC, 클러스터를 지우면 함께 삭제) | 인프라 소유 DB 또는 단일 노드 localPostgres |
| NetworkPolicy | 보통 off(로컬 CNI 한계) | on(`kubeApiCidr` 등 실제 값 주입) |
| 네트워크 접근 | 직접 / port-forward | bastion·방화벽·egress 고려 |

## 클러스터 없이 빠른 확인 (개발자 smoke, 선택)

k3d 등 클러스터를 띄우기 전에, 단일 컨테이너로 API를 빠르게 확인할 수 있다(배포 경로가 아니라 개발자 smoke다 — 비개발자 체험은 [demo.md](demo.md)).

```bash
python scripts/make_dev_tokens.py   # scripts/secrets/tokens.{json,env} (git 제외)
docker run -d --name arg-pg --network <net> -e POSTGRES_USER=arg -e POSTGRES_DB=arg -e POSTGRES_PASSWORD=<pw> postgres:17
docker build -f deploy/docker/Dockerfile --target api -t arg-api:dev .
docker run --rm --network <net> -e ARG_DATABASE_URL=postgresql+psycopg://arg:<pw>@arg-pg:5432/arg arg-api:dev alembic upgrade head
docker run -d --network <net> -p 127.0.0.1:18000:8000 \
  -e ARG_DATABASE_URL=... -e ARG_API_TOKENS_FILE=/run/secrets/tokens.json \
  -v <abs path>/scripts/secrets/tokens.json:/run/secrets/tokens.json:ro \
  --read-only --tmpfs /tmp --cap-drop ALL arg-api:dev
set -a; . scripts/secrets/tokens.env; set +a; python scripts/e2e.py --api http://127.0.0.1:18000
```
PostgreSQL 17은 Zadara에서 도는 버전(17.11)과 맞춘 것이다.

## 관련 자료
- [core 런북](runbook.md), [인프라 설계](infra-design.md), [클라우드 배포 개요](cloud/README.md), [체험(배포 아님)](demo.md)
