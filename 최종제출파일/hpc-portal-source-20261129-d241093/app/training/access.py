"""사용 교육·사용 모의의 접근 규칙. 교육 플러그인 includes/access.php(공개 범위 members)를 옮겼다.

운영은 2026-11-24에 공개 범위를 admin-only에서 members로 바꿨다(hpc-site D044, 새 사이트 P010).
새 사이트는 여기서 한 걸음 좁혔다(P011): 운영은 로그인만 하면 보지만, 새 사이트는 이메일 확인을 마친 회원만 본다.
- 볼 수 있는 사람: 이메일 확인을 마친 회원(역할과 무관, 담당자는 확인한 것으로 본다). 판정은 core.pages.can_view_restricted 한 곳에 있다.
- 못 보는 사람: 로그인하지 않았으면 로그인 화면으로 302(끝나면 그 주소로 돌아온다),
  로그인했지만 이메일 확인 전이면 가입(이메일 확인) 화면 /join/ 으로 302 — 이용신청 등 다른 회원 화면(accounts.access.member_required)과 같다.
- 이 화면들의 응답에는 누구에게나 캐시 금지와 X-Robots-Tag: noindex, nofollow 를 붙인다(「막힌 페이지」 규칙은 그대로다).
메뉴(core/menus.py)는 페이지 목록의 members_only 표시로 거르고, 챗봇 근거(chat)는 보는 사람과 무관하게 뺀다.
공개 범위를 admin-only·public으로 바꾸는 설정은 옮기지 않았다.
"""
from functools import wraps
from urllib.parse import quote

from django.http import HttpResponseRedirect
from django.utils.cache import add_never_cache_headers

from accounts.access import JOIN
from core import pages
from core.views import not_found


def can_view(user):
    return pages.can_view_restricted(user)


def _mark(response):
    add_never_cache_headers(response)
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def deny(request, url=None):
    """못 보는 사람에게 주는 응답: 비로그인 302 → /my-page/?redirect_to=…, 이메일 확인 전 회원 302 → /join/.
    그 밖(닫힌 계정 등, 실제로는 로그인되지 않는다)은 404 화면."""
    user = request.user
    if not user.is_authenticated:
        target = request.build_absolute_uri(url or request.path)
        return _mark(HttpResponseRedirect("/my-page/?redirect_to=" + quote(target, safe="")))
    if user.is_active and not getattr(user, "is_email_verified", False):
        return _mark(HttpResponseRedirect(JOIN))
    return _mark(not_found(request))


def members_page(view):
    """이메일 확인 회원 전용 화면."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not can_view(request.user):
            return deny(request)
        return _mark(view(request, *args, **kwargs))
    return wrapped


def restricted_pages():
    """막힌 페이지 전부(사용 교육과 그 하위, 사용 모의)."""
    return [page for page in pages.all_pages() if pages.restricted(page)]
