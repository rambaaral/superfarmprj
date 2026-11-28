"""관리 화면(/manage/hpc/…): 사유·알림 설정, 신청 운영 설정, 접수 기간(회차), 일괄 메일, 신청 알림 기록.

지금 사이트 wp-admin의 「신청 양식 > 사유·알림 설정 / 신청 운영 설정 / 접수 기간(회차) / 일괄 메일」과 「도구 > 신청 알림 기록」을 옮긴 것이다
(notify.php, app-settings.php, intake-round.php, bulk-mail.php, status-notices.php). 문구와 칸은 PHP와 같다.
권한(accounts.roles): 설정 네 화면과 일괄 메일은 「사이트 관리자」, 알림 기록은 「심사 담당」 이상. 그 밖의 담당자 계정은 403.
규칙과 저장은 config.py·mailer.py에 있고 여기는 화면만 그린다. 저장이 거절되면 지금 사이트(wp_die)처럼 400 화면에 문구와 돌아가기 링크를 낸다.
"""
from datetime import datetime, timezone as dt_timezone
from functools import wraps
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import admin
from django.http import HttpResponseRedirect
from django.shortcuts import render as render_template
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_http_methods

from accounts import roles
from accounts.access import no_cache
from accounts.errors import Refused

from . import archive, config, mailer, ops, rules, sanitize, scanner, uploads
from .models import Application, BulkCampaign, Digest, Mail
from .render import EMPTY, cat

BASE = "/manage/hpc/"
URLS = {"notify": BASE + "notify-settings/", "app": BASE + "app-settings/", "round": BASE + "intake-round/", "bulk": BASE + "bulk-mail/",
        "log": BASE + "notice-log/", "ops": BASE + "operations/", "archive": BASE + "archive/", "templates": BASE + "templates/"}
CHECKED = mark_safe(" checked")
SELECTED = mark_safe(" selected")
# 새로 쓴 문구(docs/m4/기록.md): 지금 사이트의 알림 기록 화면은 권한이 없으면 아무것도 그리지 않았다.
NEW_LOG_DENIED = "신청 알림 기록을 볼 권한이 없습니다."


def _page(request, title, body, status=200):
    context = {**admin.site.each_context(request), "title": title, "body": body}
    return no_cache(render_template(request, "applications/manage/page.html", context, status=status))


def _refused(request, title, message, back_url, back_label, status=400):
    body = format_html('<p class="errornote">{}</p><p><a href="{}">{}</a></p>', message, back_url, back_label)
    return _page(request, title, body, status)


