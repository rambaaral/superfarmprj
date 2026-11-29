"""첨부: 형식·크기 검사, 비공개 폴더 저장, 검사 기록(대기), 검사 통과 전 내려받기 거절.

기준: docs/m0/parts/B-이용신청-심사.md 6절, 지금 사이트 lab.php hpc_upload()·operations.php hpco_record()/hpco_require_clean().
검사 실행(ClamAV)은 M5의 예약 작업이 한다. 여기서는 기록 행을 「대기」로 만들기만 한다.
"""
import hashlib
import io
import os
import re
import secrets
import zipfile

from django.conf import settings
from django.db import connection

from accounts.errors import Refused

from . import config, rules, sanitize
from .models import Scan
from .rules import T

EXTENSIONS = ["pdf", "hwp", "hwpx", "jpg", "jpeg"]
SCAN_LIMIT = 10 * 1024 * 1024  # 검사 쪽 한도. 이보다 큰 파일은 검사할 수 없는 파일로 본다
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
TOKEN = re.compile(r"\A[a-f0-9]{40}\Z")
SHA = re.compile(r"\A[a-f0-9]{64}\Z")


def private_dir(*parts):
    base = getattr(settings, "HPC_PRIVATE_DIR", "")
    if not base:
        raise Refused(T("t04d464a0f2299d4eab20"))
    return os.path.join(base, *parts)


def path_for(entry):
    return private_dir("uploads", f'{entry["token"]}.{entry["ext"]}')


def _is_hwpx(blob):
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            infos = z.infolist()
            safe = len(infos) < 500
            total = 0
            for info in infos:
                total += info.file_size
                if ".." in info.filename or info.filename.startswith("/"):
                    safe = False
            names = z.namelist()
            # mimetype 항목은 20바이트 남짓이다. 큰 항목을 통째로 풀어 읽지 않는다.
            if "mimetype" not in names or z.getinfo("mimetype").file_size > 64:
                return False
            return (safe and total < 30 * 1024 * 1024 and "mimetype" in names
                    and z.read("mimetype").strip(b" \t\n\r\0\x0b") == b"application/hwp+zip"
                    and "Contents/section0.xml" in names)
    except (zipfile.BadZipFile, KeyError, OSError, RuntimeError, ValueError):
        return False


