"""로컬 한 줄 설치 스크립트(scripts/install_local.sh). 클러스터·Docker 없이 k3d·docker·kubectl·helm·curl 을 가짜 명령으로 바꿔 실행한다."""
import os
import pathlib
import shutil
import stat
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "install_local.sh"
pytestmark = pytest.mark.skipif(shutil.which("bash") is None or os.name == "nt", reason="bash 가 필요하다")

KUBECTL = r'''#!/usr/bin/env bash
echo "kubectl $*" >> "$FAKE_LOG"
case "$*" in
  *"config view"*) printf %s "${FAKE_SERVER:-https://0.0.0.0:51234}" ;;
  *"get nodes"*) echo "n1 Ready" ;;
  *"get secret "*) a="$*"; name=${a##*get secret }; [ -f "$FAKE_DIR/s-${name%% *}" ] ;;
  *"create secret generic "*) a="$*"; name=${a##*create secret generic }; cat > "$FAKE_DIR/s-${name%% *}" ;;
  *"exec deployment/arg-api"*) printf sk-fake-eval-key ;;
  *"create namespace"*) echo "kind: Namespace" ;;
  *"apply -f -"*) cat >/dev/null ;;
esac
'''
HELM = r'''#!/usr/bin/env bash
echo "helm $*" >> "$FAKE_LOG"
case "$*" in
  *"status arg"*) [ -f "$FAKE_DIR/release" ] ;;
  *"upgrade --install arg "*) touch "$FAKE_DIR/release" ;;
esac
'''
K3D = r'''#!/usr/bin/env bash
echo "k3d $*" >> "$FAKE_LOG"
case "$*" in
  "cluster list arg-local") [ -f "$FAKE_DIR/cluster" ] ;;
  "cluster create arg-local "*) touch "$FAKE_DIR/cluster"; [[ $* =~ 127\.0\.0\.1:([0-9]+):80 ]] && echo "127.0.0.1:${BASH_REMATCH[1]}" > "$FAKE_DIR/port" ;;
esac
'''
DOCKER = r'''#!/usr/bin/env bash
echo "docker $*" >> "$FAKE_LOG"
case "$*" in
  "context inspect"*) echo unix:///var/run/docker.sock ;;
  "image inspect"*) echo sha256:0123456789abcdef0123 ;;
  "port "*) cat "$FAKE_DIR/port" 2>/dev/null || exit 1 ;;
esac
'''


def run(tmp_path, **env):
    fake = tmp_path / "bin"
    if not fake.exists():
        fake.mkdir()
        for name, body in {"kubectl": KUBECTL, "helm": HELM, "k3d": K3D, "docker": DOCKER, "curl": "#!/bin/sh\n"}.items():
            (fake / name).write_text(body, encoding="utf-8")
            (fake / name).chmod(0o755)
    base = {"PATH": f"{fake}{os.pathsep}{os.environ['PATH']}", "HOME": str(tmp_path), "FAKE_DIR": str(tmp_path),
            "FAKE_LOG": str(tmp_path / "calls")}
    base.update(env)
    return subprocess.run(["bash", str(SCRIPT)], env=base, capture_output=True, text=True, encoding="utf-8", timeout=60)


def calls(tmp_path):
    return (tmp_path / "calls").read_text(encoding="utf-8")


def test_install_then_rerun_keeps_secrets_and_prints_none(tmp_path):
    first = run(tmp_path)
    assert first.returncode == 0, first.stderr
    pw, admin = tmp_path / ".arg-local" / "db-password", tmp_path / ".arg-local" / "admin-token"
    assert stat.S_IMODE(pw.stat().st_mode) == 0o600 and stat.S_IMODE(admin.stat().st_mode) == 0o600
    before = (pw.read_text(), admin.read_text(), (tmp_path / "s-arg-api-tokens").read_text(), (tmp_path / "s-arg-eval-job-token").read_text())
    assert before[1].strip() not in before[2]   # 클러스터에는 해시만
    out = first.stdout + first.stderr
    for secret in (before[0], before[1], before[3]):
        assert secret.strip() not in out
    assert "http://localhost:8080" in out and "arg-admin-bootstrap" in out and "k3d cluster delete arg-local" in out

    second = run(tmp_path)
    assert second.returncode == 0, second.stderr
    assert (pw.read_text(), admin.read_text(), (tmp_path / "s-arg-api-tokens").read_text(), (tmp_path / "s-arg-eval-job-token").read_text()) == before
    log = calls(tmp_path)
    assert log.count("k3d cluster create") == 1 and log.count("create secret generic arg-api-tokens") == 1
    assert log.count("upgrade --install arg ") == 2
    assert "-f deploy/providers/local/values.yaml" in log
    assert "image.api.tag=local-0123456789ab" in log and "k3d image import" in log


