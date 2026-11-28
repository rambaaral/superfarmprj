"""이용신청 메일: 대기열(F5), 본문 조립, 담당자 묶음 알림, 일괄 메일.

지금 사이트 notify.php·status-notices.php·bulk-mail.php를 옮긴 것이다. 본문·제목은 PHP 문구 그대로다(시험: tests/test_mail_ref.py가
운영 PHP 함수를 돌려 만든 기준값과 글자까지 견준다).

웹 요청은 대기열(Mail)에 행을 넣기만 한다(신호 application_changed → on_changed). 보내는 일은 5분 예약 작업
`python manage.py hpc_send_mail`(run())이 한다. 규칙: 최대 3회, 실패하면 5분 뒤, 행 잠금(FOR UPDATE SKIP LOCKED)으로 한 통만,
밀린 건은 다음 실행 때 다시 집는다(지금 사이트는 접수 확인 메일에만 이 보완이 있었다).

고친 것: F5 대기열 하나, F6 묶음 알림이 다 실패하면 기준 시각을 옮기지 않는다, F7 받는 주소마다 따로 한 통, F3 철회 요청 반려는 재제출로 세지 않는다.
"""
import logging
import re
import secrets
import time
from datetime import datetime, timedelta

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from accounts.errors import Refused
from accounts.models import User

from . import config, rules, sanitize
from .models import Application, BulkCampaign, BulkDraft, Counter, Digest, Mail, SettingLog

log = logging.getLogger("hpc.mail")

MAX_TRIES = 3
RETRY_DELAY = timedelta(minutes=5)
USER_KINDS = (Mail.RECEIPT, Mail.STATUS, Mail.CORRECTION, Mail.BULK, Mail.QNA)
MAIL_PREFIX = "[슈퍼컴퓨팅센터·모의] "
MOCK_LINE = "※ " + rules.MOCK_LABEL + ". 시험 운영 사이트에서 보낸 안내이며, 실제 이용 승인·계정 발급이 발생하지 않습니다."

BULK_SUBJECT_MAX = 100
BULK_BODY_MAX = 5000
BULK_PEOPLE_MAX = 1000
BULK_TICK_MAX = 50  # 한 번 실행에 보내는 일괄 메일 최대 수(시간당 상한 안에서)
BULK_TICK_SECONDS = 25
QUEUE_TICK_MAX = 200  # 한 번 실행에 보내는 그 밖의 메일 최대 수

STATUS_LABELS = {Mail.QUEUED: "발송 대기", Mail.SENT: "메일 시스템 접수 · 수신 미확인", Mail.FAILED: "발송 실패",
                 Mail.CANCELLED: "중지함", Mail.SKIPPED: "제외(계정 이메일 없음)"}
DIGEST_LABELS = {"queued": "발송 대기", "sent": "메일 시스템 접수 · 수신 미확인", "failed": "발송 실패", "none": "보낼 건 없음(0건, 확인함)"}
CAMPAIGN_LABELS = {"queued": "보내는 중", "done": "보내기 끝남", "cancelled": "중지함"}


# ── 주소·시각 ───────────────────────────────────────────────────────────

def detail_url(app_id):
    """신청 상세의 절대 주소(hpc_url(['view'=>'detail','id'=>N])). 메일에는 요청이 없으므로 설정값 HPC_SITE_URL을 쓴다."""
    return f"{settings.HPC_SITE_URL.rstrip('/')}/application-status/?view=detail&id={int(app_id)}"


def kst(moment):
    """hpc_kst(): Y. n. j. H:i (서울 시각)."""
    if isinstance(moment, (int, float)):
        moment = datetime.fromtimestamp(moment, tz=timezone.get_default_timezone())
    local = timezone.localtime(moment)
    return f"{local.year}. {local.month}. {local.day}. {local:%H:%M}"


def josa_ro(label):
    """받침에 맞는 조사 「로/으로」(status-notices.php): 받침이 없거나 ㄹ 받침이면 「로」."""
    code = ord(label[-1]) if label else 0
    if 0xAC00 <= code <= 0xD7A3 and (code - 0xAC00) % 28 not in (0, 8):
        return "으로"
    return "로"


# ── 본문 조립(PHP 문구 그대로) ──────────────────────────────────────────

def status_subject(correction=None):
    return MAIL_PREFIX + ("이용신청 결과 정정 안내" if correction else "이용신청 처리 상태 안내")


def status_body(app_id, receipt, state, correction=None):
    """처리 상태 안내·결과 정정 안내(hpc_notice_send). 사유·메시지·보완 기한은 넣지 않고 링크로만 안내한다."""
    label = rules.state_label(state)
    body = MOCK_LINE + "\n\n" + f"신청 {receipt if receipt != '' else '#' + str(app_id)}의 처리 상태가 {label}{josa_ro(label)} 변경되었습니다.\n"
    help_text = rules.STATE_HELP.get(state, "")
    body += (help_text + "\n" if help_text != "" else "") + "\n"
    if correction:
        labels = rules.state_labels()
        before, after = str(correction.get("from", "")), str(correction.get("to", ""))
        body += (f"결과가 정정되었습니다: {labels.get(before, before)} → {labels.get(after, after)}\n"
                 f"정정 사유: {correction.get('reason', '')}\n"
                 "후속 절차: 신청 상세에서 정정 내용을 확인해 주세요. 정정 결과에 이의가 있으면 Q&A로 문의해 주세요.\n\n")
    if state == "selected":
        body += f"다음 단계: {rules.NEXT_STEPS}\n발급 안내를 확인한 뒤 접속 준비를 진행하십시오. 모의 선정은 실제 계정 발급이 아닙니다.\n\n"
    if state == "needs_revision":
        body += "로그인하여 보완 사유를 확인하고 수정 후 다시 제출해 주세요.\n\n"
    body += f"처리 사유 및 신청 확인: {detail_url(app_id)}\n\n이 알림에는 신청서와 첨부파일이 포함되지 않습니다."
    return body


