"""담당자 메일함 화면(/manage/hpc/mail/…, 결정 P022). 사이트 관리자만 연다.

- /manage/ 아래 주소라 담당자 계정이 아니면 미들웨어가 먼저 돌려보낸다. 여기서는 역할(사이트 관리자)을 본다 — 아니면 403.
- 받은 메일은 5분 작업이 가져다 둔 것을 읽는다. 웹 요청에서 메일 서버에 연결하는 것은 보내기(SMTP, send.py)와
  「지금 새로고침」(IMAP, P027 — 30초 쿨다운, 잇달아 실패해 쉬는 중이면 연결하지 않는다)뿐이다.
- 본문은 글자로만 낸다(자동 이스케이프, 줄바꿈만). HTML 메일도 글자로 바꿔 둔 것이다. 본문 속 주소를 링크로 만들지 않는다.
- 첨부는 검사를 통과한 것만, 내려받기로만 준다(브라우저가 열어 보지 못하게 종류를 고정하고 nosniff를 붙인다).
- 상태를 바꾸는 일(읽음·보관·휴지통·보내기·다시 보내기)은 모두 POST다. 모든 응답은 캐시 금지다.
"""
from functools import wraps
from urllib.parse import quote, urlencode

from django.contrib import admin, messages
from django.db.models import Count, Q
from django.http import FileResponse, HttpResponseNotAllowed
from django.shortcuts import render
from django.utils import timezone

from accounts import roles
from accounts.access import no_cache, redirect_no_cache

from . import actions, conf, send, sync
from .models import MailAttachment, MailMessage, MailSyncState

HOME, SENT = "/manage/hpc/mail/", "/manage/hpc/mail/sent/"
PER_PAGE = 30
DENIED = "담당자 메일함은 사이트 관리자만 볼 수 있습니다."
BOXES = [(MailMessage.INBOX, "받은편지함"), (MailMessage.ARCHIVE, "보관"), (MailMessage.TRASH, "휴지통")]
NOTES = {"too_large": "메일이 너무 커서 본문과 첨부를 가져오지 않았습니다. 웹메일에서 확인해 주세요.", "parse_failed": "메일을 해석하지 못했습니다. 웹메일에서 확인해 주세요.",
         "html_only": "HTML 메일을 글자로 바꿔 보여 줍니다(그림·서식·링크는 빠집니다)."}
SKIPPED = {"extension": "허용하지 않는 종류", "too_large": "10MB 초과", "too_many": "첨부가 너무 많음"}
SCAN_LABELS = {"queued": "검사 대기", "clean": "검사 통과", "blocked": "차단됨", "error": "검사 오류", "skipped": "저장 안 함"}
OUT_FILE_LABEL = "보낸 첨부"
FLAGS = {"read": {"seen": True}, "unread": {"seen": False}, "archive": {"box": MailMessage.ARCHIVE}, "inbox": {"box": MailMessage.INBOX}}
FLAG_DONE = {"read": "읽음으로 표시했습니다.", "unread": "안 읽음으로 표시했습니다.", "archive": "보관으로 옮겼습니다.", "trash": "휴지통으로 옮겼습니다.",
             "inbox": "받은편지함으로 되돌렸습니다.", "restore": "휴지통에서 되돌렸습니다."}
# 일괄 처리(P027): 목록마다 쓸 수 있는 동작. 「delete」는 확인 화면을 한 번 거친다.
BULK_OPS = {"inbox": ["read", "unread", "archive", "trash"], "archive": ["read", "unread", "inbox", "trash"], "out": ["trash"],
            MailMessage.TRASH: ["restore", "delete"]}
BULK_LABELS = {"read": "읽음으로", "unread": "안 읽음으로", "archive": "보관", "inbox": "받은편지함으로", "trash": "휴지통으로", "restore": "복원",
               "delete": "완전 삭제"}
BULK_DONE = {"read": "{}통을 읽음으로 표시했습니다.", "unread": "{}통을 안 읽음으로 표시했습니다.", "archive": "{}통을 보관으로 옮겼습니다.",
             "inbox": "{}통을 받은편지함으로 옮겼습니다.", "trash": "{}통을 휴지통으로 옮겼습니다.", "restore": "{}통을 되돌렸습니다.",
             "delete": "{}통을 완전히 지웠습니다."}


