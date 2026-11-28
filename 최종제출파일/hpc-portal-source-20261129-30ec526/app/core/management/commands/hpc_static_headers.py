"""정적 파일을 웹 서버(LiteSpeed)가 직접 낼 때의 캐시·머리글 규칙 파일(.htaccess)을 쓴다.

    python manage.py collectstatic --noinput
    python manage.py hpc_static_headers

- STATIC_ROOT/.htaccess: 글꼴(woff2)은 1년(파일 이름이 글꼴 판마다 정해져 있다), 그 밖은 1시간(파일 이름에 해시가 없다).
- 사용 모의 런타임 묶음(HPC_RUNTIME_DIR)의 윗 폴더에도 .htaccess를 쓴다: 7일, manifest.json·NOTICE.txt는 5분.
  묶음 안의 .htaccess(미리 압축한 파일 규칙)는 건드리지 않는다.
- 이 명령이 쓴 파일(첫 줄의 표식)만 덮어쓴다. 다른 사람이 쓴 .htaccess가 있으면 건드리지 않고 알린다.
- LiteSpeed는 `Header setifempty`를 읽지 못한다. `Header always set`만 쓴다(원래 운영 호스팅에서 확인한 규칙).
"""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

MARK = "# hpc-portal hpc_static_headers"
STATIC_RULES = MARK + """ (manage.py hpc_static_headers가 쓴다. 손으로 고치지 않는다)
Options -Indexes
<IfModule mod_headers.c>
Header always set X-Content-Type-Options "nosniff"
Header always set Cache-Control "public, max-age=3600"
<FilesMatch "\\.woff2$">
Header always set Cache-Control "public, max-age=31536000, immutable"
</FilesMatch>
</IfModule>
"""
RUNTIME_RULES = MARK + """ (manage.py hpc_static_headers가 쓴다. 손으로 고치지 않는다)
Options -Indexes
<IfModule mod_headers.c>
Header always set X-Content-Type-Options "nosniff"
Header always set Cache-Control "public, max-age=604800"
<FilesMatch "^(manifest\\.json|NOTICE\\.txt)$">
Header always set Cache-Control "public, max-age=300"
</FilesMatch>
</IfModule>
"""


def write_rules(folder, text):
    """돌려주는 값: written / kept(다른 사람이 쓴 파일) / missing(폴더 없음) / failed."""
    folder = Path(folder)
    if not folder.is_dir():
        return "missing"
    target = folder / ".htaccess"
    try:
        if target.exists() and not target.read_text(encoding="utf-8", errors="replace").startswith(MARK):
            return "kept"
        target.write_text(text, encoding="utf-8", newline="\n")
    except OSError:
        return "failed"
    return "written"


class Command(BaseCommand):
    help = "정적 파일 폴더와 사용 모의 런타임 묶음 폴더에 캐시 규칙 .htaccess를 쓴다(collectstatic 뒤에 돌린다)."

    def handle(self, *args, **options):
        self.stdout.write(f"static: {write_rules(settings.STATIC_ROOT, STATIC_RULES)}")
        runtime = getattr(settings, "HPC_RUNTIME_DIR", "")
        if runtime:
            self.stdout.write(f"runtime: {write_rules(Path(runtime).parent, RUNTIME_RULES)}")
        else:
            self.stdout.write("runtime: 건너뜀(HPC_RUNTIME_DIR 없음)")