RECEIPT_SUBJECT = MAIL_PREFIX + "이용신청 제출 완료 안내"


def receipt_body(app_id, receipt, kind, stage, submitted_at):
    """신청인 접수 확인(hpc_receipt_notice_body). kind: submit / resubmit, stage: 제출 뒤의 단계."""
    resubmit = kind == "resubmit"
    back = stage != "submitted"
    if resubmit:
        first = "보완한 이용신청을 다시 제출했습니다(재제출)." if back else "보완·수정한 이용신청을 다시 제출했습니다(재제출 · 제출 완료)."
    else:
        first = "이용신청 제출이 완료되었습니다(제출 완료)."
    second = (f"보완 요청 때 정한 대로 「{rules.state_label(stage)}」 단계로 돌아갔습니다(심사를 처음으로 되돌리지 않음). 「선정」은 심사가 끝난 뒤의 결과입니다."
              if back else "아직 담당자의 「접수 확인」 전입니다. 「선정」은 심사가 끝난 뒤의 결과입니다.")
    return (MOCK_LINE + "\n\n" + first + "\n" + second + "\n\n"
            + f"접수번호: {receipt if receipt != '' else '#' + str(int(app_id))}\n"
            + f"구분: {'재제출' if resubmit else '제출'}\n"
            + f"제출 시각: {kst(submitted_at)} (KST)\n"
            + f"신청 확인: {detail_url(app_id)}\n\n"
            + "이 메일에는 신청서와 첨부파일이 포함되지 않습니다.\n"
            + "담당자가 확인한 뒤 처리 상태가 바뀌면 메일로 다시 안내합니다.\n"
            + "본인이 제출하지 않은 신청이면 Q&A로 문의해 주세요.")


DIGEST_KIND_LABELS = {"resubmit": "재제출", "withdraw_request": "철회 요청(담당자 확인 필요)",
                      "correction_request": "결과 정정 요청(관리자 승인 필요)"}


def digest_subject(count, local_day):
    return MAIL_PREFIX + f"이용신청 새 제출·재제출 {count}건 ({local_day.month}/{local_day.day})"


def digest_body(window_from, window_to, items):
    """담당자 묶음 알림(hpc_digest_body)."""
    lines = [MOCK_LINE, "", f"지난 알림 이후({kst(window_from)} ~ {kst(window_to)}, KST) 들어온 이용신청 새 제출·재제출 {len(items)}건입니다.", ""]
    labels = rules.state_labels()
    for i, item in enumerate(items):
        name = item["receipt"] if item["receipt"] != "" else "#" + str(item["id"])
        lines.append(f"{i + 1}. {name} · {DIGEST_KIND_LABELS.get(item['kind'], '제출')} · {kst(item['at'])}")
        lines.append("   과제: " + (item["title"] if item["title"] != "" else "(제목 없음)"))
        lines.append("   지금 상태: " + labels.get(item["state"], item["state"]))
        lines.append("   관리자 화면: " + detail_url(item["id"]))
    lines += ["", "신청서 내용과 첨부파일은 이 메일에 넣지 않습니다. 관리자 화면에서 확인해 주세요.",
              "이 알림은 관리자 화면 「신청 양식 > 사유·알림 설정」에서 끄거나 받는 주소·시각을 바꿀 수 있습니다."]
    return "\n".join(lines)


BULK_FOOTER = ("\n\n--\n" + MOCK_LINE + "\n이 메일은 슈퍼컴퓨팅센터 이용신청 안내로 발송되었습니다.\n"
               "받는 분마다 따로 보내며, 신청서와 첨부파일은 넣지 않습니다. 문의는 사이트 Q&A를 이용해 주세요.")
_VARS = re.compile(r"\{이름\}|\{접수번호\}|\{과제명\}")


def _fill(text, person):
    """바꿔 넣기(PHP strtr): 한 번에 바꾸므로 넣은 값 안의 {…}는 다시 바꾸지 않는다."""
    values = {"{이름}": str(person.get("name", "")), "{접수번호}": ", ".join(person.get("receipts", [])),
              "{과제명}": ", ".join(person.get("titles", []))}
    return _VARS.sub(lambda m: values[m.group(0)], text)


def bulk_subject(subject, person, legacy=False):
    """P029부터 담당자가 쓴 제목 그대로 보낸다. legacy=True는 그 전 묶음(앞에 MAIL_PREFIX)을 다시 만들 때만 쓴다."""
    text = re.sub(r"[\r\n\t]+", " ", _fill(subject, person)).strip(sanitize.PHP_TRIM)
    return MAIL_PREFIX + text if legacy else text


