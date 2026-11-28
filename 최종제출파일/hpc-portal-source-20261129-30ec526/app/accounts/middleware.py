"""회원 쪽 미들웨어.

- IpBlockMiddleware: 차단 목록의 IP가 보낸 쓰기 요청(GET·HEAD·OPTIONS가 아닌 것)은 403. 읽기는 통과(D038).
- LegacyUrlMiddleware: 옛 주소(/?hpc_member=…, /?hpc_withdrawal=…, /wp-login.php)를 새 주소로 넘긴다.
- ManageGateMiddleware: 관리 화면(/manage/…)은 담당자(is_staff)만. 비로그인은 포털 로그인으로(연 주소를 redirect_to로), 그 밖의 회원은 마이페이지로.
  지금 사이트 mu-plugin hpc-workflow-completion.php의 wp-admin 접근 막기에 해당한다.
"""
from urllib.parse import quote, urlencode

from django.http import HttpResponse, HttpResponsePermanentRedirect, HttpResponseRedirect
from django.utils.html import escape

from . import guard
from .access import MY_PAGE, login_url, no_cache

SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
# 새로 쓴 문구(사용자 확인 대상). docs/m2/기록.md에 적었다.
BLOCKED_MESSAGE = "이 IP 주소에서는 요청을 처리할 수 없습니다. 문제가 계속되면 센터 담당자에게 문의해 주세요."


def blocked_response():
    html = (
        '<!doctype html><html lang="ko"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><title>403</title></head>'
        f"<body><p>{escape(BLOCKED_MESSAGE)}</p></body></html>"
    )
    return no_cache(HttpResponse(html, status=403))


class IpBlockMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method not in SAFE_METHODS and guard.is_blocked(guard.client_ip(request)):
            return blocked_response()
        return self.get_response(request)


class LegacyUrlMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method in ("GET", "HEAD"):
            target = self.canonical_host(request) or self.target(request) or self.moved(request)
            if target:
                return HttpResponsePermanentRedirect(target)
        return self.get_response(request)

    @staticmethod
    def canonical_host(request):
        """www.가 붙은 주소는 붙지 않은 주소로 보낸다(같은 사이트가 두 주소로 열리지 않게. QA 2026-11-26)."""
        host = request.get_host()
        if host.lower().startswith("www.") and len(host) > 4:
            return f"{request.scheme}://{host[4:]}{request.get_full_path()}"
        return None

    @staticmethod
    def moved(request):
        """없어진 페이지와 옛 첨부 주소(QA 2026-11-26): 내용이 옮겨 간 페이지, 새 첨부 경로로 보낸다."""
        from core import pages

        path = request.path
        if path.startswith("/wp-content/uploads/") and len(path) > len("/wp-content/uploads/"):
            return "/media/uploads/" + quote(path[len("/wp-content/uploads/"):])
        slug = path.strip("/")
        if slug == "주요-장비":       # 글 내용 점검 6번에서 센터 소개에 합쳤다
            return pages.by_name("center")["url"]
        if slug == "주요-연구-성과":   # 글 내용 점검 5번에서 연구 및 활용에 합쳤다
            return pages.by_name("research-use")["url"]
        if slug == "이용-안내":        # 2026-11-28 페이지 주소를 영어로 통일했다. 옛 한글 주소(검색 결과·즐겨찾기·옛 글의 링크)는 새 주소로 보낸다
            return pages.by_name("guide")["url"]
        if slug == "연구·활용-안내":
            return pages.by_name("research-use")["url"]
        return None

    @staticmethod
    def target(request):
        query = request.GET
        if request.path == "/wp-login.php":
            action = query.get("action", "login")
            if action == "register":
                return "/join/"
            if action in ("lostpassword", "retrievepassword"):
                return "/password-reset/"
            redirect_to = query.get("redirect_to", "")
            return MY_PAGE + ("?" + urlencode({"redirect_to": redirect_to}) if redirect_to else "")
        if request.path in ("/join/", "/withdrawal/"):
            return None
        if "hpc_member" in query:
            keep = {k: query[k] for k in ("verify", "key") if k in query}
            return "/join/" + ("?" + urlencode(keep) if keep else "")
        if "hpc_withdrawal" in query:
            return "/withdrawal/"
        return None


class ManageGateMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith("/manage/"):
            user = request.user
            if not user.is_authenticated:
                # 연 주소(쿼리 포함)를 로그인 뒤 돌아갈 곳으로 싣는다. 로그인 패널·로그인 처리가 safe_redirect_target으로 다시 거른다.
                return no_cache(HttpResponseRedirect(login_url(request, request.get_full_path())))
            if not user.is_staff:
                return no_cache(HttpResponseRedirect(MY_PAGE))
        return self.get_response(request)
