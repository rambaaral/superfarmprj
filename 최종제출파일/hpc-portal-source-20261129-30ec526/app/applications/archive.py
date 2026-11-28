"""신청서 보관(M5): 내보내기 → 센터 보관소 수신 확인 → 사이트 삭제. 지금 사이트 archive.php(hpca_*)를 옮긴 것.

신청 상태(state)는 건드리지 않고 보관 표(models.Archive)의 상태만 바꾼다. 시각은 UTC epoch(초).
단계·상태·세대·지문·잠금 규칙은 PHP와 같다. 시점 규칙은 결정 P007·P008·P009로 바뀌었다(docs/m5/기록-P007-P009.md):

- 내보내기: 신청인이 서명본을 붙여 제출할 때마다(처음 제출·보완 재제출·수정 재제출) 한 판, 결과(선정·미선정·철회)가 정해지면
  결과와 처리 이력이 든 마지막 판을 한 번 더. 결과 뒤에 담당자 확정 값이 바뀌면 새 세대로 다시. 시간 기한(6개월·180일)은 없다.
  앞 판이 아직 수신 확인 전이면 새 판은 그 확인 뒤에 내보낸다(outbox에는 접수번호마다 한 판만 둔다).
- 사이트 삭제: 결과가 난 신청의 내용을 그 신청의 회차가 끝날 때(이미 끝났으면 마지막 판의 수신 확인 직후) 지운다.
  결과가 없는 신청은 지우지 않고 화면에 「회차 종료 · 담당자 확인 필요」로만 보인다. 행과 소유자 연결은 남긴다(P007-4).
- 한 번도 제출하지 않은 작성 중 신청은 내보내지 않고, 그 회차가 끝나면 행까지 지운다(삭제 스위치를 따른다).
  회차 표시가 없는 옛 신청은 자동으로 지우지 않는다.
- 탈퇴는 신청 보관과 상관없다.
- 스위치: 내보내기는 설정 archive_settings.export(기본 켜짐), 삭제는 신청 운영 설정의 site_purge 하나(기본 꺼짐).
- 삭제 뒤: 신청 행의 project_key를 비우고, 그 신청의 접수 확인·처리 상태 안내 기록을 지우며
  묶음 알림 기록의 과제명과 일괄 메일 받는 사람 행의 주소·이름·과제명을 가린다(조사 문서 C 11-11).
- 묶음: audit.json의 plugin_version, web_only_fields, files를 바로잡았다(C 11-14·11-26). retention_until은 내보낸 시각 + 3년(P007).

내보내기는 {비공개 폴더}/outbox/{번호}-g{세대}/ 에 놓기만 한다. 가져가는 쪽(센터 보관소의 받는 프로그램)이
{비공개 폴더}/outbox-ack/ 에 .ack(받음)·.nack(못 받음)을 쓴다. 이 코드는 사이트 밖으로 아무것도 보내지 않는다.
"""
import glob
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Q

from accounts.errors import Refused

from . import config, documents, rules, uploads
from .models import Application, Archive, Digest, Mail, Scan

log = logging.getLogger(__name__)

KST = ZoneInfo("Asia/Seoul")
TERMINAL = ("selected", "rejected", "withdrawn")
RETENTION_MONTHS = 36  # audit.json의 retention_until(보관소 쪽 보관 기한): 내보낸 시각 + 3년(P007. PHP는 결과 + 1년이었다)
# 보관 작업이 잡고 있어 신청을 바꿀 수 없는 상태. 그 밖의 상태(대기·전송 대기·확인 완료 등)에서는 심사가 그대로 이어진다.
CLOSED = ("exporting", "purging", "purge_failed", "purged")
DRAFT_BATCH = 20
LOOK_AHEAD = 200  # 한 번에 훑어볼 대기 행 수(그 가운데 지금 할 일이 있는 10건을 고른다)
ACK_BATCH = 50  # 한 번에 받아 볼 수신 확인·거절 파일 수
LOCK_SECONDS = 600
RUN_SECONDS = 180
MAX_ATTEMPTS = 5
NOTICE_WAIT = 3 * 86400
BUNDLE_VERSION = "hpc-portal-m5"  # audit.json의 plugin_version 자리(PHP는 '0.6.0-archive1' 고정값이었다)
RECEIPT_RE = re.compile(r"\AHPC-[A-Z0-9-]+\Z")
ATTACH_TYPES = ("signed", "official", "extra")

LABELS = {"waiting": "보관 대기", "exporting": "보관 처리 중", "exported": "센터 보관소 전송 대기", "verified": "보관 확인 완료",
          "purging": "사이트 삭제 중", "purged": "보관 완료", "export_failed": "보관 처리 실패", "purge_failed": "삭제 처리 실패",
          "needs_admin": "담당자 확인 필요", "cancelled": "보관 취소"}
# hpca_status()의 다음 상태 표(시험의 기준).
NEXT = {"waiting": ["exporting", "cancelled"], "exporting": ["exported", "export_failed", "needs_admin"],
        "exported": ["verified", "waiting", "needs_admin"], "verified": ["purging", "waiting", "needs_admin"],
        "purging": ["purged", "purge_failed"], "export_failed": ["exporting", "needs_admin"],
        "purge_failed": ["purging", "needs_admin"], "cancelled": ["waiting"], "purged": []}
MSG_RETRY = "재시도할 수 없는 상태입니다."
MSG_HWPX = "문서 생성 5회 실패 후에만 HWPX 단독 보관을 승인할 수 있습니다."
MSG_PURGED = "보관을 마치고 사이트에서 지운 신청은 고칠 수 없습니다."
MSG_BUSY = "보관 처리 중인 신청입니다. 잠시 뒤 다시 시도하거나 「도구 > 신청서 보관」을 확인해 주세요."
MSG_REOPEN = "보관 상태를 바꾸지 못했습니다. 다시 시도해 주세요."
# 새로 쓴 문구(docs/m5/기록-P007-P009.md)
NEW_ROUND_OVER = "회차 종료 · 담당자 확인 필요"
NEW_NO_ROUND = "회차 표시 없음 · 자동 삭제 안 함"


