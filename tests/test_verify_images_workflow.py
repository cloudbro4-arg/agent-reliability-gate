"""#510: verify-images 는 main 과 버전 태그에서 서명한 이미지만 통과시킨다."""
import pathlib
import re
import shutil
import subprocess

import pytest

WF = (pathlib.Path(__file__).resolve().parents[1] / ".github" / "workflows" / "verify-images.yml").read_text(encoding="utf-8")
REPO = "cloudbro4-arg/agent-reliability-gate"
BASE = f"https://github.com/{REPO}/.github/workflows/publish-images.yml"
# 윈도에서 subprocess 는 System32 의 WSL bash 를 먼저 잡는다. PATH 의 bash 를 직접 지정한다
BASH = shutil.which("bash")


def ident_re() -> str:
    line = next(l.strip() for l in WF.splitlines() if l.strip().startswith("ident_re="))
    out = subprocess.run([BASH, "-c", f'GITHUB_REPOSITORY={REPO}; {line}; printf %s "$ident_re"'],
                         capture_output=True, text=True, check=True)
    return out.stdout


pytestmark = pytest.mark.skipif(BASH is None, reason="bash 가 없다")


@pytest.mark.parametrize("identity", [f"{BASE}@refs/heads/main", f"{BASE}@refs/tags/v0.1.1", f"{BASE}@refs/tags/v10.20.30"])
def test_main_and_version_tags_are_accepted(identity):
    assert re.search(ident_re(), identity)


@pytest.mark.parametrize("identity", [
    f"{BASE}@refs/heads/feature", f"{BASE}@refs/heads/mainline", f"{BASE}@refs/tags/v0.1.1-rc1", f"{BASE}@refs/tags/latest",
    f"{BASE}@refs/tags/v0.1", f"{BASE}@refs/pull/1/merge",
    f"https://github.com/{"att" + "acker"}/agent-reliability-gate/.github/workflows/publish-images.yml@refs/heads/main",
    f"https://github.com/{REPO}/.github/workflows/other.yml@refs/heads/main",
    f"https://githubXcom/{REPO}/.github/workflows/publish-images.yml@refs/heads/main",
    f"x{BASE}@refs/heads/main",
])
def test_other_signers_are_rejected(identity):
    assert not re.search(ident_re(), identity)


def test_both_cosign_checks_use_the_pattern():
    lines = [l for l in WF.splitlines() if l.strip().startswith("cosign verify")]
    assert len(lines) == 2
    assert all('--certificate-identity-regexp "$ident_re"' in l for l in lines)
