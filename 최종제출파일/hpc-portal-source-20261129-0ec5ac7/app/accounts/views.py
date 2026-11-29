"""회원 화면: 가입·이메일 확인, 로그인·로그아웃, 마이페이지, 탈퇴, 비밀번호 재설정.

규칙은 signup·guard·withdrawal·limits에 있고 여기서는 주소·화면·머리글만 다룬다.
기준: docs/m0/parts/A-회원.md, 지금 사이트 membership.php·member-login.php·portal.php·withdrawal.php.
"""
import re
import secrets
import time

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth import views as auth_views
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.urls import reverse_lazy
from django.utils.crypto import constant_time_compare
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from core import audit, texts

from . import copy, guard, keys, limits, signup, withdrawal
from .access import JOIN, MY_PAGE, login_url, member_required, no_cache, redirect_no_cache, safe_redirect_target
from .errors import Refused, refuse
from .forms import ResetRequestForm, ResetSetPasswordForm
from .middleware import blocked_response

LINK_COOKIE = "hpcm_link"
LINK_VALUE = re.compile(r"\A[a-f0-9]{64}\.[a-f0-9]{64}\Z")
REMEMBER_SECONDS = 14 * 24 * 3600
LOGOUT_TOKEN = "hpc_logout_token"
# 지금 사이트가 내는 값 그대로(membership.php hpcm_page).
def post_value(request, name):
    value = request.POST.get(name, "")
    return value if isinstance(value, str) else ""


# ── 가입·이메일 확인 ─────────────────────────────────────────────────────

def auth_headers(response):
    """회원 화면(가입·비밀번호 찾기·재설정 4단계·로그아웃 확인·화면 만료, 그리고 마이페이지)의 보안 머리글(2026-11-26 P026 보강).

    캐시 금지, 다른 사이트 안에 넣기 금지(DENY), 리퍼러는 같은 사이트에만, CSP는 회원 화면 전용의 엄격한 정책
    (settings.HPC_AUTH_CSP_POLICY)을 사이트와 같은 모드(report/enforce/off)로. CSP 미들웨어가 nonce를 넣는다.
    마이페이지에 서버와 통신하는 기능(fetch 등)을 넣으면 정책에 connect-src 'self'가 필요하다(지금은 화면 정리 스크립트뿐).
    """
    no_cache(response)
    # 운영 값은 no-referrer였다. 그 값이면 브라우저가 폼을 보낼 때 Origin을 "null"로 보내 Django CSRF 출처 검사에 걸린다.
    # same-origin은 다른 사이트로는 여전히 아무것도 보내지 않는다(재설정 링크의 토큰이 주소에 있는 화면도 같다).
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Frame-Options"] = "DENY"
    if settings.HPC_CSP_MODE == "enforce":
        response._csp_config = settings.HPC_AUTH_CSP_POLICY
    elif settings.HPC_CSP_MODE == "report":
        response._csp_ro_config = settings.HPC_AUTH_CSP_POLICY
    return response


def _join_headers(response):
    return auth_headers(response)


def _link_parts(request):
    parts = request.COOKIES.get(LINK_COOKIE, "").split(".")
    return parts if len(parts) == 2 else ["", ""]


def _join_page(request, *, error="", notice="", done=False, pending=None, token="", status=200):
    user = request.user
    logged_in = user.is_authenticated
    verified = logged_in and user.is_email_verified
    if done:
        heading = texts.text("t567a1e5b06b59f6a0589")
    elif pending:
        heading = texts.text("t76faa0354cb3c20ed426")
    else:
        heading = texts.text("t28f1db1622677f4087c1" if logged_in else "te668cc2bec841912922f")
    context = {
        "heading": heading, "error": error, "notice": notice, "done": done, "pending": pending,
        "stale_link": bool(token) and not pending, "logged_in": logged_in, "verified": verified,
        "show_form": not done and not verified,
        "privacy_text": copy.signup_privacy_text(),
        "login_url": login_url(request, JOIN),
    }
    return _join_headers(render(request, "accounts/join.html", context, status=status))