def _page(request, title, context, status=200):
    context = {**admin.site.each_context(request), "title": title, "mailbox": conf.address(), "configured": conf.configured(), **context}
    return no_cache(render(request, "staffmail/page.html", context, status=status))


def gate(*methods):
    allowed = set(methods) | ({"HEAD"} if "GET" in methods else set())

    def decorate(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not roles.is_site_admin(request.user):
                return _page(request, "권한 없음", {"mode": "denied", "denied": DENIED}, 403)
            if request.method not in allowed:
                return no_cache(HttpResponseNotAllowed(sorted(allowed)))
            return no_cache(view(request, *args, **kwargs))

        return wrapper

    return decorate


def _int(value):
    value = value.strip() if isinstance(value, str) else ""
    return int(value[:9]) if value.isascii() and value.isdigit() else 0


def _when(moment):
    return timezone.localtime(moment).strftime("%Y-%m-%d %H:%M")


def _status():
    """동기화 상태 한 줄(목록 위에 낸다)."""
    state = MailSyncState.objects.filter(folder=sync.FOLDER).first()
    if not conf.configured():
        return "메일함 설정이 없습니다. 환경 파일에 메일함 계정을 넣으면 5분마다 새 메일을 가져옵니다."
    if not conf.live():
        return "개발 모드에서는 메일 서버에 연결하지 않습니다."
    if state is None or state.last_ok is None:
        return "아직 동기화한 적이 없습니다. 다음 5분 작업에서 가져옵니다."
    text = f"마지막 동기화 {_when(state.last_ok)}"
    if state.error_code:
        text += f" · 최근 오류: {sync.ERROR_LABELS.get(state.error_code, state.error_code)}"
    return text


def _filters(request):
    """목록 거름 값: (box, 검색어, only)."""
    box = request.GET.get("box", MailMessage.INBOX)
    if box not in dict(BOXES):
        box = MailMessage.INBOX
    return box, request.GET.get("q", "").strip()[:100], request.GET.get("only", "")


def _query(box="", keyword="", only="", **more):
    """목록 주소 뒤의 ?…(비어 있는 값은 뺀다)."""
    pairs = {k: v for k, v in (("box", box if box != MailMessage.INBOX else ""), ("q", keyword), ("only", only), *more.items()) if v}
    return "?" + urlencode(pairs) if pairs else ""


def _list_url(direction, box, keyword="", only=""):
    if direction == MailMessage.OUT and box != MailMessage.TRASH:
        return SENT + _query("", keyword, only)
    return HOME + _query(box, keyword, only)


REPLY_STATES = {MailMessage.SENT: "답장 완료", MailMessage.FAILED: "답장 실패", MailMessage.SENDING: "답장 보내는 중"}


def _mark(mark):
    """답장 표시 한 줄: {"label", "who", "when", "sent"}."""
    if not mark:
        return None
    return {"label": REPLY_STATES.get(mark["state"], "답장"), "who": mark["who"], "when": _when(mark["when"]), "sent": mark["state"] == MailMessage.SENT,
            "pk": mark["pk"]}


def unread_count():
    return MailMessage.objects.filter(direction=MailMessage.IN, box=MailMessage.INBOX, seen=False).count()


def _listing(request, direction):
    box, keyword, only = _filters(request)
    if direction == MailMessage.OUT:
        box = ""
    rows = actions.filtered(direction, box, keyword, only)
    total = rows.count()
    last = max(1, -(-total // PER_PAGE))
    number = min(last, max(1, _int(request.GET.get("page")) or 1))
    offset = (number - 1) * PER_PAGE
    shown = rows.annotate(files=Count("attachments")).order_by("-date", "-pk")[offset:offset + PER_PAGE]
    shown = list(shown)
    marks = actions.reply_marks([m.pk for m in shown if m.direction == MailMessage.IN])
    items = []
    for m in shown:
        outgoing = m.direction == MailMessage.OUT
        who = ("받는 사람: " + m.to_text if box == MailMessage.TRASH else m.to_text) if outgoing else (m.from_name or m.from_addr)
        items.append({"pk": m.pk, "who": who, "address": m.from_addr, "subject": m.subject or "(제목 없음)", "date": _when(m.date),
                      "seen": m.seen or outgoing, "files": m.files, "state": m.state, "outgoing": outgoing,
                      "state_label": send.STATE_LABELS.get(m.state, ""), "note": m.note, "replied": _mark(marks.get(m.pk))})
    pages = [{"n": n, "active": n == number, "href": _query(box, keyword, only, page=n)} for n in range(1, last + 1)] if last > 1 else []
    where = "out" if direction == MailMessage.OUT else box
    return _page(request, "보낸 메일" if direction == MailMessage.OUT else "담당자 메일함", {
        "mode": "list", "direction": direction, "items": items, "total": total, "pages": pages, "box": box, "boxes": BOXES, "keyword": keyword,
        "only": only, "unread": unread_count(), "status": _status(), "where": where,
        "bulk_ops": [(op, BULK_LABELS[op]) for op in BULK_OPS[where]], "carry": _query("", keyword, only)})


@gate("GET")
def inbox(request):
    return _listing(request, MailMessage.IN)


@gate("GET")
def sent(request):
    return _listing(request, MailMessage.OUT)


def _missing(request, what="메일"):
    return _page(request, "찾을 수 없음", {"mode": "denied", "denied": f"{what}을 찾을 수 없습니다.", "back": HOME}, 404)


def _people(address):
    """그 주소와 같은 이메일의 회원·신청(참고용 — 보낸 사람 주소는 꾸밀 수 있다)."""
    from accounts.models import User
    from applications.models import Application

    address = (address or "").strip().lower()
    if "@" not in address:
        return {"members": [], "applications": []}
    members = list(User.objects.filter(email__iexact=address).order_by("pk")[:5])
    apps = list(Application.objects.filter(owner__in=members).order_by("-pk")[:5]) if members else []
    return {"members": [{"label": m.display_name, "url": f"/manage/accounts/user/{m.pk}/change/"} for m in members],
            "applications": [{"label": a.receipt or f"작성 중 #{a.pk}", "url": f"/application-status/?view=detail&id={a.pk}"} for a in apps]}


@gate("GET")
def message(request, pk):
    mail = MailMessage.objects.filter(pk=pk).first()
    if mail is None:
        return _missing(request)
    files = [{"pk": a.pk, "name": a.name, "size": a.size, "state": a.state,
              "label": OUT_FILE_LABEL if a.result == "outgoing" else SCAN_LABELS.get(a.state, a.state),
              "reason": SKIPPED.get(a.result, "") if a.state == MailAttachment.SKIPPED else "", "ready": a.state == MailAttachment.CLEAN}
             for a in mail.attachments.all()]
    incoming = mail.direction == MailMessage.IN
    _box, keyword, only = _filters(request)
    newer, older = actions.neighbours(mail, keyword, only)
    direction, box = actions.place(mail)
    return _page(request, mail.subject or "(제목 없음)", {
        "newer": newer, "older": older, "carry": _query("", keyword, only), "in_trash": mail.box == MailMessage.TRASH,
        "replied": _mark(actions.reply_marks([mail.pk]).get(mail.pk)) if incoming else None,
        "parent_gone": mail.parent_id is None and bool(mail.in_reply_to) and not incoming,
        "mode": "message", "mail": mail, "incoming": incoming, "date": _when(mail.date), "files": files, "note": NOTES.get(mail.note, ""),
        "people": _people(mail.from_addr) if incoming else {"members": [], "applications": []},
        "parent": mail.parent, "replies": list(mail.replies.order_by("date")[:20]), "state_label": send.STATE_LABELS.get(mail.state, ""),
        "error_label": send.ERROR_LABELS.get(mail.error_code, mail.error_code), "can_reply": incoming and bool(mail.from_addr) and conf.configured(),
        "can_retry": send.can_retry(mail) and conf.configured() and mail.box != MailMessage.TRASH,
        "can_delete": actions.deletable(MailMessage.objects.filter(pk=mail.pk)).exists(), "back": _list_url(direction, box, keyword, only)})


@gate("POST")
def flag(request, pk):
    mail = MailMessage.objects.filter(pk=pk).first()
    if mail is None:
        return _missing(request)
    op = request.POST.get("op", "")
    one = MailMessage.objects.filter(pk=mail.pk)
    if op == "trash":
        actions.to_trash(one)
    elif op == "restore":
        actions.restore(one)
    elif op in FLAGS and mail.direction == MailMessage.IN:
        change = dict(FLAGS[op])
        if "box" in change:   # 휴지통에서 받은편지함·보관으로 바로 옮기면 휴지통 표시를 지운다
            change.update(prev_box="", trashed_at=None)
        one.update(**change)
    else:
        return _page(request, "안내", {"mode": "denied", "denied": "알 수 없는 동작입니다.", "back": f"{HOME}{pk}/"}, 400)
    messages.success(request, FLAG_DONE[op])
    if request.POST.get("next", "") == "list":
        direction, box = actions.place(mail)
        return redirect_no_cache(_list_url(direction, box))
    return redirect_no_cache(f"{HOME}{pk}/")


# ── 완전 삭제·일괄 처리(P027) ───────────────────────────────────────────

def _confirm(request, title, rows, action, back, ids=()):
    """완전 삭제 확인 화면(스크립트 없이 서버가 그린다)."""
    shown = list(rows.order_by("-date", "-pk")[:10])
    return _page(request, title, {"mode": "confirm", "action": action, "ids": list(ids), "count": rows.count(), "back": back, "shown": [
        {"subject": m.subject or "(제목 없음)", "who": m.to_text if m.direction == MailMessage.OUT else (m.from_name or m.from_addr), "date": _when(m.date)}
        for m in shown]})


@gate("GET", "POST")
def delete(request, pk):
    if not MailMessage.objects.filter(pk=pk).exists():
        return _missing(request)
    one = actions.deletable(MailMessage.objects.filter(pk=pk))
    if not one.exists():
        return _page(request, "안내", {"mode": "denied", "denied": "휴지통에 있는 메일만 완전히 지울 수 있습니다. 「보내는 중」에 멈춘 메일은 지울 수 없습니다.",
                                      "back": f"{HOME}{pk}/"}, 400)
    if request.method != "POST" or request.POST.get("confirm") != "1":
        return _confirm(request, "완전 삭제", one, f"{HOME}{pk}/delete/", f"{HOME}{pk}/")
    done = actions.hard_delete(one, request.user)
    messages.success(request, BULK_DONE["delete"].format(done))
    return redirect_no_cache(HOME + _query(MailMessage.TRASH))


@gate("GET", "POST")
def empty_trash(request):
    trash = HOME + _query(MailMessage.TRASH)
    rows = actions.deletable(MailMessage.objects.all())
    if request.method != "POST" or request.POST.get("confirm") != "1":
        if not rows.exists():
            return _page(request, "안내", {"mode": "denied", "denied": "휴지통에 지울 수 있는 메일이 없습니다.", "back": trash}, 400)
        return _confirm(request, "휴지통 비우기", rows, f"{HOME}trash/empty/", trash)
    done = actions.empty_trash(request.user)
    messages.success(request, BULK_DONE["delete"].format(done))
    return redirect_no_cache(trash)


def _ids(request):
    found = []
    for value in request.POST.getlist("ids")[:actions.BULK_MAX + 1]:
        number = _int(value)
        if number and number not in found:
            found.append(number)
    return found


@gate("POST")
def bulk(request):
    """목록에서 고른 메일을 한꺼번에. 고른 번호가 그 목록에 실제로 있는 것만 처리한다."""
    where = request.POST.get("where", "")
    if where == "out":
        direction, box = MailMessage.OUT, ""
    else:
        direction, box = MailMessage.IN, (where if where in dict(BOXES) else MailMessage.INBOX)
    back = _list_url(direction, box)
    op, ids = request.POST.get("op", ""), _ids(request)
    if op not in BULK_OPS["out" if direction == MailMessage.OUT else box]:
        return _page(request, "안내", {"mode": "denied", "denied": "이 목록에서 쓸 수 없는 동작입니다.", "back": back}, 400)
    if len(ids) > actions.BULK_MAX:
        return _page(request, "안내", {"mode": "denied", "denied": f"한 번에 {actions.BULK_MAX}통까지 처리할 수 있습니다.", "back": back}, 400)
    if not ids:
        messages.warning(request, "고른 메일이 없습니다.")
        return redirect_no_cache(back)
    rows = actions.filtered(direction, box).filter(pk__in=ids)
    if op == "delete":
        rows = actions.deletable(rows)
        if request.POST.get("confirm") != "1":
            if not rows.exists():
                return _page(request, "안내", {"mode": "denied", "denied": "지울 수 있는 메일이 없습니다.", "back": back}, 400)
            return _confirm(request, "완전 삭제", rows, f"{HOME}bulk/", back, ids=rows.values_list("pk", flat=True))
        done = actions.hard_delete(rows, request.user)
    elif op == "trash":
        done = actions.to_trash(rows)
    elif op == "restore":
        done = actions.restore(rows)
    else:
        change = dict(FLAGS[op])
        if "box" in change:
            change.update(prev_box="", trashed_at=None)
        done = rows.update(**change)
    messages.success(request, BULK_DONE[op].format(done))
    return redirect_no_cache(back)


def _download_name(name):
    """내려받기 이름: 따옴표·줄바꿈·경로 글자를 빼고, 한글은 RFC 5987 모양으로."""
    safe = "".join(ch for ch in name if ch.isprintable() and ch not in '"\\/:*?<>|').strip(". ")[:150] or "attachment"
    ascii_name = safe.encode("ascii", "replace").decode().replace("?", "_")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(safe)}"


@gate("GET")
def attachment(request, pk):
    row = MailAttachment.objects.select_related("message").filter(pk=pk).first()
    if row is None:
        return _missing(request, "첨부")
    if row.state != MailAttachment.CLEAN:
        return _page(request, "안내", {"mode": "denied", "denied": f"이 첨부는 내려받을 수 없습니다({SCAN_LABELS.get(row.state, row.state)}). 검사를 통과한 첨부만 내려받을 수 있습니다.",
                                      "back": f"{HOME}{row.message_id}/"}, 403)
    path = sync.file_path(row)
    try:
        handle = open(path, "rb") if path else None
    except OSError:
        handle = None
    if handle is None:
        return _missing(request, "첨부 파일")
    response = FileResponse(handle, content_type="application/octet-stream")
    response["Content-Disposition"] = _download_name(row.name)
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Length"] = str(row.size)
    return response


# ── 쓰기·답장 ────────────────────────────────────────────────────────────

def _compose_page(request, values, *, parent=None, error="", status=200):
    replied = _mark(actions.reply_marks([parent.pk]).get(parent.pk)) if parent else None
    return _page(request, "답장" if parent else "새 메일", {
        "mode": "compose", "values": values, "parent": parent, "error": error, "token": values.get("token") or send.new_token(), "replied": replied,
        "from_text": send.from_header(), "limits": {"subject": send.SUBJECT_MAX, "body": send.BODY_MAX, "to": send.TO_MAX, "files": send.FILE_COUNT,
                                                     "file_mb": send.FILE_MAX // (1024 * 1024), "total_mb": send.FILES_TOTAL // (1024 * 1024)},
        "file_accept": ",".join("." + ext for ext in send.FILE_EXT), "file_ext": ", ".join(send.FILE_EXT)}, status)


def _not_configured(request):
    return _page(request, "안내", {"mode": "denied", "denied": "메일함 설정이 없어 메일을 보낼 수 없습니다.", "back": HOME}, 400)


def _posted(request):
    return {name: request.POST.get(name, "") for name in ("to", "cc", "subject", "body", "token")}


@gate("GET", "POST")
def compose(request):
    if not conf.configured():
        return _not_configured(request)
    if request.method != "POST":
        return _compose_page(request, send.compose_defaults())
    return _send(request, _posted(request), None)


@gate("GET", "POST")
def reply(request, pk):
    parent = MailMessage.objects.filter(pk=pk, direction=MailMessage.IN).first()
    if parent is None:
        return _missing(request)
    if not conf.configured():
        return _not_configured(request)
    if request.method != "POST":
        return _compose_page(request, send.reply_defaults(parent), parent=parent)
    return _send(request, _posted(request), parent)


def _send(request, values, parent):
    try:
        mail = send.send(request.user, values, parent, files=request.FILES.getlist("files"))
    except send.Refused as error:
        return _compose_page(request, values, parent=parent, error=error.message, status=error.status)
    if mail.state == MailMessage.SENT:
        messages.success(request, "메일을 보냈습니다.")
    else:
        after = "보낸 메일에서 다시 보낼 수 있습니다." if send.can_retry(mail) else send.NO_RETRY.get(mail.error_code, "")
        messages.error(request, f"메일을 보내지 못했습니다({send.ERROR_LABELS.get(mail.error_code, mail.error_code)}). {after}".rstrip())
    return redirect_no_cache(f"{HOME}{mail.pk}/")


@gate("POST")
def retry(request, pk):
    mail = MailMessage.objects.filter(pk=pk, direction=MailMessage.OUT).first()
    if mail is None:
        return _missing(request)
    try:
        mail = send.retry(request.user, mail)
    except send.Refused as error:
        return _page(request, "안내", {"mode": "denied", "denied": error.message, "back": f"{HOME}{pk}/"}, error.status)
    if mail.state == MailMessage.SENT:
        messages.success(request, "메일을 보냈습니다.")
    else:
        messages.error(request, f"메일을 보내지 못했습니다({send.ERROR_LABELS.get(mail.error_code, mail.error_code)}).")
    return redirect_no_cache(f"{HOME}{mail.pk}/")


# ── 지금 새로고침(P027) ─────────────────────────────────────────────────

SYNC_DONE = {"ok": "새 메일 {fetched}통을 가져왔습니다.", "busy": "지금 다른 동기화가 돌고 있습니다. 잠시 뒤 목록을 다시 열어 주세요.",
             "waiting": "메일 서버 연결이 잇달아 실패해({error}) 메일 서버의 계정 잠금을 피하려고 잠시 쉬는 중입니다. 약 {minutes}분 뒤에 다시 시도합니다.",
             "failed": "동기화하지 못했습니다({error}).",
             "off": "메일함 설정이 없거나 개발 모드라 메일 서버에 연결하지 않습니다."}


@gate("POST")
def sync_now(request):
    """5분 작업을 기다리지 않고 한 번 가져온다. 사이트 전체에서 30초에 한 번, 5분 작업과 같은 잠금 파일.
    잇달아 실패해 쉬는 중(물러서기)이면 연결하지 않고 남은 시간을 알린다."""
    if not conf.live():
        messages.info(request, SYNC_DONE["off"])
        return redirect_no_cache(HOME)
    if sync.backoff_minutes_left():   # 쉬는 중이면 연결하지 않고(물러서기 시각도 밀지 않는다) 언제 다시 하는지 알린다
        result = {"mailbox": "waiting", "error": getattr(MailSyncState.objects.filter(folder=sync.FOLDER).first(), "error_code", "")}
    elif not sync.manual_allowed():
        messages.warning(request, f"방금 동기화했습니다. {sync.MANUAL_COOLDOWN}초 뒤에 다시 눌러 주세요.")
        return redirect_no_cache(HOME)
    else:
        result = sync.run(manual=True)
    kind = result.get("mailbox", "failed")
    text = SYNC_DONE.get(kind, SYNC_DONE["failed"]).format(fetched=result.get("fetched", 0), minutes=max(1, sync.backoff_minutes_left()),
                                                         error=sync.ERROR_LABELS.get(result.get("error", ""), result.get("error", "")))
    if kind == "ok" and result.get("left"):
        text += f" 남은 {result['left']}통은 다음 5분 작업에서 가져옵니다."
    (messages.success if kind == "ok" else messages.warning)(request, text)
    return redirect_no_cache(HOME)


# ── 서명(P027) ───────────────────────────────────────────────────────────

@gate("GET", "POST")
def signature(request):
    """새 메일·답장 본문 아래에 미리 넣어 줄 서명. 바꿀 때마다 설정 변경 기록(SettingLog)에 남는다(글자 수만)."""
    error, text = "", send.signature()
    if request.method == "POST":
        text = request.POST.get("signature", "")
        try:
            send.save_signature(text, request.user)
        except send.Refused as refused:
            error = refused.message
        else:
            messages.success(request, "서명을 저장했습니다." if text.strip() else "서명을 지웠습니다.")
            return redirect_no_cache(HOME + "signature/")
    return _page(request, "서명", {"mode": "signature", "signature": text, "error": error, "limit": send.SIGNATURE_MAX}, 400 if error else 200)