def bulk_body(body, person, legacy=False):
    """P029부터 담당자가 쓴 본문 그대로 보낸다(서명은 작성 화면이 본문에 미리 넣는다). legacy=True는 그 전 묶음(끝에 BULK_FOOTER)."""
    return _fill(body, person) + (BULK_FOOTER if legacy else "")


def bulk_legacy(campaign):
    """P029 전에 만든 묶음인가: 그때는 제목 앞 MAIL_PREFIX·본문 끝 BULK_FOOTER를 붙였다. 새 묶음은 filter에 plain=1을 적는다."""
    return not (campaign.filter or {}).get("plain")


# ── 대기열 ──────────────────────────────────────────────────────────────

def enqueue(kind, *, subject, body, user=None, to="", application=None, version=None, dedupe=None, meta=None, campaign=None,
            digest=None, now=None):
    """대기열에 한 통을 넣는다. dedupe가 같은 행이 이미 있으면 넣지 않고 None(같은 신청·버전에는 한 번만)."""
    now = now or timezone.now()
    if dedupe and Mail.objects.filter(dedupe=dedupe).exists():
        return None
    try:
        with transaction.atomic():
            return Mail.objects.create(kind=kind, user=user, to=to, subject=subject, body=body, next_try=now, application=application,
                                       app_version=version, dedupe=dedupe, meta=meta or {}, campaign=campaign, digest=digest,
                                       created=now, updated=now)
    except IntegrityError:
        return None


def queue_status(app, correction=None):
    """처리 상태 안내(담당자 전이마다)와 결과 정정 안내(정정 승인 때). 설정과 상관없이 늘 만든다."""
    kind = Mail.CORRECTION if correction else Mail.STATUS
    meta = {"state": app.state}
    if correction:
        meta["correction"] = {k: correction.get(k, "") for k in ("from", "to", "reason")}
    return enqueue(kind, user=app.owner, subject=status_subject(correction), body=status_body(app.pk, app.receipt, app.state, correction),
                   application=app, version=app.version, dedupe=f"status:{app.pk}:{app.version}", meta=meta)


def queue_receipt(app):
    """신청인 접수 확인(제출·재제출 뒤). 설정 receipt_mail이 꺼져 있으면(기본) 아무것도 넣지 않는다."""
    if not config.notify_settings()["receipt_mail"] or app.state not in ("submitted", "received", "review", "committee"):
        return None
    history = app.history or []
    if not history or history[-1].get("type") != "submitted":
        return None
    submitted = [e for e in history if e.get("type") == "submitted"]
    at = rules.event_time(submitted[-1]) or timezone.now()
    kind = "resubmit" if len(submitted) > 1 else "submit"
    return enqueue(Mail.RECEIPT, user=app.owner, subject=RECEIPT_SUBJECT, body=receipt_body(app.pk, app.receipt, kind, app.state, at),
                   application=app, version=app.version, dedupe=f"receipt:{app.pk}:{app.version}",
                   meta={"kind": kind, "receipt": app.receipt, "stage": app.state})


def on_changed(sender, application_id, op, result, actor=None, notice=None, **extra):
    """신호 application_changed(커밋 뒤). 웹 요청 안에서는 대기열에 넣기만 한다. 넣다가 난 오류가 신청 처리를 깨지 않게 한다."""
    try:
        if op == "submit":
            app = Application.objects.select_related("owner").filter(pk=application_id).first()
            if app:
                queue_receipt(app)
        elif op == "transition" or result == "corrected":
            app = Application.objects.select_related("owner").filter(pk=application_id).first()
            if app:
                queue_status(app, notice if result == "corrected" else None)
    except Exception:  # noqa: BLE001 - 메일 예약 실패를 기록만 한다(신청 처리는 이미 끝났다)
        log.exception("hpc mail enqueue %s %s", op, application_id)


def _note(row, now, ok, note):
    row.log = list(row.log or []) + [{"at": rules.stamp(now), "ok": ok, "note": note}]
    row.updated = now


def _hour_key(now):
    return "bulk_hour_" + timezone.localtime(now).strftime("%Y%m%d%H")


def hour_used(now=None):
    row = Counter.objects.filter(pk=_hour_key(now or timezone.now())).first()
    return int(row.value) if row else 0


def _slot_take(now, cap):
    """시간당 상한(모든 일괄 메일 합계, KST 정각 기준): 조건부 UPDATE로 한 자리씩 올린다. 실패한 시도도 자리를 쓴다."""
    key = _hour_key(now)
    Counter.objects.get_or_create(name=key, defaults={"value": 0})
    return Counter.objects.filter(pk=key, value__lt=cap).update(value=F("value") + 1) == 1


def _slot_give(now):
    Counter.objects.filter(pk=_hour_key(now), value__gt=0).update(value=F("value") - 1)


_shared = {"connection": None}  # send_due가 도는 동안만 열어 두는 SMTP 연결(메일마다 새로 붙지 않게)


