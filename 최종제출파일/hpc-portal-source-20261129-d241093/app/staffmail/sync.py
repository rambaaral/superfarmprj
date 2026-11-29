"""메일함 동기화(결정 P022): 5분 예약 작업이 IMAP으로 새 메일만 가져와 DB에 둔다. 웹 요청은 관리 화면의 「지금 새로고침」(P027)만
메일 서버에 연결한다(30초 쿨다운·같은 잠금 파일·작은 묶음, run(manual=True)).

- 폴더를 **읽기 전용**으로 연다(EXAMINE). 본문도 BODY.PEEK로 읽어 서버의 읽음 표시를 건드리지 않는다. 서버에서 지우거나 옮기지 않는다.
- 번호(UID)로 이어서 가져온다: 마지막으로 가져온 번호 다음부터. 처음에는 최근 FIRST_DAYS일 것만.
  서버가 번호를 새로 매기면(UIDVALIDITY가 바뀌면) 처음부터 다시 보되, 이미 있는 메일(같은 Message-ID, 없으면 지운 메일 흔적과 같은
  머리글 열쇠)은 다시 넣지 않는다.
- 한 번에 BATCH통, RUN_SECONDS초, RUN_BYTES바이트까지만. 남은 것은 다음 실행에서 이어 간다.
- 한 통이 깨져 있어도 그 통만 parse_failed로 적고 넘어간다. 너무 큰 메일(MAX_BYTES 초과)은 머리글만 저장한다.
- 실패하면 코드만 적는다(계정·본문·서버가 준 글자는 적지 않는다). 잇달아 실패하면 간격을 늘려 다시 해 본다.
- 끝까지 성공하면 last_ok를 적는다. 그 시각이 STALE_SECONDS보다 오래되면 관리 화면에 경고가 뜬다(warnings).
첨부 검사(scan_due)와 보관 기간 지난 메일 정리(purge_old)도 같은 5분 작업에서 한다.
"""
import hashlib
import imaplib
import logging
import math
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone

from django.db import IntegrityError, transaction
from django.utils import timezone as dj_timezone

from applications import scanner, uploads

from . import conf, parse
from .models import MailAttachment, MailMessage, MailSyncState

log = logging.getLogger(__name__)
FOLDER = "INBOX"
FIRST_DAYS, BATCH, RUN_SECONDS, RUN_BYTES = 30, 50, 90, 60 * 1024 * 1024
MAX_BYTES, ATTACH_MAX, ATTACH_COUNT = 15 * 1024 * 1024, 10 * 1024 * 1024, 20
ALLOWED_EXT = {"pdf", "hwp", "hwpx", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "csv", "png", "jpg", "jpeg", "gif", "zip"}
STALE_SECONDS, RETENTION_DAYS = 30 * 60, 365
SCAN_BATCH, SCAN_RETRY, SCAN_TRIES = 2, 3600, 5
STORE = "staffmail"
LOCK = "staffmail-sync.lock"   # 5분 작업과 「지금 새로고침」이 같이 잡는다(P027)
MANUAL_SECONDS, MANUAL_BATCH, MANUAL_COOLDOWN = 15, 20, 30
MANUAL_KEY = "manual-refresh"   # MailSyncState의 별도 행: 「지금 새로고침」을 누른 때만 적는다(폴더 아님. 동기화 상태는 FOLDER 행)
FAILED_LABEL = "보내지 못한 메일이 {}통 있습니다. 받는 사람 주소와 메일 서버 상태를 확인한 뒤 다시 보내 주세요."
STUCK_LABEL = "「보내는 중」에서 {}분 넘게 멈춘 메일이 {}통 있습니다. 받는 사람에게 갔는지 확인해 주세요."
STUCK_MINUTES = 10
NEW_NEVER = "담당자 메일함이 한 번도 동기화되지 않았습니다. 「HPC 운영 점검」의 5분 작업 결과와 메일함 설정을 확인하세요."
NEW_STALE = "담당자 메일함이 {} 이후 동기화되지 않았습니다({}). 메일 서버 연결과 계정을 확인하세요."
ERROR_LABELS = {"login_failed": "로그인 실패", "connect_failed": "연결 실패", "imap_error": "메일 서버 오류", "folder_failed": "폴더를 열지 못함"}
_UID = re.compile(rb"\bUID (\d+)")
_SIZE = re.compile(rb"\bRFC822\.SIZE (\d+)")
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class SyncError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _state():
    return MailSyncState.objects.get_or_create(folder=FOLDER)[0]


