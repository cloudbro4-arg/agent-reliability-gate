#!/usr/bin/env bash
# 노트북·개발 PC 한 대(macOS Apple Silicon, Linux)에 k3d 클러스터 arg-local 을 만들고 지금 받은 소스로 빌드해 설치한다.
# 다시 실행하면 업그레이드하고 비밀값과 데이터는 그대로 둔다. 안내: docs/local.md
# 사용: scripts/install_local.sh          (다른 포트: PORT=9090 scripts/install_local.sh — 클러스터를 처음 만들 때만 적용)
# 모델 게이트웨이(LiteLLM)를 함께 올려 웹의 'AI 키·예산' 에서 제공사 키를 넣으면 평가가 돈다. 끄려면 ENABLE_GATEWAY=0
# 필요: Docker, k3d, kubectl, helm, openssl, curl
set -euo pipefail

CLUSTER=arg-local
CTX=k3d-$CLUSTER                                               # 이 컨텍스트 밖은 건드리지 않는다. 현재 컨텍스트도 바꾸지 않는다
STATE_DIR=${STATE_DIR:-$HOME/.arg-local}                       # DB 비밀번호·관리자 토큰을 두는 곳(본인만 읽음)
DB_PASSWORD_FILE=${DB_PASSWORD_FILE:-$STATE_DIR/db-password}
PORT=${PORT:-8080}

fail() { echo "오류: $*" >&2; exit 1; }
wait_for() { for _ in $(seq 1 60); do "$@" >/dev/null 2>&1 && return 0; sleep 5; done; fail "시간 초과: $*"; }
kc() { kubectl --context "$CTX" "$@"; }
hm() { helm --kube-context "$CTX" "$@"; }
node_ready() { grep -q ' Ready' <<<"$(kc get nodes)"; }

[[ $PORT =~ ^[0-9]+$ ]] || fail "PORT 는 숫자여야 합니다"
for tool in docker k3d kubectl helm openssl curl; do
  command -v "$tool" >/dev/null || fail "$tool 이(가) 필요합니다(docs/local.md)"
done
cd "$(dirname "$0")/.."

