"""이용신청 화면: 이용신청 /application/(작성), 신청현황 /application-status/(목록·상세·내려받기), 미리보기.

지금 사이트 portal.php의 포털 페이지 처리(template_redirect)와 단축코드 [hpc_portal_application]·[hpc_portal_status],
lab.php hpc_post()·hpc_download(), editor.php wp_ajax_hpc_live_preview를 옮긴 것. 규칙은 service.py에 있다.
"""
import os
from urllib.parse import quote

from django.http import FileResponse, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import render as render_template
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from accounts import limits
from accounts.access import member_required, no_cache
from accounts.errors import Refused
from core import audit, texts
from core.csp import allow_wasm
from core.views import post_only

from . import config, documents, formtpl, render, rules, sanitize, service, uploads, validation
from .service import DuplicateWarning, Input

# 화면별 허용 동작(portal.php:45-46). 다른 동작이 오면 「이 화면에서 처리할 수 없는 요청입니다.」
ALLOWED = {
    "application": ["save"],
    "application-status": ["submit", "transition", "reopen", "cancel_amend", "withdraw", "delete", "staff", "correction_request",
                           "correction_decide"],
}
PREVIEW_PER_MINUTE = 20
CONVERT_PER_MINUTE = 6   # 회원 한 사람의 변환 요청(PDF·HWP 내려받기, 서명 칸 계산) 수. 담당자는 여러 신청을 이어 받으므로 뺀다(P031)
NEW_CONVERT_LIMIT = "문서 요청이 많습니다. 잠시 뒤 다시 시도해 주세요."


def _convert_allowed(user):
    return service.is_admin(user) or limits.hit("application-convert", user.pk, CONVERT_PER_MINUTE, 60)


def _page(request, key, body, status=200):
    title = texts.text("t560a559b8d4769ceb7f4" if key == "application" else "t5f7ddc7e1593b1433a45")
    response = render_template(request, "applications/page.html", {"key": key, "title": title, "body": body}, status=status)
    if key == "application":   # 작성 화면만 신청서 미리보기(RHWP WASM)를 싣는다
        allow_wasm(response)
    return no_cache(response)


def _wrap(*, error="", saved=None, body=""):
    """단축코드 감싸기(hpc_portal_capture): 오류가 있으면 오류 문단, 없고 saved가 있으면 결과 문구."""
    head = render.EMPTY
    if error:
        head = render.format_html('<p class="error" role="alert">{}</p>', error)
    elif saved is not None:
        head = render.format_html('<p class="success" role="status">{}</p>', render.result_message(saved))
    return render.cat(render.mark_safe('<div class="portal-service">'), head, body, render.mark_safe("</div>"))


def _error_body(message):
    return render.format_html('<p class="error" role="alert">{}</p>', message)


def _post(request, key):
    """POST 처리(portal.php → hpc_post). 화면 스크립트는 hpc_flow_ajax=1로 보내고 JSON을 받는다."""
    inp = Input(request.POST)
    ajax = inp("hpc_flow_ajax") == "1"
    try:
        if inp("op") not in ALLOWED[key]:
            raise Refused(texts.text("t69e7eb026c7c9be72fe8"))
        result = service.process(request.user, inp, request.FILES)
    except Refused as refused:
        if ajax:
            data = {"message": refused.message}
            if isinstance(refused, DuplicateWarning):
                data.update(duplicate=True, **{"continue": refused.continue_url})
            return no_cache(JsonResponse({"success": False, "data": data}, status=400)), None
        return None, refused
    if ajax:
        return no_cache(JsonResponse({"success": True, "data": result})), None
    return no_cache(HttpResponseRedirect(result["redirect"])), None


def _saved(request):
    return sanitize.text_field(request.GET.get("result", "")) if "saved" in request.GET else None


@member_required
@require_http_methods(["GET", "HEAD", "POST"])
def application(request):
    """이용신청: 신청서 작성(새 신청, ?view=apply&id=N은 기존 신청 고치기)."""
    error, posted, dup = "", None, None
    if request.method == "POST":
        response, refused = _post(request, "application")
        if response:
            return response
        error, posted = refused.message, Input(request.POST)
        if isinstance(refused, DuplicateWarning):
            dup = (True, refused.continue_url)
    ctx, denied = render.Ctx(request), False
    try:
        body = _apply_view(ctx, posted if posted is not None and posted("op") == "save" else None, dup)
    except Refused as refused:
        body = _error_body(refused.message)
        denied = refused.status == 403 and request.method != "POST"   # 남의 신청·없는 신청을 고치려고 연 화면(QA 2026-11-26). 저장 요청의 답은 전과 같다
    return _page(request, "application", _wrap(error=error, saved=_saved(request), body=body),
                 status=403 if denied else 400 if error else 200)


def _apply_view(ctx, posted, dup):
    request = ctx.request
    app_id = sanitize.absint(request.GET.get("id", ""))
    app = service.get(request.user, app_id) if request.GET.get("id") else None
    if app and (app.owner_id != request.user.pk or app.state not in rules.APPLICANT_EDITABLE):
        # 담당자가 남의 신청을 연 것은 권한 없음이라 403(상세·내려받기와 같은 규칙). 본인 신청이 고칠 수 없는 상태인 것은 전과 같다
        raise Refused(rules.RECEIVED_EDIT if app.state == "received" else texts.text("t13a4b4fd0884dfcb1e4c"),
                      403 if app.owner_id != request.user.pk else 400)
    if app and rules.is_purged(app):
        raise Refused("보관 완료 신청은 수정할 수 없습니다.")
    if not app and not config.intake_open():  # 접수 기간 밖에는 새 신청 양식을 보여 주지 않는다
        return render.closed_notice()
    return render.cat(render.round_notice(), render.form_html(ctx, app, posted, dup), render.live_preview_ui(app))


