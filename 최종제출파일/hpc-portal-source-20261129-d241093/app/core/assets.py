"""자체 CSS·JS 주소의 캐시 버스트(?v=, 2026-11-29).

파일 이름은 그대로 둔다 — ManifestStaticFilesStorage(이름에 해시)는 쓰지 않는다: 파일 무결성 점검(core/integrity.py check_static)과
묶음 목록(tools/make_bundle.py)이 「묶음의 경로 = 공개 폴더의 경로」를 전제로 하기 때문이다. 주소 뒤에 짧은 판 글자만 붙인다.

- 판 글자: 환경 변수 HPC_ASSET_VERSION이 있으면 그것, 없으면 앱의 정적 .css·.js 내용 전체의 sha256 앞 10자.
  파일이 바뀐 판을 올리면 저절로 바뀌고, 바뀌지 않았으면 그대로라 캐시를 버리지 않는다. 프로세스마다 처음 한 번만 센다.
"""
import hashlib
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.templatetags.static import static

SUFFIXES = (".css", ".js")


@lru_cache(maxsize=1)
def version():
    fixed = getattr(settings, "HPC_ASSET_VERSION", "")
    if fixed:
        return fixed
    base = Path(settings.BASE_DIR)
    digest = hashlib.sha256()
    for path in sorted(base.glob("*/static/**/*")):
        if path.suffix in SUFFIXES and path.is_file():
            digest.update(path.relative_to(base).as_posix().encode())
            digest.update(b"\0")
            digest.update(path.read_bytes())
    return digest.hexdigest()[:10]


def url(path):
    return f"{static(path)}?v={version()}"