def gate(check, denied):
    """역할 관문. /manage/ 전체는 ManageGateMiddleware가 담당자 계정(is_staff)만 들인다. 여기서는 역할을 본다."""

    def decorate(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not check(request.user):
                return _page(request, "권한 없음", format_html('<p class="errornote">{}</p>', denied), 403)
            return view(request, *args, **kwargs)

        return wrapper

    return decorate


def _csrf(request):
    from django.middleware.csrf import get_token

    return format_html('<input type="hidden" name="csrfmiddlewaretoken" value="{}">', get_token(request))


def _saved(request, text="설정을 저장했습니다."):
    return format_html('<p class="success">{}</p>', text) if "saved" in request.GET else EMPTY


def _kst(moment):
    return mailer.kst(moment) if moment else ""


# ── 처음 화면 ───────────────────────────────────────────────────────────

@gate(roles.is_reviewer, "이용신청 운영 화면을 볼 권한이 없습니다.")
def index(request):
    links = [("신청현황 (전체 신청·처리)", "/application-status/"), ("신청 알림 기록", URLS["log"])]
    if roles.is_site_admin(request.user):
        links += [("사유·알림 설정", URLS["notify"]), ("신청 운영 설정", URLS["app"]), ("접수 기간(회차)", URLS["round"]),
                  ("신청서 양식", URLS["templates"]),
                  ("일괄 메일", URLS["bulk"]), ("신청서 보관", URLS["archive"]), (rules.T("t0c31a24ac7042f18e608"), URLS["ops"])]
    items = cat(*[format_html('<li><a href="{}">{}</a></li>', url, label) for label, url in links])
    return _page(request, "이용신청 운영", format_html("<ul>{}</ul>", items))


# ── 사유·알림 설정 ──────────────────────────────────────────────────────

@gate(roles.is_site_admin, "사유·알림 설정을 바꿀 권한이 없습니다.")
@require_http_methods(["GET", "HEAD", "POST"])
def notify_settings(request):
    title = "신청 사유·알림 설정"
    if request.method == "POST":
        try:
            config.save_notify_settings(request.POST, request.user)
        except Refused as refused:
            return _refused(request, "사유·알림 설정 안내", refused.message, URLS["notify"], "사유·알림 설정으로 돌아가기")
        return HttpResponseRedirect(URLS["notify"] + "?saved=1")
    s = config.notify_settings()
    out = [_saved(request)]
    if not s["digest_to"]:
        out.append(mark_safe('<p class="warning hpc-no-recipients"><strong>담당자 알림 받는 주소가 설정되지 않았습니다.</strong> 지금은 받는 사람이 없어 '
                             "담당자 묶음 알림을 보내지 않습니다. 기관이 지정한 업무용 공용 주소를 아래 「받는 주소」에 적어 저장하세요(소스코드에는 주소를 "
                             "두지 않습니다).</p>"))
    digest_state = f"켜짐 (매일 {s['digest_time']} KST 이후 한 번)" if s["digest"] else "꺼짐"
    out.append(format_html("<p>신청인 접수 확인 메일: <strong>{}</strong> · 담당자 묶음 알림: <strong>{}</strong></p>",
                           "켜짐" if s["receipt_mail"] else "꺼짐", digest_state))
    today = Digest.objects.filter(day=timezone.localdate()).first()
    if today:
        out.append(format_html("<p>오늘 묶음 알림: {}</p>", f"{mailer.DIGEST_LABELS.get(today.status, today.status)} · {today.count}건"))
    out += [format_html('<form method="post" action="{}">', URLS["notify"]), _csrf(request),
            mark_safe("<h2>처리 사유 목록</h2><p>관리자가 보완 요청·미선정으로 처리할 때 고르는 사유입니다. 한 줄에 하나씩 적습니다(한 줄 60자 이내). "
                      "「기타」는 지워도 늘 목록 끝에 붙고, 「기타」를 고르면 신청인에게 보내는 메시지를 꼭 적어야 합니다. 이미 처리한 신청의 사유 문구는 "
                      '목록을 바꿔도 그대로 남습니다.</p><table class="form-table" role="presentation">')]
    for state, label in (("needs_revision", "보완 요청 사유"), ("rejected", "미선정 사유")):
        out.append(format_html('<tr><th scope="row"><label for="reasons_{0}">{1}</label></th><td><textarea id="reasons_{0}" '
                               'name="reasons_{0}" rows="8" class="large-text">{2}</textarea></td></tr>',
                               state, label, "\n".join(s["reasons"][state])))
    out.append(mark_safe("</table><h2>메일 알림</h2><p>두 알림 모두 처음에는 꺼져 있습니다. 꺼져 있으면 메일을 예약하거나 보내지 않습니다. 처리 상태 안내 "
                         "메일(보완 요청·선정 등)은 이 설정과 상관없이 지금처럼 보냅니다. 메일에는 신청서와 첨부파일을 넣지 않습니다.</p>"
                         '<table class="form-table" role="presentation">'))
    out.append(format_html('<tr><th scope="row">신청인 접수 확인 메일</th><td><label><input type="checkbox" name="receipt_mail" value="1"{}> '
                           '켜기</label><p class="description">신청인이 제출·재제출하면 신청인 계정 이메일로 「제출 완료」 안내(접수번호·제출 시각·'
                           "신청 확인 주소, 모의 표시)를 보냅니다.</p></td></tr>", CHECKED if s["receipt_mail"] else EMPTY))
    out.append(format_html('<tr><th scope="row">담당자 묶음 알림</th><td><label><input type="checkbox" name="digest" value="1"{}> 켜기</label>'
                           '<p class="description">하루 한 번, 지난 알림 이후 들어온 새 제출·재제출 목록(접수번호·과제명·제출/재제출·시각·관리자 '
                           "화면 주소)을 보냅니다. 0건이면 보내지 않고 「확인함」만 기록합니다. 처음 켜면 켠 때부터 들어온 제출만 셉니다.</p></td></tr>",
                           CHECKED if s["digest"] else EMPTY))
    out.append(format_html('<tr><th scope="row"><label for="digest_to">받는 주소</label></th><td><textarea id="digest_to" name="digest_to" '
                           'rows="3" class="regular-text">{}</textarea><p class="description">한 줄에 하나씩(또는 쉼표로 나눠), 10개까지. '
                           "기관이 지정한 업무용 공용 주소를 적습니다. 묶음 알림을 켜려면 하나 이상 필요합니다.</p></td></tr>",
                           "\n".join(s["digest_to"])))
    out.append(format_html('<tr><th scope="row"><label for="digest_time">보내는 시각 (KST)</label></th><td><input id="digest_time" '
                           'name="digest_time" type="time" required value="{}"><p class="description">이 시각이 지난 뒤 처음 도는 5분 작업에서 '
                           "보냅니다(하루 한 번).</p></td></tr>", s["digest_time"]))
    out.append(format_html('</table><p class="submit"><input type="submit" class="button button-primary" value="설정 저장"></p></form>'
                           '<p><a href="{}">신청 알림 기록 보기</a></p>', URLS["log"]))
    out.append(_log_table("notify_settings"))
    return _page(request, title, cat(*out))


def _log_table(key):
    """설정 변경 기록(최근 30건). 지금 사이트는 옵션에만 남기고 화면에 보이지 않았다."""
    rows = mailer.settings_log(key)
    if not rows:
        return EMPTY
    items = [format_html("<tr><td>{}</td><td>{}</td><td>{}</td></tr>", _kst(row.at) + " KST",
                         row.by.display_name if row.by else "(삭제된 계정)", _log_text(row.entry)) for row in rows]
    return format_html('<details class="hpc-settings-log"><summary>설정 변경 기록 (최근 {}건)</summary><table class="widefat"><thead><tr>'
                       "<th>바꾼 때</th><th>바꾼 사람</th><th>내용</th></tr></thead><tbody>{}</tbody></table></details>",
                       config.LOG_KEEP, cat(*items))


def _log_text(entry):
    import json

    return json.dumps(entry, ensure_ascii=False, sort_keys=True)


# ── 신청 운영 설정 ──────────────────────────────────────────────────────

@gate(roles.is_site_admin, "신청 운영 설정을 바꿀 권한이 없습니다.")
@require_http_methods(["GET", "HEAD", "POST"])
def app_settings(request):
    if request.method == "POST":
        try:
            config.save_app_settings(request.POST, request.user)
        except Refused as refused:
            return _refused(request, "신청 운영 설정 안내", refused.message, URLS["app"], "신청 운영 설정으로 돌아가기")
        return HttpResponseRedirect(URLS["app"] + "?saved=1")
    s = config.app_settings()
    out = [_saved(request)]
    if not config.notify_settings()["digest_to"]:
        out.append(format_html('<p class="warning">담당자 알림 받는 주소가 설정되지 않았습니다. 지금은 받는 사람이 없어 담당자 묶음 알림을 보내지 않습니다. '
                               '<a href="{}">사유·알림 설정</a>에서 기관이 지정한 업무용 주소를 적어 주세요.</p>', URLS["notify"]))
    tag = "DEMO" if s["demo_receipt"] else config.receipt_year()
    out.append(format_html("<p>지금 새 접수번호: <strong>HPC-{}-000000</strong> 형식 · 첨부 크기 한도: <strong>파일당 {}MB</strong></p>",
                           tag, s["upload_mb"]))
    out += [format_html('<form method="post" action="{}">', URLS["app"]), _csrf(request),
            mark_safe('<table class="form-table" role="presentation">')]
    out.append(format_html('<tr><th scope="row"><label for="upload_mb">첨부 크기 한도 (MB)</label></th><td><input id="upload_mb" name="upload_mb" '
                           'type="number" min="1" max="{}" required value="{}"><p class="description">서명 신청서·추가파일 한 개마다의 '
                           "최대 크기입니다. 기본 10MB. 이 값은 사이트 업로드 설정값이며 기관 기준이 아닙니다.</p></td></tr>",
                           config.UPLOAD_MB_CAP, s["upload_mb"]))
    out.append(format_html('<tr><th scope="row">데모 접수번호</th><td><label><input type="checkbox" name="demo_receipt" value="1"{}> 켜기 — 새 '
                           '접수번호를 HPC-DEMO-000001처럼 시험용임이 분명한 번호로 만듭니다</label><p class="description">기본 켜짐. 이미 받은 '
                           "접수번호는 바꾸지 않습니다. 끄면 HPC-연도-일련번호(연도는 회차 사용 연도, 회차가 없으면 제출 연도)로 돌아갑니다. 같은 번호가 "
                           "이미 있으면 겹치지 않게 건너뜁니다.</p></td></tr>",
                           CHECKED if s["demo_receipt"] else EMPTY))
    out.append(format_html('<tr><th scope="row"><label for="correction_days">결과 정정 요청 기간 (일)</label></th><td><input id="correction_days" '
                           'name="correction_days" type="number" min="0" max="3650" value="{}"><p class="description">0 = 제한 없음(기본). '
                           "결과(선정·미선정) 뒤 이 기간 안에만 정정을 요청할 수 있습니다. 정정은 「요청 → 사이트 관리자 승인 → 신청인 재통지」로 "
                           "진행합니다.</p></td></tr>", s["correction_days"]))
    out.append(format_html('<tr><th scope="row"><label for="round_limit">회차당 신청 건수 한도 (한 사람)</label></th><td><input id="round_limit" '
                           'name="round_limit" type="number" min="0" max="100" value="{}"><p class="description">0 = 끔(기본). 미선정·철회 '
                           "신청은 세지 않습니다. 같은 신청자·회차·과제·사용 구분(신청 유형)의 중복은 이 설정과 상관없이 경고하고 기존 신청 이어쓰기를 "
                           "안내합니다.</p></td></tr>", s["round_limit"]))
    out.append(format_html('<tr><th scope="row">결과 뒤 사이트 자동 삭제</th><td><label><input type="checkbox" name="site_purge" value="1"{}> '
                           '켜기 — 센터 보관소(K8) 보관이 확인된 신청 자료를 사이트에서 지웁니다</label><p class="description">기본 꺼짐: {}. 켜면 '
                           "결과(선정·미선정·철회)가 난 신청의 내용을 그 접수 회차가 끝날 때 지우고(접수번호와 처리 상태 기록은 남김), 한 번도 "
                           "제출하지 않은 작성 중 신청은 회차가 끝날 때 삭제합니다. 꺼져 있어도 서명본을 제출할 때와 결과가 정해질 때 K8 "
                           "보관(사본 전송·수신 확인)은 그대로 합니다.</p></td></tr>", CHECKED if s["site_purge"] else EMPTY, rules.RETENTION_TEXT))
    out.append(format_html('<tr><th scope="row"><label for="notice_log_days">알림 기록 정리 기간 (일)</label></th><td><input id="notice_log_days" '
                           'name="notice_log_days" type="number" min="0" max="3650" value="{}"><p class="description">0 = 자동 삭제 안 함(기본). '
                           "정하면 그 기간이 지난 처리 상태 안내·접수 확인·묶음 알림 기록을 5분 작업이 지웁니다(보관 절차가 아직 확인해야 하는 기록은 "
                           "남김).</p></td></tr>", s["notice_log_days"]))
    out.append(format_html('<tr><th scope="row"><label for="bulk_mask_days">일괄 메일 받는 사람 가림 (일)</label></th><td><input id="bulk_mask_days" '
                           'name="bulk_mask_days" type="number" min="0" max="3650" value="{}"><p class="description">0 = 가리지 않음(기본). '
                           "정하면 끝난 묶음의 받는 주소를 그 기간 뒤 가린 값으로 바꾸고 이름·과제명을 지웁니다.</p></td></tr>", s["bulk_mask_days"]))
    out.append(mark_safe('</table><p class="submit"><input type="submit" class="button button-primary" value="설정 저장"></p></form>'))
    out.append(_log_table("app_settings"))
    return _page(request, "신청 운영 설정", cat(*out))


# ── 접수 기간(회차) ─────────────────────────────────────────────────────

@gate(roles.is_site_admin, "접수 기간을 바꿀 권한이 없습니다.")
@require_http_methods(["GET", "HEAD", "POST"])
def intake_round(request):
    if request.method == "POST":
        op = request.POST.get("op", "")
        try:
            if op == "save":
                config.save_round(request.POST, request.user)
            elif op == "clear":
                config.clear_round(request.POST, request.user)
            else:
                raise Refused("지원하지 않는 작업입니다.")
        except Refused as refused:
            return _refused(request, "접수 기간 설정 안내", refused.message, URLS["round"], "접수 기간 설정으로 돌아가기")
        return HttpResponseRedirect(URLS["round"] + "?" + urlencode({"saved": op}))
    r = config.current_round()
    v = config.raw_round()
    out = []
    if "saved" in request.GET:
        out.append(format_html('<p class="success">{}</p>',
                               "회차 설정을 해제했습니다. 이제 접수는 닫혀 있고, 사용기간은 예전 고정 문구로 출력합니다."
                               if request.GET.get("saved") == "clear" else "접수 기간을 저장했습니다."))
    if not r:
        out.append(format_html("<p><strong>현재: 회차 설정 없음</strong> — 접수가 닫혀 있습니다(새 신청과 첫 제출을 받지 않습니다). 사용기간은 「{}」, "
                               "접수번호 연도는 제출한 해로 정합니다.</p>", config.USAGE_PERIOD_DEFAULT))
    else:
        now = timezone.now()
        start, end = config._round_dt(r["start"]), config._round_dt(r["end"])
        state = "접수 전" if start and now < start else ("접수 마감" if end and now > end else "접수 중")
        link = (format_html('<br>공식 안내 링크: <a href="{0}" target="_blank" rel="noopener">{0}</a>', r["notice_url"])
                if r.get("notice_url") else EMPTY)
        out.append(format_html("<p><strong>현재: {}</strong> (회차 코드 {})<br>접수 기간 {} · 사용기간 {} · 접수번호 HPC-{}-000000{}</p>",
                               f'{r["name"]} · {state}', r["id"], config.intake_window_text(), config.usage_period_text(),
                               "DEMO" if config.app_settings()["demo_receipt"] else str(int(r["year"])), link))
    out.append(mark_safe("<p>시각은 사이트 시간대(Asia/Seoul) 기준입니다. 접수 기간 밖에는 새 신청 작성과 첫 제출을 막습니다. 보완 요청을 받은 신청의 "
                         "재제출과, 제출한 신청을 고친 뒤의 재제출은 기간 밖에도 받습니다.</p>"
                         "<p>같은 과제(과제번호, 없으면 과제명)는 한 회차에 한 건만 신청할 수 있습니다. 회차 코드가 같으면 같은 회차로 봅니다. 이름이나 "
                         "날짜만 고치면 회차 코드는 그대로이고, 다음 회차를 받을 때는 「새 회차로 시작」에 체크하세요.</p>"))
    out += [format_html('<form method="post" action="{}">', URLS["round"]), _csrf(request),
            mark_safe('<input type="hidden" name="op" value="save"><table class="form-table" role="presentation">')]

    def row(label, html):
        out.append(format_html('<tr><th scope="row">{}</th><td>{}</td></tr>', label, html))

    row(mark_safe('<label for="round_name">회차 이름</label>'),
        format_html('<input id="round_name" name="round_name" class="regular-text" maxlength="60" required placeholder="2027년 상반기" '
                    'value="{}">', v.get("name", "")))
    row(mark_safe('<label for="intake_start">접수 시작</label>'),
        format_html('<input id="intake_start" name="intake_start" type="datetime-local" required value="{}">',
                    str(v.get("start", "")).replace(" ", "T")))
    row(mark_safe('<label for="intake_end">접수 마감</label>'),
        format_html('<input id="intake_end" name="intake_end" type="datetime-local" required value="{}"><p class="description">이 시각까지 '
                    "받습니다(분 단위).</p>", str(v.get("end", "")).replace(" ", "T")))
    row(mark_safe('<label for="use_start">사용 시작일</label>'),
        format_html('<input id="use_start" name="use_start" type="date" required value="{}">', v.get("use_start", "")))
    row(mark_safe('<label for="use_end">사용 종료일</label>'),
        format_html('<input id="use_end" name="use_end" type="date" required value="{}"><p class="description">신청서·문서의 「사용기간」에 '
                    "들어갑니다. 이미 제출한 신청은 제출할 때의 사용기간을 유지합니다.</p>", v.get("use_end", "")))
    row(mark_safe('<label for="year">사용 연도</label>'),
        format_html('<input id="year" name="year" type="number" min="2000" max="2100" required value="{}"><p class="description">「데모 '
                    "접수번호」를 끈 경우 접수번호 HPC-연도-일련번호의 연도입니다(신청 운영 설정, 기본은 HPC-DEMO-일련번호).</p>",
                    str(v.get("year", ""))))
    row(mark_safe('<label for="notice_url">공식 안내 링크 (선택)</label>'),
        format_html('<input id="notice_url" name="notice_url" type="url" class="regular-text" maxlength="500" placeholder="https://" '
                    'value="{}"><p class="description">이 회차의 공식 공고·안내 페이지 주소입니다. 신청 화면에 「공식 안내(공고) 보기」로 보입니다. '
                    "이 사이트의 신청은 모의 절차이며 공식 신청은 공고를 따릅니다.</p>", str(v.get("notice_url", "") or "")))
    row("회차 코드",
        mark_safe('<label><input type="checkbox" name="new_round" value="1"> 새 회차로 시작 (회차 코드를 새로 만들어 과제 중복 확인을 새로 '
                  "시작합니다)</label>") if r else
        mark_safe('<label><input type="checkbox" name="new_round" value="1"> 새 회차로 시작</label><p class="description">체크하지 않으면 회차 '
                  "설정 전에 받은 신청과 같은 회차(코드 base)로 봅니다. 지금 받고 있는 회차를 설정하는 경우에는 체크하지 마세요.</p>"))
    out.append(mark_safe('</table><p class="submit"><input type="submit" class="button button-primary" value="접수 기간 저장"></p></form>'))
    if r:
        out += [format_html("<hr><h2>회차 설정 해제</h2><p>해제하면 접수가 닫히고(이 회차는 끝난 것으로 봅니다), 사용기간은 예전 고정 문구로 "
                            "출력합니다.</p>"
                            '<form method="post" action="{}">', URLS["round"]), _csrf(request),
                mark_safe('<input type="hidden" name="op" value="clear"><label><input type="checkbox" name="confirm_clear" value="1" '
                          'required> 회차 설정을 해제합니다.</label><p class="submit"><input type="submit" class="button" '
                          'value="회차 설정 해제"></p></form>')]
    out.append(_log_table("intake_round"))
    return _page(request, "접수 기간(회차) 설정", cat(*out))


# ── 일괄 메일 ───────────────────────────────────────────────────────────

def _bulk_url(**args):
    return URLS["bulk"] + ("?" + urlencode(args) if args else "")


def _bulk_refused(request, message, **back):
    return _refused(request, "일괄 메일 안내", message, _bulk_url(**back), "일괄 메일 화면으로 돌아가기")


def _user_label(user, user_id=None):
    return user.display_name if user else "(삭제된 계정)"


@gate(roles.is_site_admin, "일괄 메일을 다룰 권한이 없습니다.")
@require_http_methods(["GET", "HEAD", "POST"])
def bulk_mail(request):
    if request.method == "POST":
        return _bulk_post(request)
    tab = sanitize.text_field(request.GET.get("tab", "compose")) or "compose"
    s = config.bulk_settings()
    tabs = []
    for key, label in (("compose", "쓰기"), ("log", "보낸 기록"), ("settings", "설정")):
        active = tab == key or (key == "compose" and tab == "preview") or (key == "log" and tab == "detail")
        tabs.append(format_html('<a class="nav-tab{}" href="{}">{}</a>', " nav-tab-active" if active else "", _bulk_url(tab=key), label))
    out = [format_html('<nav class="nav-tab-wrapper">{}</nav>', cat(*tabs))]
    if s["enabled"]:
        out.append(format_html("<p>「일괄 메일 보내기」: <strong>켜짐</strong> · 시간당 최대 {}통</p>", mailer.bulk_hour_cap(s["per_hour"])))
    else:
        out.append(mark_safe('<p class="warning">「일괄 메일 보내기」 설정이 <strong>꺼져 있습니다</strong>. 받는 사람 고르기와 미리 보기는 할 수 '
                             "있지만 실제로 보내지는 않습니다.</p>"))
    view = {"preview": _bulk_preview, "log": _bulk_log, "detail": _bulk_detail, "settings": _bulk_settings}.get(tab, _bulk_compose)
    out.append(view(request))
    return _page(request, "일괄 메일", cat(*out))


def _bulk_post(request):
    post = request.POST
    action = post.get("action", "")
    if action == "hpc_bulk_preview":
        round_code, state = post.get("round", "").strip(), post.get("state", "").strip()
        try:
            ids = [sanitize.absint(v) for v in post.getlist("ids[]") + post.getlist("ids")]
            token = mailer.bulk_preview(request.user, round_code, state, ids, post.get("subject", ""), post.get("body", ""))
        except Refused as refused:
            return _bulk_refused(request, refused.message, round=round_code, state=state)
        return HttpResponseRedirect(_bulk_url(tab="preview", draft=token))
    if action == "hpc_bulk_send":
        token = post.get("draft", "")
        try:
            campaign, made = mailer.bulk_send(request.user, token, post.get("confirm", ""), post.get("n", ""))
        except Refused as refused:
            if not mailer.bulk_token_ok(token):
                return _bulk_refused(request, refused.message)
            return _bulk_refused(request, refused.message, tab="preview", draft=token)
        return HttpResponseRedirect(_bulk_url(tab="detail", c=campaign.token, **({"created": 1} if made else {"dup": 1})))
    if action == "hpc_bulk_cancel":
        token = post.get("c", "")
        campaign = BulkCampaign.objects.filter(token=token).first() if mailer.bulk_token_ok(token) else None
        if not campaign:
            return _bulk_refused(request, "일괄 메일 기록을 찾을 수 없습니다.", tab="log")
        if post.get("confirm_cancel", "") != "1":
            return _bulk_refused(request, "중지 확인란에 체크해 주세요.", tab="detail", c=token)
        return HttpResponseRedirect(_bulk_url(tab="detail", c=token, cancelled=mailer.bulk_cancel(campaign, request.user)))
    if action == "hpc_bulk_settings":
        try:
            config.save_bulk_settings(post, request.user)
        except Refused as refused:
            return _bulk_refused(request, refused.message, tab="settings")
        return HttpResponseRedirect(_bulk_url(tab="settings", saved=1))
    return _bulk_refused(request, "지원하지 않는 작업입니다.")


def _bulk_compose(request):
    draft = mailer.bulk_draft_mine(request.user, sanitize.text_field(request.GET.get("draft", "")))
    d = draft.data if draft else {}
    round_code = sanitize.text_field(request.GET["round"]) if "round" in request.GET else d.get("round", "")
    state = sanitize.text_field(request.GET["state"]) if "state" in request.GET else d.get("state", "selected")
    states = mailer.bulk_states()
    if state not in states:
        state = "selected"
    rounds = mailer.bulk_rounds()
    out = [mark_safe("<p>선정 뒤 별도 안내처럼 여러 신청인에게 같은 안내를 보낼 때 씁니다. 받는 사람마다 한 통씩 따로 보내므로 서로의 주소가 보이지 않습니다. "
                     "신청서·첨부파일·내부 메모는 넣지 않습니다.</p>"),
           format_html('<h2>1. 받는 사람 고르기</h2><form method="get" action="{}"><label for="bulk-round">회차</label> '
                       '<select id="bulk-round" name="round"><option value="">전체 회차</option>{}</select> <label for="bulk-state">상태'
                       '</label> <select id="bulk-state" name="state">{}</select> <button class="button">조건으로 찾기</button></form>',
                       URLS["bulk"],
                       cat(*[format_html('<option value="{}"{}>{}</option>', k, SELECTED if round_code == k else EMPTY, label)
                             for k, label in rounds.items()]),
                       cat(*[format_html('<option value="{}"{}>{}</option>', k, SELECTED if state == k else EMPTY, label)
                             for k, label in states.items()]))]
    candidates = mailer.bulk_candidates(round_code, state)
    if d and d.get("round", "") == round_code and d.get("state", "") == state:
        selected = [int(i) for i in d.get("ids", [])]
    else:
        selected = list(candidates)
    people, skipped = mailer.bulk_people(list(candidates.values()))
    out.append(format_html("<p>조건에 맞는 신청 <strong>{}건</strong> · 보낼 수 있는 받는 사람 <strong>{}명</strong> (같은 계정 이메일은 한 통만){}</p>",
                           len(candidates), len(people),
                           format_html(" · 계정 이메일이 없거나 올바르지 않아 뺄 신청 <strong>{}건</strong>", len(skipped)) if skipped else EMPTY))
    out += [format_html('<form method="post" action="{}" id="hpc-bulk-compose">', URLS["bulk"]), _csrf(request),
            format_html('<input type="hidden" name="action" value="hpc_bulk_preview"><input type="hidden" name="round" value="{}">'
                        '<input type="hidden" name="state" value="{}">', round_code, state)]
    if candidates:
        out.append(mark_safe('<p><button type="button" class="button" data-bulk-check="1">전체 선택</button> <button type="button" '
                             'class="button" data-bulk-check="0">전체 해제</button></p><table class="widefat striped" '
                             'data-hpc-w="960"><thead><tr><th class="hpc-th-check"><span class="screen-reader-text">선택</span></th>'
                             "<th>접수번호</th><th>과제명</th><th>신청인</th><th>받는 주소</th></tr></thead><tbody>"))
        for app_id, item in candidates.items():
            ok = item["email"] != ""
            title = item["title"] if item["title"] != "" else ("(보관 완료 — 신청 자료 삭제됨)" if item["purged"] else "(제목 없음)")
            address = (mailer.bulk_mask(item["email"]) if ok else
                       format_html("<em>{}</em>", "계정 이메일이 올바르지 않음 — 제외" if item["user"] else "계정 없음 — 제외"))
            out.append(format_html('<tr><td><input type="checkbox" name="ids[]" value="{0}" id="bulk-id-{0}"{1}{2}></td><td>'
                                   '<label for="bulk-id-{0}">{3}</label></td><td>{4}</td><td>{5}</td><td>{6}</td></tr>',
                                   app_id, CHECKED if ok and app_id in selected else EMPTY, EMPTY if ok else mark_safe(" disabled"),
                                   item["receipt"], title, item["name"], address))
        out.append(mark_safe("</tbody></table>"))
    else:
        out.append(mark_safe("<p><em>조건에 맞는 신청이 없습니다.</em></p>"))
    # P029: 담당자 메일함처럼 쓴 그대로 보낸다. 새로 쓸 때만 본문 아래에 메일함 서명을 미리 넣는다(보낼 때 다시 붙이지 않음).
    if d:
        body = d.get("body", "")
    else:
        from staffmail import send as staffmail_send  # 메일함 서명(P027)을 같이 쓴다

        sig = staffmail_send.signature()
        body = f"\n\n{sig}" if sig else ""
    out.append(format_html('<h2>2. 제목과 본문</h2><p>보내는 주소: <code>{}</code></p><table class="form-table" role="presentation"><tr>'
                           '<th scope="row"><label for="bulk-subject">제목</label></th><td><input id="bulk-subject" name="subject" '
                           'class="regular-text" maxlength="{}" required value="{}"><p class="description">{}자 이내.</p></td></tr>',
                           settings.DEFAULT_FROM_EMAIL, mailer.BULK_SUBJECT_MAX, d.get("subject", ""), mailer.BULK_SUBJECT_MAX))
    out.append(format_html('<tr><th scope="row"><label for="bulk-body">본문</label></th><td><textarea id="bulk-body" name="body" rows="14" '
                           'class="large-text" maxlength="{}" required>{}</textarea><p class="description">일반 글(서식 없음), {}자 이내. '
                           "쓴 그대로 보냅니다. 바꿔 넣기: <code>{{이름}}</code> 신청인 이름, <code>{{접수번호}}</code>, <code>{{과제명}}</code> "
                           '(한 사람이 신청을 여러 건 골랐으면 쉼표로 이어 넣습니다). 서명은 <a href="{}">메일함 서명</a>에서 정합니다.</p></td></tr>'
                           "</table>", mailer.BULK_BODY_MAX, body, f"{mailer.BULK_BODY_MAX:,}", reverse("staffmail_signature")))
    if candidates:
        out.append(mark_safe('<p class="submit"><input type="submit" class="button button-primary" value="미리 보기"></p>'))
    out.append(mark_safe("</form>"))
    return cat(*out)


def _bulk_preview(request):
    token = sanitize.text_field(request.GET.get("draft", ""))
    draft = mailer.bulk_draft_mine(request.user, token)
    if not draft:
        return format_html('<p>미리 보기 정보가 없거나 기한(하루)이 지났습니다. <a href="{}">처음부터 다시</a></p>', _bulk_url())
    d = draft.data
    try:
        resolved = mailer.bulk_resolve(str(d["round"]), str(d["state"]), list(d["ids"]))
    except Refused as refused:
        return format_html('<p class="errornote">{}</p><p><a href="{}">받는 사람 다시 고르기</a></p>', refused.message, _bulk_url(draft=token))
    n, first, rounds = len(resolved["people"]), resolved["people"][0], mailer.bulk_rounds()
    s = config.bulk_settings()
    out = [format_html("<h2>미리 보기</h2><p>조건: 회차 {} · 상태 {} · 고른 신청 {}건 · 받는 사람 <strong>{}명</strong>{}</p>",
                       "전체 회차" if d["round"] == "" else rounds.get(d["round"], d["round"]),
                       mailer.bulk_states().get(d["state"], d["state"]), len(resolved["ids"]), n,
                       f" · 계정 이메일이 없어 뺀 신청 {len(resolved['skipped'])}건" if resolved["skipped"] else "")]
    if n != int(d["n"]):
        out.append(format_html('<p class="warning">미리 보기를 만든 뒤 받는 사람 수가 바뀌었습니다({}명 → {}명). 받는 사람을 다시 골라 주세요.</p>',
                               int(d["n"]), n))
    out.append(format_html('<h3>첫 받는 사람 기준 메일 ({})</h3><div class="hpc-bulk-preview">'
                           '<p><strong>제목:</strong> <span id="bulk-preview-subject">{}</span>'
                           '</p><pre id="bulk-preview-body">{}</pre></div>',
                           mailer.bulk_mask(first["email"]), mailer.bulk_subject(d["subject"], first), mailer.bulk_body(d["body"], first)))
    rows = cat(*[format_html("<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>", i + 1, mailer.bulk_mask(p["email"]), p["name"],
                             ", ".join(p["receipts"])) for i, p in enumerate(resolved["people"])])
    out.append(format_html('<details class="hpc-gap-top"><summary>받는 사람 {}명 보기</summary><table class="widefat striped" '
                           'data-hpc-w="760"><thead><tr><th>#</th><th>받는 주소</th><th>이름</th><th>접수번호</th></tr></thead><tbody>{}'
                           "</tbody></table></details>", n, rows))
    if resolved["skipped"]:
        out.append(format_html("<p>뺀 신청: {}</p>", ", ".join(item["receipt"] for item in resolved["skipped"])))
    out.append(mark_safe("<h2>보내기 확인</h2>"))
    if not s["enabled"]:
        out.append(mark_safe("<p><strong>지금은 「일괄 메일 보내기」 설정이 꺼져 있어 아래 단추를 눌러도 보내지 않습니다.</strong></p>"))
    out += [format_html('<form method="post" action="{}" id="hpc-bulk-confirm">', URLS["bulk"]), _csrf(request),
            format_html('<input type="hidden" name="action" value="hpc_bulk_send"><input type="hidden" name="draft" value="{0}">'
                        '<input type="hidden" name="n" value="{1}"><p><label><input type="checkbox" name="confirm" value="1" required> '
                        "<strong>{1}명에게 보냅니다.</strong> 보낸 메일은 되돌릴 수 없습니다(남은 발송은 「보낸 기록」에서 중지할 수 있음).</label></p>"
                        '<p>시간당 최대 {2}통씩 5분 작업이 차례로 보냅니다.</p><input type="submit" class="button button-primary" '
                        'value="{1}명에게 보내기"> <a class="button" href="{3}">고치기</a></form>',
                        token, int(d["n"]), mailer.bulk_hour_cap(s["per_hour"]), _bulk_url(draft=token))]
    return cat(*out)


def _bulk_log(request):
    keep = config.app_settings()["bulk_mask_days"]
    note = (f"받는 사람 주소·이름은 만든 날부터 {keep}일 뒤 지웁니다(제목·본문·발송 결과는 남김)." if keep > 0
            else f"받는 사람 주소·이름 보관: {rules.RETENTION_TEXT}(신청 운영 설정에서 기간을 정할 수 있음).")
    out = [format_html("<h2>보낸 기록</h2><p>메일 시스템 접수는 실제 수신함 도착을 뜻하지 않습니다. 받는 주소는 일부만 보여 줍니다. {}</p>"
                       '<table class="widefat striped"><thead><tr><th>만든 때</th><th>보낸 사람</th><th>제목</th><th>대상</th><th>보냄</th>'
                       "<th>실패</th><th>대기</th><th>제외·중지</th><th>상태</th><th></th></tr></thead><tbody>", note)]
    campaigns = list(BulkCampaign.objects.select_related("by").order_by("-pk")[:100])
    for c in campaigns:
        n = mailer.bulk_counts(c)
        out.append(format_html("<tr><td>{}</td><td>{}</td><td>{}</td><td>{}명</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td>"
                               '<td><a href="{}">자세히</a></td></tr>', _kst(c.created), _user_label(c.by), c.subject, c.n, n["sent"],
                               n["failed"], n["queued"], n["skipped"] + n["cancelled"], mailer.CAMPAIGN_LABELS.get(c.status, c.status),
                               _bulk_url(tab="detail", c=c.token)))
    if not campaigns:
        out.append(mark_safe('<tr><td colspan="10">아직 보낸 일괄 메일이 없습니다.</td></tr>'))
    out.append(mark_safe("</tbody></table>"))
    return cat(*out)


def _bulk_detail(request):
    token = sanitize.text_field(request.GET.get("c", ""))
    c = (BulkCampaign.objects.select_related("by", "cancelled_by").filter(token=token).first() if mailer.bulk_token_ok(token) else None)
    if not c:
        return mark_safe("<p>일괄 메일 기록을 찾을 수 없습니다.</p>")
    out = []
    if "created" in request.GET:
        out.append(format_html('<p class="success">{}명에게 보낼 일괄 메일을 만들었습니다. 5분 작업이 시간당 상한 안에서 차례로 보냅니다.</p>', c.n))
    if "dup" in request.GET:
        out.append(mark_safe('<p class="info">이미 만든 일괄 메일입니다. 같은 미리 보기로 두 번 만들지 않습니다.</p>'))
    if "cancelled" in request.GET:
        out.append(format_html('<p class="success">중지했습니다. 남은 {}명에게는 보내지 않습니다.</p>', sanitize.absint(request.GET["cancelled"])))
    n, rounds, f = mailer.bulk_counts(c), mailer.bulk_rounds(), c.filter or {}
    round_code = f.get("round", "")
    out.append(format_html('<h2>{}</h2><p>상태: <strong id="bulk-campaign-status">{}</strong> · 만든 때 {} KST · 보낸 사람 {} · 조건: 회차 {}, '
                           "상태 {}</p>", c.subject, mailer.CAMPAIGN_LABELS.get(c.status, c.status), _kst(c.created), _user_label(c.by),
                           "전체 회차" if round_code == "" else rounds.get(round_code, round_code),
                           rules.state_label(f.get("state", ""))))
    out.append(format_html("<p>대상 {}명(신청 {}건, 계정 이메일이 없어 뺀 신청 {}건) · 보냄 {} · 실패 {} · 대기 {} · 제외 {} · 중지 {}</p>",
                           c.n, c.apps, c.skipped, n["sent"], n["failed"], n["queued"], n["skipped"], n["cancelled"]))
    if c.status == "cancelled" and c.cancelled_at:
        out.append(format_html("<p>중지: {}</p>", f"{_kst(c.cancelled_at)} KST · {_user_label(c.cancelled_by)}"))
    out.append(format_html('<details><summary>본문(바꿔 넣기 전)</summary><pre class="hpc-bulk-raw">'
                           '{}</pre></details>', c.body + (mailer.BULK_FOOTER if mailer.bulk_legacy(c) else "")))
    if c.status == "queued":
        out += [format_html('<form method="post" action="{}" class="hpc-form-gap">', URLS["bulk"]), _csrf(request),
                format_html('<input type="hidden" name="action" value="hpc_bulk_cancel"><input type="hidden" name="c" value="{}"><label>'
                            '<input type="checkbox" name="confirm_cancel" value="1" required> 아직 보내지 않은 받는 사람에게는 보내지 않습니다.'
                            '</label> <input type="submit" class="button" value="남은 발송 중지"></form>', token)]
    out.append(mark_safe('<table class="widefat striped"><thead><tr><th>#</th><th>받는 주소</th><th>이름</th><th>접수번호</th><th>상태</th>'
                         "<th>시도</th><th>갱신</th></tr></thead><tbody>"))
    for row in c.mails.order_by("pk"):
        meta = row.meta or {}
        note = (row.log or [{}])[-1].get("note", "") if row.status in (Mail.SKIPPED, Mail.FAILED) and row.log else ""
        out.append(format_html("<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>", meta.get("i", ""),
                               row.to if meta.get("scrubbed") else mailer.bulk_mask(row.to), meta.get("name", ""),
                               ", ".join(meta.get("receipts", [])),
                               mailer.STATUS_LABELS.get(row.status, row.status) + (" · " + note if note else ""), row.tries,
                               _kst(row.updated)))
    out.append(format_html('</tbody></table><p><a href="{}">보낸 기록으로</a></p>', _bulk_url(tab="log")))
    return cat(*out)


def _bulk_settings(request):
    s = config.bulk_settings()
    return cat(
        _saved(request),
        format_html('<h2>설정</h2><form method="post" action="{}">', URLS["bulk"]), _csrf(request),
        format_html('<input type="hidden" name="action" value="hpc_bulk_settings"><table class="form-table" role="presentation"><tr>'
                    '<th scope="row">일괄 메일 보내기</th><td><label><input type="checkbox" name="enabled" value="1"{}> 켜기</label>'
                    '<p class="description">처음에는 꺼져 있습니다. 꺼져 있으면 미리 보기까지만 되고 최종 보내기를 거절하며, 이미 만든 일괄 메일도 '
                    "보내지 않고 기다립니다(다시 켜면 이어서 보냄).</p></td></tr>"
                    '<tr><th scope="row"><label for="bulk-per-hour">시간당 최대 발송 수</label></th><td><input id="bulk-per-hour" '
                    'name="per_hour" type="number" min="1" max="500" required value="{}"><p class="description">1~500. 모든 일괄 메일을 합쳐 '
                    "한 시간(KST 정각 기준)에 이만큼까지 보냅니다. 이번 시간 보낸 수: {}통. 다른 알림 메일까지 합친 전체 상한은 시간당 {}통이라, "
                    "그보다 크게 적어도 그만큼까지만 나갑니다.</p></td></tr></table>"
                    '<p class="submit"><input type="submit" class="button button-primary" value="설정 저장"></p></form>',
                    CHECKED if s["enabled"] else EMPTY, s["per_hour"], mailer.hour_used(), settings.HPC_MAIL_HOUR_MAX),
        _log_table("bulk_settings"))


# ── 신청 알림 기록 ──────────────────────────────────────────────────────

@gate(roles.is_reviewer, NEW_LOG_DENIED)
@require_http_methods(["GET", "HEAD"])
def notice_log(request):
    """대기열 행 보기(처리 상태 안내·결과 정정 안내·접수 확인·묶음 알림)와 묶음 알림 하루 기록, 일괄 메일 묶음 요약."""
    entries = []
    for row in Mail.objects.exclude(kind=Mail.BULK).select_related("user").order_by("-pk")[:100]:
        meta = row.meta or {}
        target = f"{row.application_id or meta.get('id', '')} / {row.app_version}" if row.app_version is not None else ""
        if row.kind == Mail.RECEIPT:
            what = ("재제출" if meta.get("kind") == "resubmit" else "제출") + (" · " + meta["receipt"] if meta.get("receipt") else "")
        elif row.kind == Mail.DIGEST:
            what = row.subject
        elif row.kind == Mail.QNA:  # Q&A 답변 알림(M6): 글 번호
            what = f"Q&A {meta.get('question', '')}"
        else:
            what = rules.state_label(meta.get("state", ""))
        to = row.to or (row.user.email if row.user and not row.user.withdrawn_at else "")
        history = cat(*[format_html("<li>{} · {}</li>", e.get("at", ""), e.get("note", "")) for e in row.log or []])
        entries.append((row.updated, format_html(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}{}</td></tr>",
            Mail.KIND_LABELS.get(row.kind, row.kind), target, what, to, mailer.STATUS_LABELS.get(row.status, row.status), row.tries,
            _kst(row.next_try) + " KST" if row.status == Mail.QUEUED else "", _kst(row.updated) + " KST",
            format_html("<details><summary>기록</summary><ul>{}</ul></details>", history) if row.log else EMPTY)))
    for digest in Digest.objects.order_by("-pk")[:100]:
        entries.append((digest.updated, format_html(
            "<tr><td>담당자 묶음 알림 (하루 기록)</td><td>{}</td><td>{}</td><td></td><td>{}</td><td></td><td></td><td>{}</td></tr>",
            digest.day.isoformat(), f"{digest.count}건 · 받는 주소 {len(digest.to_addr or [])}개",
            mailer.DIGEST_LABELS.get(digest.status, digest.status), _kst(digest.updated) + " KST")))
    for c in BulkCampaign.objects.order_by("-pk")[:100]:
        entries.append((c.updated, format_html(
            '<tr><td>일괄 메일</td><td>{}명</td><td><a href="{}">{}</a></td><td></td><td>{}</td><td>보냄 {}</td><td></td><td>{}</td></tr>',
            c.n, _bulk_url(tab="detail", c=c.token), c.subject, mailer.CAMPAIGN_LABELS.get(c.status, c.status),
            mailer.bulk_counts(c)["sent"], _kst(c.updated) + " KST")))
    entries.sort(key=lambda entry: entry[0], reverse=True)
    body = format_html(
        "<p>메일 시스템 접수는 실제 수신함 도착을 의미하지 않습니다. 실패 시 최대 3회 시도합니다. 접수 확인 메일·담당자 묶음 알림은 「신청 양식 &gt; "
        '사유·알림 설정」에서 켜야 보냅니다.</p><table class="widefat"><tr><th>종류</th><th>신청 / 버전</th><th>내용</th><th>받는 사람</th>'
        "<th>메일 상태</th><th>시도</th><th>다음 시도</th><th>갱신</th></tr>{}</table>", cat(*[html for _, html in entries[:100]]))
    return _page(request, "신청 알림 기록", body)


