#!/usr/bin/env bash
# 리눅스 서버 1대(x86_64)에 K3s + ARG 를 HTTPS 로 설치한다. 다시 실행해도 된다(업그레이드). 안내: docs/cloud/quickstart.md
# 사용: sudo HOST=<도메인 또는 공인IP.nip.io> scripts/install_server.sh
# 모델 게이트웨이(팀 키·예산)까지: sudo HOST=... GATEWAY_HOST=gateway.<HOST> ENABLE_GATEWAY=1 scripts/install_server.sh
# 게시 이미지 대신 지금 받은 소스로 빌드해 설치: sudo HOST=... BUILD_IMAGES=1 scripts/install_server.sh
#   (아직 태그를 올리지 않은 브랜치·main 을 시험할 때. 다시 실행할 때도 붙여야 게시 이미지로 돌아가지 않는다)
# GitHub App(웹에서 저장소 연결·CI 실패 분류)까지: 먼저 Secret arg-github-app(webhook-secret, private-key.pem, gateway-key)을 만들고
#   sudo HOST=... ENABLE_GITHUB_APP=1 GITHUB_APP_ID=<숫자> [GITHUB_APP_GATEWAY_URL=https://api.upstage.ai] [GITHUB_APP_CROSS_MODEL=<모델>] scripts/install_server.sh
#   절차: docs/github-app.md. 비밀값은 Helm 값으로 넘기지 않는다(Secret 에서만 읽는다)
# 켠 사실은 STATE_DIR 에 남아 다시 실행해도 유지된다. 끄려면 ENABLE_GATEWAY=0 / ENABLE_GITHUB_APP=0 을 명시한다.
set -euo pipefail

STATE_DIR=${STATE_DIR:-/root}                                  # DB 비밀번호·관리자 토큰을 두는 곳(root 만 읽음)
DB_PASSWORD_FILE=${DB_PASSWORD_FILE:-$STATE_DIR/.arg-db-password}
CERT_MANAGER_VERSION=v1.21.3

fail() { echo "오류: $*" >&2; exit 1; }
wait_for() { for _ in $(seq 1 60); do "$@" >/dev/null 2>&1 && return 0; sleep 5; done; fail "시간 초과: $*"; }
node_ready() { grep -q ' Ready' <<<"$(kubectl get nodes)"; }

[[ ${HOST:-} =~ ^[A-Za-z0-9.-]+$ ]] || fail "HOST 를 지정하세요(도메인 또는 <공인 IP>.nip.io)"
[ "$(id -u)" = 0 ] || fail "root 로 실행하세요(sudo)"
[ "$(uname -m)" = x86_64 ] || fail "게시된 이미지는 x86_64 용입니다(docs/deployment.md 의 arm64 절 참고)"
cd "$(dirname "$0")/.."

export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
command -v k3s >/dev/null || curl -sfL https://get.k3s.io | sh -s - --write-kubeconfig-mode 600
command -v helm >/dev/null || curl -fsSL https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash
wait_for node_ready

if [ ! -s "$DB_PASSWORD_FILE" ] && helm status arg -n arg >/dev/null 2>&1; then
  fail "이미 설치돼 있는데 DB 비밀번호 파일이 없습니다. 처음 설치 때 만든 파일을 DB_PASSWORD_FILE=<경로> 로 지정하세요(새로 만들면 API 가 DB 에 접속하지 못합니다)"
fi

# HTTPS: cert-manager, 발급자, 리다이렉트·보안 헤더. Traefik 은 K3s 가 늦게 올리므로 CRD 를 기다린다
wait_for kubectl get crd middlewares.traefik.io
helm repo add jetstack https://charts.jetstack.io --force-update >/dev/null
helm upgrade --install cert-manager jetstack/cert-manager --version "$CERT_MANAGER_VERSION" -n cert-manager --create-namespace --set crds.enabled=true --wait
for ns in arg arg-eval; do kubectl create namespace "$ns" --dry-run=client -o yaml | kubectl apply -f -; done
kubectl apply -f deploy/providers/zadara/tls/cluster-issuers.yaml
kubectl -n arg apply -f deploy/providers/zadara/tls/redirect-https.yaml -f deploy/providers/zadara/tls/security-headers.yaml
kubectl apply -f deploy/providers/zadara/traefik-client-ip.yaml