def _backoff_minutes(failures):
    return min(60, 5 * (2 ** max(0, failures - 3)))


def _backoff_left(state, now):
    """잇달아 실패해 쉬는 중이면 남은 시간(timedelta), 아니면 None. 쉬는 동안은 5분 작업도 「지금 새로고침」도 연결하지 않는다."""
    if state.failures < 3 or not state.last_try:
        return None
    left = state.last_try + timedelta(minutes=_backoff_minutes(state.failures)) - now
    return left if left > timedelta(0) else None


def backoff_minutes_left(now=None):
    """화면 안내용: 물러서기가 끝날 때까지 남은 분(올림). 쉬는 중이 아니면 0."""
    state = MailSyncState.objects.filter(folder=FOLDER).first()
    left = _backoff_left(state, now or dj_timezone.now()) if state else None
    return math.ceil(left.total_seconds() / 60) if left else 0


def _imap_date(moment):
    return f"{moment.day:02d}-{_MONTHS[moment.month - 1]}-{moment.year}"


def _internal_date(meta):
    parsed = imaplib.Internaldate2tuple(meta)
    if parsed is None:
        return dj_timezone.now()
    return datetime.fromtimestamp(time.mktime(parsed), tz=timezone.utc)


def _ok(typ):
    return typ == "OK"


def _fetch(connection, uid, what):
    """(머리 줄 바이트, 내용 바이트). 응답 모양이 다르면 SyncError."""
    typ, data = connection.uid("FETCH", str(uid), what)
    if not _ok(typ):
        raise SyncError("imap_error")
    for item in data or []:
        if isinstance(item, tuple) and len(item) == 2 and isinstance(item[1], (bytes, bytearray)):
            return bytes(item[0]), bytes(item[1])
    return (bytes(data[0]) if data and isinstance(data[0], (bytes, bytearray)) else b""), None


def _store_file(data):
    """비공개 폴더에 임의 이름으로 쓴다. (저장 이름, sha256)"""
    folder = uploads.private_dir(STORE)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    name = secrets.token_hex(20) + ".bin"
    path = os.path.join(folder, name)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with open(fd, "wb") as handle:
            handle.write(data)
    except OSError:
        _remove(path)   # 쓰다 만 파일(디스크 가득 참 등)을 남기지 않는다
        raise
    return name, hashlib.sha256(data).hexdigest()


def file_path(attachment):
    """첨부 파일의 실제 경로. 저장 이름이 우리가 만든 모양이 아니면 빈 글자열."""
    if not re.fullmatch(r"[0-9a-f]{40}\.bin", attachment.stored or ""):
        return ""
    return os.path.join(uploads.private_dir(STORE), attachment.stored)