# ── HPC 운영 점검(M5) ───────────────────────────────────────────────────
# 지금 사이트 「도구 > HPC 운영 점검」(operations.php hpco_page). 문구는 texts.json의 같은 키를 쓴다.
# 새로 쓴 문구(docs/m5/기록.md): 단계 표의 이름, 「서명 DB: 」, 검사 실패 목록과 「다시 검사」.

def _ops_steps(record):
    if not record:
        return EMPTY
    rows = [format_html("<tr><td>{}</td><td>{}</td><td>{}</td><td>{}초</td></tr>", ops.STEP_LABELS.get(step.get("key"), step.get("key")),
                        "정상" if step.get("ok") else "실패", step.get("out", ""), step.get("seconds", ""))
            for step in record.get("steps", [])]
    return format_html('<table class="widefat"><thead><tr><th>단계</th><th>결과</th><th>내용</th><th>걸린 시간</th></tr></thead>'
                       "<tbody>{}</tbody></table>", cat(*rows))


@gate(roles.is_site_admin, rules.T("ta20ccb3e6b01e3245b66"))
@require_http_methods(["GET", "HEAD", "POST"])
def operations(request):
    T = rules.T
    title = T("t0c31a24ac7042f18e608")
    message = ""
    if request.method == "POST":
        op = request.POST.get("op", "")
        if op == "probe":
            scanner.request_probe()
            message = T("tc28eab10646394ce5758")
        elif op == "rescan":
            try:
                scanner.rescan(sanitize.text_field(request.POST.get("token", "")))
                message = scanner.NEW_RESCAN_DONE
            except Refused as refused:
                message = refused.message
    tick, hourly, probe = ops.last("tick"), ops.last("hourly"), scanner.probe_result()
    out = [format_html("<p>{}</p>", T("tf8d5d91ce70ba0791d75"))]
    for warning in ops.warnings():
        out.append(format_html('<p class="warning">{}</p>', warning))
    if message:
        out.append(format_html('<p class="info">{}</p>', message))
    out.append(format_html("<h2>{}</h2><p>hpc_tick (5분) — {}{} / Python {}</p>", T("td88393873630fbfc2b81"), T("t76805ac886effcd20a09"),
                           tick.get("at") or T("tea254b18045fc7053aaf"), tick.get("python", "")))
    out.append(_ops_steps(tick))
    out.append(format_html("<p>hpc_hourly (1시간) — {}{} / Python {}</p>", T("t76805ac886effcd20a09"),
                           hourly.get("at") or T("tea254b18045fc7053aaf"), hourly.get("python", "")))
    out.append(_ops_steps(hourly))
    local = ops.mail_is_local()
    if local:
        out.append(format_html('<p class="warning">{}</p>', ops.MAIL_SKIPPED.format(local)))
    probe_text = "{} / {}".format(probe.get("at") or T("t72ea3d64ace5bc941449"), probe.get("state") or T("t4edfdc9bd4cf6492042b"))
    out.append(format_html("<h2>{}</h2><p>{}{}</p><p>서명 DB: {}</p><p>{}{}</p>", T("t3dab3a47f88d3ace89df"), T("t2c0455f71e03c6236232"),
                           scanner.scanner() or T("t70004a2fb921272dc304"), scanner.database_text(), T("tdaad40c4ede16c4b4482"),
                           probe_text))
    out += [format_html('<form method="post" action="{}">', URLS["ops"]), _csrf(request),
            format_html('<input type="hidden" name="op" value="probe"><input type="submit" class="button" value="{}"></form><ul>',
                        T("t4d1dd4726777f68520da"))]
    for state, n in sorted(scanner.counts().items()):
        out.append(format_html("<li>{} : {}</li>", state, n))
    out.append(format_html("</ul><p>{}</p>", T("t0de97eda9e9dd9940720")))
    stopped = list(scanner.stopped_rows()[:100])
    if stopped:
        out.append(format_html('<h2>{}</h2><table class="widefat"><thead><tr><th>첨부</th><th>신청</th><th>마지막 검사(UTC)</th>'
                               "<th></th></tr></thead><tbody>", scanner.NEW_STOPPED_LABEL))
        for row in stopped:
            app = uploads.apps_with_token(row.token).first()
            checked = datetime.fromtimestamp(row.checked, dt_timezone.utc).strftime("%Y-%m-%d %H:%M") if row.checked else ""
            link = (format_html('<a href="/application-status/?view=detail&amp;id={}">{}</a>', app.pk, app.receipt or "#" + str(app.pk))
                    if app else EMPTY)
            out += [format_html("<tr><td>{}….{}</td><td>{}</td><td>{}</td><td>", row.token[:8], row.ext, link, checked),
                    format_html('<form method="post" action="{}">', URLS["ops"]), _csrf(request),
                    format_html('<input type="hidden" name="op" value="rescan"><input type="hidden" name="token" value="{}">'
                                '<input type="submit" class="button" value="{}"></form></td></tr>', row.token, scanner.NEW_RESCAN_BUTTON)]
        out.append(mark_safe("</tbody></table>"))
    return _page(request, title, cat(*out))