def _total_key(now):
    return "mail_hour_" + timezone.localtime(now).strftime("%Y%m%d%H")


def total_used(now=None):
    """이 시각(KST 정각 기준)에 대기열이 보내려고 시도한 메일 수(종류와 무관)."""
    row = Counter.objects.filter(pk=_total_key(now or timezone.now())).first()
    return int(row.value) if row else 0


def _total_take(now):
    """전체 시간당 상한(HPC_MAIL_HOUR_MAX, 메일 서비스의 한도 아래로 둔다). 실패한 시도도 한 자리를 쓴다."""
    key = _total_key(now)
    Counter.objects.get_or_create(name=key, defaults={"value": 0})
    return Counter.objects.filter(pk=key, value__lt=settings.HPC_MAIL_HOUR_MAX).update(value=F("value") + 1) == 1


def bulk_hour_cap(per_hour=None):
    """일괄 메일이 실제로 한 시간에 나갈 수 있는 수: 일괄 메일 설정값과 전체 상한(HPC_MAIL_HOUR_MAX) 가운데 작은 쪽."""
    value = config.bulk_settings()["per_hour"] if per_hour is None else per_hour
    return min(value, settings.HPC_MAIL_HOUR_MAX)


def _deliver(row, to):
    """실제로 보내는 한 줄. 받는 사람 칸에는 그 사람 주소 하나만 넣는다(참조·숨은 참조 없음)."""
    connection = _shared["connection"]
    try:
        message = EmailMessage(row.subject, row.body, settings.DEFAULT_FROM_EMAIL, [to], connection=connection)
        return message.send(fail_silently=False) == 1
    except Exception:
        if connection is not None:  # 열어 둔 연결이 끊겼을 수 있다. 버리고 다음 메일부터는 새로 붙는다.
            _shared["connection"] = None
            try:
                connection.close()
            except Exception:  # noqa: BLE001
                pass
        raise


def send_one(pk, now, cap=None):
    """한 통을 보낸다. 행을 잠그고(다른 실행이 잡고 있으면 건너뜀) 상태를 다시 본 뒤 보내고 결과를 적는다."""
    with transaction.atomic():
        row = (Mail.objects.select_for_update(skip_locked=True).select_related("user")
               .filter(pk=pk, status=Mail.QUEUED, next_try__lte=now).first())
        if not row:
            return "skip"
        if row.kind == Mail.RECEIPT and not config.notify_settings()["receipt_mail"]:
            # 설정을 끈 뒤에는 이미 넣어 둔 것도 보내지 않는다(지금 사이트의 status off).
            row.status = Mail.CANCELLED
            _note(row, now, False, "보내지 않음(설정 꺼짐)")
            row.save()
            return "off"
        if row.kind == Mail.BULK:
            campaign = BulkCampaign.objects.filter(pk=row.campaign_id).first()
            if not campaign or campaign.status != "queued":
                row.status = Mail.CANCELLED
                _note(row, now, False, "중지함")
                row.save()
                return "cancelled"
            if not _slot_take(now, cap if cap is not None else config.bulk_settings()["per_hour"]):
                return "cap"
        to, problem = row.to, ""
        if row.kind in USER_KINDS:
            user = row.user
            if not user or user.withdrawn_at:
                to, problem = "", "계정이 없음"
            elif not sanitize.is_email(user.email):
                to, problem = "", "계정 이메일이 올바르지 않음"
            else:
                to = user.email
        if problem and row.kind == Mail.BULK:
            row.status = Mail.SKIPPED
            _note(row, now, False, problem)
            row.save()
            _slot_give(now)
            return "skipped"
        if not problem and not _total_take(now):
            if row.kind == Mail.BULK:
                _slot_give(now)
            return "cap"  # 전체 시간당 상한. 행은 대기로 남고 다음 시각에 이어서 보낸다
        row.tries += 1
        ok, note = False, problem
        if not problem:
            try:
                ok = _deliver(row, to)
                note = "메일 시스템 접수" if ok else "메일 시스템이 받지 않음"
            except Exception as error:  # noqa: BLE001 - 어떤 발송 오류든 실패 한 번으로 적는다
                note = "발송 오류: " + type(error).__name__
            row.to = to
        if ok:
            row.status, row.sent_at = Mail.SENT, now
        elif row.tries >= MAX_TRIES:
            row.status = Mail.FAILED
        else:
            row.next_try = now + RETRY_DELAY
        _note(row, now, ok, note)
        row.save()
        if row.kind == Mail.DIGEST and row.digest_id:
            _digest_after(row, now)
        return "sent" if ok else "fail"


def send_due(now=None):
    """보낼 때가 된 행을 차례로 보낸다. 일괄 메일은 설정이 켜져 있을 때만, 시간당 상한과 한 번 실행 한도 안에서.
    도는 동안 SMTP 연결 하나를 열어 두고 같이 쓴다(못 열면 메일마다 따로 붙는다)."""
    now = now or timezone.now()
    try:
        connection = get_connection()
        connection.open()
        _shared["connection"] = connection
    except Exception:  # noqa: BLE001 - 연결 실패는 메일마다의 실패로 적히게 둔다
        _shared["connection"] = None
    try:
        return _send_due(now)
    finally:
        connection, _shared["connection"] = _shared["connection"], None
        if connection is not None:
            try:
                connection.close()
            except Exception:  # noqa: BLE001
                pass


