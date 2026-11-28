"""첨부 검사 실행(M5). 지금 사이트 operations.php hpco_scanner()·hpco_exec()·hpco_scan_one()·hpco_tick()을 옮긴 것.

- 문서를 밖으로 보내지 않는다. 이 서버의 clamscan만 쓴다. 검사하지 못하면 내려받기를 막는다(uploads.require_clean).
- 예약 작업(hpc_tick)에서만 돈다. 웹 요청에서는 돌리지 않는다(서명 DB를 읽는 데만 몇 초가 걸린다).
- 한 번에 2건: 「대기」, 그리고 「오류」 뒤 1시간이 지난 것(오래 기다린 순).
- 고친 것(조사 문서 C 11-5): 오류가 잇달아 5회 나면 result를 permanent_error로 두고 더 검사하지 않는다.
  「검사 실패(담당자 확인 필요)」로 운영 화면에 보이고, 담당자가 「다시 검사」를 눌러야 다시 대기에 들어간다.
- 실행 인자·제한 시간(45초)·결과 분류는 지금 사이트와 같다. --cvdcertsdir는 검사기가 지원할 때만 붙인다
  (가능성 시험 hpc-site/output/django-probe-20261123에서 확인: Debian의 1.4.6에는 이 인자가 없다).
"""
import functools
import glob
import os
import secrets
import subprocess
import time
from contextlib import contextmanager

from django.conf import settings
from django.db.models import Q

from accounts.errors import Refused

from . import uploads
from .models import Scan, Setting

try:
    import fcntl
except ImportError:  # pragma: no cover - 윈도에서 모듈을 읽을 때만
    fcntl = None

SCAN_SECONDS = 45
SCANNER_PATHS = ["/usr/local/cpanel/3rdparty/bin/clamscan", "/usr/bin/clamscan", "/usr/local/bin/clamscan"]
BATCH = 2
RETRY_AFTER = 3600
MAX_ERRORS = 5
PERMANENT = "permanent_error"
PROBE_TEXT = "HPC harmless scanner availability check\n"
CERTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "clamav-certs")
DB_DIRS = ["/var/lib/clamav", "/usr/local/cpanel/3rdparty/share/clamav"]

# 새로 쓴 문구(docs/m5/기록.md)
NEW_STOPPED_LABEL = "검사 실패(담당자 확인 필요)"
NEW_RESCAN_BUTTON = "다시 검사"
NEW_RESCAN_DONE = "다시 검사하도록 대기에 넣었습니다. 다음 5분 작업에서 검사합니다."
NEW_RESCAN_REFUSED = "다시 검사할 수 없는 상태입니다."


def scanner():
    """검사기 경로. 설정 HPC_SCAN_BIN이 있으면 그것만 본다(지금 사이트의 상수 HPC_SCAN_BIN)."""
    override = getattr(settings, "HPC_SCAN_BIN", "")
    for path in [override] if override else SCANNER_PATHS:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return ""


@functools.lru_cache(maxsize=8)
def scanner_supports(binary, option):
    try:
        text = subprocess.run([binary, "--help"], capture_output=True, timeout=20).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        return False
    return option in text


def scan_args(binary, path, database=None):
    args = [binary]
    if scanner_supports(binary, "--cvdcertsdir"):
        args.append("--cvdcertsdir=" + CERTS_DIR)
    database = database or getattr(settings, "HPC_SCAN_DB", "")
    if database:  # 시험에서만 쓴다(작은 시험용 서명 DB). 운영은 검사기의 기본 DB 폴더를 쓴다.
        args.append("--database=" + database)
    # 암호 걸린 파일, 한도 초과, 검사할 수 없는 묶음도 경고로 본다.
    args += ["--no-summary", "--infected", "--alert-encrypted=yes", "--alert-exceeds-max=yes", "--max-filesize=12M",
             "--max-scansize=40M", "--max-files=500", "--max-recursion=16", "--", path]
    return args


def run_scan(args, seconds=SCAN_SECONDS):
    """결과 분류(hpco_exec): 종료 코드 0 = 통과, 1 = 차단, 그 밖 = 오류. 제한 시간을 넘기면 죽이고 timeout."""
    try:
        done = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=seconds)
    except subprocess.TimeoutExpired:
        return {"state": "error", "result": "timeout"}
    except OSError:
        return {"state": "error", "result": "start_failed"}
    if done.returncode == 0:
        return {"state": "clean", "result": "scan_passed"}
    if done.returncode == 1:
        return {"state": "blocked", "result": "scanner_alert"}
    return {"state": "error", "result": "scanner_error"}


def database_info():
    """서명 DB가 어떤 것인지(운영 화면·기록용). 공식 DB 파일 이름과 가장 최근 받은 때, 빌드 때 남긴 결과 한 줄."""
    for folder in DB_DIRS:
        files = sorted(glob.glob(os.path.join(folder, "*.c[lv]d")))
        if files:
            newest = max(os.path.getmtime(p) for p in files)
            note = ""
            try:
                with open(os.path.join(folder, "hpc-build.txt"), encoding="utf-8") as fh:
                    note = " ".join(fh.read().split())
            except OSError:
                pass
            return {"dir": folder, "files": [os.path.basename(p) for p in files],
                    "newest": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(newest)), "build": note}
    return {"dir": "", "files": [], "newest": "", "build": ""}


def database_text():
    info = database_info()
    if not info["files"]:
        return "없음 — 검사기가 서명 DB를 찾지 못하면 모든 검사가 오류가 됩니다"
    return f'{", ".join(info["files"])} ({info["dir"]}, 최근 받은 때 {info["newest"]}' + (f', 빌드 기록: {info["build"]}' if info["build"] else "") + ")"