class ArchiveError(RuntimeError):
    """보관 작업 안의 오류(PHP의 RuntimeException('archive_…')). 코드만 기록에 남긴다."""


def label(state):
    return LABELS.get(state, "보관 진행 중")


def now_ts():
    return int(time.time())


# ── 스위치 ─────────────────────────────────────────────────────────────

def export_on():
    return config.archive_settings()["export"]


def purge_on():
    return config.app_settings()["site_purge"]


# ── 기한 ───────────────────────────────────────────────────────────────

def add_months(ts, months):
    """서울 달력으로 달을 더한다(같은 날·같은 시각. 그 달에 없는 날이면 그 달 마지막 날)."""
    local = datetime.fromtimestamp(int(ts), KST)
    index = local.year * 12 + (local.month - 1) + months
    year, month = divmod(index, 12)
    month += 1
    day = local.day
    while True:
        try:
            moved = local.replace(year=year, month=month, day=day)
            break
        except ValueError:
            day -= 1
    return int(moved.timestamp())


def basis(app):
    """내보낼 판의 (결과, 기준 시각). 내보낼 것이 없는 신청(한 번도 제출하지 않음·보관 완료)이면 None.

    결과가 난 신청은 그 결과 이력의 마지막 시각(없으면 바뀐 때)이고 PHP와 같다.
    결과가 없는 판(제출 직후)은 결과가 빈 값이고 기준 시각은 마지막 제출 시각이다(묶음의 연도 폴더를 정하는 데만 쓴다).
    """
    if rules.is_purged(app) or not app.receipt:
        return None
    decided = app.state in TERMINAL
    kind = app.state if decided else "submitted"
    at = None
    for e in app.history or []:
        if isinstance(e, dict) and e.get("type") == kind:
            at = rules.event_time(e) or at
    return (app.state if decided else ""), int((at or app.updated).timestamp())


def row_for(app_id):
    return Archive.objects.filter(pk=app_id).first()


def is_open(row):
    """보관 작업이 잡고 있지 않아 신청을 바꿀 수 있는 상태(hpca_open).

    제출마다 내보내므로(P008) 전송 대기·확인 완료에서도 심사는 이어진다. 묶음을 만드는 중과 사이트 삭제가 시작된 뒤에만 막는다.
    """
    if not row:
        return True
    if row.state == "needs_admin":
        return row.resume_state not in CLOSED
    return row.state not in CLOSED


def started(app):
    """보관 작업이 이 신청을 잡고 있는가. service.archive_started_checks에 등록한다(잡힌 신청은 바꿀 수 없다)."""
    return not is_open(row_for(app.pk))


# ── 회차 ───────────────────────────────────────────────────────────────

def round_mark(app):
    """신청에 적힌 회차 코드. 표시가 없으면 빈 문자열(회차 설정 전에 만든 옛 신청)."""
    return re.sub(r"[^A-Za-z0-9_-]", "", str((app.data or {}).get("_round") or ""))


def round_end(app):
    """그 신청의 회차가 지금 설정된 회차이면 접수 마감 시각(UTC epoch). 아니면 None."""
    r = config.current_round()
    if not r or str(r["id"]) != round_mark(app):
        return None
    end = config._round_dt(r["end"])
    return int(end.timestamp()) if end else None


def round_state(app, now=None):
    """그 신청의 회차: 'open'(아직 안 끝남) · 'ended'(끝남) · 'none'(회차 표시가 없어 알 수 없음).

    지금 설정된 회차와 코드가 같으면 접수 마감이 지났는지로 본다. 코드가 다르면 지난 회차다
    (새 회차로 바뀌었거나 회차 설정이 해제됐다. 회차가 없으면 접수는 닫힘이다 — P009).
    """
    now = int(now if now is not None else now_ts())
    code = round_mark(app)
    if code == "":
        return "none"
    if str(config.raw_round().get("id") or "") == code:
        end = round_end(app)
        if end is None:  # 설정 행이 덜 채워져 마감을 읽을 수 없다: 끝났다고 보지 않는다
            return "none"
        return "ended" if now > end else "open"
    return "ended"


def _round_over(rows, now, prefix=""):
    """회차 표시가 있고 그 회차가 끝난 것만 남긴다(한 건씩의 판정은 round_state가 다시 한다)."""
    rows = rows.filter(**{prefix + "data__has_key": "_round"})
    raw = config.raw_round()
    if raw.get("id"):
        r = config.current_round()
        end = config._round_dt(r["end"]) if r else None
        if not end or int(now) <= int(end.timestamp()):
            rows = rows.exclude(**{prefix + "data___round": str(raw["id"])})
    return rows


# ── 내보내기 요청 ──────────────────────────────────────────────────────

def _want(row, now, code=""):
    """새 판을 내보내 달라고 보관 표에 적는다. 보관 작업이 잡고 있는 상태(CLOSED)에서는 부르지 않는다.

    앞 판이 아직 수신 확인 전이면 그 판을 지우지 않고 export_again만 켜 둔다(확인 뒤 새 세대로 나간다).
    """
    state = row.resume_state if row.state == "needs_admin" else row.state
    if state in ("waiting", "export_failed"):
        return  # 아직 내보내기 전이다. 내보낼 때의 내용이 나간다
    if row.state == "cancelled":
        Archive.objects.filter(pk=row.pk, state="cancelled").update(state="waiting", due_at=now, attempts=0, nacks=0, error_code="")
        return
    if row.state == "verified" and row.lock_until < now:
        changed = Archive.objects.filter(pk=row.pk, state="verified", lock_owner=row.lock_owner).update(
            state="waiting", gen=row.gen + 1, due_at=now, nacks=0, attempts=0, error_code=code, export_again=False)
        if changed == 1:
            return
    Archive.objects.filter(pk=row.pk).update(export_again=True)