def test_every_cluster_call_names_the_local_context_and_none_switches_it(tmp_path):
    assert run(tmp_path).returncode == 0
    lines = calls(tmp_path).splitlines()
    assert all("--context k3d-arg-local" in line for line in lines if line.startswith("kubectl "))
    assert all("--kube-context k3d-arg-local" in line for line in lines if line.startswith("helm "))
    assert not any("use-context" in line for line in lines)
    assert all("--kubeconfig-switch-context=false" in line for line in lines
               if line.startswith(("k3d cluster create", "k3d kubeconfig merge")))


@pytest.mark.parametrize("server", ["https://ABC.gr7.ap-northeast-2.eks.amazonaws.com", "https://10.0.0.5:6443",
                                    "https://127.0.0.1.example.com:6443"])
def test_non_local_api_server_is_refused_before_any_change(tmp_path, server):
    r = run(tmp_path, FAKE_SERVER=server)
    assert r.returncode != 0
    log = calls(tmp_path)
    assert "create secret" not in log and "apply" not in log and "upgrade" not in log


def test_remote_docker_daemon_is_refused_before_creating_a_cluster(tmp_path):
    r = run(tmp_path, DOCKER_HOST="ssh://build@server")
    assert r.returncode != 0 and not (tmp_path / "cluster").exists()


def test_existing_release_without_password_file_stops(tmp_path):
    (tmp_path / "release").touch()
    r = run(tmp_path)
    assert r.returncode != 0 and "db-password" in r.stdout + r.stderr
    assert "upgrade --install" not in calls(tmp_path)


def test_port_is_used_at_creation_and_read_back_on_rerun(tmp_path):
    assert "http://localhost:9090" in run(tmp_path, PORT="9090").stdout
    assert "http://localhost:9090" in run(tmp_path).stdout
    assert calls(tmp_path).count("api.publicOrigin=http://localhost:9090") == 2


def test_cluster_made_without_a_port_mapping_gets_a_port_forward_hint(tmp_path):
    (tmp_path / "cluster").touch()
    r = run(tmp_path)
    assert r.returncode == 0, r.stderr
    assert "port-forward svc/arg-web 8080:8080" in r.stdout


@pytest.mark.parametrize("port", ["abc", "80 80", "8080@server:0"])
def test_bad_port_is_rejected(tmp_path, port):
    r = run(tmp_path, PORT=port)
    assert r.returncode != 0 and not (tmp_path / "calls").exists()


def test_gateway_is_on_by_default_so_the_web_can_run_evaluations(tmp_path):
    """게이트웨이가 없으면 설치 직후 웹에서 제공사 키를 넣을 곳도, 평가가 부를 모델 주소도 없다."""
    first = run(tmp_path)
    assert first.returncode == 0, first.stderr
    names = ("arg-litellm", "arg-litellm-db", "arg-secret-keys", "arg-eval-model-key")
    made = {n: (tmp_path / f"s-{n}").read_text() for n in names}
    for value in made.values():
        for line in value.splitlines():
            secret = line.split("=", 1)[1] if line.startswith(("master-key=", "salt-key=", "password=", "url=")) else line
            assert secret and secret not in first.stdout + first.stderr
    assert run(tmp_path).returncode == 0
    assert {n: (tmp_path / f"s-{n}").read_text() for n in names} == made      # 재실행에도 그대로
    log = calls(tmp_path)
    assert "gateway.litellm.enabled=true" in log and "gateway.litellm.database.enabled=true" in log
    assert "gateway.litellm.models=[]" in log and "sk-fake-eval-key" not in log
    assert "AI 키" in first.stdout


def test_gateway_can_be_turned_off(tmp_path):
    r = run(tmp_path, ENABLE_GATEWAY="0")
    assert r.returncode == 0, r.stderr
    assert "gateway.litellm" not in calls(tmp_path) and not (tmp_path / "s-arg-litellm").exists()


def test_local_guide_uses_the_script():
    for doc in ("docs/local.md", "README.md", "deploy/providers/local/README.md"):
        assert "scripts/install_local.sh" in (ROOT / doc).read_text(encoding="utf-8"), doc