def _save(uidvalidity, uid, received, size, raw, note=""):
    """한 통을 저장한다. 이미 있는 메일이면 None."""
    try:
        parsed = parse.parse(raw) if raw is not None else None
    except Exception:  # noqa: BLE001 - 깨진 메일 하나가 동기화를 멈추지 않게. 내용은 기록에 남기지 않는다
        parsed, note = None, "parse_failed"
    if parsed is None:
        parsed = {"message_id": "", "in_reply_to": "", "references": "", "from_name": "", "from_addr": "", "to_text": "", "cc_text": "",
                  "subject": "", "body": "", "note": note or "parse_failed", "attachments": [], "report": False}
    if parsed["message_id"] and MailMessage.objects.filter(direction=MailMessage.IN, message_id=parsed["message_id"]).exists():
        return None   # 번호를 새로 매긴 서버에서 다시 온 같은 메일
    from . import actions   # 늦게 불러온다(actions가 이 모듈을 쓴다)

    key = actions.tomb_key(parsed["message_id"], parsed["from_addr"], parsed["subject"], received, min(size, 2 ** 31 - 1))
    if actions.is_tombstoned(key):
        return None   # 사이트에서 완전히 지운 메일(P027) — 서버가 번호를 새로 매겨 다시 훑어도 되살리지 않는다
    if not parsed["message_id"]:
        # Message-ID 없는 메일: 번호를 새로 매긴 서버에서 다시 온 같은 메일인지 흔적과 같은 머리글 열쇠로 본다.
        # 받은 때가 같은 행만 견주고(날짜 색인), 같은 번호 회차(uidvalidity)의 행은 서로 다른 메일이므로 뺀다.
        same = (MailMessage.objects.filter(direction=MailMessage.IN, message_id="", date=received).exclude(uidvalidity=uidvalidity)
                .only("from_addr", "subject", "date", "size"))
        if any(actions.tomb_key("", row.from_addr, row.subject, row.date, row.size) == key for row in same):
            return None
    files = parsed.pop("attachments")
    report = parsed.pop("report") and conf.cfg().get("auto_report", True)
    place = {"box": MailMessage.ARCHIVE, "note": "auto_report"} if report else {"note": note or parsed["note"]}
    parent = None
    if parsed["in_reply_to"]:
        parent = MailMessage.objects.filter(message_id=parsed["in_reply_to"]).order_by("-pk").first()
    stored = []
    try:
        with transaction.atomic():
            message = MailMessage.objects.create(
                direction=MailMessage.IN, uidvalidity=uidvalidity, uid=uid, date=received, size=min(size, 2 ** 31 - 1), parent=parent,
                created=dj_timezone.now(), **{**parsed, **place})
            for index, item in enumerate(files):
                name, data = item["name"], item["data"]
                ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
                reason = "too_many" if index >= ATTACH_COUNT else "too_large" if len(data) > ATTACH_MAX else "" if ext in ALLOWED_EXT else "extension"
                if reason:
                    MailAttachment.objects.create(message=message, name=name, size=len(data), state=MailAttachment.SKIPPED, result=reason)
                    continue
                file_name, digest = _store_file(data)
                stored.append(file_name)
                MailAttachment.objects.create(message=message, name=name, size=len(data), sha=digest, stored=file_name)
    except IntegrityError:
        for file_name in stored:   # 같은 번호가 이미 있다(겹쳐 돈 경우). 방금 쓴 파일은 치운다
            _remove(os.path.join(uploads.private_dir(STORE), file_name))
        return None
    return message


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _pull(connection, state, deadline, batch=BATCH):
    typ, _data = connection.select(FOLDER, readonly=True)
    if not _ok(typ):
        raise SyncError("folder_failed")
    # imaplib의 response()는 ("UIDVALIDITY", [값])을 돌려준다 — 첫 값은 "OK"가 아니라 물어본 이름이다(2026-11-26 운영 첫 동기화에서 확인)
    _name, data = connection.response("UIDVALIDITY")
    try:
        uidvalidity = int(data[0]) if data and data[0] else 0
    except (TypeError, ValueError):
        uidvalidity = 0
    if not uidvalidity:
        raise SyncError("folder_failed")
    if state.uidvalidity != uidvalidity:   # 처음이거나 서버가 번호를 새로 매겼다
        state.uidvalidity, state.last_uid = uidvalidity, 0
    if state.last_uid:
        typ, data = connection.uid("SEARCH", None, f"UID {state.last_uid + 1}:*")
    else:
        since = dj_timezone.now() - timedelta(days=FIRST_DAYS)
        typ, data = connection.uid("SEARCH", None, f"SINCE {_imap_date(since)}")
    if not _ok(typ):
        raise SyncError("imap_error")
    # 「n:*」는 n보다 큰 것이 없어도 가장 큰 번호 하나를 돌려준다 — 이미 가져온 번호는 걸러 낸다
    uids = sorted(int(x) for x in (data[0] or b"").split() if x.isdigit() and int(x) > state.last_uid)
    stats = {"fetched": 0, "skipped": 0, "left": 0, "bytes": 0}
    for position, uid in enumerate(uids):
        if stats["fetched"] + stats["skipped"] >= batch or time.monotonic() > deadline or stats["bytes"] > RUN_BYTES:
            stats["left"] = len(uids) - position
            break
        meta, _none = _fetch(connection, uid, "(UID RFC822.SIZE INTERNALDATE)")
        found = _UID.search(meta or b"")
        if not found or int(found.group(1)) != uid:
            raise SyncError("imap_error")
        size = int(_SIZE.search(meta).group(1)) if _SIZE.search(meta) else 0
        received = _internal_date(meta)
        if size > MAX_BYTES:
            _meta, raw = _fetch(connection, uid, "(BODY.PEEK[HEADER])")
            saved = _save(uidvalidity, uid, received, size, raw, note="too_large")
        else:
            _meta, raw = _fetch(connection, uid, "(BODY.PEEK[])")
            stats["bytes"] += len(raw or b"")
            saved = _save(uidvalidity, uid, received, size, raw)
        stats["fetched" if saved else "skipped"] += 1
        state.last_uid = uid
        state.save(update_fields=["uidvalidity", "last_uid"])
    return stats