def sync(app, now=None, submitted=False):
    """신청이 저장된 뒤 보관 표를 맞춘다(hpca_sync). 호출자는 신청 행을 잠근 트랜잭션 안에 있어야 한다.

    내보낼 판이 생기는 때: 서명본을 붙여 제출했을 때(submitted), 결과가 정해졌을 때, 결과가 난 뒤에 바뀔 때마다
    (담당자 확정 값, 정정 요청·반려·승인). 결과 전의 그 밖의 저장(심사 단계 이동, 보완 요청 등)은 새 판을 만들지 않는다.
    """
    now = int(now if now is not None else now_ts())
    found = basis(app)
    if not found:
        return
    decided = found[0] != ""
    row = row_for(app.pk)
    if not row:
        if submitted or decided:
            Archive.objects.create(app_id=app.pk, state="waiting", receipt=app.receipt, decision=found[0], decided_at=found[1],
                                   due_at=now, file_sha256={}, cleanup_files=[])
        return
    if not is_open(row):
        return
    if submitted or decided:
        _want(row, now)
    # 아직 내보낸 판이 없는 행에만 화면용 값을 맞춘다. 내보낸 판의 값(수신 확인의 연도 폴더)은 그대로 둔다.
    Archive.objects.filter(pk=row.pk, state__in=["waiting", "cancelled"]).update(decision=found[0], decided_at=found[1])


def reopen(app, now=None):
    """결과가 난 뒤 담당자 확정 값·정정 승인으로 내용이 바뀔 때 새 세대로 다시 보관한다(hpca_reopen).

    호출자는 신청 행을 잠근 트랜잭션 안에 있어야 한다. 결과 전의 변경은 새 판을 만들지 않는다(다음 제출·결과 때 나간다).
    """
    now = int(now if now is not None else now_ts())
    row = row_for(app.pk)
    if not row:
        return
    if row.state == "purged" or rules.is_purged(app):
        raise Refused(MSG_PURGED)
    if not is_open(row) or (row.state in ("exported", "verified") and row.lock_until >= now):
        raise Refused(MSG_BUSY)
    if app.state in TERMINAL:
        _want(row, now, "content_changed")


# ── 폴더·파일 ──────────────────────────────────────────────────────────

def folder(name):
    """비공개 폴더 아래의 보관 폴더(hpca_dir). 심볼릭 링크를 거치지 않는다."""
    base = uploads.private_dir()
    if os.path.islink(base.rstrip("/")):
        raise ArchiveError("archive_symlink")
    path = uploads.private_dir(name)
    if os.path.islink(path):
        raise ArchiveError("archive_symlink")
    try:
        os.makedirs(path, mode=0o700, exist_ok=True)
    except OSError:
        raise ArchiveError("archive_storage")
    return path


def bundle_name(row):
    if not RECEIPT_RE.match(row.receipt or ""):
        raise ArchiveError("archive_receipt")
    return f"{row.receipt}-g{int(row.gen)}"


def _write(path, blob):
    if isinstance(blob, str):
        blob = blob.encode("utf-8")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(blob)
        os.chmod(path, 0o600)
    except OSError:
        raise ArchiveError("archive_write")


def _remove(path):
    """비공개 폴더 안의 파일·폴더만 지운다(hpcw_remove)."""
    base = os.path.realpath(uploads.private_dir())
    full = os.path.abspath(path)
    if not full.startswith(base + os.sep) or ".." in os.path.relpath(full, base).split(os.sep):
        raise ArchiveError("unsafe_path")
    if os.path.islink(full) or os.path.isfile(full):
        os.unlink(full)
    elif os.path.isdir(full):
        shutil.rmtree(full)


def _sha_file(path):
    return uploads.file_sha(path)


def _json(value):
    """묶음의 JSON(wp_json_encode에 JSON_UNESCAPED_UNICODE|JSON_PRETTY_PRINT): 한글 그대로, 4칸 들여쓰기, 빗금은 역빗금을 붙여 적는다."""
    return json.dumps(value, ensure_ascii=False, indent=4).replace("/", "\\/")