def _send_due(now):
    out = {"sent": 0, "failed": 0, "skipped": 0, "bulk": "idle"}

    def count(result):
        if result == "sent":
            out["sent"] += 1
        elif result == "fail":
            out["failed"] += 1
        elif result == "skipped":
            out["skipped"] += 1

    due = Mail.objects.filter(status=Mail.QUEUED, next_try__lte=now)
    for pk in list(due.exclude(kind=Mail.BULK).order_by("pk").values_list("pk", flat=True)[:QUEUE_TICK_MAX]):
        result = send_one(pk, now)
        if result == "cap":
            out["cap"] = "total"
            break
        count(result)
    if not config.bulk_settings()["enabled"]:
        out["bulk"] = "off"
        return out
    budget, deadline = BULK_TICK_MAX, time.monotonic() + BULK_TICK_SECONDS
    for campaign in BulkCampaign.objects.filter(status="queued").order_by("pk"):
        out["bulk"] = "sending"
        stop = False
        for pk in list(due.filter(campaign=campaign).order_by("pk").values_list("pk", flat=True)):
            if budget <= 0 or time.monotonic() > deadline:
                out["bulk"], stop = "batch", True
                break
            # 보내기 직전마다 설정을 다시 읽는다(중간에 끄면 바로 멈춘다). 묶음 상태는 send_one이 잠금 안에서 다시 본다.
            current = config.bulk_settings()
            if not current["enabled"]:
                out["bulk"], stop = "off", True
                break
            result = send_one(pk, now, current["per_hour"])
            if result == "cap":
                out["bulk"], stop = "cap", True
                break
            count(result)
            if result in ("sent", "fail"):
                budget -= 1
        bulk_maybe_finish(campaign)
        if stop:
            break
    return out


# ── 담당자 묶음 알림 ────────────────────────────────────────────────────

def digest_items(start, end):
    """기준 시각 뒤부터 지금까지의 새 제출·재제출·철회 요청·결과 정정 요청(이력 기준).

    F3: 철회 요청 반려는 전용 이벤트(withdraw_declined)라 세지 않는다. 옮겨 온 옛 자료의 반려 이벤트(이전 단계 이름 +
    withdraw_declined=true)도 건너뛴다.
    """
    from .render import summary

    items = []
    for app in Application.objects.filter(updated__gte=start - timedelta(days=1)).order_by("pk"):
        n = 0
        for e in app.history or []:
            kind = str(e.get("type", ""))
            if kind not in ("submitted", "withdraw_requested", "correction_requested") or e.get("withdraw_declined"):
                continue
            if kind == "submitted":
                n += 1
            at = rules.event_time(e)
            if at and start < at <= end:
                what = (("resubmit" if n > 1 else "submit") if kind == "submitted"
                        else ("withdraw_request" if kind == "withdraw_requested" else "correction_request"))
                items.append({"id": app.pk, "receipt": app.receipt, "title": summary(app, "title")[:160], "kind": what,
                              "at": int(at.timestamp()), "state": app.state})
    items.sort(key=lambda item: (item["at"], item["id"]))
    return items


def digest_run(now=None):
    """정한 시각(KST)이 지나면 그날 한 번만 목록을 만들어 받는 주소마다 한 통씩 대기열에 넣는다(0건이면 「확인함」만 남긴다)."""
    now = now or timezone.now()
    s = config.notify_settings()
    if not s["digest"]:
        return "off"
    if not s["digest_to"]:
        return "no_recipients"  # 받는 주소가 없으면 그날 기록·기준 시각을 건드리지 않는다
    local = timezone.localtime(now)
    if local.strftime("%H:%M") < s["digest_time"]:
        return "early"
    day = local.date()
    if Digest.objects.filter(day=day).exists():
        return "done"
    try:
        with transaction.atomic():
            Counter.objects.get_or_create(name="digest_lock", defaults={"value": 0})
            Counter.objects.select_for_update().get(pk="digest_lock")
            if Digest.objects.filter(day=day).exists():
                return "done"
            cursor = config.digest_cursor()
            start = cursor if cursor and cursor > now - timedelta(days=7) else now - timedelta(days=1)
            start = min(start, now)
            items = digest_items(start, now)
            digest = Digest.objects.create(day=day, window_from=start, window_to=now, count=len(items), items=items,
                                           to_addr=s["digest_to"], status="queued" if items else "none", updated=now)
            if not items:
                config.set_digest_cursor(now)
                return "none"
            subject, body = digest_subject(len(items), local), digest_body(start, now, items)
            for address in s["digest_to"]:  # F7: 받는 주소마다 따로 한 통
                enqueue(Mail.DIGEST, to=address, subject=subject, body=body, digest=digest, now=now)
            return "queued"
    except IntegrityError:
        return "done"