def _is_jpeg(blob):
    """실제 JPEG인지: 시작 표식과 그림 크기 구획(SOF)이 있어야 한다(PHP getimagesize()에 해당)."""
    if not blob.startswith(b"\xff\xd8"):
        return False
    i = 2
    while i + 4 <= len(blob):
        if blob[i] != 0xFF:
            return False
        marker = blob[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        size = int.from_bytes(blob[i + 2:i + 4], "big")
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            return size >= 7 and i + 2 + size <= len(blob)
        if size < 2:
            return False
        i += 2 + size
    return False


def store(files, key, required, user_now=None):
    """올린 파일 하나를 검사해 비공개 폴더에 넣고 files 항목을 돌려준다. 없으면 None."""
    items = files.getlist(key) if hasattr(files, "getlist") else ([files[key]] if key in files else [])
    if not items:
        if required:
            raise Refused(T("taf8294acc718a34d8132"))
        return None
    upload = items[0]
    if len(items) > 1 or upload.size < 8 or upload.size > config.upload_max_bytes():
        raise Refused(rules.upload_size_message())
    ext = os.path.splitext(upload.name)[1][1:].lower()
    blob = b"".join(upload.chunks())
    head = blob[:65536]
    ok = False
    if ext == "pdf":
        ok = head.startswith(b"%PDF-")
    if ext == "hwp":
        ok = head.startswith(OLE_MAGIC) and b"HWP Document File" in head
    if ext == "hwpx":
        ok = _is_hwpx(blob)
    if key == "extra" and ext in ("jpg", "jpeg"):
        ok = _is_jpeg(blob)
    if not ok:
        raise Refused(T("t245f32b0ead5f166c519") if key == "extra" else T("t97575578a6cbb2efbaf2"))
    folder = private_dir("uploads")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    token = secrets.token_hex(20)
    path = os.path.join(folder, f"{token}.{ext}")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(blob)
    except OSError:
        raise Refused(T("ta0c9253fb9022c340cf9"))
    return {"token": token, "ext": ext, "name": sanitize.file_name(upload.name), "at": rules.stamp(), "type": key,
            "sha256": hashlib.sha256(blob).hexdigest()}


def remove(entry):
    try:
        os.unlink(path_for(entry))
    except (OSError, Refused):
        pass


def apps_with_token(token):
    """그 첨부(토큰)를 첨부 목록에 가진 신청들. 토큰은 TOKEN 모양일 때만 찾는다(아니면 빈 결과).
    files는 [{"token": …, …}] 목록이라 JSON 포함 검색으로 찾는다(예전에는 files 열을 LIKE로 훑었다)."""
    from .models import Application

    if not TOKEN.match(str(token)):
        return Application.objects.none()
    return Application.objects.filter(files__contains=[{"token": str(token)}])


# ── 검사 기록 ──────────────────────────────────────────────────────────

def record(entry):
    """검사 기록을 「대기」로 만든다(이미 있으면 그대로). 그 행을 돌려준다."""
    if (not TOKEN.match(str(entry.get("token", ""))) or entry.get("ext") not in EXTENSIONS
            or not SHA.match(str(entry.get("sha256", "")))):
        raise Refused(T("t04e616e9e1047c205a5e"))
    table = connection.ops.quote_name(Scan._meta.db_table)
    with connection.cursor() as cursor:
        cursor.execute(f"INSERT IGNORE INTO {table} (token, ext, sha, state, result, checked) VALUES (%s, %s, %s, 'queued', '', 0)",
                       [entry["token"], entry["ext"], entry["sha256"]])
    return Scan.objects.get(pk=entry["token"])


def scan_path(row):
    if not TOKEN.match(row.token) or row.ext not in EXTENSIONS:
        return ""
    path = private_dir("uploads", f"{row.token}.{row.ext}")
    if os.path.islink(path) or not os.path.isfile(path) or os.path.getsize(path) > SCAN_LIMIT:
        return ""
    return path


def file_sha(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require_clean(entry):
    """검사 통과(clean)인 첨부만 내려받을 수 있다. 담당자도 같다. 통과하면 파일 경로."""
    row = record(entry)
    if row.ext != entry["ext"] or not secrets.compare_digest(row.sha, entry["sha256"]):
        raise Refused(T("t5d788e4c72a62dcdf842"))
    path = scan_path(row)
    if not path or not secrets.compare_digest(row.sha, file_sha(path)):
        raise Refused(T("td312070d589646a0841f"))
    if row.state != "clean":
        raise Refused(T("tad57e791fc43a56ca80f"))
    return path


def scan_label(entry):
    state = Scan.objects.filter(pk=entry.get("token", "")).values_list("state", flat=True).first()
    keys = {"queued": "t24013022e6f47f3781fa", "clean": "t559c087cac9411f2016a", "blocked": "t8879d3c868a68e686f02",
            "error": "tc477148d6e14725ee9f2"}
    return T(keys.get(state, "te3bf8c16db476f7ed07f"))


def delete_app_files(app_id, entries):
    """지운 신청의 올린 파일·검사 기록·만든 문서를 지운다. 다른 신청이 같은 파일을 가리키면 남긴다. 실패해도 삭제는 되돌리지 않는다."""
    from .documents import prune

    for entry in entries or []:
        try:
            token = str(entry.get("token", ""))
            if not TOKEN.match(token) or entry.get("ext") not in EXTENSIONS:
                continue
            if apps_with_token(token).exists():
                continue
            remove(entry)
            Scan.objects.filter(pk=token).delete()
        except Exception:  # noqa: BLE001 - 정리 실패는 기록만(지금 사이트와 같음)
            continue
    prune(app_id, "")
