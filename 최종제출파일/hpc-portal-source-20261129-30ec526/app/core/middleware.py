"""보안 머리글. 운영 mu-plugin hpc-security-headers.php의 규칙을 옮겼다.

- 뷰나 다른 미들웨어가 이미 정한 머리글은 건드리지 않고, 없을 때만 붙인다
  (예: 회원 이메일 인증 화면은 자기 값 DENY·no-referrer·CSP를 따로 낸다).
- X-Content-Type-Options: nosniff 와 Strict-Transport-Security(HTTPS 요청에서만)는
  Django SecurityMiddleware가 설정값으로 낸다(운영은 서버 설정이 낸다).
- 2026-11-26(보안 점검 리포트): 이 사이트가 쓰는 메서드는 GET·HEAD·POST뿐이다. 그 밖(TRACE·OPTIONS·PUT·DELETE …)은 뷰까지
  보내지 않고 405로 끝낸다(전에는 TRACE·OPTIONS 에도 홈 화면이 200으로 나갔다).
- 2026-11-26: 뷰가 캐시 정책을 정하지 않은 HTML 응답에는 Cache-Control: no-cache 를 붙인다(저장은 하되 매번 서버에 확인).
  로그인·가입·내 정보처럼 이미 no-store·private 을 내는 화면은 그대로다.
- 내용 보안 정책(CSP)은 Django의 ContentSecurityPolicyMiddleware가 설정값(config/settings.py HPC_CSP_*)으로 낸다(2026-11-25).
"""

from django.http import HttpResponse, HttpResponseNotAllowed

ALLOWED_METHODS = ("GET", "HEAD", "POST")
# 요청 본문 크기 상한(P031): Django는 multipart의 파일 칸에 크기 상한이 없어, 파일을 받지 않는 주소(로그인 등)에 보낸 큰 본문도
# CSRF 실패 화면이 끝까지 읽었다. 본문을 읽기 전에 Content-Length로 끊는다. 파일을 받는 곳은 첨부 한도(한 개 10MB)보다 넉넉히 둔다.
UPLOAD_PATHS = ("/application/", "/application-status/", "/manage/")
BODY_MAX_UPLOAD, BODY_MAX_OTHER = 60 * 1024 * 1024, 5 * 1024 * 1024


def body_too_large(request):
    if request.method != "POST":
        return False
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        return True
    return length < 0 or length > (BODY_MAX_UPLOAD if request.path.startswith(UPLOAD_PATHS) else BODY_MAX_OTHER)
PERMISSIONS_POLICY = (
    "camera=(), microphone=(), geolocation=(), payment=(), usb=(), serial=(), bluetooth=(), midi=(), "
    "magnetometer=(), gyroscope=(), accelerometer=(), display-capture=(), fullscreen=(self)"
)


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method not in ALLOWED_METHODS:
            response = HttpResponseNotAllowed(ALLOWED_METHODS)
            response.headers["Cache-Control"] = "no-store"
        elif body_too_large(request):
            response = HttpResponse("요청이 너무 큽니다.", status=413, content_type="text/plain; charset=utf-8")
            response.headers["Cache-Control"] = "no-store"
        else:
            response = self.get_response(request)
            if "Cache-Control" not in response.headers and response.headers.get("Content-Type", "").startswith("text/html"):
                response.headers["Cache-Control"] = "no-cache"
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", PERMISSIONS_POLICY)
        return response