def _digest_after(row, now):
    """묶음 알림 한 통의 결과를 그날 기록에 반영한다.

    F6: 기준 시각은 한 통이라도 나갔을 때 옮긴다. 받는 주소 전부가 3회 실패하면 「발송 실패」로 두고 기준 시각을 옮기지 않아,
    그 건들이 다음 날 목록에 다시 들어간다. 일부 주소만 실패하면 보낸 것으로 본다(실패한 주소는 대기열 기록에 남는다).
    """
    digest = Digest.objects.select_for_update().get(pk=row.digest_id)
    if row.status == Mail.SENT:
        if digest.status != "sent":
            digest.status, digest.updated = "sent", now
            digest.save()
        cursor = config.digest_cursor()
        if not cursor or cursor < digest.window_to:
            config.set_digest_cursor(digest.window_to)
    elif row.status == Mail.FAILED and digest.status == "queued":
        if not digest.mails.exclude(pk=row.pk).filter(status__in=[Mail.QUEUED, Mail.SENT]).exists():
            digest.status, digest.updated = "failed", now
            digest.save()


# ── 일괄 메일 ───────────────────────────────────────────────────────────

def bulk_states():
    labels = rules.state_labels()
    labels.pop("draft", None)
    return labels


def bulk_mask(email):
    email = str(email)
    at = email.rfind("@")
    if at < 0:
        return "" if email == "" else "***"
    local = email[:at]
    return local[:2 if len(local) > 2 else 1] + "***" + email[at:]


def bulk_rounds():
    """회차 선택지: 회차 설정 전(base), 설정 기록의 회차, 신청에 남은 회차 코드, 지금 회차, 보관 완료(회차 정보 없음)."""
    out = {"base": "회차 설정 전 (base)"}
    for entry in config.round_log():
        for key in ("round", "previous"):
            r = entry.get(key)
            if isinstance(r, dict) and r.get("id") and r["id"] != "base":
                out[str(r["id"])] = f'{r.get("name", "")} ({r["id"]})'
    for data in Application.objects.filter(data__has_key="_round").values_list("data", flat=True)[:5000]:
        code = re.sub(r"[^A-Za-z0-9_-]", "", str((data or {}).get("_round", "") or ""))
        if code != "" and code not in out:
            out[code] = code + " (이름 기록 없음)"
    r = config.current_round()
    if r and r["id"] != "base":
        out[str(r["id"])] = f'{r["name"]} ({r["id"]})'
    elif r:
        out["base"] = f'{r["name"]} (base)'
    out["_purged"] = "예전에 보관 완료된 신청 (회차 정보 없음)"
    return out


def bulk_app_round(app):
    data = app.data or {}
    if data.get("_purged") and not data.get("_round"):
        return "_purged"
    return rules.app_round(data)


def bulk_candidates(round_code, state):
    """조건(회차·상태)에 맞는 신청. 신청인 = 신청 계정. 계정이 없거나(탈퇴 포함) 이메일이 올바르지 않으면 email=''."""
    from .render import summary

    if state not in bulk_states():
        return {}
    items = {}
    for app in Application.objects.select_related("owner").filter(state=state).order_by("pk")[:5000]:
        code = bulk_app_round(app)
        if round_code != "" and code != round_code:
            continue
        purged = rules.is_purged(app)
        title = "" if purged else summary(app, "title")
        name = "" if purged else summary(app, "name")
        user = app.owner if app.owner and not app.owner.withdrawn_at else None
        email = user.email if user and sanitize.is_email(user.email) else ""
        if name == "" and user:
            name = user.display_name
        items[app.pk] = {"id": app.pk, "owner": app.owner_id or 0, "receipt": app.receipt if app.receipt != "" else f"#{app.pk}",
                         "title": title[:160], "name": name[:60], "email": email, "user": bool(user), "round": code, "purged": purged}
    return items


def bulk_people(items):
    """고른 신청을 받는 사람(주소)으로 묶는다. 같은 주소(대소문자 무시)는 한 사람·한 통. 주소 없는 신청은 따로 센다."""
    people, skipped = {}, []
    for item in items:
        if item["email"] == "":
            skipped.append(item)
            continue
        key = item["email"].lower()
        person = people.setdefault(key, {"uid": item["owner"], "email": item["email"], "name": item["name"], "ids": [],
                                         "receipts": [], "titles": []})
        if person["name"] == "" and item["name"] != "":
            person["name"] = item["name"]
        person["ids"].append(item["id"])
        person["receipts"].append(item["receipt"])
        if item["title"] != "" and item["title"] not in person["titles"]:
            person["titles"].append(item["title"])
    return list(people.values()), skipped


def bulk_clean_text(subject, body):
    subject = re.sub(r"[\r\n\t]+", " ", str(subject)).strip(sanitize.PHP_TRIM)
    body = str(body).replace("\r\n", "\n").replace("\r", "\n").strip(sanitize.PHP_TRIM)
    if subject == "":
        raise Refused("메일 제목을 적어 주세요.")
    if len(subject) > BULK_SUBJECT_MAX:
        raise Refused(f"메일 제목은 {BULK_SUBJECT_MAX}자 이내로 적어 주세요.")
    if body == "":
        raise Refused("메일 본문을 적어 주세요.")
    if len(body) > BULK_BODY_MAX:
        raise Refused(f"메일 본문은 {BULK_BODY_MAX:,}자 이내로 적어 주세요.")
    return subject, body


