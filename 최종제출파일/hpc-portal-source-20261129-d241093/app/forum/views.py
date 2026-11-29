"""이용자 포럼 화면(/forum/…, 결정 P019).

모든 화면이 gate()를 거친다: 포럼 꺼짐 → 없는 주소, 비로그인 → 로그인 화면(쓰기 요청은 403), 이메일 미확인 → 가입 화면,
자격 없음 → 403 안내(글·댓글·글 수를 전혀 내지 않는다). 글·댓글을 찾는 일은 그 뒤에 한다 — 자격 없는 사람에게는 있는 글 번호와
없는 글 번호가 똑같이 403이다. 모든 응답에 캐시 금지(no-store)와 검색 제외를 붙인다.
쓰기는 POST만 받고, 끝나면 다른 주소로 넘긴다(새로고침으로 두 번 등록되지 않게). 읽기 판정은 access.py, 쓰기 규칙은 service.py.
"""
from functools import wraps
from urllib.parse import urlencode

from django.contrib import messages
from django.db.models import Count, Q
from django.http import HttpResponseNotAllowed
from django.shortcuts import render
from django.utils import timezone

from accounts.access import JOIN, login_url, no_cache, redirect_no_cache
from core import pages, texts

from . import access, service
from .models import HIDDEN, VISIBLE

PER_PAGE = 10
TARGETS = [("", "전체"), ("title", "제목"), ("content", "내용"), ("author", "작성자")]
HOME = "/forum/"
MSG_LOGIN = "로그인이 필요합니다."


def _page(request, context, status=200):
    page = pages.by_name("forum")
    context.setdefault("heading", page["title"])
    context.setdefault("title", f'{page["title"]} - {texts.text("t26bd551efdba9b898efe")}')
    context["page"] = page
    context["chat_uses_forum"] = _chat_uses_forum()
    return no_cache(render(request, "forum/board.html", context, status=status))


def _chat_uses_forum():
    """AI 챗봇의 새 처리(P020)가 켜져 있으면 포럼 글이 선정 회원의 질문에 근거로 쓰인다 — 포럼 안내문에 한 줄 알린다."""
    from chat import index

    return index.pipeline_on()


def _denied(request, message=access.DENIED_MESSAGE):
    return _page(request, {"mode": "denied", "denied": message}, status=403)


def _refused(request, error, back=HOME):
    return _page(request, {"mode": "error", "error": error.message, "back": back}, status=error.status)


