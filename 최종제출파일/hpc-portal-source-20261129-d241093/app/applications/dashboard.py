"""관리 화면 첫 쪽(/manage/)의 운영 대시보드에 넣을 값(결정 P021). **읽기만 한다** — 모델·상태·권한 규칙은 건드리지 않는다.

build(user, app_list)가 역할을 보고 그 사람에게 보일 것만 만든다. 역할 밖의 숫자는 계산하지도, 템플릿에 넘기지도 않는다.
  - 심사 담당 이상: 심사 대기, 보완·철회 요청
  - 내용 담당 이상: 답변 대기 Q&A (Q&A 답변 권한이 있는 역할)
  - 사이트 관리자: 신청서 보관, 예약 작업, 오늘 AI 챗봇 사용량, 담당자 메일함(설정돼 있을 때), 운영 경고
메뉴 묶음은 Django가 이미 그 사람의 권한으로 거른 목록(app_list)과 이용신청 운영 화면의 역할 규칙에서만 만든다.
값을 읽다 오류가 나도 첫 쪽은 그린다(그 칸만 빠진다).
"""
import logging
from datetime import datetime, timezone

from django.db.models import Count

from accounts import roles

from . import ops, rules
from .models import Application, Archive

log = logging.getLogger(__name__)
REVIEW_STATES = ["submitted", "received", "review", "committee"]
REQUEST_STATES = ["needs_revision", "withdraw_requested"]
ARCHIVE_DONE, ARCHIVE_TROUBLE = ["purged", "cancelled"], ["needs_admin", "export_failed"]
STATUS_URL, QNA_URL, ARCHIVE_URL, OPS_URL, USAGE_URL = "/application-status/", "/manage/qna/question/?status=unanswered", "/manage/hpc/archive/", "/manage/hpc/operations/", "/manage/chat/usage/"

# 메뉴 묶음: (묶음 이름, [(앱, 모델)])
GROUPS = [
    ("글·문의", [("content", "notice"), ("content", "event"), ("content", "banner"), ("content", "faq"), ("content", "faqcategory"), ("content", "image"), ("qna", "question"),
               ("forum", "forumpost"), ("forum", "forumcomment")]),
    ("회원·권한", [("accounts", "user"), ("accounts", "iprule"), ("forum", "forumsuspension"), ("forum", "forumsuspensionlog"), ("auth", "group")]),
    ("시스템", [("chat", "usage"), ("core", "securityevent")]),
]
REVIEWER_LINKS = [("신청현황 (전체 신청·처리)", STATUS_URL), ("신청 알림 기록", "/manage/hpc/notice-log/")]
ADMIN_REVIEW_LINKS = [("접수 기간(회차)", "/manage/hpc/intake-round/"), ("신청서 양식", "/manage/hpc/templates/"),
                      ("사유·알림 설정", "/manage/hpc/notify-settings/"), ("신청 운영 설정", "/manage/hpc/app-settings/")]
MAIL_URL = "/manage/hpc/mail/"
ADMIN_SYSTEM_LINKS = [("HPC 운영 점검", OPS_URL), ("신청서 보관", ARCHIVE_URL), ("일괄 메일", "/manage/hpc/bulk-mail/"), ("담당자 메일함", MAIL_URL)]


def _safe(build):
    """칸 하나를 만든다. 읽다 실패하면 그 칸만 뺀다."""
    try:
        return build()
    except Exception:  # noqa: BLE001 - 첫 쪽은 어떤 경우에도 그린다
        log.exception("대시보드 값을 읽지 못했다")
        return None


def _state_card(key, label, states, counts):
    parts = [{"state": state, "label": rules.state_label(state), "count": counts.get(state, 0)} for state in states]
    total = sum(part["count"] for part in parts)
    return {"key": key, "label": label, "value": total, "url": STATUS_URL, "tone": "attention" if total else "", "parts": parts}


def _review_cards():
    counts = dict(Application.objects.values_list("state").annotate(n=Count("pk")))
    return [_state_card("review", "심사 대기", REVIEW_STATES, counts), _state_card("requests", "보완·철회 요청", REQUEST_STATES, counts)]


def _qna_card():
    from qna.models import VISIBLE, Question

    waiting = Question.objects.filter(status=VISIBLE, answer="").count()
    return {"key": "qna", "label": "답변 대기 Q&A", "value": waiting, "url": QNA_URL, "tone": "attention" if waiting else ""}


def _archive_card():
    rows = dict(Archive.objects.values_list("state").annotate(n=Count("pk")))
    trouble = sum(rows.get(state, 0) for state in ARCHIVE_TROUBLE)
    waiting = sum(n for state, n in rows.items() if state not in ARCHIVE_DONE + ARCHIVE_TROUBLE)
    return {"key": "archive", "label": "신청서 보관", "value": waiting, "unit": "건 진행 중", "url": ARCHIVE_URL,
            "tone": "bad" if trouble else "", "note": f"확인 필요 {trouble}건" if trouble else "확인 필요 없음"}