def scan_one(row, now=None, healthy=None):
    """검사 기록 한 행을 검사하고 결과를 적는다(hpco_scan_one)."""
    now = int(now if now is not None else time.time())
    try:
        path = uploads.scan_path(row)
    except Refused:
        path = ""
    binary = scanner()
    if not path:
        out = {"state": "error", "result": "file_unavailable"}
    elif not secrets.compare_digest(row.sha, uploads.file_sha(path)):
        out = {"state": "blocked", "result": "hash_mismatch"}
    elif not binary:
        out = {"state": "error", "result": "scanner_unavailable"}
    else:
        out = run_scan(scan_args(binary, path))
        if out["state"] == "clean" and (not os.path.isfile(path) or not secrets.compare_digest(row.sha, uploads.file_sha(path))):
            out = {"state": "blocked", "result": "hash_mismatch"}
    # 오류 횟수: 검사기가 없거나 못 띄운 것은 파일 탓이 아니므로 세지 않는다. 검사기 오류·시간 초과는 해가 없는 글 파일도
    # 통과하지 못하면(서명 DB가 없거나 깨짐) 환경 문제로 보고 세지 않는다. 그래야 서버 문제로 모든 첨부가 멈추지 않는다.
    tries = 0
    if out["state"] == "error":
        counted = out["result"] == "file_unavailable"
        if out["result"] in ("scanner_error", "timeout"):
            counted = (healthy() if healthy else harmless_scan()["state"] == "clean")
        tries = row.tries + 1 if counted else row.tries
    if out["state"] == "error" and tries >= MAX_ERRORS:
        out = {"state": "error", "result": PERMANENT}
    Scan.objects.filter(pk=row.pk).update(state=out["state"], result=out["result"], checked=now, tries=tries)
    return out


def due_rows(now):
    """검사 대상: 대기, 그리고 오류 뒤 1시간이 지난 것(멈춘 것은 빼고). 마지막 검사 시각이 오래된 순으로 2건."""
    return list(Scan.objects.filter(Q(state="queued") | (Q(state="error") & Q(checked__lt=now - RETRY_AFTER) & ~Q(result=PERMANENT)))
                .order_by("checked", "token")[:BATCH])


def stopped_rows():
    return Scan.objects.filter(state="error", result=PERMANENT).order_by("checked", "token")


def rescan(token):
    """담당자 「다시 검사」: 멈춘 검사(5회 오류)나 오류 상태를 다시 대기로 돌린다. 차단·통과는 다시 검사하지 않는다."""
    if Scan.objects.filter(pk=token, state="error").update(state="queued", result="", tries=0, checked=0) != 1:
        raise Refused(NEW_RESCAN_REFUSED)


@contextmanager
def file_lock(name):
    """비공개 폴더의 잠금 파일(flock, 기다리지 않음). 못 잡으면 None을 준다."""
    path = uploads.private_dir(name)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        os.chmod(path, 0o600)
        if fcntl:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                yield None
                return
        try:
            yield fd
        finally:
            if fcntl:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


# ── 검사기 시험(운영 화면의 「가상 텍스트로 검사기 실행 확인」) ──────────────

def request_probe():
    Setting.objects.update_or_create(key="scan_probe_requested", defaults={"value": {"at": int(time.time())}})


def probe_result():
    row = Setting.objects.filter(pk="scan_probe").first()
    return row.value if row and isinstance(row.value, dict) else {}


def harmless_scan():
    """해가 없는 임시 글 파일을 같은 명령으로 검사한 결과. 검사기·서명 DB가 멀쩡한지 보는 데 쓴다."""
    binary = scanner()
    if not binary:
        return {"state": "error", "result": "scanner_unavailable"}
    path = None
    try:
        folder = uploads.private_dir("preview")
        os.makedirs(folder, mode=0o700, exist_ok=True)
        path = os.path.join(folder, "preview-probe-" + secrets.token_hex(8))
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(PROBE_TEXT)
        return run_scan(scan_args(binary, path))
    finally:
        if path and os.path.isfile(path):
            os.unlink(path)


def run_probe():
    """검사기 시험 요청을 처리해 결과를 남긴다."""
    result = harmless_scan()
    value = {"at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()), **result}
    Setting.objects.update_or_create(key="scan_probe", defaults={"value": value})
    Setting.objects.filter(pk="scan_probe_requested").delete()
    return value


def tick(now=None):
    """5분 작업의 검사 단계(hpco_tick): 잠금 → 검사기 시험 요청 처리 → 첨부 2건 검사."""
    now = int(now if now is not None else time.time())
    out = {"probe": "", "scanned": 0, "results": []}
    with file_lock("scan-worker.lock") as lock:
        if lock is None:
            return {"skipped": "locked"}
        if Setting.objects.filter(pk="scan_probe_requested").exists():
            out["probe"] = run_probe()["state"]
        health = []

        def healthy():  # 한 번 도는 동안 환경 확인은 한 번만
            if not health:
                health.append(harmless_scan()["state"] == "clean")
            return health[0]

        for row in due_rows(now):
            result = scan_one(row, now, healthy)
            out["scanned"] += 1
            out["results"].append(result["state"] + "/" + result["result"])
    return out


def counts():
    from django.db.models import Count

    return {row["state"]: row["n"] for row in Scan.objects.values("state").annotate(n=Count("pk"))}