# API 토큰: 처음 한 번만 만든다. 서버에는 해시만 저장하고 관리자 토큰 원문은 root 만 읽는 파일에 둔다(화면·로그에 찍지 않는다)
mkdir -p "$STATE_DIR"
if ! kubectl -n arg get secret arg-api-tokens >/dev/null 2>&1 || ! kubectl -n arg-eval get secret arg-eval-job-token >/dev/null 2>&1; then
  admin=arg-$(openssl rand -hex 24); job=arg-$(openssl rand -hex 24)
  sha() { printf %s "$1" | openssl dgst -sha256 -r | cut -d' ' -f1; }
  kubectl -n arg delete secret arg-api-tokens --ignore-not-found >/dev/null
  kubectl -n arg-eval delete secret arg-eval-job-token --ignore-not-found >/dev/null
  printf '{"%s":{"subject":"root","platform_admin":true},"%s":{"subject":"arg-eval-job","platform_admin":false}}' "$(sha "$admin")" "$(sha "$job")" |
    kubectl -n arg create secret generic arg-api-tokens --from-file=tokens.json=/dev/stdin >/dev/null
  printf %s "$job" | kubectl -n arg-eval create secret generic arg-eval-job-token --from-file=token=/dev/stdin >/dev/null
  (umask 077; printf '%s\n' "$admin" > "$STATE_DIR/arg-admin-token")
fi

[ -s "$DB_PASSWORD_FILE" ] || (umask 077; openssl rand -hex 16 > "$DB_PASSWORD_FILE")
# 모델 게이트웨이(선택). 비밀값은 처음 한 번만 만들고 helm --set 으로 넘기지 않는다(릴리스 기록에 남는다)
gateway_state="$STATE_DIR/.arg-gateway-host"
enable=${ENABLE_GATEWAY:-}
[ -n "$enable" ] || { [ -s "$gateway_state" ] && enable=1 || enable=0; }
gateway_args=()
if [ "$enable" = 1 ]; then
  gw_host=${GATEWAY_HOST:-}
  [ -n "$gw_host" ] || { [ -s "$gateway_state" ] && gw_host=$(cat "$gateway_state") || gw_host="gateway.$HOST"; }
  [[ $gw_host =~ ^[A-Za-z0-9.-]+$ ]] || fail "GATEWAY_HOST 형식이 틀렸습니다"
  have() { kubectl -n arg get secret "$1" >/dev/null 2>&1; }
  # DB 는 남아 있는데 솔트 키가 없으면 새로 만들지 않는다. 저장된 제공사 키를 복호화할 수 없게 된다
  if ! have arg-litellm && have arg-litellm-db; then fail "arg-litellm-db 는 있는데 arg-litellm(솔트 키) Secret 이 없습니다. 보관해 둔 값으로 되살리세요"; fi
  if ! have arg-litellm; then
    printf 'master-key=sk-%s\nsalt-key=sk-%s\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" |
      kubectl -n arg create secret generic arg-litellm --from-env-file=/dev/stdin >/dev/null
  fi
  if ! have arg-litellm-db; then
    dbpw=$(openssl rand -hex 24)
    printf 'password=%s\nurl=postgresql://litellm:%s@arg-postgres:5432/litellm\n' "$dbpw" "$dbpw" |
      kubectl -n arg create secret generic arg-litellm-db --from-env-file=/dev/stdin >/dev/null
  fi
  have arg-secret-keys || openssl rand -base64 32 | tr '+/' '-_' | tr -d '\n' |
    kubectl -n arg create secret generic arg-secret-keys --from-file=keys=/dev/stdin >/dev/null
  printf '%s\n' "$gw_host" > "$gateway_state"
  gateway_args=(--set gateway.litellm.enabled=true --set gateway.litellm.database.enabled=true
                --set gateway.litellm.ingress.enabled=true --set gateway.litellm.ingress.host="$gw_host"
                --set api.secrets.secretKeys.name=arg-secret-keys)
  # 제공사 키 Secret 을 직접 만들지 않았으면 모델은 웹에서만 넣는다. 차트의 예시 모델은 키 없이 올라가 같은 이름의 반영을 막는다
  have arg-litellm-provider-keys || gateway_args+=(--set-json 'gateway.litellm.models=[]')
else
  rm -f "$gateway_state"
fi