def _age(moment):
    minutes = int((datetime.now(timezone.utc) - moment).total_seconds() // 60)
    return "방금" if minutes < 1 else f"{minutes}분 전" if minutes < 120 else f"{minutes // 60}시간 전"


def _cron_card(warnings):
    last = ops.last_ok("tick")
    note = f"5분 작업 {_age(last)}" if last else "5분 작업 기록 없음"
    if warnings:
        return {"key": "cron", "label": "예약 작업", "value": "경고", "unit": f"{len(warnings)}건", "url": OPS_URL, "tone": "bad", "note": note}
    return {"key": "cron", "label": "예약 작업", "value": "정상", "url": OPS_URL, "tone": "ok", "note": note}


def _chat_card():
    from chat import service
    from chat.models import Usage

    row = Usage.objects.filter(day=service.seoul_day()).first()
    calls = row.calls if row else 0
    tokens = (row.input_tokens + row.output_tokens) if row else 0
    return {"key": "chat", "label": "오늘 AI 챗봇", "value": calls, "unit": f"/ {service.daily_limit()}건", "url": USAGE_URL, "tone": "",
            "note": f"토큰 {tokens:,}" + (f" · 연결 실패 {row.failures}" if row and row.failures else "")}


def _mail_card():
    """담당자 메일함(P022): 안 읽은 메일 수와 마지막 동기화. 메일함 설정이 없으면 칸을 내지 않는다."""
    from staffmail import conf, sync
    from staffmail.models import MailMessage, MailSyncState

    if not conf.configured():
        return None
    unread = MailMessage.objects.filter(direction=MailMessage.IN, box=MailMessage.INBOX, seen=False).count()
    state = MailSyncState.objects.filter(folder=sync.FOLDER).first()
    stale = bool(sync.warnings())
    note = f"동기화 {_age(state.last_ok)}" if state and state.last_ok else "동기화 기록 없음"
    return {"key": "mail", "label": "담당자 메일함", "value": unread, "unit": "통 안 읽음", "url": MAIL_URL,
            "tone": "bad" if stale else "attention" if unread else "", "note": note}


def _mail_send_warnings():
    """보낸 메일 실패·멈춤 경고(P027): 글자와 그 목록 주소. 예약 작업 경고(글자만)와 함께 맨 위에 낸다."""
    from staffmail import sync

    return sync.send_warnings()


def _mail_unread():
    """메뉴의 「담당자 메일함」 옆 배지(P027): 받은편지함의 안 읽은 메일 수. 메일함 설정이 없거나 0이면 내지 않는다."""
    from staffmail import conf
    from staffmail.models import MailMessage

    if not conf.configured():
        return None
    return MailMessage.objects.filter(direction=MailMessage.IN, box=MailMessage.INBOX, seen=False).count() or None


def _model_links(app_list):
    """app_list(권한으로 거른 것)를 (앱, 모델) → 링크로."""
    found = {}
    for app in app_list or []:
        for model in app.get("models", []):
            url = model.get("admin_url")
            if url:
                found[(app["app_label"], model["object_name"].lower())] = {"label": model["name"], "url": url, "add_url": model.get("add_url") or ""}
    return found


def _groups(user, app_list):
    links = _model_links(app_list)
    groups = []
    review = [{"label": label, "url": url, "add_url": ""} for label, url in (REVIEWER_LINKS if roles.is_reviewer(user) else [])]
    if roles.is_site_admin(user):
        review += [{"label": label, "url": url, "add_url": ""} for label, url in ADMIN_REVIEW_LINKS]
    if review:
        groups.append({"title": "이용신청·심사", "links": review})
    used = set()
    for title, wanted in GROUPS:
        items = [links[key] for key in wanted if key in links]
        used.update(key for key in wanted if key in links)
        if title == "시스템" and roles.is_site_admin(user):
            items = [{"label": label, "url": url, "add_url": "", "badge": _safe(_mail_unread) if url == MAIL_URL else None}
                     for label, url in ADMIN_SYSTEM_LINKS] + items
        if items:
            groups.append({"title": title, "links": items})
    rest = [link for key, link in links.items() if key not in used]
    if rest:
        groups.append({"title": "그 밖", "links": rest})
    return groups


def build(user, app_list):
    """{"warnings": […], "todo": [카드…], "system": [카드…], "groups": [묶음…]}"""
    data = {"warnings": [], "todo": [], "system": [], "groups": _safe(lambda: _groups(user, app_list)) or []}
    if roles.is_reviewer(user):
        data["todo"] += _safe(_review_cards) or []
    if roles.is_content_editor(user):
        data["todo"] += [card for card in [_safe(_qna_card)] if card]
    if roles.is_site_admin(user):
        warnings = _safe(ops.warnings) or []
        data["warnings"] = warnings + (_safe(_mail_send_warnings) or [])
        data["system"] = [card for card in (_safe(_archive_card), _safe(lambda: _cron_card(warnings)), _safe(_chat_card), _safe(_mail_card)) if card]
    return data
