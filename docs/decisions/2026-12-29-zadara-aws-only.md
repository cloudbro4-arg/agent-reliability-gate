# 지원 클라우드는 Zadara 와 AWS

결정일: 2026-12-29 (저장소 소유자)

## 결정
클라우드 배포 지원 대상은 Zadara zCompute 와 AWS 두 곳이다. GCP 템플릿(`deploy/providers/gcp`, `docs/cloud/gcp.md`)은 지운다.
로컬 Kubernetes 와 서버 1대(K3s) 설치는 그대로다.

## 이유
GCP 는 실제로 배포해 본 적이 없고 확인할 계획이 없다. 확인하지 않는 템플릿을 남기면 지원하는 것처럼 보인다.

## 상태
Zadara 는 배포·E2E 확인. AWS 는 실제 확인 전까지 미검증 표시를 유지한다(#509).