def bulk_resolve(round_code, state, ids):
    """화면에서 받은 조건·선택을 검사하고 받는 사람을 만든다(미리 보기와 최종 보내기에서 똑같이 쓴다)."""
    if state not in bulk_states():
        raise Refused("신청 상태를 다시 골라 주세요.")
    if round_code != "" and not re.match(r"\A[A-Za-z0-9_-]{1,40}\Z", round_code):
        raise Refused("회차를 다시 골라 주세요.")
    ids = sorted({int(i) for i in ids if int(i)})
    if not ids:
        raise Refused("받을 신청을 하나 이상 골라 주세요.")
    candidates = bulk_candidates(round_code, state)
    picked = [candidates[i] for i in ids if i in candidates]
    gone = len(ids) - len(picked)
    if gone:
        raise Refused(f"고른 신청 중 {gone}건이 지금 조건(회차·상태)에 맞지 않습니다. 신청 상태가 바뀌었을 수 있으니 받는 사람을 다시 골라 주세요.")
    people, skipped = bulk_people(picked)
    if not people:
        raise Refused("보낼 수 있는 받는 사람이 없습니다(고른 신청의 계정 이메일이 없거나 올바르지 않음).")
    if len(people) > BULK_PEOPLE_MAX:
        raise Refused(f"한 번에 {BULK_PEOPLE_MAX}명까지 보낼 수 있습니다. 나눠서 보내 주세요.")
    return {"ids": ids, "people": people, "skipped": skipped}


def bulk_preview(user, round_code, state, ids, subject, body):
    """1단계 → 2단계: 미리 보기(초안 저장). 아무것도 보내지 않는다."""
    subject, body = bulk_clean_text(subject, body)
    resolved = bulk_resolve(round_code, state, ids)
    token = secrets.token_hex(16)
    BulkDraft.objects.create(token=token, by=user, created=timezone.now(),
                             data={"round": round_code, "state": state, "ids": resolved["ids"], "subject": subject, "body": body,
                                   "n": len(resolved["people"]), "skipped": len(resolved["skipped"])})
    return token


def bulk_token_ok(token):
    return isinstance(token, str) and bool(re.match(r"\A[a-f0-9]{32}\Z", token))


def bulk_draft_mine(user, token):
    draft = BulkDraft.objects.filter(pk=token, by=user).first() if bulk_token_ok(token) else None
    return draft if draft and draft.created >= timezone.now() - timedelta(days=1) else None


def bulk_send(user, token, confirm, n):
    """3단계: 최종 보내기. 모든 조건을 다시 검사하고 같은 초안으로는 한 묶음만 만든다. (묶음, 새로 만들었는지)를 돌려준다."""
    if not bulk_token_ok(token):
        raise Refused("미리 보기 정보가 없습니다. 처음부터 다시 해 주세요.")
    existing = BulkCampaign.objects.filter(token=token).first()
    if existing:  # 두 번 누르거나 다시 보내도 같은 묶음으로 간다
        return existing, False
    try:
        with transaction.atomic():
            draft = BulkDraft.objects.select_for_update().filter(pk=token).first()
            if not draft or draft.by_id != user.pk or draft.created < timezone.now() - timedelta(days=1):
                raise Refused("미리 보기 정보가 없거나 기한(하루)이 지났습니다. 처음부터 다시 해 주세요.")
            d = draft.data
            if confirm != "1":
                raise Refused(f"「{int(d['n'])}명에게 보냅니다」 확인란에 체크해 주세요.")
            if n != str(int(d["n"])):
                raise Refused("확인한 받는 사람 수가 미리 보기와 다릅니다. 미리 보기를 다시 확인해 주세요.")
            if not config.bulk_settings()["enabled"]:
                raise Refused("「일괄 메일 보내기」 설정이 꺼져 있어 보내지 않았습니다. 받는 사람 고르기와 미리 보기는 할 수 있지만, 실제로 보내려면 "
                              "「설정」 탭에서 켠 뒤 다시 보내기를 눌러 주세요(지금 미리 보기는 하루 동안 유지됩니다).")
            subject, body = bulk_clean_text(d["subject"], d["body"])
            resolved = bulk_resolve(str(d["round"]), str(d["state"]), list(d["ids"]))
            if resolved["ids"] != [int(i) for i in d["ids"]]:
                raise Refused("고른 신청이 미리 보기와 다릅니다. 다시 골라 주세요.")
            if len(resolved["people"]) != int(d["n"]):
                raise Refused(f"미리 보기 뒤 받는 사람 수가 바뀌었습니다({int(d['n'])}명 → {len(resolved['people'])}명). 미리 보기를 다시 해 주세요.")
            now = timezone.now()
            campaign = BulkCampaign.objects.create(token=token, by=user, created=now, subject=subject, body=body,
                                                   filter={"round": d["round"], "state": d["state"], "plain": 1}, apps=len(resolved["ids"]),
                                                   n=len(resolved["people"]), skipped=len(resolved["skipped"]), status="queued",
                                                   updated=now)
            users = {u.pk: u for u in User.objects.filter(pk__in=[p["uid"] for p in resolved["people"]])}
            for i, person in enumerate(resolved["people"]):
                enqueue(Mail.BULK, user=users.get(person["uid"]), to=person["email"], subject=bulk_subject(subject, person),
                        body=bulk_body(body, person), campaign=campaign, now=now,
                        meta={"i": i + 1, "name": person["name"], "ids": person["ids"], "receipts": person["receipts"],
                              "titles": person["titles"]})
            draft.delete()
            return campaign, True
    except IntegrityError:  # 거의 동시에 들어온 다른 요청이 먼저 만들었으면 그 묶음으로 보낸다
        existing = BulkCampaign.objects.filter(token=token).first()
        if existing:
            return existing, False
        raise