@member_required
@require_http_methods(["GET", "HEAD", "POST"])
def status(request):
    """신청현황: 목록, ?view=detail&id=N 상세, ?view=download&id=N&format=…|file=… 내려받기. 담당자는 전체 신청을 본다."""
    error, denied = "", False
    view = sanitize.text_field(request.GET.get("view", ""))
    if request.method == "POST":
        response, refused = _post(request, "application-status")
        if response:
            return response
        error = refused.message
    elif view == "download":
        try:
            return _download(request)
        except Refused as refused:
            error, denied = refused.message, refused.status == 403
            if denied:   # 남의 신청·없는 신청을 열어 보려 함
                audit.record("download.denied", request=request, user=request.user)
    elif view == "signslots":   # 전자서명: 서명 칸((날인))의 자리만 알려 준다. 서명 그림은 서버로 오지 않는다(결정 P018)
        try:
            app = service.get(request.user, sanitize.absint(request.GET.get("id", "")))
            if rules.is_purged(app):
                raise Refused("보관 완료 신청은 내려받을 수 없습니다.")
            if not _convert_allowed(request.user):
                return no_cache(JsonResponse({"message": NEW_CONVERT_LIMIT}, status=429))
            return no_cache(JsonResponse({"slots": documents.sign_slots(app)}))
        except Refused as refused:
            # 남의 신청·없는 신청은 403(service.get, 둘을 구분하지 않는다). 보관 완료는 내려받기와 같이 400
            return no_cache(JsonResponse({"message": refused.message}, status=403 if refused.status == 403 else 400))
    ctx = render.Ctx(request)
    try:
        if view == "detail":
            back = render.format_html("<p>{}</p>", render.link(texts.text("ta9e385fd115a74c80391"), "status"))
            body = render.cat(back, render.detail_html(ctx, service.get(request.user, sanitize.absint(request.GET.get("id", "")))))
        elif view == "download":
            body = render.EMPTY  # 내려받기 실패: 오류 문단만 그린다(지금 사이트와 같음)
        else:
            body = render.listing_html(ctx)
    except Refused as refused:
        body = _error_body(refused.message)
        denied = denied or refused.status == 403
    # 남의 신청·없는 신청(접근 권한 없음)은 403, 그 밖의 거절은 전과 같이 400
    return _page(request, "application-status", _wrap(error=error, saved=_saved(request), body=body),
                 status=403 if denied else 400 if error else 200)


def _download(request):
    """생성 문서 또는 첨부 내려받기(hpc_download). F12: 주소의 확인값 대신 로그인 + 본인 또는 담당자 검사."""
    app = service.get(request.user, sanitize.absint(request.GET.get("id", "")))
    if rules.is_purged(app):
        raise Refused("보관 완료 신청은 내려받을 수 없습니다.")
    fmt = sanitize.text_field(request.GET.get("format", "")).lower()
    if fmt:
        if fmt in ("pdf", "hwp") and not _convert_allowed(request.user):
            raise Refused(NEW_CONVERT_LIMIT)
        path = documents.document(app, fmt)
        name = f"application-{app.pk}-v{app.version}.{fmt}"
    else:
        token = sanitize.text_field(request.GET.get("file", "")).lower()
        path = name = None
        for entry in app.files or []:
            if entry.get("token") == token:
                path, name = uploads.require_clean(entry), entry.get("name", "")
                break
        if not path:
            raise Refused(texts.text("tafdc66fded0b38f28428"))
    if not os.path.isfile(path):
        raise Refused(texts.text("t55c7961182264fae7045"))
    audit.record("download.ok", request=request, user=request.user, application=app.pk, what=fmt or "file")
    response = FileResponse(open(path, "rb"), content_type="application/octet-stream")
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(name, safe="")
    response["Content-Length"] = str(os.path.getsize(path))
    return no_cache(response)


@post_only
@member_required
@require_http_methods(["POST"])
def preview(request):
    """실시간 출력물 미리보기: 저장하지 않은 입력으로 채운 HWPX를 돌려준다(브라우저가 RHWP WASM으로 그린다)."""
    try:
        if not limits.hit("application-preview", request.user.pk, PREVIEW_PER_MINUTE, 60):
            return no_cache(JsonResponse({"message": rules.NEW_PREVIEW_LIMIT}, status=429))
        inp = Input(request.POST)
        app_id = sanitize.absint(inp("application_id"))
        app = service.get(request.user, app_id) if app_id else None
        if app and rules.is_purged(app):
            raise Refused("보관 완료 신청은 미리 볼 수 없습니다.")
        template = formtpl.for_data(app.data) if app else formtpl.active()
        if sanitize.absint(inp("template_id")) != template.pk:
            raise Refused(texts.text("tcfc61c2e9dcf8aa2e841"))
        today = timezone.localdate().isoformat()
        if formtpl.is_legacy(template):
            data = validation.preview_data(inp, today)
        else:
            data = validation.validate_mapped(inp, template, strict=False, today=today)
        response = HttpResponse(documents.preview_bytes(data, template), content_type="application/octet-stream")
        response["X-Content-Type-Options"] = "nosniff"
        return no_cache(response)
    except Refused as refused:
        return no_cache(JsonResponse({"message": refused.message}, status=400))
