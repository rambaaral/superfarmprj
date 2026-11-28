"""공개 미디어 폴더의 파일 이름과 내려 주기(M6)."""
import os
import secrets

from django.conf import settings
from django.http import FileResponse, Http404
from django.utils import timezone
from django.utils._os import safe_join
from django.views.decorators.http import require_safe

PUBLIC_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp"}
# 내려 주기만 하는 종류(관리 화면에서 올릴 수는 없다): 워드프레스에서 옮겨 온 공지의 첨부 문서(PDF). 2026-11-25 전환 때 공지 2건의 링크가 404였다.
SERVED_TYPES = {**PUBLIC_TYPES, ".pdf": "application/pdf"}


def upload_name(filename):
    """uploads/연/월/임의값.확장자 — 올린 사람의 파일 이름은 주소에 쓰지 않는다."""
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in PUBLIC_TYPES:
        ext = ".bin"
    return timezone.localtime().strftime("uploads/%Y/%m/") + secrets.token_hex(12) + ext


@require_safe
def media(request, path):
    """공개 미디어 폴더의 그림과 옮겨 온 PDF만 내려 준다(그 밖의 확장자는 없는 주소로 답한다). 운영에서도 앱이 내려 준다."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in SERVED_TYPES:
        raise Http404
    try:
        full = safe_join(settings.MEDIA_ROOT, path)
    except Exception as error:  # noqa: BLE001 - 폴더 밖 경로
        raise Http404 from error
    if not os.path.isfile(full):
        raise Http404
    response = FileResponse(open(full, "rb"), content_type=SERVED_TYPES[ext])
    response.headers["Cache-Control"] = "public, max-age=86400"
    return response
