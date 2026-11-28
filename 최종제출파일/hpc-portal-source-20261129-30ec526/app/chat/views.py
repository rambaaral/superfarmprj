"""AI 챗봇 화면과 질문 요청. 플러그인 hpc-knowledge-chat 1.1.1(hpc-knowledge-chat.php의 [hkc_chat], api.php)을 옮겼다."""
import json

from django.conf import settings
from django.http import JsonResponse
from django.middleware.csrf import CsrfViewMiddleware, get_token
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.views.decorators.http import require_POST, require_safe

from accounts import guard
from core import pages
from core.views import post_only

from . import service

MAX_QUESTION = 500


@require_safe
@never_cache  # 운영: 챗봇 화면은 캐시 금지
@ensure_csrf_cookie
def page(request):
    info = pages.by_name("ai-chatbot")
    return render(request, "chat/page.html", {
        "page": info,
        # 화면 스크립트(chat.js, 플러그인 것에서 글 내용 점검 25번의 「도움받기」만 뺌)는 data-nonce 값을 X-CSRFToken 머리글로 보낸다(P025 전에는 X-WP-Nonce). 여기에 CSRF 토큰을 싣는다.
        "nonce": get_token(request),
    })  # 연락처 줄(이메일·전화·임시 안내)은 글 내용 점검 25번에서 화면에서 지웠다(API의 links는 그대로)


def _json(data, status=200):
    response = JsonResponse(data, status=status, json_dumps_params={"ensure_ascii": False})
    response["Cache-Control"] = "private, no-store, max-age=0"
    response["Vary"] = "Cookie"
    return response


def _csrf_ok(request):
    """Django의 표준 CSRF 검사를 X-CSRFToken 머리글 값으로 돌린다(전역 CSRF_HEADER_NAME은 그대로 둔다)."""
    request.META[settings.CSRF_HEADER_NAME] = request.META.get("HTTP_X_CSRFTOKEN", "")
    return CsrfViewMiddleware(lambda r: None).process_view(request, lambda r: None, (), {}) is None


def _absolute(request, data):
    data["links"]["qna"] = request.build_absolute_uri(data["links"]["qna"])
    for source in data["sources"]:
        source["url"] = request.build_absolute_uri(source["url"])
    return data


@csrf_exempt  # 검사는 아래 _csrf_ok가 한다(토큰이 폼 칸이 아니라 X-CSRFToken 머리글로 온다)
@post_only
@require_POST
def api(request):
    """POST /ai-chatbot/api/  {"question": "…"} → {answer, sources:[{title,url,kind}], links:{qna,email,phone,temporary}, mode}"""
    if request.content_type != "application/json":
        # CSRF 검사가 폼 본문을 읽어 버리면 아래 request.body가 예외(500)를 낸다(P031). JSON이 아니면 여기서 끝낸다.
        return _json({"code": "rest_invalid_param", "message": "content-type"}, 415)
    if not _csrf_ok(request):
        return _json({"code": "csrf", "message": "forbidden"}, 403)
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        payload = None
    question = payload.get("question") if isinstance(payload, dict) else None
    if not isinstance(question, str) or question.strip() == "" or len(question) > MAX_QUESTION:
        return _json({"code": "rest_invalid_param", "message": "question"}, 400)
    user = request.user
    member = bool(user.is_authenticated)
    # 사람은 서버가 정한다: 회원 번호, 비회원은 IP. 요청 본문의 사용자 번호·역할은 받지 않는다.
    identity = f"u{user.pk}" if member else "ip" + guard.rate_key(guard.client_ip(request))
    return _json(_absolute(request, service.ask(question, identity, member, user=user)))
