# 서버 1대에 올리기 (K3s 빠른 설치)

리눅스 서버 1대와 도메인(또는 공인 IP)만 있으면 HTTPS 콘솔까지 뜬다. AWS EC2 와 Zadara VM 에서 절차가 같다.

> **확인한 범위(2026-12-28)**: 새 x86_64 Ubuntu 서버(GitHub 호스팅 러너)에서 `install_server.sh` 를 게시된 `v0.1.1` 이미지로 두 번 실행했다. 첫 설치 뒤 HTTPS 로그인과 API 프로젝트 생성, 두 번째 실행 뒤 토큰·DB 비밀번호·프로젝트가 유지되는 것, 설치 출력에 비밀값이 없는 것을 확인했다. 공인 IP 가 없어 접속은 서버 안에서 자체 서명 인증서로 했다. Let's Encrypt 발급은 같은 매니페스트로 Zadara 에서 확인했다. AWS EC2 1대 확인(2026-12-29)은 [aws.md](aws.md) 에 있다. 아래 지우기 명령은 확인하지 않았다.
>
> **체험·검증용이다.** DB 가 같은 서버의 디스크에 있어 서버를 잃으면 데이터도 잃는다. 운영은 외부 DB 를 쓴다([external-db.md](../external-db.md)).

## 준비물
- 리눅스 서버: 2 vCPU · 메모리 4 GB · 디스크 40 GB 이상, **x86_64**(게시 이미지가 amd64 다. arm64 서버는 이미지를 직접 빌드한다: [deployment.md](../deployment.md#이미지-플랫폼-arm64--amd64)).
- 방화벽: 80·443 은 전체에 연다(80 은 인증서 검증과 HTTPS 이동에 쓴다). 22 는 내 IP 만. 6443 은 열지 않는다.
- 주소: 서버를 가리키는 도메인. 없으면 `<공인 IP>.nip.io` 를 쓴다.
- 도구: `git`·`curl`·`openssl`·`sudo`. 최소 설치 이미지에는 `git` 이 없을 수 있다(Ubuntu·Debian: `sudo apt-get update && sudo apt-get install -y git`).

AWS 라면 서버를 만드는 것까지 명령 한 번이다: [aws.md](aws.md). 아래는 서버가 이미 있을 때다. 명령은 모두 **서버 안에서** 실행한다.

## 1. 설치
```sh
git clone https://github.com/cloudbro4-arg/agent-reliability-gate.git && cd agent-reliability-gate
sudo HOST=arg.example.com scripts/install_server.sh      # 내 도메인 또는 <공인 IP>.nip.io
```
[install_server.sh](../../scripts/install_server.sh) 가 K3s·Helm·cert-manager 설치, HTTPS 설정, API 토큰과 DB 비밀번호 생성, ARG 설치를 차례로 한다. 비밀값은 화면에 찍지 않고 `/root` 아래 root 만 읽는 파일에 둔다. **다시 실행하면 업그레이드**이고 토큰과 DB 비밀번호는 그대로다.
이 스크립트가 생기기 전에 손으로 설치한 서버는 그때 만든 비밀번호 파일을 알려 줘야 한다: `sudo HOST=... DB_PASSWORD_FILE=$HOME/.arg-db-password scripts/install_server.sh`.

게시 이미지(`deploy/providers/k3s/values.yaml` 의 `tag`)는 그 버전의 태그를 올린 뒤에 생긴다. 아직 태그가 없는 브랜치나 `main` 을 시험할 때는 `BUILD_IMAGES=1` 을 붙인다. 서버에서 Docker 로 `api`·`eval`·`web` 이미지를 빌드해 K3s 에 넣는다(시간이 더 걸리고, 다시 실행할 때도 붙여야 한다).

## 2. 로그인
```sh
sudo k3s kubectl -n arg get pods,certificate      # 모두 Running, 인증서 READY=True (발급에 1~2분)
sudo k3s kubectl -n arg get secret arg-admin-bootstrap -o jsonpath='{.data.password}' | base64 -d; echo
```
`https://<내 주소>` 에서 아이디 `admin` 과 이 임시 비밀번호로 로그인하고 새 비밀번호로 바꾼다. 첫 화면은 비어 있는 것이 정상이다. 화면의 '첫 프로젝트 만들기'에서 시작한다. API 로 만들 수도 있다:
```sh
ADMIN_TOKEN=$(sudo cat /root/arg-admin-token)      # 비밀번호 관리자에 옮긴 뒤 파일은 지운다
curl -H "Authorization: Bearer $ADMIN_TOKEN" -H 'Content-Type: application/json' -d '{"slug":"my-agent","name":"My agent"}' https://arg.example.com/v1/projects
```
다음 순서(데이터셋 → 정책 → 실행)는 [getting-started.md](../getting-started.md#3-rest-api로-데이터-시드).

## 3. 웹에서 모델 평가까지 돌리려면 (선택)
모델 제공사의 키와 주소를 준다. 절차는 [zadara.md 7.1절](zadara.md#71-웹에서-클러스터-평가-돌리기-2026-11-15-실측)과 같고 네임스페이스만 `arg` 로 바꾼다. 이 빠른 설치 환경에서 실제 모델 평가까지 돌려 보지는 않았다. CI 에서 평가하고 결과만 올리는 방식은 이 설정이 필요 없다.

## 문제가 생기면
| 증상 | 확인 |
|---|---|
| 설치가 중간에 멈춤 | 같은 명령을 다시 실행 |
| `ImagePullBackOff` | 게시된 태그인지 확인(`deploy/providers/k3s/values.yaml` 의 `tag`), 서버가 x86_64 인지 확인 |
| 인증서가 `READY=False` | `kubectl -n arg describe challenge`. 도메인이 서버를 가리키는지, 80 이 전체에 열렸는지 |
| `arg-api` 가 Ready 가 되지 않음 | `kubectl -n arg logs deploy/arg-api`, `kubectl -n arg get pods` 에서 DB 상태 |

지우기: `sudo k3s kubectl delete namespace arg arg-eval && sudo rm -f /root/.arg-db-password /root/arg-admin-token`(DB 데이터도 지워진다).