def bulk_counts(campaign):
    counts = {Mail.QUEUED: 0, Mail.SENT: 0, Mail.FAILED: 0, Mail.SKIPPED: 0, Mail.CANCELLED: 0}
    for status in campaign.mails.values_list("status", flat=True):
        counts[status] = counts.get(status, 0) + 1
    return counts


def bulk_cancel(campaign, user):
    """남은 발송 중지. 아직 보내지 않은 받는 사람만 「중지함」이 된다. 이미 보낸 것은 그대로다."""
    now = timezone.now()
    if BulkCampaign.objects.filter(pk=campaign.pk, status="queued").update(status="cancelled", cancelled_by=user, cancelled_at=now,
                                                                            updated=now) != 1:
        return 0
    return campaign.mails.filter(status=Mail.QUEUED).update(status=Mail.CANCELLED, updated=now)


def bulk_maybe_finish(campaign):
    now = timezone.now()
    if campaign.mails.filter(status=Mail.QUEUED).exists():
        return False
    return BulkCampaign.objects.filter(pk=campaign.pk, status="queued").update(status="done", finished=now, updated=now) == 1


# ── 주기 정리 ───────────────────────────────────────────────────────────

def housekeeping(now=None):
    """지난 초안·시간 집계 지우기, 일괄 메일 받는 사람 가림, 알림 기록 정리. 설정이 꺼져 있어도 돈다."""
    now = now or timezone.now()
    BulkDraft.objects.filter(created__lt=now - timedelta(days=1)).delete()
    cut = "bulk_hour_" + timezone.localtime(now - timedelta(days=2)).strftime("%Y%m%d%H")
    Counter.objects.filter(name__startswith="bulk_hour_", name__lt=cut).delete()
    Counter.objects.filter(name__startswith="mail_hour_", name__lt=cut.replace("bulk_hour_", "mail_hour_")).delete()
    s = config.app_settings()
    keep = s["bulk_mask_days"]
    if keep > 0:  # 끝난 묶음의 받는 주소는 가린 값으로, 이름·과제명은 지운다. 한 번 돌 때 묶음 하나씩.
        campaign = (BulkCampaign.objects.filter(scrubbed__isnull=True, status__in=["done", "cancelled"],
                                                created__lt=now - timedelta(days=keep)).order_by("pk").first())
        if campaign:
            for row in campaign.mails.all():
                meta = dict(row.meta or {})
                meta.update(name="", titles=[], scrubbed=1)
                Mail.objects.filter(pk=row.pk).update(to=bulk_mask(row.to), user=None, meta=meta)
            BulkCampaign.objects.filter(pk=campaign.pk).update(scrubbed=now)
    return notice_log_cleanup(now)


def notice_log_cleanup(now=None):
    """알림 기록 정리(hpc_notice_log_cleanup): 설정 기간(0 = 지우지 않음)이 지난 끝난 기록을 지운다. 일괄 메일 행은 대상이 아니다.

    결과가 난 신청의 지금 버전 처리 상태 안내 기록은 남긴다(보관 절차가 확인한다. 보관은 M5).
    """
    now = now or timezone.now()
    days = config.app_settings()["notice_log_days"]
    if days <= 0:
        return 0
    cut = now - timedelta(days=days)
    n = 0
    rows = (Mail.objects.exclude(kind=Mail.BULK).filter(status__in=[Mail.SENT, Mail.FAILED, Mail.CANCELLED], updated__lt=cut)
            .select_related("application").order_by("pk")[:500])
    for row in rows:
        app = row.application
        if (row.kind in (Mail.STATUS, Mail.CORRECTION) and app and app.version == row.app_version
                and app.state in ("selected", "rejected", "withdrawn")):
            continue
        row.delete()
        n += 1
    for digest in Digest.objects.filter(status__in=["sent", "failed", "none"], updated__lt=cut).order_by("pk")[:500]:
        digest.delete()
        n += 1
    return n


def run(now=None):
    """5분 예약 작업 한 번: 정리 → 묶음 알림 만들기 → 대기열 보내기."""
    now = now or timezone.now()
    out = {}
    for name, step in (("cleanup", housekeeping), ("digest", digest_run)):
        try:
            out[name] = step(now)
        except Exception as error:  # noqa: BLE001 - 한 단계가 실패해도 다음 단계는 돈다(operations-cron.php와 같다)
            log.exception("hpc_send_mail %s", name)
            out[name] = "error:" + type(error).__name__
    out.update(send_due(now))
    return out


def settings_log(key):
    return list(SettingLog.objects.filter(key=key).select_related("by").order_by("-pk")[:config.LOG_KEEP])