# ── 신청서 보관(M5) ─────────────────────────────────────────────────────
# 지금 사이트 「도구 > 신청서 보관」(archive.php). PHP 화면은 번호·상태 코드와 단추뿐이었다. 목록에 상태 이름·기한을 더하고,
# 「다시 시도」는 상태가 맞을 때만 보이며(C 11-25), 내보내기·삭제 스위치를 여기서 바꾼다(C 11-27).

def _day(ts):
    return datetime.fromtimestamp(ts, archive.KST).strftime("%Y-%m-%d") if ts else ""


@gate(roles.is_site_admin, "신청서 보관 화면을 볼 권한이 없습니다.")
@require_http_methods(["GET", "HEAD", "POST"])
def archive_page(request):
    title = "신청서 보관"
    message = ""
    if request.method == "POST":
        if request.POST.get("action") == "switches":
            config.save_archive_switches(request.POST, request.user)
            return HttpResponseRedirect(URLS["archive"] + "?saved=1")
        if "archive_retry" in request.POST:
            try:
                archive.retry(sanitize.absint(request.POST.get("archive_retry", "")), request.POST.get("hwpx_only") == "1")
                message = "재시도를 예약했습니다."
            except Refused as refused:
                message = refused.message
    out = [_saved(request)]
    if message:
        out.append(format_html('<p class="info">{}</p>', message))
    if archive.warnings():
        out.append(mark_safe('<p class="warning">신청서 보관 수신이 지연되거나 전송 대기 용량이 큽니다. 신청서 보관 화면을 확인하세요.</p>'))
    out += [format_html('<form method="post" action="{}">', URLS["archive"]), _csrf(request),
            format_html('<input type="hidden" name="action" value="switches"><table class="form-table" role="presentation">'
                        '<tr><th scope="row">센터 보관소로 내보내기</th><td><label><input type="checkbox" name="export" value="1"{}> 켜기</label>'
                        '<p class="description">기본 켜짐. 신청인이 서명본을 붙여 제출할 때마다(처음 제출·재제출), 그리고 결과(선정·미선정·철회)가 '
                        "정해질 때 신청의 사본을 만들어 센터 보관소가 가져가도록 내놓고 수신 확인을 기다립니다. 꺼져 있으면 대기로 "
                        "쌓입니다.</p></td></tr>"
                        '<tr><th scope="row">결과 뒤 사이트 자동 삭제</th><td><label><input type="checkbox" name="site_purge" value="1"{}> '
                        "켜기 — 센터 보관소(K8) 보관이 확인된 신청 자료를 사이트에서 지웁니다</label>"
                        '<p class="description">기본 꺼짐. 켜면 결과가 난 신청의 내용을 그 접수 회차가 끝날 때(이미 끝났으면 마지막 판의 수신 '
                        "확인 직후) 지우고 접수번호와 처리 상태 기록만 남기며, 한 번도 제출하지 않은 작성 중 신청은 회차가 끝날 때 삭제합니다. "
                        "꺼져 있으면 수신 확인까지만 하고 기다립니다. 「신청 운영 설정」의 같은 이름 설정과 "
                        '같은 값입니다.</p></td></tr></table><p class="submit"><input type="submit" class="button button-primary" '
                        'value="설정 저장"></p></form>',
                        CHECKED if archive.export_on() else EMPTY, CHECKED if archive.purge_on() else EMPTY),
            mark_safe("<p>HWPX 단독 보관은 PDF 생성 5회 실패 뒤에만 승인하세요.</p>")]
    now = archive.now_ts()
    rows = archive.status_rows()
    out.append(mark_safe('<table class="widefat striped"><thead><tr><th>신청</th><th>번호</th><th>결과</th><th>보관 상태</th>'
                         "<th>내보내기 요청일</th><th>세대</th><th>오류</th><th></th></tr></thead><tbody>"))
    labels = rules.state_labels()
    for row, _allowed in rows:
        action = EMPTY
        if archive.retryable(row, now):
            hwpx = (mark_safe('<label><input type="checkbox" name="hwpx_only" value="1">HWPX만 보관 승인</label> ')
                    if archive.hwpx_only_allowed(row) else EMPTY)
            action = cat(format_html('<form method="post" action="{}">', URLS["archive"]), _csrf(request), hwpx,
                         format_html('<button name="archive_retry" value="{}">다시 시도</button></form>', row.pk))
        state = archive.label(row.state) + " (" + row.state + (" → " + row.resume_state if row.state == "needs_admin" else "") + ")"
        out.append(format_html('<tr><td><a href="/application-status/?view=detail&amp;id={0}">#{0}</a></td><td>{1}</td><td>{2}</td><td>{3}</td>'
                               "<td>{4}</td><td>{5}</td><td>{6}</td><td>{7}</td></tr>", row.pk, row.receipt,
                               labels.get(row.decision, "결과 없음"), state, _day(row.due_at), row.gen, row.error_code, action))
    if not rows:
        out.append(mark_safe('<tr><td colspan="8">보관 기록이 없습니다.</td></tr>'))
    out.append(mark_safe("</tbody></table>"))
    over = archive.round_over_undecided(now)
    if over:
        out.append(format_html('<h2>{}</h2><p>접수 회차가 끝났는데 결과(선정·미선정·철회)가 나지 않은 신청입니다. 자동으로 지우지 않습니다. '
                               "결과를 정하면 마지막 판을 내보내고 수신 확인 뒤 내용을 지웁니다.</p>"
                               '<table class="widefat striped"><thead><tr><th>신청</th><th>접수번호</th><th>상태</th>'
                               "<th>회차</th><th>마지막으로 바뀐 날</th></tr></thead><tbody>", archive.NEW_ROUND_OVER))
        for app in over:
            out.append(format_html('<tr><td><a href="/application-status/?view=detail&amp;id={0}">#{0}</a></td><td>{1}</td><td>{2}</td>'
                                   "<td>{3}</td><td>{4}</td></tr>", app.pk, app.receipt, labels.get(app.state, app.state),
                                   archive.round_mark(app), _day(int(app.updated.timestamp()))))
        out.append(mark_safe("</tbody></table>"))
    unmarked = archive.unmarked()
    if unmarked:
        out.append(format_html('<h2>{}</h2><p>회차 설정 전에 만든 신청에는 회차 표시가 없어 회차가 끝났는지 알 수 없습니다. 한 번도 제출하지 '
                               "않은 작성 중 신청과 결과가 난 신청을 자동으로 지우지 않고 여기에만 보입니다.</p>"
                               '<table class="widefat striped"><thead><tr><th>신청</th><th>접수번호</th><th>상태</th>'
                               "<th>마지막으로 바뀐 날</th></tr></thead><tbody>", archive.NEW_NO_ROUND))
        for app in unmarked:
            out.append(format_html('<tr><td><a href="/application-status/?view=detail&amp;id={0}">#{0}</a></td><td>{1}</td><td>{2}</td>'
                                   "<td>{3}</td></tr>", app.pk, app.receipt, labels.get(app.state, app.state),
                                   _day(int(app.updated.timestamp()))))
        out.append(mark_safe("</tbody></table>"))
    out.append(_log_table("archive_settings"))
    return _page(request, title, cat(*out))