def run(now=None, manual=False):
    """동기화 한 번. 돌려주는 값은 예약 작업 기록에 한 줄로 남는다(숫자와 코드뿐).

    5분 작업과 화면의 「지금 새로고침」(manual)이 같은 잠금 파일을 잡는다 — 겹쳐 돌지 않고, 이미 돌고 있으면 busy로 끝난다.
    화면에서 부를 때는 웹 요청 안이라 MANUAL_BATCH통, MANUAL_SECONDS초까지만 가져오고 나머지는 5분 작업에 넘긴다.
    """
    if not conf.live():
        return {"mailbox": "off"}
    with scanner.file_lock(LOCK) as lock:
        if lock is None:
            return {"mailbox": "busy"}
        return _run(now, manual)


def _run(now, manual):
    now = now or dj_timezone.now()
    state = _state()
    if _backoff_left(state, now):
        return {"mailbox": "waiting", "error": state.error_code}
    state.last_try = now
    state.save(update_fields=["last_try"])
    connection, stats = None, {}
    try:
        try:
            connection = conf.open_imap()
        except imaplib.IMAP4.error:
            raise SyncError("login_failed")
        except OSError:
            raise SyncError("connect_failed")
        try:
            seconds, batch = (MANUAL_SECONDS, MANUAL_BATCH) if manual else (RUN_SECONDS, BATCH)
            stats = _pull(connection, state, time.monotonic() + seconds, batch)
        except (imaplib.IMAP4.error, OSError):
            raise SyncError("imap_error")
    except SyncError as error:
        state.failures, state.error_code = state.failures + 1, error.code
        state.save(update_fields=["uidvalidity", "last_uid", "failures", "error_code"])
        log.warning("메일함 동기화 실패: %s", error.code)   # 코드만 적는다
        return {"mailbox": "failed", "error": error.code}
    finally:
        if connection is not None:
            try:
                connection.logout()
            except (imaplib.IMAP4.error, OSError):
                pass
    state.failures, state.error_code, state.last_ok = 0, "", dj_timezone.now()
    state.save(update_fields=["uidvalidity", "last_uid", "failures", "error_code", "last_ok"])
    return {"mailbox": "ok", **stats}


# ── 첨부 검사 ────────────────────────────────────────────────────────────

def scan_due(now=None):
    """검사 대기인 첨부(와 오류 뒤 한 시간이 지난 것)를 SCAN_BATCH건 검사한다. 검사하지 못하면 내려받기는 계속 막힌다."""
    now = int(now if now is not None else time.time())
    rows = list(MailAttachment.objects.filter(state=MailAttachment.QUEUED).order_by("pk")[:SCAN_BATCH])
    if len(rows) < SCAN_BATCH:
        rows += list(MailAttachment.objects.filter(state=MailAttachment.ERROR, checked__lt=now - SCAN_RETRY, tries__lt=SCAN_TRIES)
                     .order_by("checked", "pk")[:SCAN_BATCH - len(rows)])
    done = 0
    for row in rows:
        path = file_path(row)
        binary = scanner.scanner()
        if not path or not os.path.isfile(path):
            out = {"state": "error", "result": "file_unavailable"}
        elif not secrets.compare_digest(row.sha, uploads.file_sha(path)):
            out = {"state": "blocked", "result": "hash_mismatch"}
        elif not binary:
            out = {"state": "error", "result": "scanner_unavailable"}
        else:
            out = scanner.run_scan(scanner.scan_args(binary, path))
        tries = row.tries + 1 if out["state"] == "error" and out["result"] != "scanner_unavailable" else row.tries
        MailAttachment.objects.filter(pk=row.pk).update(state=out["state"], result=out["result"], checked=now, tries=tries)
        done += 1
    return done


