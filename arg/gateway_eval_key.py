"""평가 Job 이 쓸 게이트웨이 키를 하나 만들어 표준 출력으로만 내보낸다(#515). 설치 스크립트가 바로 Secret 으로 넣는다.

마스터 키를 평가 Job 에 주지 않기 위한 것이다. 모델 목록을 비워 두어 나중에 더하는 모델도 부를 수 있다(예산 없음).
"""
from __future__ import annotations

import sys

from .adapters.litellm_admin import GatewayError, LiteLLMAdmin


def main() -> int:
    try:
        key, _ = LiteLLMAdmin().create_key(team_id=None, models=[], alias="arg-eval")
    except GatewayError as e:
        print(str(e), file=sys.stderr)
        return 1
    sys.stdout.write(key)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
