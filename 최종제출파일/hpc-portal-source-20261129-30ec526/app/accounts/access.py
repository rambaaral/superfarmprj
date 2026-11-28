"""회원 전용 화면의 관문과 주소 도우미.

- member_required: 비로그인은 로그인 패널(/my-page/?redirect_to=…)로, 로그인했지만 이메일 미확인이면 가입 화면(/join/)으로 보낸다.
  지금 사이트 membership.php의 template_redirect(-20)와 portal.php의 auth_redirect에 해당한다.
  이용신청·신청현황·Q&A 글쓰기도 이 데코레이터를 쓴다.
"""
from functools import wraps
from urllib.parse import quote

from django.http import HttpResponseRedirect
from django.utils.cache import add_never_cache_headers
from django.utils.http import url_has_allowed_host_and_scheme

MY_PAGE = "/my-page/"
JOIN = "/join/"
# 지금 사이트(워드프레스 nocache_headers)가 내는 값과 같다.
NO_CACHE = "no-cache, must-revalidate, max-age=0, no-store, private"
EXPIRES = "Wed, 11 Jan 1984 05:00:00 GMT"


def no_cache(response, robots=True):
    """캐시 금지. robots=True면 검색 제외(noindex)도 붙인다."""
    response.headers["Cache-Control"] = NO_CACHE
    response.headers["Expires"] = EXPIRES
    if robots:
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


def safe_redirect_target(request, target, fallback=MY_PAGE):
    """같은 사이트 주소만 돌려준다. 바깥 주소·이상한 값이면 fallback."""
    target = (target or "").strip()
    if target and url_has_allowed_host_and_scheme(
            target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return target
    return fallback


def login_url(request, target=""):
    """로그인 패널 주소. target이 있으면 redirect_to로 붙인다(운영과 같이 절대 주소를 인코딩해서)."""
    if not target:
        return MY_PAGE
    return MY_PAGE + "?redirect_to=" + quote(request.build_absolute_uri(target), safe="")


def redirect_no_cache(url):
    response = HttpResponseRedirect(url)
    add_never_cache_headers(response)
    return no_cache(response)


def member_required(view=None, *, allow_anonymous=False):
    """회원 전용 화면. allow_anonymous=True면 비로그인은 뷰가 직접 다룬다(마이페이지의 로그인 패널)."""

    def decorate(func):
        @wraps(func)
        def wrapper(request, *args, **kwargs):
            user = request.user
            if not user.is_authenticated:
                if allow_anonymous:
                    return func(request, *args, **kwargs)
                return redirect_no_cache(login_url(request, request.get_full_path()))
            if not user.is_email_verified:
                return redirect_no_cache(JOIN)
            return func(request, *args, **kwargs)

        return wrapper

    return decorate(view) if view else decorate