def fingerprint(app):
    """내보낼 때의 신청 내용 지문(hpca_fingerprint). 삭제 전에 내용이 그대로인지 본다."""
    payload = json.dumps([app.state, app.version, app.receipt, app.data, app.files, app.history], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def decision_year(row):
    return datetime.fromtimestamp(int(row.decided_at), KST).strftime("%Y")


# ── 잠금 ───────────────────────────────────────────────────────────────

def _owned(row, **values):
    """이 작업자가 잡고 있는 행만 바꾼다(hpca_owned). 잠금을 잃었으면 올린다."""
    values["lock_until"] = now_ts() + LOCK_SECONDS
    if Archive.objects.filter(pk=row.pk, lock_owner=row.lock_owner, state=row.state).update(**values) != 1:
        raise ArchiveError("archive_lock_lost")
    for key, value in values.items():
        setattr(row, key, value)


# ── 준비 확인 ──────────────────────────────────────────────────────────

def ready(app, row, now):
    """내보내도 되는가(hpca_ready). '' = 됨, 'wait' = 기다림, 그 밖 = 담당자 확인이 필요한 오류 코드.

    ① 선정·미선정은 지금 버전의 처리 상태 안내가 끝나(보냄·실패) 있어야 한다. 3일 넘게 안 끝나면 notice_timeout.
       철회와 결과 없는 신청은 이 확인을 하지 않는다. 담당자가 「다시 시도」로 면제할 수 있다.
    ② 첨부가 모두 검사 통과여야 한다. 차단됐거나 다시 검사해도 소용없는 오류면 scan_failed.
    """
    folder("uploads")
    if app.state in ("selected", "rejected") and row.notice_waived_version != app.version:
        mail = Mail.objects.filter(dedupe=f"status:{app.pk}:{app.version}").first()
        if not mail or mail.status == Mail.QUEUED:
            since = int((mail.updated if mail else app.updated).timestamp())
            return "notice_timeout" if now - since > NOTICE_WAIT else "wait"
    for entry in app.files or []:
        scan = uploads.record(entry)
        if scan.state == "blocked" or (scan.state == "error" and scan.result in ("file_unavailable", "hash_mismatch", "permanent_error")):
            return "scan_failed"
        if scan.state != "clean":
            return "wait"
        try:
            uploads.require_clean(entry)
        except Refused:
            return "scan_failed"
    return ""


# ── 내보내기 ───────────────────────────────────────────────────────────

def export(row, app, now):
    """묶음을 만들어 outbox에 놓는다(hpca_export). 형식은 PHP와 같다(보관소 쪽 프로그램이 그대로 받는다)."""
    outbox = folder("outbox")
    retention = add_months(int(now), RETENTION_MONTHS)  # 보관소 쪽 보관 기한: 내보낸 시각 + 3년(서울 달력)
    # 같은 세대 이름의 묶음이 이미 있으면 세대를 올린 뒤에 만든다(PHP는 만든 뒤에 올려 audit.json의 gen이 폴더 이름과 어긋났다).
    while os.path.exists(os.path.join(outbox, bundle_name(row))):
        _owned(row, gen=row.gen + 1)
    final = os.path.join(outbox, bundle_name(row))
    tmp = final + ".partial-" + row.lock_owner
    for stale in glob.glob(os.path.join(outbox, glob.escape(row.receipt) + "-g*.partial-*")):
        _remove(stale)
    os.mkdir(tmp, 0o700)
    try:
        for fmt in (["hwpx"] if row.hwpx_only else ["hwpx", "pdf"]):
            with open(documents.document(app, fmt), "rb") as fh:
                _write(os.path.join(tmp, "application." + fmt), fh.read())
        latest = {}
        for entry in app.files or []:
            latest[entry["type"]] = entry  # 종류별로 가장 나중 첨부 하나
        for kind, entry in latest.items():
            if kind not in ATTACH_TYPES:
                raise ArchiveError("archive_type")
            with open(uploads.require_clean(entry), "rb") as fh:
                _write(os.path.join(tmp, f'{kind}.{entry["ext"]}'), fh.read())
        audit_files = []
        for entry in app.files or []:
            included = latest.get(entry["type"]) is entry
            scan = Scan.objects.filter(pk=entry.get("token", "")).values_list("state", flat=True).first() or ""
            item = {"type": entry["type"], "name": entry["name"], "sha256": entry["sha256"], "scan": scan, "included": included}
            if included:
                item["file"] = f'{entry["type"]}.{entry["ext"]}'
            audit_files.append(item)
        # 수정 전 사본(amend_snapshot)은 넣지 않는다. 결정 사유·내부 메모는 그대로 보관한다.
        history = [{k: v for k, v in e.items() if k != "previous_data"} for e in app.history or []
                   if isinstance(e, dict) and e.get("type") != "amend_snapshot"]
        data = app.data or {}
        audit = {"receipt": row.receipt, "app_id": app.pk, "owner": int(app.owner_id or 0), "version": app.version, "gen": int(row.gen),
                 "template_id": int(data.get("_template_id") or rules.ACTIVE_TEMPLATE), "template_revision": 0, "history": history,
                 # 결과가 없는 판(제출 직후)은 결과 시각이 비어 있다. 연도 폴더(decision_year)는 그 판의 제출 연도다.
                 "files": audit_files, "decided_at": int(row.decided_at) if row.decision else None,
                 "decision_year": decision_year(row),
                 "retention_until": retention, "created_at": int(now), "plugin_version": BUNDLE_VERSION,
                 "consent_version": data.get("consent_version"), "consented_at": data.get("consented_at"),
                 "usage_rules_version": data.get("_usage_rules_version"), "usage_rules_at": data.get("_usage_rules_at"),
                 "hwpx_only": bool(row.hwpx_only),
                 # 새 사이트가 더한 것: 결과(결과가 없는 판은 빈 값)와 그때의 신청 상태.
                 "decision": row.decision, "state": app.state}
        for name, value in (("data", data), ("history", history), ("audit", audit)):
            _write(os.path.join(tmp, name + ".json"), _json(value))
        hashes = {name: _sha_file(os.path.join(tmp, name)) for name in sorted(os.listdir(tmp))}
        sums = "".join(f"{digest}  {name}\n" for name, digest in hashes.items())
        _write(os.path.join(tmp, "SHA256SUMS"), sums)
        # 묶음을 내놓는 것과 DB 전이는 잠금을 다시 확인한 같은 트랜잭션에서 한다.
        with transaction.atomic():
            current = Archive.objects.select_for_update().filter(pk=row.pk).first()
            if not current or current.lock_owner != row.lock_owner or current.state != "exporting":
                raise ArchiveError("archive_lock_lost")
            if os.path.exists(final):
                raise ArchiveError("archive_rename")
            try:
                os.rename(tmp, final)
            except OSError:
                raise ArchiveError("archive_rename")
            _owned(row, state="exported", version=app.version, export_fingerprint=fingerprint(app), file_sha256=hashes,
                   bundle_sha256=hashlib.sha256(sums.encode("utf-8")).hexdigest(), exported_at=int(now), attempts=0, error_code="",
                   retention_until=retention, export_again=False)
    finally:
        if os.path.isdir(tmp):
            _remove(tmp)


# ── 수신 확인 ──────────────────────────────────────────────────────────

def ack_valid(row, ack):
    """수신 확인(.ack)이 맞는가(hpca_ack_valid): 묶음 해시, 파일별 해시(빠짐·더 있음 모두 거절), 보관 경로, 확인 시각."""
    if not isinstance(ack, dict) or not isinstance(ack.get("bundle_sha256"), str) or not isinstance(ack.get("file_sha256"), dict):
        return False
    if not row.bundle_sha256 or not secrets.compare_digest(row.bundle_sha256, ack["bundle_sha256"]):
        return False
    verified_at = ack.get("verified_at")
    path = decision_year(row) + "\\" + row.receipt
    return (dict(row.file_sha256 or {}) == ack["file_sha256"] and ack.get("k8_path") == path
            and isinstance(verified_at, int) and not isinstance(verified_at, bool))


def _read_control(path):
    try:
        if os.path.getsize(path) > 16384:
            return None
        with open(path, encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def take_ack(row, now):
    path = os.path.join(folder("outbox-ack"), bundle_name(row) + ".ack")
    if os.path.islink(path):
        os.unlink(path)
        return
    if not os.path.isfile(path):
        return
    ack = _read_control(path)
    if ack_valid(row, ack):
        _owned(row, state="verified", ack_verified_at=int(now), k8_path=ack["k8_path"], error_code="")
        _remove(os.path.join(folder("outbox"), bundle_name(row)))
    else:
        # PHP는 맞지 않는 수신 확인을 흔적 없이 지웠다(C 11-24). 상태는 그대로 두되 화면에 보이도록 코드만 남긴다.
        _owned(row, error_code="ack_invalid")
    os.unlink(path)


def take_nack(row, now):
    path = os.path.join(folder("outbox-ack"), bundle_name(row) + ".nack")
    if not os.path.isfile(path) and not os.path.islink(path):
        return
    if os.path.islink(path) or os.path.getsize(path) > 16384:
        os.unlink(path)
        return
    value = _read_control(path)
    os.unlink(path)
    if not isinstance(value, dict):
        return
    _owned(row, nacks=row.nacks + 1)
    if row.nacks < 3:
        return
    # 세 번 못 받았다고 하면 사이트 쪽 묶음을 다시 본다. 깨졌으면 새 세대로 다시 만들고, 멀쩡하면 담당자가 본다.
    bundle = os.path.join(folder("outbox"), bundle_name(row))
    hashes = dict(row.file_sha256 or {})
    sums = os.path.join(bundle, "SHA256SUMS")
    broken = not os.path.isfile(sums) or _sha_file(sums) != row.bundle_sha256
    for name, digest in hashes.items():
        item = os.path.join(bundle, name)
        if not os.path.isfile(item) or os.path.islink(item) or _sha_file(item) != digest:
            broken = True
    if not os.path.isdir(bundle) or len(os.listdir(bundle)) != len(hashes) + 1:
        broken = True
    if broken:
        _remove(bundle)
        _owned(row, state="waiting", gen=row.gen + 1, due_at=int(now), nacks=0, error_code="bundle_damaged")
    else:
        _owned(row, state="needs_admin", resume_state="exported", error_code="receiver_failed")


# ── 사이트 삭제 ────────────────────────────────────────────────────────

def scrub_records(app_id):
    """그 신청의 알림 기록에 남은 주소·이름·과제명을 지우거나 가린다(C 11-11).

    - 처리 상태 안내·결과 정정 안내·접수 확인 대기열 행: 지운다.
    - 묶음 알림 하루 기록: 그 신청의 과제명을 비우고, 그 기록으로 만든 메일 본문도 비운 과제명으로 다시 만든다.
    - 일괄 메일 받는 사람 행: 주소는 가린 값으로, 이름·과제명은 지우고, 사람마다 바꿔 넣은 제목·본문은 바꿔 넣기 전 글로 되돌린다.
    """
    from . import mailer

    Mail.objects.filter(application_id=app_id, kind__in=[Mail.STATUS, Mail.CORRECTION, Mail.RECEIPT]).delete()
    for digest in Digest.objects.filter(items__contains=[{"id": app_id}]):
        items = digest.items or []
        for item in items:
            if int(item.get("id") or 0) == app_id:
                item["title"] = ""
        Digest.objects.filter(pk=digest.pk).update(items=items)
        body = mailer.digest_body(digest.window_from, digest.window_to, items)
        Mail.objects.filter(digest=digest).update(body=body)
    for row in (Mail.objects.filter(kind=Mail.BULK, meta__contains={"ids": [app_id]}).exclude(status=Mail.QUEUED)
                .select_related("campaign")):
        meta = dict(row.meta or {})
        if not meta.get("scrubbed"):
            row.to = mailer.bulk_mask(row.to)
        meta.update(name="", titles=[], scrubbed=1)
        legacy = bool(row.campaign) and mailer.bulk_legacy(row.campaign)
        subject = ((mailer.MAIL_PREFIX if legacy else "") + row.campaign.subject) if row.campaign else ""
        body = (row.campaign.body + (mailer.BULK_FOOTER if legacy else "")) if row.campaign else ""
        Mail.objects.filter(pk=row.pk).update(to=row.to, user=None, meta=meta, subject=subject, body=body)


def purge_due(app, row, now):
    """지금 이 신청의 내용을 지워도 되는가(P009). 차례대로: 결과가 났다 → 그 회차가 끝났다 → 처리를 기다리는 정정 요청이 없다
    → 더 내보낼 판이 없다. 내보낸 판이 지금 내용과 같은지(지문)는 purge가 이 뒤에 본다.
    """
    if rules.is_purged(app):
        return True  # 이미 비운 신청은 남은 파일 정리를 끝낸다
    if app.state not in TERMINAL or round_state(app, now) != "ended":
        return False
    return not rules.correction_pending(app) and not row.export_again


def purge(row, now, gate=False):
    """보관이 확인된 신청의 내용을 사이트에서 지운다(hpca_purge). 신청 행과 소유자 연결은 남긴다(P007-4).

    gate가 참이면 신청 행을 잠근 뒤 purge_due를 다시 보고, 아직 때가 아니면 아무것도 하지 않는다.
    """
    with transaction.atomic():
        app = Application.objects.select_for_update().filter(pk=row.pk).first()
        current = Archive.objects.select_for_update().filter(pk=row.pk).first()
        if not app or not current or current.lock_owner != row.lock_owner:
            raise ArchiveError("archive_lock_lost")
        if current.state != row.state:  # 그 사이 새 판 요청으로 대기에 돌아갔다
            row.state = current.state
            return
        if gate and row.state == "verified" and not purge_due(app, current, now):
            return
        if not rules.is_purged(app):
            if app.version != row.version or not secrets.compare_digest(row.export_fingerprint, fingerprint(app)):
                _owned(row, state="waiting", gen=row.gen + 1, due_at=int(now), error_code="content_changed")
                return
            check = ready(app, row, now)
            if check != "":
                _owned(row, state="verified" if check == "wait" else "needs_admin", error_code=check, resume_state="verified")
                return
            history = [{k: e[k] for k in ("type", "at", "by") if k in e} for e in app.history or []
                       if isinstance(e, dict) and e.get("type") != "amend_snapshot"]
            _owned(row, state="purging", cleanup_files=list(app.files or []))
            data = app.data or {}
            round_code = re.sub(r"[^A-Za-z0-9_-]", "", str(data.get("_round") or "")) or "base"
            # 사이트에는 기록만 남긴다(P007-4): 접수번호·상태·회차 코드·이력의 단계 이름과 시각. 소유자 연결도 남아
            # 신청인은 자기 목록에서 「보관 완료 신청」으로 계속 본다. 과제 키는 과제명 해시라 비운다.
            Application.objects.filter(pk=app.pk).update(
                data={"_template_id": int(data.get("_template_id") or 1), "_purged": True, "_round": round_code},
                history=history, files=[], project_key="")
        elif row.state != "purging":
            _owned(row, state="purging")
    # 다시 돌릴 때 지울 대상은 DB(cleanup_files)에 남겨 두고 끝난 뒤에 비운다.
    with transaction.atomic():
        lease = Archive.objects.select_for_update().filter(pk=row.pk).first()
        if not lease or lease.lock_owner != row.lock_owner or lease.state != "purging":
            raise ArchiveError("archive_lock_lost")
        for entry in row.cleanup_files or []:
            token = str(entry.get("token", "")) if isinstance(entry, dict) else ""
            if not uploads.TOKEN.match(token) or entry.get("ext") not in uploads.EXTENSIONS:
                raise ArchiveError("archive_manifest")
            if uploads.apps_with_token(token).exclude(pk=row.pk).exists():
                raise ArchiveError("archive_shared_file")
            _remove(uploads.private_dir("uploads", f'{token}.{entry["ext"]}'))
            Scan.objects.filter(pk=token).delete()
        for path in glob.glob(os.path.join(folder("generated"), f"{int(row.pk)}-*")):
            _remove(path)
        for path in glob.glob(os.path.join(folder("outbox"), glob.escape(row.receipt) + "-g*")):
            _remove(path)
        scrub_records(row.pk)
        _owned(row, state="purged", purged_at=int(now), cleanup_files=[], attempts=0, error_code="")
    purged_marker(row)


def purged_marker(row):
    """보관소 쪽에 「사이트에서 지웠음」을 알리는 표식 파일(.purged)."""
    path = os.path.join(folder("outbox-ack"), bundle_name(row) + ".purged")
    _write(path + ".tmp", json.dumps({"receipt": row.receipt, "gen": int(row.gen), "version": int(row.version),
                                      "bundle_sha256": row.bundle_sha256, "purged_at": int(row.purged_at)}, ensure_ascii=False))
    try:
        os.rename(path + ".tmp", path)
    except OSError:
        raise ArchiveError("archive_marker")


def purge_allowed(row):
    """삭제 단계를 돌릴 것인가. 이미 지우기 시작한 것(purging·purge_failed)은 스위치와 상관없이 끝낸다."""
    if row.state in ("purging", "purge_failed"):
        return True
    return row.state == "verified" and purge_on()


# ── 작업자 ─────────────────────────────────────────────────────────────

def backfill(now):
    """보관 표에 빠진 신청을 채운다: 제출한 적이 있는데(접수번호 있음) 행이 없는 것. 한 번에 20건씩.

    이 규칙 전에 제출된 신청과 옮겨 온 신청이 여기로 들어온다. 행이 생기면 지금 내용이 한 판 나간다.
    """
    missing = list(Application.objects.filter(archive__isnull=True).exclude(receipt="").exclude(data__has_key="_purged")
                   .values_list("pk", flat=True)[:20])
    for app_id in missing:
        try:
            with transaction.atomic():
                app = Application.objects.select_for_update().filter(pk=app_id).first()
                if app:
                    sync(app, now, submitted=True)
        except Exception as error:  # noqa: BLE001 - 한 건의 실패가 다른 건을 막지 않게
            log.error("hpc_archive backfill id=%s %s", app_id, type(error).__name__)


def drop_drafts(now):
    """한 번도 제출하지 않은 작성 중 신청을 그 회차가 끝나면 행까지 지운다(P007-1). 내보내지 않는다.

    삭제 스위치가 꺼져 있으면 지우지 않는다. 회차 표시가 없는 옛 작성 중 신청은 건드리지 않는다(화면에만 보인다).
    """
    if not purge_on():
        return 0
    done = 0
    ids = list(_round_over(Application.objects.filter(state="draft", receipt=""), now).values_list("pk", flat=True)[:DRAFT_BATCH])
    for app_id in ids:
        try:
            files = None
            with transaction.atomic():
                app = Application.objects.select_for_update().filter(pk=app_id).first()
                if app and rules.deletable(app) and round_state(app, now) == "ended" and not rules.is_purged(app):
                    files = list(app.files or [])
                    app.delete()
            if files is not None:
                uploads.delete_app_files(app_id, files)
                done += 1
        except Exception as error:  # noqa: BLE001
            log.error("hpc_archive draft id=%s %s", app_id, type(error).__name__)
    return done


def round_over_undecided(now=None):
    """회차가 끝났는데 결과가 나지 않은 신청(제출한 것). 자동으로 지우지 않고 화면에만 보인다(P009)."""
    now = int(now if now is not None else now_ts())
    rows = _round_over(Application.objects.exclude(receipt="").exclude(state__in=TERMINAL), now).order_by("updated")[:500]
    return [app for app in rows if not rules.is_purged(app) and round_state(app, now) == "ended"]


def unmarked():
    """회차 표시가 없어 회차 종료를 알 수 없는 신청: 한 번도 제출하지 않은 작성 중, 결과가 난 신청. 자동으로 지우지 않는다."""
    rows = (Application.objects.exclude(data__has_key="_round").exclude(data__has_key="_purged")
            .filter(Q(state="draft", receipt="") | Q(state__in=TERMINAL)).order_by("pk")[:500])
    return list(rows)


def _waits(row, now):
    """준비 확인이 「기다림」인가(첨부 검사 대기, 처리 상태 안내 대기). 그런 행은 이번 실행에서 할 일이 없다."""
    try:
        return ready(row.app, row, now) == "wait"
    except Exception:  # noqa: BLE001 - 판정하다 난 오류는 행을 처리할 때 다시 나고 그때 기록된다
        return False


def _answered(rows):
    """수신 확인(.ack)·거절(.nack) 파일이 와 있는 전송 대기 행."""
    try:
        names = os.listdir(folder("outbox-ack"))
    except (ArchiveError, OSError, Refused):
        return []
    wanted = {name.rsplit(".", 1)[0] for name in names if name.endswith((".ack", ".nack"))}
    if not wanted:
        return []
    found = [pk for pk, receipt, gen in rows.filter(state="exported").order_by("due_at", "pk").values_list("pk", "receipt", "gen")
             if f"{receipt}-g{gen}" in wanted]
    return found[:ACK_BATCH]


def _work(now):
    """이번 실행에서 볼 보관 행. 단계마다 10건씩, 지금 할 일이 있는 것만 고른다.

    제출마다 내보내므로(P008) 첨부 검사를 기다리는 대기 행, 수신 확인을 기다리는 전송 대기 행, 회차가 끝나기를 기다리는
    확인 완료 행이 늘 많다. 그런 행이 10건의 자리를 차지해 뒤의 행이 밀리지 않게 한다.
    """
    rows = Archive.objects.filter(lock_until__lt=now)
    ids = []

    def take(group, check):
        picked = 0
        for row in group.select_related("app").order_by("due_at", "pk")[:LOOK_AHEAD]:
            if check and row.state != "exporting" and _waits(row, now):
                continue
            if row.pk not in ids:
                ids.append(row.pk)
            picked += 1
            if picked >= 10:
                break

    if export_on():  # 수정 중인 신청은 다시 제출하거나 수정을 취소할 때까지 내보내기를 미룬다
        take(rows.filter(state__in=["waiting", "export_failed", "exporting"], due_at__lte=now).exclude(app__state="amending"), True)
    for app_id in _answered(rows):
        if app_id not in ids:
            ids.append(app_id)
    take(rows.filter(state="verified", export_again=True), False)
    take(rows.filter(state__in=["purging", "purge_failed"]), False)
    if purge_on():  # 결과가 났고 회차가 끝났고 대기 중인 정정 요청이 없는 것만(P009)
        take(_round_over(rows.filter(state="verified", export_again=False, app__state__in=TERMINAL), now, "app__")
             .exclude(app__data__has_key="_correction"), True)
    return ids


def run(now=None):
    """보관 작업 한 번(hpca_worker). 예약 작업에서만 부른다. 처리한 일을 세어 돌려준다."""
    now = int(now if now is not None else now_ts())
    started_at = time.monotonic()
    out = {"exported": 0, "verified": 0, "purged": 0, "failed": 0, "drafts": 0}
    # DB는 지움으로 바뀌었는데 표식 파일을 못 쓴 채 멈춘 것을 다음 실행에서 메운다.
    for done in Archive.objects.filter(state="purged").order_by("-purged_at")[:20]:
        try:
            if not os.path.isfile(os.path.join(folder("outbox-ack"), bundle_name(done) + ".purged")):
                purged_marker(done)
        except Exception as error:  # noqa: BLE001
            log.error("hpc_archive marker app=%s %s", done.pk, type(error).__name__)
    backfill(now)
    for app_id in _work(now):
        if time.monotonic() - started_at > RUN_SECONDS:
            break
        token = secrets.token_hex(16)
        try:
            _process(app_id, token, now, out)
        except Exception as error:  # noqa: BLE001 - 한 건의 실패는 그 행에만 적고 다음 건으로 간다
            log.error("hpc_archive app=%s %s %s", app_id, type(error).__name__, error if isinstance(error, ArchiveError) else "")
            out["failed"] += 1
            current = row_for(app_id)
            if current and current.lock_owner == token and current.state != "purged":
                purging = current.state in ("purging", "purge_failed")
                resume = "purge_failed" if purging else (current.state if current.state in ("exported", "verified") else "waiting")
                n = current.attempts + 1
                state = "needs_admin" if n >= MAX_ATTEMPTS else ("export_failed" if resume == "waiting" else resume)
                code = "purge_error" if purging else ("export_error" if resume == "waiting" else "cleanup_error")
                try:
                    _owned(current, state=state, resume_state=resume, attempts=n, error_code=code)
                except ArchiveError:
                    pass
        finally:
            Archive.objects.filter(pk=app_id, lock_owner=token).update(lock_owner="", lock_until=0)
    out["drafts"] = drop_drafts(now)
    return out


def _process(app_id, token, now, out):
    """보관 행 하나를 잡아 지금 상태에서 할 수 있는 데까지 나아간다."""
    row = row_for(app_id)
    if not row:
        return
    with transaction.atomic():
        # 신청 → 보관 순서로 잠근다(결정 변경과 겹치지 않게). 신청 잠금을 놓기 전에 exporting으로 바꾼다.
        app = Application.objects.select_for_update().filter(pk=app_id).first()
        won = Archive.objects.filter(pk=app_id, state=row.state, lock_until__lt=now).update(lock_owner=token,
                                                                                         lock_until=now_ts() + LOCK_SECONDS)
        if won == 1:
            row = row_for(app_id)
            if app and row.state in ("waiting", "export_failed", "exporting") and export_on() and row.due_at <= now:
                found = basis(app)
                if not found:
                    _owned(row, state="cancelled")
                elif app.state != "amending" or row.state == "exporting":
                    try:
                        check = ready(app, row, now)
                    except (Refused, ArchiveError, OSError):
                        check = "scan_failed"
                    if check == "":
                        # 이 판의 결과와 기준 시각은 여기서 정한다. 수신 확인이 올 때까지 바꾸지 않는다(연도 폴더가 여기서 나온다).
                        _owned(row, state="exporting", decision=found[0], decided_at=found[1])
                    elif check != "wait":
                        _owned(row, state="needs_admin", resume_state="waiting", error_code=check)
    if won != 1 or not app:
        return
    row = row_for(app_id)
    if row.state == "exporting" and export_on() and row.due_at <= now:
        if not basis(app):
            _owned(row, state="cancelled")
            return
        check = ready(app, row, now)
        if check == "wait":
            return
        if check != "":
            _owned(row, state="needs_admin", resume_state="waiting", error_code=check)
            return
        _owned(row, state="exporting")
        export(row, app, now)
        out["exported"] += 1
    if row.state == "exported":
        take_ack(row, now)
        if row.state == "exported":
            take_nack(row, now)
        if row.state == "verified":
            out["verified"] += 1
    if row.state == "verified":
        _remove(os.path.join(folder("outbox"), bundle_name(row)))
        if Archive.objects.filter(pk=row.pk).values_list("export_again", flat=True).first():
            # 수신 확인을 기다리는 동안 새 판이 생겼다(재제출·결과). 새 세대로 다시 내보낸다.
            _owned(row, state="waiting", gen=row.gen + 1, due_at=int(now), nacks=0, attempts=0, error_code="", export_again=False)
            return
    if row.state in ("verified", "purging", "purge_failed") and purge_allowed(row):
        purge(row, now, gate=True)
        if row.state == "purged":
            out["purged"] += 1


# ── 담당자 동작 ─────────────────────────────────────────────────────────

def retryable(row, now=None):
    now = int(now if now is not None else now_ts())
    return bool(row) and row.state in ("needs_admin", "export_failed", "purge_failed") and row.lock_until < now


def hwpx_only_allowed(row):
    return row.error_code == "export_error" and row.attempts >= MAX_ATTEMPTS


def retry(app_id, hwpx=False, now=None):
    """담당자 「다시 시도」(hpca_retry): 담당자 확인 필요·처리 실패 상태를 돌아갈 상태로 되돌린다."""
    now = int(now if now is not None else now_ts())
    row = row_for(app_id)
    if not retryable(row, now):
        raise Refused(MSG_RETRY)
    if hwpx and not hwpx_only_allowed(row):
        raise Refused(MSG_HWPX)
    values = {"state": row.resume_state, "attempts": 0, "nacks": 0, "error_code": "", "hwpx_only": bool(hwpx) or row.hwpx_only}
    if row.error_code == "notice_timeout":  # 알림 대기를 면제한다(지금 버전에만)
        version = Application.objects.filter(pk=app_id).values_list("version", flat=True).first()
        if version is not None:
            values["notice_waived_version"] = version
    if Archive.objects.filter(pk=app_id, state=row.state, lock_owner=row.lock_owner).update(**values) != 1:
        raise Refused(MSG_RETRY)


def status_rows():
    rows = []
    for row in Archive.objects.select_related("app").order_by("pk"):
        allowed = [row.resume_state] if row.state == "needs_admin" else NEXT.get(row.state, [])
        rows.append((row, allowed))
    return rows


def warnings(now=None):
    """수신이 늦거나(전송 대기 72시간 초과) 전송 대기 묶음이 500MB를 넘으면 True."""
    now = int(now if now is not None else now_ts())
    if Archive.objects.filter(state="exported", exported_at__lt=now - 72 * 3600).exists():
        return True
    size = 0
    try:
        root = uploads.private_dir("outbox")
    except Refused:
        return False
    if os.path.isdir(root) and not os.path.islink(root):
        for base, _dirs, files in os.walk(root):
            for name in files:
                path = os.path.join(base, name)
                if os.path.isfile(path) and not os.path.islink(path):
                    size += os.path.getsize(path)
    return size > 500 * 1024 * 1024
