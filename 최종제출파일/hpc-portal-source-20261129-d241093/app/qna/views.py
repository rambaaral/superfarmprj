"""Q&A 화면(/qna/). 주소 모양은 지금 사이트(KBoard)와 같다: ?mod=list / ?mod=document&uid=N / ?mod=editor[&uid=N].

읽기 판정은 access.py, 쓰기·답변 규칙은 service.py에 있다. 이 파일은 화면만 그린다.
"""
from urllib.parse import urlencode

from django.contrib import messages
from django.db.models import Q
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.utils import timezone
from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_http_methods

from accounts.access import JOIN, login_url, no_cache, redirect_no_cache
from content.html import autop
from core import texts

from . import access, service
from .models import Question

PER_PAGE = 10
SORTS = {"newest": ("최신순", ["-pk"]), "viewed": ("조회순", ["-views", "-pk"]), "updated": ("업데이트순", ["-updated", "-pk"])}
TARGETS = [("", "전체"), ("title", "제목"), ("content", "내용"), ("member_display", "작성자")]
HEADING = "Q&A 게시판"
# 운영 페이지 16의 설정값(SEO 설명). 페이지 본문을 옮기는 M7에서 페이지 자료로 간다.
DESCRIPTION = ("슈퍼컴퓨터 이용 중 궁금한 점을 묻고 센터 답변을 확인하는 공개 게시판입니다. "
               "개인정보와 실제 연구 내용은 적지 마세요.")


def _int(value):
    value = value.strip() if isinstance(value, str) else ""
    return int(value[:9]) if value.isascii() and value.isdigit() else 0


def _page(request, context, status=200):
    site = texts.text("t26bd551efdba9b898efe")
    context.setdefault("heading", HEADING)
    context.setdefault("title", f"{HEADING} - {site}")
    context.setdefault("description", DESCRIPTION)
    context["can_write"] = service.can_write(request.user)
    return no_cache(render(request, "qna/board.html", context, status=status), robots=False)


def _date_label(moment, today):
    local = timezone.localtime(moment)
    return local.strftime("%H:%M") if local.date() == today else local.strftime("%Y.%m.%d")


def _refused(request, error, back="/qna/?mod=list"):
    return _page(request, {"mode": "error", "error": error.message, "back": back}, status=error.status)


def _need_member(request):
    """글쓰기 화면의 관문(accounts.access.member_required와 같은 규칙). 통과하면 None."""
    user = request.user
    if not user.is_authenticated:
        return redirect_no_cache(login_url(request, request.get_full_path() if request.method == "GET" else "/qna/?mod=editor"))
    if not user.is_email_verified:
        return redirect_no_cache(JOIN)
    return None


# ── 목록 ────────────────────────────────────────────────────────────────

