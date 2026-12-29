"""서버 1대 설치 스크립트(scripts/install_server.sh)와 AWS 템플릿(deploy/providers/aws/single-server.yaml).

실제 서버·AWS 없이, 스크립트는 kubectl·helm 등을 가짜 명령으로 바꿔 실행하고 템플릿은 내용으로 확인한다.
"""
import os
import re
import pathlib
import shutil
import stat
import subprocess

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "install_server.sh"
TEMPLATE = ROOT / "deploy" / "providers" / "aws" / "single-server.yaml"
pytestmark = pytest.mark.skipif(shutil.which("bash") is None or os.name == "nt", reason="bash 가 필요하다")

KUBECTL = r'''#!/usr/bin/env bash
echo "kubectl $*" >> "$FAKE_LOG"
case "$*" in
  *"get nodes"*jsonpath*) printf 10.0.0.5 ;;
  *"get nodes"*) echo "n1 Ready" ;;
  *"get secret arg-litellm-provider-keys"*) [ -f "$FAKE_DIR/providerkeys" ] ;;
  *"get secret arg-api-tokens"*) [ -f "$FAKE_DIR/tokens" ] ;;
  *"get secret arg-eval-job-token"*) [ -f "$FAKE_DIR/jobtoken" ] ;;
  *"create secret generic arg-api-tokens"*) cat > "$FAKE_DIR/tokens" ;;
  *"create secret generic arg-eval-job-token"*) cat > "$FAKE_DIR/jobtoken" ;;
  *"create namespace"*) echo "kind: Namespace" ;;
  *"apply -f -"*) cat >/dev/null ;;
esac
'''
HELM = r'''#!/usr/bin/env bash
echo "helm $*" >> "$FAKE_LOG"
case "$*" in
  "status arg"*) [ -f "$FAKE_DIR/release" ] ;;
  "upgrade --install arg "*) touch "$FAKE_DIR/release" ;;
esac
'''


def run(tmp_path, **env):
    fake = tmp_path / "bin"
    if not fake.exists():
        fake.mkdir()
        stubs = {"kubectl": KUBECTL, "helm": HELM, "k3s": "#!/bin/sh\n", "curl": "#!/bin/sh\n",
                 "id": "#!/bin/sh\necho 0\n", "uname": "#!/bin/sh\necho x86_64\n"}
        for name, body in stubs.items():
            (fake / name).write_text(body, encoding="utf-8")
            (fake / name).chmod(0o755)
    base = {"PATH": f"{fake}{os.pathsep}{os.environ['PATH']}", "FAKE_DIR": str(tmp_path), "FAKE_LOG": str(tmp_path / "calls"),
            "STATE_DIR": str(tmp_path / "state"), "HOST": "arg.example.com"}
    base.update(env)
    return subprocess.run(["bash", str(SCRIPT)], env={k: v for k, v in base.items() if v is not None},
                          capture_output=True, text=True, encoding="utf-8", timeout=60)


def test_install_then_rerun_keeps_password_and_tokens_and_prints_no_secret(tmp_path):
    first = run(tmp_path)
    assert first.returncode == 0, first.stderr
    pw, admin = tmp_path / "state" / ".arg-db-password", tmp_path / "state" / "arg-admin-token"
    assert stat.S_IMODE(pw.stat().st_mode) == 0o600 and stat.S_IMODE(admin.stat().st_mode) == 0o600
    before = (pw.read_text(), admin.read_text(), (tmp_path / "tokens").read_text())
    assert before[1].strip().startswith("arg-") and before[1].strip() not in before[2]   # 서버에는 해시만
    out = first.stdout + first.stderr
    assert before[0] not in out and before[1].strip() not in out and "https://arg.example.com" in out

    second = run(tmp_path)
    assert second.returncode == 0, second.stderr
    assert (pw.read_text(), admin.read_text(), (tmp_path / "tokens").read_text()) == before
    calls = (tmp_path / "calls").read_text()
    assert calls.count("create secret generic arg-api-tokens") == 1
    assert "-f deploy/providers/k3s/values.yaml" in calls and "ingress.host=arg.example.com" in calls
    assert "networkPolicy.kubeApiCidr=10.0.0.5/32" in calls


def test_existing_release_without_password_file_stops_before_changing_anything(tmp_path):
    (tmp_path / "release").touch()          # 문서대로 손으로 설치한 서버: DB 비밀번호가 다른 곳에 있다
    r = run(tmp_path)
    assert r.returncode != 0 and "DB_PASSWORD_FILE" in r.stdout + r.stderr
    assert "upgrade --install arg " not in (tmp_path / "calls").read_text()


@pytest.mark.parametrize("host", [None, "", "a b", "x;reboot", "arg.example.com,localPostgres.password=x"])
def test_bad_host_is_rejected(tmp_path, host):
    r = run(tmp_path, HOST=host)
    assert r.returncode != 0 and not (tmp_path / "calls").exists()


def test_every_repository_file_the_script_applies_exists():
    words = SCRIPT.read_text(encoding="utf-8").split()
    paths = [w for w in words if w.startswith("deploy/")]
    assert paths and all((ROOT / p).exists() for p in paths), paths


def test_quickstart_uses_the_same_script():
    assert "scripts/install_server.sh" in (ROOT / "docs" / "cloud" / "quickstart.md").read_text(encoding="utf-8")