# GitHub App(선택). 비밀값은 미리 만든 Secret 에서만 읽는다. App id 와 모델 주소는 비밀이 아니라 STATE_DIR 에 남긴다
github_state="$STATE_DIR/.arg-github-app"
gh_enable=${ENABLE_GITHUB_APP:-}
[ -n "$gh_enable" ] || { [ -s "$github_state" ] && gh_enable=1 || gh_enable=0; }
github_args=()
if [ "$gh_enable" = 1 ]; then
  saved_id=""; saved_url=""; saved_cross=""
  if [ -s "$github_state" ]; then read -r saved_id saved_url saved_cross < "$github_state" || true; fi
  gh_id=${GITHUB_APP_ID:-$saved_id}
  gh_url=${GITHUB_APP_GATEWAY_URL:-${saved_url:-https://api.upstage.ai}}
  gh_cross=${GITHUB_APP_CROSS_MODEL-${saved_cross:--}}            # 비우려면 GITHUB_APP_CROSS_MODEL= 로 명시. 저장값 "-" 는 비어 있음
  [ "$gh_cross" = "-" ] && gh_cross=""
  [[ $gh_id =~ ^[0-9]+$ ]] || fail "GITHUB_APP_ID(숫자)를 지정하세요"
  [[ $gh_url =~ ^https://[A-Za-z0-9.:/-]+$ ]] || fail "GITHUB_APP_GATEWAY_URL 형식이 틀렸습니다(https 주소)"
  [[ $gh_cross =~ ^[A-Za-z0-9._:/-]*$ ]] || fail "GITHUB_APP_CROSS_MODEL 형식이 틀렸습니다"
  kubectl -n arg get secret arg-github-app >/dev/null 2>&1 || fail "arg-github-app Secret 이 없습니다. 만드는 법: docs/github-app.md"
  for key in webhook-secret 'private-key\.pem' gateway-key; do
    [ -n "$(kubectl -n arg get secret arg-github-app -o "jsonpath={.data.$key}")" ] || fail "arg-github-app Secret 에 ${key//\\/} 키가 없습니다"
  done
  printf '%s %s %s\n' "$gh_id" "$gh_url" "${gh_cross:--}" > "$github_state"
  github_args=(--set api.githubApp.enabled=true --set-string api.githubApp.appId="$gh_id" --set api.githubApp.gatewayUrl="$gh_url"
               --set api.githubApp.crossModel="$gh_cross")
else
  rm -f "$github_state"
fi

image_args=()
if [ "${BUILD_IMAGES:-0}" = 1 ]; then
  command -v docker >/dev/null || { apt-get update && apt-get install -y docker.io docker-buildx; }
  tag="local-$(git rev-parse --short=12 HEAD)"
  # 이름:Dockerfile:target. K3s 는 docker 와 다른 containerd 를 쓰므로 빌드한 이미지를 옮겨 넣는다
  for spec in arg-api:Dockerfile:api arg-eval-runner:Dockerfile:eval arg-web:Dockerfile.web:; do
    IFS=: read -r name file target <<<"$spec"
    DOCKER_BUILDKIT=1 docker build -f "deploy/docker/$file" ${target:+--target "$target"} -t "$name:$tag" .
    docker save "$name:$tag" | k3s ctr images import -
  done
  for part in api:arg-api eval:arg-eval-runner web:arg-web; do
    image_args+=(--set "image.${part%%:*}.repository=docker.io/library/${part#*:}" --set "image.${part%%:*}.tag=$tag")
  done
fi

node_ip=$(kubectl get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')
helm upgrade --install arg deploy/helm/arg -n arg -f deploy/providers/k3s/values.yaml \
  --set ingress.host="$HOST" --set api.publicOrigin="https://$HOST" \
  --set networkPolicy.kubeApiCidr="$node_ip/32" --set localPostgres.password="$(cat "$DB_PASSWORD_FILE")" \
  ${gateway_args[@]+"${gateway_args[@]}"} ${github_args[@]+"${github_args[@]}"} ${image_args[@]+"${image_args[@]}"} --wait --timeout 15m

# 평가 Job 은 게이트웨이 마스터 키를 쓰지 않는다. 평가 전용 키를 처음 한 번 만든다(값은 화면에 찍지 않는다)
if [ "$enable" = 1 ] && ! kubectl -n arg-eval get secret arg-eval-model-key >/dev/null 2>&1; then
  kubectl -n arg exec deployment/arg-api -- python -m arg.gateway_eval_key |
    kubectl -n arg-eval create secret generic arg-eval-model-key --from-file=key=/dev/stdin >/dev/null
fi

cat <<EOF

설치 완료: https://$HOST   (인증서 발급에 1~2분 더 걸립니다)
아이디 admin, 임시 비밀번호 확인:
  sudo k3s kubectl -n arg get secret arg-admin-bootstrap -o jsonpath='{.data.password}' | base64 -d; echo
API 관리자 토큰: $STATE_DIR/arg-admin-token (비밀번호 관리자에 옮긴 뒤 지우세요)
EOF
if [ "$gh_enable" = 1 ]; then
  echo "GitHub App: 웹훅 주소 https://$HOST/github/webhook  (App id $gh_id)"
fi
if [ "$enable" = 1 ]; then
  echo "모델 게이트웨이: https://$(cat "$gateway_state")  (키와 예산은 웹의 'AI 키·예산' 에서 만듭니다)"
  echo "arg-litellm Secret 의 salt-key 를 안전한 곳에 따로 보관하세요. 잃으면 저장한 제공사 키를 복호화할 수 없습니다."
fi
