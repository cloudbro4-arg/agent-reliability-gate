#!/usr/bin/env bash
# 리눅스 서버 1대(x86_64)에 K3s + ARG 를 HTTPS 로 설치한다. 다시 실행해도 된다(업그레이드). 안내: docs/cloud/quickstart.md
# 사용: sudo HOST=<도메인 또는 공인IP.nip.io> scripts/install_server.sh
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
node_ip=$(kubectl get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')
helm upgrade --install arg deploy/helm/arg -n arg -f deploy/providers/k3s/values.yaml \
  --set ingress.host="$HOST" --set api.publicOrigin="https://$HOST" \
  --set networkPolicy.kubeApiCidr="$node_ip/32" --set localPostgres.password="$(cat "$DB_PASSWORD_FILE")" --wait --timeout 10m

cat <<EOF

설치 완료: https://$HOST   (인증서 발급에 1~2분 더 걸립니다)
아이디 admin, 임시 비밀번호 확인:
  sudo k3s kubectl -n arg get secret arg-admin-bootstrap -o jsonpath='{.data.password}' | base64 -d; echo
API 관리자 토큰: $STATE_DIR/arg-admin-token (비밀번호 관리자에 옮긴 뒤 지우세요)
EOF