def resources(kind):
    doc = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    return [r.get("Properties", {}) for r in doc["Resources"].values() if r["Type"] == kind]


def test_aws_template_opens_only_web_ports_and_protects_the_instance():
    (sg,), (vm,) = resources("AWS::EC2::SecurityGroup"), resources("AWS::EC2::Instance")
    always = [r for r in sg["SecurityGroupIngress"] if "Fn::If" not in r]
    assert sorted((r["FromPort"], r["ToPort"]) for r in always) == [(80, 80), (443, 443)]
    assert vm["MetadataOptions"] == {"HttpTokens": "required", "HttpPutResponseHopLimit": 1}
    assert vm["BlockDeviceMappings"][0]["Ebs"]["Encrypted"] is True


def test_aws_template_needs_no_iam_permission_when_an_ssh_key_is_given():
    """IAM 역할을 만들 권한이 없는 계정(2026-12-29 실측: iam:CreateRole 거부)은 키 페어로 설치한다. 기본값은 SSH 를 열지 않는다."""
    doc = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    assert doc["Parameters"]["KeyName"]["Default"] == ""
    res = doc["Resources"]
    assert res["Role"]["Condition"] == res["InstanceProfile"]["Condition"] == "UseSsm"
    (sg,), (vm,) = resources("AWS::EC2::SecurityGroup"), resources("AWS::EC2::Instance")
    cond, ssh, other = sg["SecurityGroupIngress"][-1]["Fn::If"]
    assert cond == "UseSsm" and ssh == {"Ref": "AWS::NoValue"} and other["FromPort"] == 22 and other["CidrIp"] == {"Ref": "SshCidr"}
    assert vm["IamInstanceProfile"]["Fn::If"][0] == vm["KeyName"]["Fn::If"][0] == "UseSsm"
    assert "0.0.0.0/0" not in doc["Parameters"]["SshCidr"]["Default"]


def test_aws_template_runs_the_install_script_and_reports_the_result():
    (vm,) = resources("AWS::EC2::Instance")
    user_data = str(vm["UserData"])
    assert "scripts/install_server.sh" in user_data and "SUCCESS" in user_data and "FAILURE" in user_data
    assert resources("AWS::CloudFormation::WaitCondition")   # 설치가 끝나야 스택이 성공한다


def test_gateway_is_off_by_default_stays_on_after_rerun_and_secrets_are_not_passed_to_helm(tmp_path):
    assert run(tmp_path).returncode == 0
    calls = (tmp_path / "calls").read_text(encoding="utf-8")
    assert "gateway.litellm" not in calls and "arg-litellm" not in calls
    out = run(tmp_path, ENABLE_GATEWAY="1")
    assert out.returncode == 0, out.stderr
    calls = (tmp_path / "calls").read_text(encoding="utf-8")
    assert "gateway.litellm.ingress.host=gateway.arg.example.com" in calls
    assert not re.search(r"--set [^ ]*(master-key|salt|sk-)", calls) and not re.search(r"sk-[0-9a-f]{20}", out.stdout + calls)
    (tmp_path / "calls").write_text("", encoding="utf-8")
    assert run(tmp_path).returncode == 0
    assert "gateway.litellm.database.enabled=true" in (tmp_path / "calls").read_text(encoding="utf-8")
    (tmp_path / "calls").write_text("", encoding="utf-8")
    assert run(tmp_path, ENABLE_GATEWAY="0").returncode == 0
    assert "gateway.litellm" not in (tmp_path / "calls").read_text(encoding="utf-8")



def test_build_images_uses_the_built_tag_and_the_default_uses_published_ones(tmp_path):
    assert run(tmp_path).returncode == 0
    calls = (tmp_path / "calls").read_text(encoding="utf-8")
    assert "image.api.tag" not in calls
    for name, body in {"docker": '#!/bin/sh\necho "docker $*" >> "$FAKE_LOG"\n', "git": "#!/bin/sh\necho abc123\n"}.items():
        (tmp_path / "bin" / name).write_text(body, encoding="utf-8")
        (tmp_path / "bin" / name).chmod(0o755)
    r = run(tmp_path, BUILD_IMAGES="1")
    assert r.returncode == 0, r.stderr
    calls = (tmp_path / "calls").read_text(encoding="utf-8")
    assert "--target api" in calls and "--target eval" in calls and "Dockerfile.web -t arg-web:local-abc123" in calls
    for part in ("api", "eval", "web"):
        assert f"image.{part}.tag=local-abc123" in calls


def test_gateway_without_a_provider_key_secret_starts_with_no_static_models(tmp_path):
    """2026-12-29 EC2 실측: 차트 예시 모델이 키 없이 올라가 웹에서 같은 이름을 반영할 수 없었다."""
    assert run(tmp_path, ENABLE_GATEWAY="1").returncode == 0
    assert "gateway.litellm.models=[]" in (tmp_path / "calls").read_text(encoding="utf-8")
    (tmp_path / "providerkeys").touch()      # 운영자가 키 Secret 을 직접 만든 설치는 고정 목록을 유지한다
    (tmp_path / "calls").write_text("", encoding="utf-8")
    assert run(tmp_path).returncode == 0
    assert "gateway.litellm.models" not in (tmp_path / "calls").read_text(encoding="utf-8")
