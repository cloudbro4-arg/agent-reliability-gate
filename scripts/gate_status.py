"""`arg/github_status.py` 의 실행 입구. 이 저장소의 워크플로가 설치 없이 부를 수 있게 둔다."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from arg.github_status import (DESC, MARKER, STATE, GhError, gh_api, load_gate, post_status, run,  # noqa: E402,F401
                               status_payload, upsert_comment)

if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
