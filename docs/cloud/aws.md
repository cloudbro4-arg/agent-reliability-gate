# AWS 배포 가이드

## 가장 쉬운 방법: EC2 1대를 명령 한 번으로

[`deploy/providers/aws/single-server.yaml`](../../deploy/providers/aws/single-server.yaml) 은 EC2 1대를 만들고 그 안에서 [install_server.sh](../../scripts/install_server.sh) 를 실행해 HTTPS 콘솔까지 띄우는 CloudFormation 템플릿이다.

> **확인한 범위(2026-12-29, 서울 리전, t3.medium)**: `KeyName`(SSH) 방식으로 스택 생성, Let's Encrypt HTTPS, `/readyz`, 토큰 없는 API 401, 게이트웨이를 켠 뒤 외부에서 실제 Upstage 호출·예산 초과 거절·관리 경로 404, 스택 삭제를 확인했다. **IAM 역할을 만드는 기본(Session Manager) 방식은 확인하지 않았다**(시험 계정에 `iam:CreateRole` 권한이 없었다).
> **체험·검증용이다.** DB 가 인스턴스 디스크에 있어 스택을 지우면 데이터도 지워진다. 비용은 [AWS Pricing Calculator](https://calculator.aws/) 로 확인한다(EC2 `t3.medium`, EBS 40 GB, 공인 IPv4).

```sh
git clone https://github.com/cloudbro4-arg/agent-reliability-gate.git && cd agent-reliability-gate
VPC=$(aws ec2 describe-vpcs --filters Name=is-default,Values=true --query 'Vpcs[0].VpcId' --output text)
SUBNET=$(aws ec2 describe-subnets --filters Name=vpc-id,Values=$VPC Name=default-for-az,Values=true --query 'Subnets[0].SubnetId' --output text)
aws cloudformation deploy --stack-name arg --template-file deploy/providers/aws/single-server.yaml \
  --capabilities CAPABILITY_IAM --parameter-overrides VpcId=$VPC SubnetId=$SUBNET
aws cloudformation describe-stacks --stack-name arg --query 'Stacks[0].Outputs' --output table
```

- 콘솔에서 하려면: CloudFormation → 스택 생성 → 이 파일 업로드 → VPC 와 서브넷 선택.
- `deploy` 는 설치가 끝나야 성공한다. 주소(`Url`)와 서버 접속 명령(`Connect`)이 출력에 나온다.
- SSH 포트는 열지 않는다. Session Manager 로 접속해 `AdminPassword` 출력의 명령을 실행하면 임시 비밀번호가 나온다(로컬에 [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html) 이 필요하다. 콘솔의 EC2 → 연결 → Session Manager 도 된다).
- IAM 역할을 만들 권한이 없으면(`iam:CreateRole` 거부) `KeyName=<키 페어> SshCidr=<내 IP>/32` 를 더한다. 역할을 만들지 않고 SSH 로 접속하며 `--capabilities` 는 필요 없다.
- 도메인을 쓰려면 `DomainName=arg.example.com` 을 주고, 출력의 `Address` 로 A 레코드를 만든다. 비우면 `<주소>.nip.io`.
- 콘솔을 내 IP 에서만 열려면 `WebCidr=<내 IP>/32`. 80 포트는 인증서 발급 때문에 전체에 열린다.
- 실패하면 서버의 `/var/log/cloud-init-output.log` 를 본다. 지우기: `aws cloudformation delete-stack --stack-name arg`.

# 관리형(EKS + RDS) — 아직 템플릿

> **상태: 📝 템플릿 (미검증).** 아래는 AWS 에서 다를 것으로 예상되는 점의 초안이다. 실제로 밟아 확인하기 전까지 "되는 절차"로 신뢰하지 않는다. 클라우드 로드밸런서가 파드로 직접 들어오는 방식(ALB ip 대상)은 아직 지원하지 않는다.

공통 절차는 [core 런북](../runbook.md)을 따른다. 이 절은 **AWS에서만 다른 점**만 적는다.

## 1. 노드 생성
- EC2 인스턴스(예: `t3.medium` 이상, 2 vCPU / 4 GiB). 또는 관리형 EKS 사용.
- 단일 노드 K3s: core 런북의 K3s 설치를 그대로 적용. EKS면 K3s 설치 단계는 생략하고 kubeconfig만 받는다.

## 2. 네트워크 / 방화벽
- 보안그룹: 관리 포트(22, 6443)는 bastion/허용 IP로 제한. 80/443은 ALB 또는 허용 소스로.
- egress: NAT Gateway 또는 public subnet + IGW. (Zadara와 달리 NAT Gateway가 표준)

## 3. L7 진입점
- **옵션 A (중립 권장):** 클러스터 내 Traefik/nginx Ingress + 노드/NLB로 노출.
- **옵션 B:** ALB + AWS Load Balancer Controller로 Ingress 연결. 벤더 종속이 생기므로 선택적.

## 4. 레지스트리 / 이미지
- ECR 또는 GHCR. ECR이면 `aws ecr get-login-password`로 로그인 후 push.
- 멀티아키(amd64+arm64) 빌드 권장(#37). Graviton(arm64) 노드면 arm64 필수.

## 5. 저장소 / DB
- DB: **Amazon RDS for PostgreSQL 17** 최소 사양(`db.t4g.micro`, gp3 20 GiB, Single-AZ, 자동 백업, 삭제 보호). 클러스터 안 번들 PostgreSQL 은 쓰지 않는다. RDS 보안그룹은 노드/파드 CIDR 의 5432 만 허용.
- EBS 루트 볼륨 크기를 넉넉히(또는 추가 EBS를 `/var/lib/rancher`에).

## 6. 배포 / 검증
- [`deploy/providers/aws/values.yaml`](../../deploy/providers/aws/values.yaml)을 쓰고 이미지 digest·ingress·CIDR 은 `--set` 으로 준다. DB 는 RDS(Secret `arg-db-external`).
- `/readyz`, `scripts/e2e.py` 20/20.

## 특이사항 / 함정
- (검증 시 기록)