docker_host=${DOCKER_HOST:-$(docker context inspect -f '{{.Endpoints.docker.Host}}')}
[[ $docker_host == unix://* ]] || fail "이 컴퓨터의 Docker 가 아닙니다($docker_host). 로컬 Docker 에서만 설치합니다"
docker info >/dev/null || fail "Docker 가 실행 중이 아니거나 권한이 없습니다"

if k3d cluster list "$CLUSTER" >/dev/null 2>&1; then
  k3d cluster start "$CLUSTER"
else
  k3d cluster create "$CLUSTER" -p "127.0.0.1:$PORT:80@loadbalancer" --kubeconfig-switch-context=false --wait
fi
k3d kubeconfig merge "$CLUSTER" --kubeconfig-merge-default --kubeconfig-switch-context=false >/dev/null
server=$(kc config view --minify -o 'jsonpath={.clusters[0].cluster.server}')
[[ $server =~ ^https://(127\.0\.0\.1|0\.0\.0\.0|localhost|host\.docker\.internal):[0-9]+$ ]] ||
  fail "$CTX 컨텍스트가 로컬 주소가 아닙니다($server). 아무것도 바꾸지 않았습니다"
wait_for node_ready

if [ ! -s "$DB_PASSWORD_FILE" ] && hm status arg -n arg >/dev/null 2>&1; then
  fail "이미 설치돼 있는데 DB 비밀번호 파일($DB_PASSWORD_FILE)이 없습니다. 처음 설치 때 만든 파일을 DB_PASSWORD_FILE=<경로> 로 지정하거나, 데이터를 버려도 되면 k3d cluster delete $CLUSTER 후 다시 실행하세요"
fi

# 이미지: 태그를 이미지 ID 로 붙여, 소스가 바뀌었을 때만 파드가 교체되게 한다. 빌드 시각이 담기는 attestation 은 끈다
export DOCKER_BUILDKIT=1 BUILDX_NO_DEFAULT_ATTESTATIONS=1
images=() image_args=()
for spec in api:Dockerfile:api eval:Dockerfile:eval web:Dockerfile.web:; do
  IFS=: read -r part file target <<<"$spec"
  docker build -f "deploy/docker/$file" ${target:+--target "$target"} -t "arg-$part:dev" .
  id=$(docker image inspect -f '{{.Id}}' "arg-$part:dev")
  id=${id#sha256:}
  tag=local-${id:0:12}
  docker tag "arg-$part:dev" "arg-$part:$tag"
  images+=("arg-$part:$tag")
  image_args+=(--set "image.$part.tag=$tag")
done
k3d image import "${images[@]}" -c "$CLUSTER"

for ns in arg arg-eval; do kc create namespace "$ns" --dry-run=client -o yaml | kc apply -f -; done

# API 토큰: 처음 한 번만 만든다. 클러스터에는 해시만 저장하고 관리자 토큰 원문은 본인만 읽는 파일에 둔다(화면에 찍지 않는다)
mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR"
if ! kc -n arg get secret arg-api-tokens >/dev/null 2>&1 || ! kc -n arg-eval get secret arg-eval-job-token >/dev/null 2>&1; then
  admin=arg-$(openssl rand -hex 24); job=arg-$(openssl rand -hex 24)
  sha() { printf %s "$1" | openssl dgst -sha256 -r | cut -d' ' -f1; }
  kc -n arg delete secret arg-api-tokens --ignore-not-found >/dev/null
  kc -n arg-eval delete secret arg-eval-job-token --ignore-not-found >/dev/null
  printf '{"%s":{"subject":"root","platform_admin":true},"%s":{"subject":"arg-eval-job","platform_admin":false}}' "$(sha "$admin")" "$(sha "$job")" |
    kc -n arg create secret generic arg-api-tokens --from-file=tokens.json=/dev/stdin >/dev/null
  printf %s "$job" | kc -n arg-eval create secret generic arg-eval-job-token --from-file=token=/dev/stdin >/dev/null
  (umask 077; printf '%s\n' "$admin" > "$STATE_DIR/admin-token")
fi
[ -s "$DB_PASSWORD_FILE" ] || (umask 077; openssl rand -hex 16 > "$DB_PASSWORD_FILE")

# 모델 게이트웨이. 비밀값은 처음 한 번만 만들고 helm --set 으로 넘기지 않는다(릴리스 기록에 남는다)
enable=${ENABLE_GATEWAY:-1}
gateway_args=()
if [ "$enable" = 1 ]; then
  have() { kc -n arg get secret "$1" >/dev/null 2>&1; }
  # DB 는 남아 있는데 솔트 키가 없으면 새로 만들지 않는다. 저장된 제공사 키를 복호화할 수 없게 된다
  if ! have arg-litellm && have arg-litellm-db; then fail "arg-litellm-db 는 있는데 arg-litellm(솔트 키) Secret 이 없습니다. 보관해 둔 값으로 되살리세요"; fi
  if ! have arg-litellm; then
    printf 'master-key=sk-%s\nsalt-key=sk-%s\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" |
      kc -n arg create secret generic arg-litellm --from-env-file=/dev/stdin >/dev/null
  fi
  if ! have arg-litellm-db; then
    dbpw=$(openssl rand -hex 24)
    printf 'password=%s\nurl=postgresql://litellm:%s@arg-postgres:5432/litellm\n' "$dbpw" "$dbpw" |
      kc -n arg create secret generic arg-litellm-db --from-env-file=/dev/stdin >/dev/null
  fi
  have arg-secret-keys || openssl rand -base64 32 | tr '+/' '-_' | tr -d '\n' |
    kc -n arg create secret generic arg-secret-keys --from-file=keys=/dev/stdin >/dev/null
  gateway_args=(--set gateway.litellm.enabled=true --set gateway.litellm.database.enabled=true
                --set api.secrets.secretKeys.name=arg-secret-keys)
  # 제공사 키 Secret 을 직접 만들지 않았으면 모델은 웹에서만 넣는다. 차트의 예시 모델은 키 없이 올라가 같은 이름의 반영을 막는다
  have arg-litellm-provider-keys || gateway_args+=(--set-json 'gateway.litellm.models=[]')
fi

# 클러스터를 만들 때 연 포트를 읽는다. 손으로 만든 클러스터처럼 열린 포트가 없으면 port-forward 를 안내한다
url='' origin_args=()
if mapped=$(docker port "k3d-$CLUSTER-serverlb" 80/tcp 2>/dev/null) && [ -n "$mapped" ]; then
  mapped=${mapped%%$'\n'*}
  url=http://localhost:${mapped##*:}
  origin_args=(--set api.publicOrigin="$url")             # 로그인 뒤 변경 요청의 same-origin 검사 기준
fi

# K3s 에 든 Traefik 이 웹 주소 하나를 화면(/)과 API(/v1, /auth)로 나눈다
hm upgrade --install arg deploy/helm/arg -n arg -f deploy/providers/local/values.yaml \
  --set ingress.enabled=true --set ingress.host=localhost --set api.evalJobSubject=arg-eval-job \
  --set localPostgres.password="$(cat "$DB_PASSWORD_FILE")" "${image_args[@]}" ${origin_args[@]+"${origin_args[@]}"} ${gateway_args[@]+"${gateway_args[@]}"} --wait --timeout 15m

# 평가 Job 은 게이트웨이 마스터 키를 쓰지 않는다. 평가 전용 키를 처음 한 번 만든다(값은 화면에 찍지 않는다)
if [ "$enable" = 1 ] && ! kc -n arg-eval get secret arg-eval-model-key >/dev/null 2>&1; then
  kc -n arg exec deployment/arg-api -- python -m arg.gateway_eval_key |
    kc -n arg-eval create secret generic arg-eval-model-key --from-file=key=/dev/stdin >/dev/null
fi

if [ -n "$url" ]; then
  wait_for curl -fsS -o /dev/null "$url/"
  wait_for curl -fsS -o /dev/null "$url/openapi.json"
  echo; echo "설치 완료: $url"
else
  echo; echo "설치 완료. 이 클러스터에는 열린 포트가 없으니 아래를 실행한 채로 http://localhost:8080 을 여세요"
  echo "  kubectl --context $CTX -n arg port-forward svc/arg-web 8080:8080"
fi
cat <<EOF
아이디 admin, 임시 비밀번호 확인(처음 로그인하면 바꿉니다):
  kubectl --context $CTX -n arg get secret arg-admin-bootstrap -o jsonpath='{.data.password}' | base64 -d; echo
API 관리자 토큰: $STATE_DIR/admin-token
평가하려면: 웹 '모델 설정' 에 제공사 키를 넣고 모델을 게이트웨이에 반영합니다(docs/model-gateway.md)
'AI 키·예산' 에서 팀 키와 예산을 만듭니다. arg-litellm Secret 의 salt-key 는 따로 보관하세요
업데이트: 소스를 받은 뒤 이 스크립트를 다시 실행합니다(데이터·비밀값 유지)
삭제(데이터까지): k3d cluster delete $CLUSTER && rm -rf $STATE_DIR
EOF