def listing(request):
    user = request.user
    rows = access.visible(user).select_related("author")
    target = request.GET.get("target", "")
    keyword = request.GET.get("keyword", "").strip()[:100]
    if target not in dict(TARGETS):
        target = ""
    if keyword:
        by = {"title": Q(title__icontains=keyword), "content": Q(body__icontains=keyword),
              "member_display": Q(author_name__icontains=keyword)}
        rows = rows.filter(by[target] if target else by["title"] | by["content"] | by["member_display"])
    sort = request.GET.get("sort", "newest")
    if sort not in SORTS:
        sort = "newest"
    rows = rows.order_by(*SORTS[sort][1])
    total = rows.count()
    pages = max(1, -(-total // PER_PAGE))
    page = min(pages, max(1, _int(request.GET.get("pageid")) or 1))
    today = timezone.localdate()
    offset = (page - 1) * PER_PAGE
    items = [{"number": total - offset - i, "url": q.url, "title": service.title_label(q), "author": service.author_label(q),
              "date": _date_label(q.created, today), "views": q.views}
             for i, q in enumerate(rows[offset:offset + PER_PAGE])]
    extra = {k: v for k, v in (("target", target), ("keyword", keyword)) if v}
    if sort != "newest":
        extra["sort"] = sort
    numbers = [{"n": n, "active": n == page, "href": "?" + urlencode({"pageid": n, "mod": "list", **extra})}
               for n in range(1, pages + 1)]
    return _page(request, {"mode": "list", "items": items, "total": total, "numbers": numbers, "sort": sort,
                           "sorts": [(key, label) for key, (label, _) in SORTS.items()], "targets": TARGETS, "target": target,
                           "keyword": keyword})


# ── 글 보기 ─────────────────────────────────────────────────────────────

def document(request):
    user = request.user
    uid = _int(request.GET.get("uid"))
    question = access.readable(user, uid)
    if question is None:
        # 없는 글, 남의 비밀 글, 숨김 글, 지운 글을 구분하지 않는다. 탭 제목에도 글 제목이 없다.
        return _page(request, {"mode": "denied", "denied": service.MSG_DENIED}, status=404)
    seen = service.count_view(request, question)
    visible = access.visible(user)
    older = visible.filter(pk__lt=question.pk).order_by("-pk").first()
    newer = visible.filter(pk__gt=question.pk).order_by("pk").first()
    editor = access.is_editor(user)
    context = {
        "mode": "document", "q": question, "h1": service.title_label(question), "author": service.author_label(question),
        "date": timezone.localtime(question.created).strftime("%Y-%m-%d %H:%M"),
        # 본문과 답변은 글자 그대로 낸다(태그 무효). 본문은 줄바꿈만 <br />, 답변은 빈 줄을 문단으로(wpautop(esc_html())).
        "body": mark_safe("<br />\n".join(escape(line) for line in question.body.replace("\r\n", "\n").split("\n"))),
        "answer": mark_safe(autop(escape(question.answer))) if question.answered else "",
        "prev": {"url": older.url, "title": service.title_label(older)} if older else None,
        "next": {"url": newer.url, "title": service.title_label(newer)} if newer else None,
        "can_edit": service.can_edit(user, question), "can_delete": service.can_delete(user, question),
        "is_editor": editor, "answer_version": service.answer_hash(question.answer) if editor else "",
    }
    if not question.secret and question.status == "":
        # 공개 글만 탭 제목·설명을 글 기준으로 낸다(hpc-qa-fixes.php). 비밀·숨김 글은 게시판 제목 그대로.
        site = texts.text("t26bd551efdba9b898efe")
        text = " ".join(question.body.split())
        context.update(title=f"{question.title} - {site}", description=text[:150] + "…" if len(text) > 150 else text)
    response = _page(request, context)
    return service.set_seen_cookie(response, seen) if seen is not None else response


# ── 글쓰기·수정 화면 ─────────────────────────────────────────────────────

def _editor_page(request, question=None, *, values=None, error="", status=200):
    values = values or {
        "title": question.title if question else "", "content": question.body if question else "",
        "visibility": ("private" if question.secret else "public") if question else "private"}
    locked = bool(question and question.private_lock)
    return _page(request, {"mode": "editor", "q": question, "values": values, "error": error, "locked": locked}, status=status)


def editor(request):
    gate = _need_member(request)
    if gate:
        return gate
    uid = _int(request.GET.get("uid"))
    if not uid:
        return _editor_page(request)
    question = access.readable(request.user, uid)
    if question is None or not service.can_edit(request.user, question):
        return _refused(request, service.Refused(texts.text("tc7bff45dcbb38631632a"), 403))
    return _editor_page(request, question)


# ── 동작(POST) ──────────────────────────────────────────────────────────

def _save(request):
    gate = _need_member(request)
    if gate:
        return gate
    post = request.POST
    uid = _int(post.get("uid"))
    values = {"title": post.get("title", ""), "content": post.get("content", ""),
              "visibility": "public" if post.get("hkb_visibility") == "public" else "private"}
    try:
        if uid:
            question = service.update(request.user, uid, values["title"], values["content"], post.get("hkb_visibility", ""))
            messages.success(request, service.MSG_UPDATED)
        else:
            question = service.create(request.user, values["title"], values["content"], values["visibility"])
            messages.success(request, service.MSG_SAVED)
    except service.Refused as error:
        if error.status == 403:
            return _refused(request, error)
        question = access.readable(request.user, uid) if uid else None
        return _editor_page(request, question, values=values, error=error.message, status=error.status)
    return redirect_no_cache(question.url)


def _delete(request):
    uid = _int(request.POST.get("uid"))
    try:
        service.delete(request.user, uid)
    except service.Refused as error:
        return _refused(request, error, back=f"/qna/?mod=document&uid={uid}" if error.status == 400 else "/qna/?mod=list")
    messages.success(request, service.MSG_DELETED)
    return redirect_no_cache("/qna/?mod=list")


def _answer(request):
    uid = _int(request.POST.get("uid"))
    try:
        service.save_answer(request.user, uid, request.POST.get("answer_version", ""), request.POST.get("answer", ""))
    except service.Refused as error:
        back = f"/qna/?mod=document&uid={uid}" if access.is_editor(request.user) and uid else "/qna/?mod=list"
        return _refused(request, error, back=back)
    messages.success(request, service.MSG_ANSWER_SAVED)
    return redirect_no_cache(f"/qna/?mod=document&uid={uid}")


OPS = {"save": _save, "delete": _delete, "answer": _answer}


@require_http_methods(["GET", "HEAD", "POST"])
def board(request):
    if request.method == "POST":
        handler = OPS.get(request.POST.get("op", ""))
        if handler is None:
            return HttpResponseRedirect("/qna/")
        return handler(request)
    mod = request.GET.get("mod", "")
    if mod == "document":
        return document(request)
    if mod == "editor":
        return editor(request)
    return listing(request)
