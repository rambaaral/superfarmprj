
from django.conf import settings
from django.db import connection
from django.http import HttpResponsePermanentRedirect, JsonResponse
from django.shortcuts import render
from django.utils.safestring import mark_safe
from django.urls import Resolver404, resolve
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_safe

from . import pages

# 운영 홈의 탭 제목과 설명(SiteSEO 설정값).
SITE = {
    "title": "슈퍼컴퓨팅센터 | 시험 운영",
    "description": "슈퍼컴퓨팅센터 안내·교육·이용신청 포털의 시험 운영 사이트입니다. 실제 접수는 진행하지 않으며, 가상 정보로 기능을 체험해 주세요.",
}


def healthz(request):
    """앱과 DB가 살아 있는지만 알려 준다. 판 번호 같은 내부 정보는 내지 않는다."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        cursor.fetchone()
    return JsonResponse({"ok": True})


def home(request):
    """홈. 사이트 검색 화면은 글 내용 점검 23번(2026-11-25)에서 지웠고, 옛 검색 주소 /?s=낱말 은 /로 301 이동한다(사이트 보완 6번).
    옛 페이지 번호·FAQ 주소 인자가 함께 있으면 그쪽 이동이 먼저다."""
    from content import views as content_views

    if "hkc_faq" in request.GET or request.GET.get("post_type") == "hkc_faq":
        return content_views.faq_single(request)  # FAQ 단일 글 주소
    if "page_id" in request.GET or "p" in request.GET:
        return legacy_page(request)
    if "s" in request.GET:
        return HttpResponsePermanentRedirect("/")
    context = {"site": SITE, **content_views.home_context(request)}
    return render(request, "pages/home.html", context)


def post_only(view):
    """화면 스크립트가 POST로만 부르는 주소(신청서 미리보기·챗봇 API). 주소창으로 직접 열면(GET 등) 405 대신 공통 404 화면을 보인다
    (2026-11-26 사이트 보완 6번). 로그인 확인보다 먼저 건다 — 비로그인 GET도 로그인 화면이 아니라 404."""
    from functools import wraps

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if request.method != "POST":
            return not_found(request)
        return view(request, *args, **kwargs)
    return wrapped


ROBOTS = """# 시험 운영 사이트입니다. 모든 화면에 noindex가 붙어 있어 검색에 올라가지 않습니다.
User-agent: *
Disallow: /manage/
Disallow: /my-page/
Disallow: /join/
Disallow: /withdrawal/
Disallow: /password-reset/
Disallow: /application/
Disallow: /application-status/
Disallow: /forum/
Disallow: /usage-training/
Disallow: /usage-simulation/
Disallow: /ai-chatbot/api/
"""


@require_safe
def robots(request):
    """robots.txt(QA 2026-11-26: 파일이 없어 404였다). 회원·담당자 화면은 긁지 않게 하고, 공개 화면은 열어 둔다
    — 공개 화면의 noindex를 검색 로봇이 읽을 수 있어야 색인에서 빠진다. 사이트맵은 시험 운영이 끝날 때 넣는다."""
    from django.http import HttpResponse

    return HttpResponse(ROBOTS, content_type="text/plain; charset=utf-8")


@csrf_exempt  # 없는 주소로 온 POST도 403이 아니라 404로 답한다(아무 일도 하지 않는 화면)
def not_found(request, exception=None, path=None):
    """없는 주소. 공통 틀로 404를 그린다(어디에도 맞지 않는 주소는 DEBUG가 켜져 있어도 같은 화면).

    맨 끝 경로(config.urls)가 모든 주소를 받으므로 CommonMiddleware의 「끝 빗금 붙이기」가 동작하지 않는다.
    그래서 빗금을 붙이면 맞는 주소가 있을 때 여기서 그쪽으로 보낸다.
    """
    if exception is None and settings.APPEND_SLASH and not request.path_info.endswith("/"):
        try:
            match = resolve(request.path_info + "/")
        except Resolver404:
            match = None
        if match and match.func is not not_found:
            return HttpResponsePermanentRedirect(request.get_full_path(force_append_slash=True))
    return render(request, "pages/not_found.html", status=404)


BLOCK_STYLES = {"details": "portal/block-details-inline.css", "list": "portal/block-list-inline.css", "paragraph": "portal/block-paragraph-inline.css"}


def legacy_page(request):
    """옛 주소 /?page_id=N·/?p=N(워드프레스의 글 번호 주소). 운영(2026-11-24 비로그인)에서 본 대로:
    공개 페이지는 그 주소로 301, 회원 전용 페이지(사용 교육·사용 모의)는 그 화면의 접근 규칙대로(비로그인은 로그인으로 302, 이메일 확인 전 회원은 가입 화면으로 302, 이메일 확인 회원은 301),
    없는 번호·페이지가 아닌 글 번호는 404. 원격 접속 모의 확인용 글(370)은 옮기지 않았으므로 404다.
    """
    raw = request.GET.get("page_id") or request.GET.get("p") or ""
    page = pages.by_id(int(raw)) if raw.isascii() and raw.isdigit() and len(raw) < 10 else None
    if page is None or not pages.enabled(page):
        return not_found(request)
    if pages.restricted(page) and not pages.can_view_restricted(request.user):
        from training.access import deny

        return deny(request, page["url"])
    return HttpResponsePermanentRedirect(page["url"])


@require_safe
def info_page(request, name):
    """안내 페이지(센터 소개·신청 안내·이용 수칙·주요 장비·주요 연구 성과·연구 및 활용·이용 안내). 본문은 저장소 파일이 원본이다."""
    page = pages.by_name(name)
    styles = page.get("styles", [])
    return render(request, "pages/standard.html", {
        "page": page, "body": mark_safe(pages.body(page)),
        "block_styles": [BLOCK_STYLES[s] for s in styles if s in BLOCK_STYLES],
        "naas_inline": "naas-inline" in styles, "page_blocks": "page-blocks" in styles,
    })


