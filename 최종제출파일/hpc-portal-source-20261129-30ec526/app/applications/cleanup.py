"""임시 파일 정리(M5, 5분 작업의 마지막 단계).

지금 사이트에는 주기 정리가 없었다(미리보기 임시 파일은 요청이 끝날 때, 예전 생성 문서는 새로 만들 때만 지웠다).
요청이 중간에 죽으면 남는 것들을 치운다. 규칙(모두 비공개 폴더 안):

| 대상 | 지우는 때 |
|---|---|
| preview/preview-* (미리보기·검사기 시험 임시 파일) | 만든 지 1시간 뒤 |
| generated/*/pending.* (만들다 만 문서) | 1시간 뒤 |
| generated/{신청 번호}-… 폴더 | 그 신청이 없어졌거나 보관을 마쳐 지워졌을 때(만든 지 1시간 뒤) |
| uploads/{토큰}.{형식} (올리다 만 첨부) | 어느 신청의 첨부 목록에도, 보관 표의 「지울 파일」에도 없고 하루가 지났을 때. 검사 기록도 함께 |
| 검사 기록만 남고 파일도 신청도 없는 행 | 바로 |
| outbox/*.partial-* (만들다 만 내보내기 묶음) | 1시간 뒤 |

올리기는 파일을 먼저 쓰고 같은 요청의 트랜잭션이 끝난 뒤에야 신청에 적히므로, 올리다 만 파일은 넉넉히 하루를 둔다.
"""
import glob
import os
import re
import shutil
import time

from accounts.errors import Refused

from . import rules, uploads
from .models import Application, Archive, Scan

TEMP_SECONDS = 3600
ORPHAN_SECONDS = 86400
GENERATED = re.compile(r"\A([0-9]+)-[a-f0-9]{16}-r[0-9]+\Z")
UPLOAD = re.compile(r"\A([a-f0-9]{40})\.(pdf|hwp|hwpx|jpg|jpeg)\Z")


def _old(path, now, seconds):
    try:
        return now - os.lstat(path).st_mtime > seconds
    except OSError:
        return False


def _referenced_tokens():
    tokens = set()
    for files in Application.objects.values_list("files", flat=True):
        tokens.update(str(f.get("token", "")) for f in files or [] if isinstance(f, dict))
    for files in Archive.objects.values_list("cleanup_files", flat=True):
        tokens.update(str(f.get("token", "")) for f in files or [] if isinstance(f, dict))
    return tokens


def run(now=None):
    now = now if now is not None else time.time()
    out = {"preview": 0, "pending": 0, "generated": 0, "uploads": 0, "scans": 0, "partial": 0}
    try:
        base = uploads.private_dir()
    except Refused:
        return out
    for path in glob.glob(os.path.join(base, "preview", "preview-*")):
        if os.path.isfile(path) and not os.path.islink(path) and _old(path, now, TEMP_SECONDS):
            os.unlink(path)
            out["preview"] += 1
    for path in glob.glob(os.path.join(base, "generated", "*", "pending.*")):
        if os.path.isfile(path) and not os.path.islink(path) and _old(path, now, TEMP_SECONDS):
            os.unlink(path)
            out["pending"] += 1
    folders = {}
    for path in glob.glob(os.path.join(base, "generated", "*")):
        match = GENERATED.match(os.path.basename(path))
        if match and os.path.isdir(path) and not os.path.islink(path):
            folders.setdefault(int(match.group(1)), []).append(path)
    if folders:
        alive = {app.pk for app in Application.objects.filter(pk__in=list(folders)) if not rules.is_purged(app)}
        for app_id, paths in folders.items():
            if app_id in alive:
                continue
            for path in paths:
                if _old(path, now, TEMP_SECONDS):  # 방금 만든 것은 건드리지 않는다
                    shutil.rmtree(path, ignore_errors=True)
                    out["generated"] += 1
    tokens = None
    for path in glob.glob(os.path.join(base, "uploads", "*")):
        match = UPLOAD.match(os.path.basename(path))
        if not match or os.path.islink(path) or not os.path.isfile(path) or not _old(path, now, ORPHAN_SECONDS):
            continue
        if tokens is None:
            tokens = _referenced_tokens()
        if match.group(1) in tokens:
            continue
        os.unlink(path)
        Scan.objects.filter(pk=match.group(1)).delete()
        out["uploads"] += 1
    stale = [row.token for row in Scan.objects.all().only("token", "ext")
             if not os.path.exists(os.path.join(base, "uploads", f"{row.token}.{row.ext}"))]
    if stale:
        if tokens is None:
            tokens = _referenced_tokens()
        gone = [token for token in stale if token not in tokens]
        out["scans"] = Scan.objects.filter(pk__in=gone).delete()[0] if gone else 0
    for path in glob.glob(os.path.join(base, "outbox", "*.partial-*")):
        if os.path.isdir(path) and not os.path.islink(path) and _old(path, now, TEMP_SECONDS):
            shutil.rmtree(path, ignore_errors=True)
            out["partial"] += 1
    return out