def gate(*methods):
    """포럼의 관문. methods: 받는 요청 방식."""
    allowed = set(methods) | ({"HEAD"} if "GET" in methods else set())

    def decorate(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            standing = access.standing(request.user)
            if standing == access.OFF:
                from core.views import not_found

                return no_cache(not_found(request))
            if request.method not in allowed:
                return no_cache(HttpResponseNotAllowed(sorted(allowed)))
            reading = request.method in ("GET", "HEAD")
            if standing == access.ANONYMOUS:
                return redirect_no_cache(login_url(request, request.get_full_path())) if reading else _denied(request, MSG_LOGIN)
            if standing == access.UNVERIFIED:
                return redirect_no_cache(JOIN) if reading else _denied(request)
            if standing != access.OK:
                return _denied(request)
            return no_cache(view(request, *args, **kwargs))

        return wrapper

    return decorate


def _int(value):
    value = value.strip() if isinstance(value, str) else ""
    return int(value[:9]) if value.isascii() and value.isdigit() else 0


def _when(moment):
    return timezone.localtime(moment).strftime("%Y-%m-%d %H:%M")


def _date_label(moment, today):
    local = timezone.localtime(moment)
    return local.strftime("%H:%M") if local.date() == today else local.strftime("%Y.%m.%d")


# ── 목록 ────────────────────────────────────────────────────────────────

@gate("GET")
def listing(request):
    user = request.user
    rows = access.visible_posts(user).select_related("author")
    target = request.GET.get("target", "")
    keyword = request.GET.get("keyword", "").strip()[:100]
    if target not in dict(TARGETS):
        target = ""
    if keyword:
        by = {"title": Q(title__icontains=keyword), "content": Q(body__icontains=keyword), "author": Q(author_name__icontains=keyword)}
        rows = rows.filter(by[target] if target else by["title"] | by["content"] | by["author"])
    total = rows.count()
    last = max(1, -(-total // PER_PAGE))
    number = min(last, max(1, _int(request.GET.get("pageid")) or 1))
    offset = (number - 1) * PER_PAGE
    today = timezone.localdate()
    shown = rows.annotate(replies=Count("comments", filter=Q(comments__status=VISIBLE))).order_by("-pk")[offset:offset + PER_PAGE]
    items = [{"number": total - offset - i, "url": post.url, "title": post.title, "hidden": post.status == HIDDEN,
              "author": service.author_label(post), "date": _date_label(post.created, today), "replies": post.replies}
             for i, post in enumerate(shown)]
    extra = {k: v for k, v in (("target", target), ("keyword", keyword)) if v}
    numbers = [{"n": n, "active": n == number, "href": "?" + urlencode({"pageid": n, **extra})} for n in range(1, last + 1)]
    return _page(request, {"mode": "list", "items": items, "total": total, "numbers": numbers, "targets": TARGETS, "target": target,
                           "keyword": keyword})


# ── 글 보기 ─────────────────────────────────────────────────────────────

def _detail(request, post, *, comment_error="", comment_text="", status=200):
    user = request.user
    comments = [{"pk": c.pk, "author": service.author_label(c), "date": _when(c.created), "edited": c.updated > c.created, "body": c.body,
                 "hidden": c.status == HIDDEN, "can_edit": access.can_edit(user, c), "can_delete": access.can_delete(user, c),
                 "can_hide": access.can_hide(user, c)}
                for c in access.visible_comments(user, post).select_related("author").order_by("pk")]
    return _page(request, {
        "mode": "document", "post": post, "author": service.author_label(post), "date": _when(post.created),
        "edited": _when(post.updated) if post.updated > post.created else "", "hidden": post.status == HIDDEN,
        "can_edit": access.can_edit(user, post), "can_delete": access.can_delete(user, post), "can_hide": access.can_hide(user, post),
        "comments": comments, "comment_error": comment_error, "comment_text": comment_text, "comment_max": service.COMMENT_MAX,
        "title": f'{post.title} - {pages.by_name("forum")["title"]}'}, status=status)


def _missing(request, message=service.MSG_MISSING):
    return _refused(request, service.Refused(message, 404))


@gate("GET")
def document(request, pk):
    post = access.readable_post(request.user, pk)
    if post is None:
        return _missing(request)
    return _detail(request, post)


# ── 글쓰기·수정 ──────────────────────────────────────────────────────────

def _editor(request, post=None, *, values=None, error="", status=200):
    values = values or {"title": post.title if post else "", "body": post.body if post else ""}
    return _page(request, {"mode": "editor", "post": post, "values": values, "error": error, "title_max": service.TITLE_MAX,
                           "body_max": service.BODY_MAX}, status=status)


@gate("GET", "POST")
def write(request):
    if request.method != "POST":
        return _editor(request)
    values = {"title": request.POST.get("title", ""), "body": request.POST.get("body", "")}
    try:
        post = service.create_post(request.user, values["title"], values["body"])
    except service.Refused as error:
        return _editor(request, values=values, error=error.message, status=error.status)
    messages.success(request, service.MSG_POSTED)
    return redirect_no_cache(post.url)


@gate("GET", "POST")
def edit(request, pk):
    post = access.readable_post(request.user, pk)
    if post is None:
        return _missing(request)
    if not access.can_edit(request.user, post):
        return _refused(request, service.Refused(service.MSG_FORBIDDEN, 403), back=post.url)
    if request.method != "POST":
        return _editor(request, post)
    values = {"title": request.POST.get("title", ""), "body": request.POST.get("body", "")}
    try:
        post = service.update_post(request.user, pk, values["title"], values["body"])
    except service.Refused as error:
        if error.status in (403, 404):
            return _refused(request, error)
        return _editor(request, post, values=values, error=error.message, status=error.status)
    messages.success(request, service.MSG_UPDATED)
    return redirect_no_cache(post.url)


@gate("POST")
def delete(request, pk):
    try:
        service.delete_post(request.user, pk)
    except service.Refused as error:
        return _refused(request, error, back=f"/forum/{pk}/" if error.status == 403 else HOME)
    messages.success(request, service.MSG_DELETED)
    return redirect_no_cache(HOME)


@gate("POST")
def hide(request, pk):
    try:
        post = service.toggle_post(request.user, pk)
    except service.Refused as error:
        return _refused(request, error, back=f"/forum/{pk}/" if error.status == 403 else HOME)
    messages.success(request, service.MSG_HIDDEN if post.status == HIDDEN else service.MSG_SHOWN)
    return redirect_no_cache(post.url)


# ── 댓글 ────────────────────────────────────────────────────────────────

def _anchor(post_id):
    return f"/forum/{post_id}/#comments"


@gate("POST")
def comment_add(request, pk):
    text = request.POST.get("body", "")
    try:
        service.create_comment(request.user, pk, text)
    except service.Refused as error:
        post = access.readable_post(request.user, pk)
        if post is None or error.status == 404:
            return _missing(request)
        return _detail(request, post, comment_error=error.message, comment_text=text, status=error.status)
    messages.success(request, service.MSG_COMMENTED)
    return redirect_no_cache(_anchor(pk))


@gate("GET", "POST")
def comment_edit(request, pk):
    comment = access.readable_comment(request.user, pk)
    if comment is None:
        return _missing(request, service.MSG_COMMENT_MISSING)
    back = comment.post.url
    if not access.can_edit(request.user, comment):
        return _refused(request, service.Refused(service.MSG_FORBIDDEN, 403), back=back)
    text, error, status = comment.body, "", 200
    if request.method == "POST":
        text = request.POST.get("body", "")
        try:
            service.update_comment(request.user, pk, text)
        except service.Refused as refused:
            if refused.status in (403, 404):
                return _refused(request, refused, back=back)
            error, status = refused.message, refused.status
        else:
            messages.success(request, service.MSG_COMMENT_UPDATED)
            return redirect_no_cache(_anchor(comment.post_id))
    return _page(request, {"mode": "comment", "comment": comment, "post": comment.post, "text": text, "error": error,
                           "comment_max": service.COMMENT_MAX}, status=status)


def _comment_op(request, pk, op, done):
    comment = access.readable_comment(request.user, pk)
    if comment is None:
        return _missing(request, service.MSG_COMMENT_MISSING)
    try:
        changed = op(request.user, pk)
    except service.Refused as error:
        return _refused(request, error, back=comment.post.url)
    messages.success(request, done(changed))
    return redirect_no_cache(_anchor(comment.post_id))


@gate("POST")
def comment_delete(request, pk):
    return _comment_op(request, pk, service.delete_comment, lambda c: service.MSG_COMMENT_DELETED)


@gate("POST")
def comment_hide(request, pk):
    return _comment_op(request, pk, service.toggle_comment, lambda c: service.MSG_HIDDEN if c.status == HIDDEN else service.MSG_SHOWN)