@sensitive_post_parameters("password", "confirm")
@require_http_methods(["GET", "HEAD", "POST"])
def join(request):
    # 메일 링크: 토큰을 확인하거나 쓰지 않고 쿠키에 담은 뒤 주소에서 지운다.
    if request.method != "POST" and "verify" in request.GET and "key" in request.GET:
        response = _join_headers(HttpResponseRedirect(JOIN))
        value = request.GET["key"] + "." + request.GET["verify"]
        if LINK_VALUE.match(value):
            response.set_cookie(LINK_COOKIE, value, max_age=signup.LINK_SECONDS, path="/",
                                secure=request.is_secure(), httponly=True, samesite="Lax")
        return response

    key, token = _link_parts(request)
    pending = signup.pending_for(key, token)
    error = notice = ""
    done = False
    if request.method == "POST":
        ip = guard.client_ip(request)
        op = post_value(request, "op")
        try:
            if op == "request":
                if post_value(request, "agree") != "yes":
                    raise refuse("t3cc04880b0327c368f87")
                signup.request_verification(
                    post_value(request, "email"), current_user=request.user, ip=ip,
                    join_url=request.build_absolute_uri(JOIN),
                    login_url=request.build_absolute_uri(login_url(request, JOIN)),
                    reset_url=request.build_absolute_uri("/password-reset/"),
                )
                notice = texts.text("tad8e59f1e54f0fca8c8c")
            elif op == "complete":
                if not limits.hit("complete", guard.rate_key(ip), 30, 3600):
                    raise refuse("t342642f837c870b31e6a")
                if post_value(request, "agree") != "yes":
                    raise refuse("t3cc04880b0327c368f87")
                signup.complete(key, token, name=post_value(request, "member_name"),
                                password=post_value(request, "password"), confirm=post_value(request, "confirm"),
                                current_user=request.user)
                if request.user.is_authenticated:
                    request.user.refresh_from_db()  # 방금 확인된 기존 계정
                pending, done = None, True
                notice = texts.text("te66fa2c73840bc9239dd")
            else:
                raise refuse("tba44d61a5dc6d955f774")
        except Refused as refused:
            error = refused.message
    response = _join_page(request, error=error, notice=notice, done=done, pending=pending, token=token,
                          status=400 if error else 200)
    if done:
        response.delete_cookie(LINK_COOKIE, path="/", samesite="Lax")
    return response


def csrf_failure(request, reason=""):
    """CSRF 검사 실패(화면을 오래 열어 두었거나 쿠키가 없을 때). 지금 사이트의 「화면이 만료되었습니다…」 문구를 쓴다."""
    message = texts.text("t31a21d895652ea89deb4")
    if request.POST.get("hpc_flow_ajax") == "1":
        # 이용신청 화면 스크립트(fetch)가 보낸 요청: 스크립트가 읽을 수 있게 JSON으로 답한다(M3. 지금 사이트의 nonce 불일치 문구).
        return no_cache(JsonResponse({"success": False, "data": {"message": texts.text("t1a672ccdb3f49d406000")}}, status=403))
    if request.path == JOIN:
        key, token = _link_parts(request)
        return _join_page(request, error=message, pending=signup.pending_for(key, token), token=token, status=403)
    back = request.path if request.path in ("/withdrawal/", "/password-reset/") else MY_PAGE
    response = render(request, "accounts/expired.html", {"message": message, "back": back, "copy": copy}, status=403)
    return auth_headers(response)


# ── 로그인·로그아웃 ──────────────────────────────────────────────────────

def _login_failed(request, redirect_to, status):
    url = login_url(request, redirect_to) if redirect_to else MY_PAGE
    return redirect_no_cache(url + ("&" if "?" in url else "?") + "login_status=" + status)


LOGIN_IP_MAX, LOGIN_IP_WINDOW = 30, 600   # IP 하나에 10분 동안 30번(같은 망을 쓰는 기관에도 넉넉하다)