# ── 보관 기간 ────────────────────────────────────────────────────────────

def purge_old(now=None, limit=200):
    """받은 지(보낸 지) RETENTION_DAYS일이 지난 메일의 본문과 첨부를 지운다. 머리글(누가·언제·제목)은 남는다."""
    now = now or dj_timezone.now()
    rows = list(MailMessage.objects.filter(purged=False, date__lt=now - timedelta(days=RETENTION_DAYS)).order_by("pk")[:limit])
    for message in rows:
        for attachment in message.attachments.all():
            path = file_path(attachment)
            if path:
                _remove(path)
        message.attachments.all().delete()
        MailMessage.objects.filter(pk=message.pk).update(body="", references="", purged=True)
    return len(rows)


def tick():
    """5분 작업의 단계: 동기화 → 첨부 검사 → 보관 기간 정리. 메일함 설정이 없으면 아무것도 하지 않는다."""
    if not conf.live():
        return "꺼짐"
    result = run()
    result["scanned"] = scan_due()
    result["purged"] = purge_old()
    from . import actions

    actions.prune_tombs()
    return result


# ── 경고 ────────────────────────────────────────────────────────────────

def warnings(now=None):
    """관리 화면에 낼 경고(없으면 빈 목록). 메일함이 꺼져 있으면 경고하지 않는다."""
    if not conf.live():
        return []
    now = now or dj_timezone.now()
    state = MailSyncState.objects.filter(folder=FOLDER).first()
    if state is None or state.last_ok is None:
        return [NEW_NEVER + (f" (마지막 오류: {ERROR_LABELS.get(state.error_code, state.error_code)})" if state and state.error_code else "")]
    if (now - state.last_ok).total_seconds() > STALE_SECONDS:
        when = dj_timezone.localtime(state.last_ok).strftime("%Y-%m-%d %H:%M")
        return [NEW_STALE.format(when, ERROR_LABELS.get(state.error_code, state.error_code) or "원인 미상")]
    return []


def manual_allowed(now=None):
    """「지금 새로고침」 쿨다운(MANUAL_COOLDOWN초): 마지막으로 누른 때와 마지막 실제 연결 시도(5분 작업 포함)에서 그만큼 지났을 때만
    한 번 통과한다(조건부 갱신이라 동시에 눌러도 하나만).

    누른 때는 같은 표의 별도 행(MANUAL_KEY)의 last_try에 적는다. INBOX 행의 last_try는 실제로 연결을 시도할 때만(_run) 바뀐다 —
    누르기만 해도 그 값을 밀면 잇달아 실패한 뒤의 물러서기가 누를 때마다 늘어난다.
    """
    now = now or dj_timezone.now()
    edge = now - timedelta(seconds=MANUAL_COOLDOWN)
    state = _state()
    if state.last_try and state.last_try > edge:
        return False
    MailSyncState.objects.get_or_create(folder=MANUAL_KEY)
    from django.db.models import Q

    return MailSyncState.objects.filter(folder=MANUAL_KEY).filter(Q(last_try__isnull=True) | Q(last_try__lte=edge)).update(last_try=now) == 1


def send_warnings(now=None):
    """보낸 메일 문제(P027): [{"text", "url", "label"}]. 휴지통에 넣은 것은 세지 않는다. 메일함 설정이 없으면 빈 목록."""
    if not conf.configured():
        return []
    now = now or dj_timezone.now()
    rows = MailMessage.objects.filter(direction=MailMessage.OUT).exclude(box=MailMessage.TRASH)
    out = []
    failed = rows.filter(state=MailMessage.FAILED).count()
    if failed:
        out.append({"text": FAILED_LABEL.format(failed), "url": "/manage/hpc/mail/sent/?only=failed", "label": "보내지 못한 메일 보기"})
    stuck = rows.filter(state=MailMessage.SENDING, date__lt=now - timedelta(minutes=STUCK_MINUTES)).count()
    if stuck:
        out.append({"text": STUCK_LABEL.format(STUCK_MINUTES, stuck), "url": "/manage/hpc/mail/sent/", "label": "보낸 메일 보기"})
    return out
