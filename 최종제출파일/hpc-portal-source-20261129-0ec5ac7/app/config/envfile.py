"""저장소 밖 환경 파일 읽기(운영 호스팅용).

호스팅의 Python 앱에 넣은 환경 변수는 웹 프로세스에만 전해지고, 예약 작업·SSH·호스팅 도구(python_run)가 돌리는
`manage.py`에는 전해지지 않는다고 보고 만들었다(관문 H에서 확인한다). 호스팅 안내도 비밀값은 환경 변수가 아니라
파일에 두라고 한다. 그래서 웹과 명령줄이 모두 거치는 settings.py 맨 위에서 파일 하나를 읽는다.

- 파일 경로: 환경 변수 HPC_ENV_FILE. 없으면 정해진 자리 `<저장소 자리>/hpc-portal.env`(app/ 폴더의 바로 위. 호스팅에서는
  앱 폴더 밖이고 웹 공개 폴더도 아니다)에 파일이 있을 때만 그것을 읽는다. 둘 다 없으면 아무 일도 하지 않는다
  (로컬 Docker에서는 그 자리가 /hpc-portal.env 라서 없다 — 로컬과 시험은 그대로다).
- 줄 모양은 `이름=값`이다. 빈 줄과 `#`으로 시작하는 줄은 건너뛴다. 값 양끝의 같은 따옴표 한 쌍은 떼어 낸다.
  값 안의 `$`·`#`·공백은 글자 그대로다(바꿔 넣기 없음).
- 이미 있는 환경 변수는 덮어쓰지 않는다(셸에서 준 값이 이긴다).
- 파일이 없거나, 소유자 말고 다른 사람이 읽을 수 있거나(권한 600이 아님), 줄 모양이 틀리면 멈춘다.
  오류 문구에는 값을 넣지 않는다.
"""
import os
import re
import stat
from pathlib import Path

_NAME = re.compile(r"\A[A-Z][A-Z0-9_]*\Z")
# 환경 변수를 줄 수 없는 실행(호스팅 도구의 관리 명령 등)이 찾는 정해진 자리: app/ 폴더의 바로 위
DEFAULT_FILE = Path(__file__).resolve().parents[2] / "hpc-portal.env"


class EnvFileError(RuntimeError):
    pass


def parse(text):
    """`이름=값` 줄들을 (이름, 값) 목록으로. 틀린 줄은 줄 번호만 알려 준다."""
    pairs = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition("=")
        name = name.strip()
        if not sep or not _NAME.match(name):
            raise EnvFileError(f"환경 파일 {number}번째 줄을 읽을 수 없습니다. `이름=값` 모양이어야 합니다.")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        pairs.append((name, value))
    return pairs


def load(environ=None, default=None):
    """환경 파일의 값을 environ에 넣는다(없는 이름만). 넣은 이름 목록을 돌려준다.
    HPC_ENV_FILE이 있으면 그 파일(없으면 멈춘다), 없으면 정해진 자리에 파일이 있을 때만 읽는다."""
    environ = os.environ if environ is None else environ
    path = environ.get("HPC_ENV_FILE", "")
    if not path:
        default = DEFAULT_FILE if default is None else default
        if not os.path.isfile(default):
            return []
        path = str(default)
    try:
        info = os.stat(path)
    except OSError:
        raise EnvFileError(f"환경 파일이 없습니다: {path} (HPC_ENV_FILE)") from None
    # 권한 검사는 POSIX에서만 뜻이 있다(Windows는 권한 비트가 없다).
    if os.name == "posix" and stat.S_IMODE(info.st_mode) & 0o077:
        raise EnvFileError(f"환경 파일을 소유자만 읽을 수 있어야 합니다: chmod 600 {path}")
    with open(path, encoding="utf-8-sig") as handle:
        pairs = parse(handle.read())
    added = []
    for name, value in pairs:
        if name not in environ:
            environ[name] = value
            added.append(name)
    return added