@sensitive_post_parameters("pwd")
@require_http_methods(["GET", "HEAD", "POST"])
def login_view(request):
    if request.method != "POST":
        # 로그인 화면은 마이페이지의 로그인 패널이다(지금 사이트의 wp-login.php GET → 마이페이지).
        target = safe_redirect_target(request, request.GET.get("redirect_to"), "")
        return redirect_no_cache(login_url(request, target) if target else MY_PAGE)
    ip = guard.client_ip(request)
    if guard.is_blocked(ip):
        return blocked_response()
    identifier, password = post_value(request, "log").strip(), post_value(request, "pwd")
    redirect_to = safe_redirect_target(request, post_value(request, "redirect_to"), "")
    if not identifier or not password:
        return _login_failed(request, redirect_to, "failed")
    if guard.is_locked(identifier, ip):
        audit.record("login.locked", request=request)
        return _login_failed(request, redirect_to, "locked")  # 잠긴 동안은 비밀번호를 확인하지 않는다
    # P031: IP 하나가 받는 비밀번호 검사(해시 계산) 수의 상한. 식별자를 바꿔 가며 보내도 넘지 못한다. 맞든 틀리든 센다.
    if not guard.is_allowed(ip) and not limits.hit("login-ip", guard.rate_key(ip), LOGIN_IP_MAX, LOGIN_IP_WINDOW):
        return _login_failed(request, redirect_to, "locked")
    # 시도는 비밀번호 검사 전에 센다(동시에 보낸 시도가 실패 기록 전에 모두 검사받지 못하게, P031)
    if not guard.reserve_attempt(identifier, ip):
        return _login_failed(request, redirect_to, "locked")
    user = authenticate(request, username=identifier, password=password)
    if user is None:
        guard.record_ip_failure(ip)
        exists, staff_target = audit.login_target(identifier)   # 입력한 글자는 남기지 않는다(있는 계정인가·담당자인가만)
        audit.record("login.fail", request=request, exists=exists, staff_target=staff_target)
        return _login_failed(request, redirect_to, "failed")  # 원인을 구분하지 않는다
    guard.record_success(identifier, ip)
    login(request, user)
    # 「로그인 상태 유지」: 체크하면 14일, 아니면 브라우저를 닫을 때까지.
    request.session.set_expiry(REMEMBER_SECONDS if post_value(request, "rememberme") else 0)
    return redirect_no_cache(redirect_to or MY_PAGE)


def logout_token(request):
    """머리의 로그아웃 링크에 싣는 확인값. 세션에 묶여 있어 남이 만든 링크로는 로그아웃되지 않는다."""
    if not hasattr(request, "session"):
        return ""
    token = request.session.get(LOGOUT_TOKEN)
    if not token:
        token = request.session[LOGOUT_TOKEN] = secrets.token_urlsafe(24)
    return token


@require_http_methods(["GET", "HEAD", "POST"])
def logout_view(request):
    if not request.user.is_authenticated:
        return redirect_no_cache("/")
    expected = request.session.get(LOGOUT_TOKEN, "")
    given = request.GET.get("token", "")
    # POST는 CSRF 검사를 지난 요청이다. GET은 세션의 확인값이 맞을 때만 로그아웃한다.
    if request.method == "POST" or (expected and constant_time_compare(given, expected)):
        logout(request)
        return redirect_no_cache("/")
    return auth_headers(render(request, "accounts/logout_confirm.html"))


# ── 마이페이지 ───────────────────────────────────────────────────────────

@member_required(allow_anonymous=True)
def my_page(request):
    user = request.user
    if not user.is_authenticated:
        fallback = request.build_absolute_uri(MY_PAGE)
        target = safe_redirect_target(request, request.GET.get("redirect_to"), fallback)
        status = request.GET.get("login_status")
        context = {
            "redirect_to": target,
            "login_error": {"failed": texts.text("tbd4e349dbfae7079e31e"), "locked": copy.NEW_LOGIN_LOCKED}.get(status, ""),
            "login_reason": copy.login_reason(request.GET.get("redirect_to", "")),
            "intro": copy.MY_PAGE_INTRO,
        }
        return auth_headers(render(request, "accounts/my_page.html", context))
    error = ""
    if request.method == "POST":  # 이 화면이 받는 동작은 없다
        error = texts.text("t69e7eb026c7c9be72fe8")
    context = {
        "member": user, "initial": user.display_name[:1], "error": error, "intro": copy.MY_PAGE_INTRO,
        "forum_enabled": getattr(settings, "HPC_FORUM_ENABLED", False),
    }
    return auth_headers(render(request, "accounts/my_page.html", context, status=400 if error else 200))


# ── 탈퇴 ────────────────────────────────────────────────────────────────

@sensitive_post_parameters("current_password")
@require_http_methods(["GET", "HEAD", "POST"])
def withdrawal_view(request):
    # 로그인만 요구한다. 이메일 미확인 회원도 탈퇴할 수 있다(지금 사이트와 같음).
    if not request.user.is_authenticated:
        return redirect_no_cache(login_url(request, "/withdrawal/"))
    error = ""
    done = False
    if request.method == "POST":
        try:
            # 계정을 바로 닫는다(D040). 남은 세션은 규칙 코드가 끊고, 이 요청의 세션은 아래에서 끝낸다.
            withdrawal.withdraw(request.user, password=post_value(request, "current_password"),
                                confirmed=post_value(request, "erase_confirm") == "yes")
            logout(request)
            done = True
        except Refused as refused:
            error = refused.message
    context = {"error": error, "done": done, "intro": copy.NEW_WITHDRAWAL_INTRO}
    if not done:
        reason = withdrawal.eligibility(request.user)
        context.update(reason=reason, allowed=reason is None, scope=copy.NEW_WITHDRAWAL_SCOPE,
                       irreversible=copy.NEW_WITHDRAWAL_IRREVERSIBLE)
    else:
        context.update(done_title=copy.NEW_WITHDRAWAL_DONE_TITLE, done_body=copy.NEW_WITHDRAWAL_DONE_BODY)
    # 다른 회원 화면과 같은 머리글(캐시 금지·DENY·same-origin·회원 화면 전용 CSP). 인라인 style과 같은 사이트 폼만 쓴다.
    return auth_headers(render(request, "accounts/withdrawal.html", context, status=400 if error else 200))


# ── 비밀번호 재설정 ──────────────────────────────────────────────────────

class _ResetScreen:
    """재설정 화면 공통: 캐시 금지와 검색 제외."""

    extra_context = {"copy": copy}

    def dispatch(self, request, *args, **kwargs):
        return auth_headers(super().dispatch(request, *args, **kwargs))


class ResetRequestView(_ResetScreen, auth_views.PasswordResetView):
    template_name = "accounts/password_reset_form.html"
    email_template_name = "accounts/mail/password_reset_email.txt"
    subject_template_name = "accounts/mail/password_reset_subject.txt"
    form_class = ResetRequestForm
    success_url = reverse_lazy("password_reset_done")
    extra_email_context = {"head": copy.NEW_RESET_MAIL_HEAD, "tail": copy.NEW_RESET_MAIL_TAIL,
                           "subject": copy.NEW_RESET_SUBJECT}

    def form_valid(self, form):
        # 가입 요청과 같은 방식의 횟수 제한. 계정이 있든 없든 똑같이 센다(있는지 드러나지 않게).
        ip = guard.client_ip(self.request)
        key = keys.email_key(form.cleaned_data["email"])
        try:
            if not limits.hit("reset-ip", guard.rate_key(ip), 20, 3600):
                raise refuse("t342642f837c870b31e6a")
            if not limits.hit("reset-email-minute", key, 1, 60):
                raise refuse("ta0cbce64aaf26cc68f95")
            if not limits.hit("reset-email-hour", key, 5, 3600):
                raise refuse("t56b887acc0fa4ec6fee3")
        except Refused as refused:
            form.add_error(None, refused.message)
            return self.form_invalid(form)
        started = time.monotonic()
        response = super().form_valid(form)   # 계정이 있을 때만 여기서 메일을 보낸다(수백 ms~수 초)
        # 계정이 있든 없든 같은 시간에 답한다(P031). 횟수 제한을 지난 요청만 여기 오므로 이 기다림으로 작업자를 오래 묶을 수 없다.
        time.sleep(max(0.0, settings.HPC_RESET_MIN_SECONDS - (time.monotonic() - started)))
        return response

    def form_invalid(self, form):
        response = super().form_invalid(form)
        response.status_code = 400
        return response


class ResetDoneView(_ResetScreen, auth_views.PasswordResetDoneView):
    template_name = "accounts/password_reset_done.html"


class ResetConfirmView(_ResetScreen, auth_views.PasswordResetConfirmView):
    template_name = "accounts/password_reset_confirm.html"
    form_class = ResetSetPasswordForm
    success_url = reverse_lazy("password_reset_complete")

    # 리퍼러 same-origin(주소에 토큰이 있는 화면)은 _ResetScreen의 auth_headers가 붙인다.

    def form_invalid(self, form):
        response = super().form_invalid(form)
        response.status_code = 400
        return response


class ResetCompleteView(_ResetScreen, auth_views.PasswordResetCompleteView):
    template_name = "accounts/password_reset_complete.html"
