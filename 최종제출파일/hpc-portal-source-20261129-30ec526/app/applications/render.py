"""이용신청 화면 조각. 지금 사이트가 PHP에서 글자를 이어 붙여 만들던 HTML을 같은 순서·같은 class로 만든다.

옮긴 것: lab.php hpc_form()·hpc_detail()·hpc_owner_actions(), portal.php hpc_portal_applications()·검색·쪽 나눔,
flow.php(정정·제출본·중복 확인란), app-settings.php(모의 표시·담당자 값 표시), decision-ui.php(최근 처리).
담당자 양식(M4): 처리 상태 변경(사유·메시지·내부 메모·보완 기한·복귀 단계), 담당자 확정 값, 정정 요청·처리.
누가 무엇을 보는지는 accounts.roles의 역할로 정한다(ctx.admin = 심사 담당 이상, ctx.site_admin = 사이트 관리자).
값은 모두 format_html로 이스케이프한다.
"""
import re
from datetime import datetime
from urllib.parse import urlencode

from django.middleware.csrf import get_token
from django.templatetags.static import static
from django.utils import timezone
from django.utils.html import conditional_escape, escape, format_html, format_html_join
from django.utils.safestring import mark_safe

from accounts.models import User
from core import texts

from . import archive, config, formtpl, rules, uploads
from .models import Application, Archive
from .rules import T
from .service import app_url, can_decide_correction, dup_others, is_admin

EMPTY = mark_safe("")
CHECKED = mark_safe(" checked='checked'")
SELECTED = mark_safe(" selected='selected'")
PAGE_SIZE = 10


def cat(*parts):
    return mark_safe("".join(conditional_escape(p) for p in parts))


def nl2br(value):
    return mark_safe(escape(value).replace("\n", "<br />\n"))


def label_for(identifier):
    """hpct_label(): 글자의 해시로 만든 키의 문구. 없으면 글자 그대로."""
    import hashlib

    return T("t" + hashlib.sha256(identifier.encode("utf-8")).hexdigest()[:20]) or identifier


class Ctx:
    """그리는 데 필요한 요청 정보: 보는 사람, 담당자 여부, CSRF 값."""

    def __init__(self, request):
        self.request = request
        self.user = request.user
        self.admin = is_admin(request.user)  # 심사 담당·사이트 관리자·superuser
        self.site_admin = can_decide_correction(request.user)  # 결과 정정 승인·반려
        self.token = get_token(request)

    def owns(self, app):
        return app.owner_id == self.user.pk


def nonce(ctx, op, app=None):
    """양식의 숨은 칸(hpc_nonce). 워드프레스 nonce 자리에 Django CSRF 값이 들어간다."""
    out = format_html('<input type="hidden" name="csrfmiddlewaretoken" value="{}"><input type="hidden" name="op" value="{}">',
                      ctx.token, op)
    if app:
        out = cat(out, format_html('<input type="hidden" name="id" value="{}"><input type="hidden" name="version" value="{}">',
                                   app.pk, app.version))
    return out


def link(label, view, **args):
    return format_html('<a href="{}">{}</a>', app_url(view, **args), label)


def summary(app, role):
    if rules.is_purged(app):
        return f"보관 완료 신청 · {app.receipt}" if role == "title" else ""
    value = (app.data or {}).get("project" if role == "title" else "name", "")
    return ", ".join(str(v) for v in value) if isinstance(value, list) else str(value)


def over_badge(app):
    return mark_safe(' <span class="status-badge hpc-over-badge">초과 요청</span>') if rules.over_request(app.data) else EMPTY


def dup_badge(ctx, app):
    if not ctx.admin:
        return EMPTY
    out = EMPTY
    if app.state in ("draft", "submitted", "received", "review", "committee", "needs_revision", "amending",
                     "withdraw_requested", "selected"):
        n = dup_others(app)
        if n:
            out = format_html(' <span class="status-badge hpc-dup-badge">확인 필요 · 같은 과제 다른 신청인 {}건</span>', n)
    if rules.correction_pending(app):
        out = cat(out, mark_safe(' <span class="status-badge hpc-correction-badge">정정 요청 대기</span>'))
    return out


def applicant_cell(app):
    if rules.is_purged(app):
        return mark_safe('<span aria-hidden="true">—</span><span class="screen-reader-text">삭제됨</span>')
    # 탈퇴한 신청인(또는 1년 뒤 회원 정보가 지워진 신청)은 신청서의 이름 대신 「탈퇴자」로 보인다(D037·D040).
    if app.owner is None or app.owner.withdrawn_at:
        return rules.NEW_WITHDRAWN_APPLICANT
    return summary(app, "name")


def archive_badge(app, row):
    """목록의 보관 배지(hpca_badge). 제출할 때마다 보관 행이 생기므로(P008) 결과가 난 신청과 보관 완료 신청에만 보인다."""
    if not row or not (rules.is_purged(app) or app.state in archive.TERMINAL):
        return EMPTY
    return format_html('<span class="status-badge">{}</span>', "보관 완료 신청" if rules.is_purged(app) else archive.label(row.state))


# 새로 쓴 문구(docs/m5/기록-P007-P009.md): 삭제 스위치가 켜져 있을 때 결과가 난 신청의 띠에 붙는다.
NEW_PURGE_AT_ROUND_END = "접수 회차가 끝나면({}) 신청 내용을 사이트에서 삭제합니다. 그 전에 문서를 내려받으세요."
NEW_PURGE_SOON = "접수 회차가 끝나 곧 신청 내용을 사이트에서 삭제합니다. 필요한 문서는 지금 내려받으세요."


def archive_banner(app):
    """상세의 보관 띠(hpca_banner). 결과가 난 신청과 보관 완료 신청에만 보인다(심사 중 화면은 그대로 둔다).

    삭제 스위치가 켜져 있으면 언제 내용이 지워지는지 알린다: 그 신청의 회차가 끝날 때(P009).
    """
    row = archive.row_for(app.pk)
    if not row or row.state == "cancelled" or not (rules.is_purged(app) or app.state in archive.TERMINAL):
        return EMPTY
    text = "보관 완료 신청" if rules.is_purged(app) else archive.label(row.state)
    if not rules.is_purged(app) and row.state in ("waiting", "exporting", "exported", "verified") and archive.purge_on():
        over = archive.round_state(app)
        if over == "open":
            day = datetime.fromtimestamp(archive.round_end(app), archive.KST).strftime("%Y-%m-%d")
            text += " · " + NEW_PURGE_AT_ROUND_END.format(day)
        elif over == "ended":
            text += " · " + NEW_PURGE_SOON
    return format_html('<p role="status">{}</p>', text)


def internal_memo(ctx, e):
    if not ctx.admin or not isinstance(e, dict) or (e.get("internal") or "") == "":
        return EMPTY
    return format_html('<br><span class="hpc-internal-memo" style="display:inline-block;margin-top:4px;padding:2px 6px;'
                       'background:#fff4d1;border-left:3px solid #b26b00"><strong>내부 메모 (신청인에게 보이지 않음):</strong> {}</span>',
                       nl2br(str(e["internal"])))


def decision_summary(app):
    if rules.is_purged(app):
        return format_html("<p>{}</p>", rules.state_label(app.state))
    e = rules.latest_decision(app)
    if not e:
        return EMPTY
    return format_html('<p class="application-decision"><strong>최근 처리: {}</strong><br>{}</p>',
                       rules.event_label(e["type"]), nl2br(e.get("text") or "별도 사유 없음"))


def decision_banner(ctx, app):
    out = decision_summary(app)
    if ctx.admin and not rules.is_purged(app):
        e = rules.latest_decision(app)
        if e:
            out = cat(out, internal_memo(ctx, e))
    if app.state == "withdraw_requested":
        out = cat(out, mark_safe('<aside class="notice-box hpc-withdraw-pending" role="status"><strong>철회 요청을 받았습니다.</strong>'
                                 "<p>담당자가 확인하면 「철회」로 바뀝니다. 요청하는 동안에는 신청을 고칠 수 없습니다. 기록은 지우지 않습니다.</p></aside>"))
    if app.state == "needs_revision":
        out = cat(out, mark_safe('<aside class="notice-box" role="status"><strong>신청 내용 보완이 필요합니다.</strong><p>위 사유를 확인하여 '
                                 "수정한 뒤 서명 신청서를 확인하고 다시 제출해 주세요. 저장만으로는 재접수되지 않습니다.</p>"))
        note = rules.revision_note(app)
        if note != "":
            out = cat(out, format_html('<p class="hpc-revision-note">{}</p>', note))
        if ctx.owns(app):
            out = cat(out, format_html('<a class="button" href="{}">보완하기</a>', app_url("apply", id=app.pk)))
        out = cat(out, mark_safe("</aside>"))
    return out


# ── 작성 화면 ───────────────────────────────────────────────────────────

def round_notice():
    r = config.current_round()
    if not r:
        return EMPTY
    more = format_html(' · <a href="{}" target="_blank" rel="noopener">공식 안내(공고) 보기</a>', r["notice_url"]) \
        if r.get("notice_url") else EMPTY
    return format_html('<p class="notice-box" role="note">{}{}</p>',
                       f'접수 회차: {r["name"]} · 접수 기간: {config.intake_window_text()} · 사용기간: {config.usage_period_text()}', more)


def closed_notice():
    return format_html('<p class="notice-box" role="status">{}</p>', config.intake_closed_message())


def usage_rules_ui(checked):
    return format_html('<fieldset class="usage-rules-consent"><legend>{}</legend><p>{}</p><p><a href="/usage-rules/" target="_blank" '
                       'rel="noopener">{}</a></p><label class="inline"><input type="checkbox" name="usage_rules" value="1" required '
                       "{}>{}</label></fieldset>", T("tf18b05fd2b37dddca55a"), T("t18a8061c8db6b53ccc49"), T("tb595bdf0636bf50b3696"),
                       CHECKED if checked else EMPTY, T("t43956fd6ae3eb89e82e3"))


def dup_confirm(show=False, url=""):
    more = format_html(' <a class="hpc-dup-continue" href="{}">기존 신청 이어서 작성</a>', url) if url \
        else mark_safe(' <a class="hpc-dup-continue" href="#" hidden>기존 신청 이어서 작성</a>')
    return format_html('<div class="hpc-dup-confirm"{}><p class="notice-box">같은 회차·과제·사용 구분의 본인 신청이 이미 있습니다.{}</p>'
                       '<label class="inline"><input type="checkbox" name="confirm_duplicate" value="1"> 기존 신청이 있다는 안내를 확인했고, '
                       "새 신청으로 저장합니다.</label></div>", EMPTY if show else mark_safe(" hidden"), more)


def over_reason_field(value=""):
    """노드 칸 바로 아래(입력 칸 너비)에 둔다. 화면 스크립트가 노드 수가 100을 넘을 때만 보이고 필수로 만든다(portal-flow.js).
    설명 문구는 2026-11-26 사이트 보완 4번에서 지웠다. 필수 여부·500자 제한·서버 검사와 오류 문구는 그대로다."""
    return format_html('<div class="hpc-over-reason"><label for="nodes_over_reason">100노드 초과 사유</label>'
                       '<textarea id="nodes_over_reason" name="nodes_over_reason" rows="3" maxlength="{max}">{value}</textarea></div>',
                       max=rules.OVER_REASON_MAX, value=str(value))


def account_attrs():
    return format_html('maxlength="{}" pattern="{}" autocapitalize="off" autocomplete="off" spellcheck="false"', rules.ACCOUNT_MAX,
                       "[a-z0-9_]{%d,%d}" % (rules.ACCOUNT_MIN, rules.ACCOUNT_MAX))


def form_html(ctx, app=None, posted=None, dup=None):
    """신청서 양식(hpc_form, legacy). posted는 저장에 실패한 요청의 입력(다시 그릴 때 입력을 유지한다).
    새 신청은 지금 쓰는 판으로, 이미 있는 신청은 처음 저장한 판으로 그린다. 판 1이 아니면 form_mapped가 그린다(결정 P018)."""
    template = formtpl.for_data(app.data) if app else formtpl.active()
    if not formtpl.is_legacy(template):
        return form_mapped(ctx, app, posted, dup, template)
    d = dict(app.data or {}) if app else {}
    today = timezone.localdate().isoformat()
    if posted is not None:
        usage_checked = posted("usage_rules") == "1"
        from . import sanitize

        for key in posted.post:
            value = posted.post.get(key)
            if isinstance(value, str) and not key.endswith("[]"):
                d[key] = sanitize.textarea_field(value)
        d["domains"] = [v for v in rules.DOMAINS if v in posted.list("domains")]
        d["privacy"] = posted("privacy") == "1"
        d["security"] = posted("security") == "1"
    else:
        usage_checked = bool(app and (app.data or {}).get("_usage_rules_version"))
    out = [format_html('<h2>{}</h2><p>{}</p><form method="post">', T("t4e6a3c83c8330450932b"), T("t6d7b941f1f15faf35ffe")),
           nonce(ctx, "save", app), format_html('<input type="hidden" name="template_id" value="{}">', template.pk)]
    fields = {
        "organization": (T("ta84fa7935b5b6c90bb70"), 100), "department": (T("t57bcfb6e119961a2aa23"), 100),
        "position": (T("t5c05f87e7706f0856162"), 50), "name": (T("t2a93785b96acbee08279"), 40),
        "email": (T("t3b7dbc4c0c4cebcaa2ed"), 120, "email"), "phone": (T("t4edc94394feec0a6ca6b"), 30),
        "project": (T("tdd1954eb2a453614f1f7"), 160), "project_no": (T("t2257fd9b33f609eecd19"), 60),
        "purpose": (T("t70ea5deceb39b0d7b54d"), 400, "textarea"), "method": (T("t00cdcd621625e722da5c"), 1500, "textarea"),
        "nodes": (rules.nodes_label(), rules.NODES_CAP, "number"), "disk": (T("t9f97b44dff2eda30e56d"), 1000000, "number"),
        "programs": (T("t77c7f1ae6af5405d7e79"), 200), "account1": (T("t9c2e9371265ffd35d5ae"), rules.ACCOUNT_MAX),
        "account2": (T("t9816c9050da591941a75"), rules.ACCOUNT_MAX),
    }
    out.append(format_html("<p>{}</p>", rules.resource_note()))
    out.append(format_html('<fieldset class="hpc-account-type"><legend>{}</legend>', T("t2c2060d9574dcd85d16d")))
    chosen = d.get("account_type", "공동활용" if app else "")
    helps = {"운영자": T("t47c50d619a3a251c8ad7"), "전용": T("te7daca26c87b8a4ddfe4"), "공동활용": T("t7a0995e4423e4506a4bd")}
    for kind, help_text in helps.items():
        out.append(format_html('<label class="inline"><input type="radio" name="account_type" value="{}" required {}>{}</label>',
                               kind, CHECKED if chosen == kind else EMPTY, f"{label_for(kind)} — {help_text}"))
    out.append(mark_safe("</fieldset>"))
    sections = {"organization": "t302be97f00b35f93082e", "position": "tb2f7700ad1106d4a9baa", "project": "t746d6f023f2340080d61",
                "nodes": "tc16197deb83e5d76f282", "programs": "tefe5938d1751e27bc843", "account1": "t6c9d6248a9d40ba12c52"}
    part_names = ["", T("tf107ef18851de1c9c119"), T("t89c9ab91ab96a5d98e54"), T("tfb89e74d52334b038ec8")]
    for key, spec in fields.items():
        if key == "project":
            out.append(format_html("<fieldset><legend>{}</legend>", T("t3d1100b56f747d630b04")))
            for value in rules.DOMAINS:
                out.append(format_html('<label class="inline"><input type="checkbox" name="domains[]" value="{}" {}>{}</label>', value,
                                       CHECKED if value in (d.get("domains") or []) else EMPTY, label_for(value)))
            out.append(mark_safe("</fieldset>"))
        if key in sections:
            out.append(format_html("<h3>{}</h3>", T(sections[key])))
        if key == "nodes":
            if config.current_round():
                period = config.app_usage_period(app.data or {}) if app and app.receipt else config.usage_period_text()
                out.append(format_html("<p>{}</p>", "사용기간: " + period))
            else:
                out.append(format_html("<p>{}</p>", T("t9fc8947a85cb24228b66")))
        kind = spec[2] if len(spec) > 2 else "text"
        value = d.get(key, "")
        out.append(format_html('<label for="{}">{}</label>', key, spec[0]))
        if key == "phone":
            parts = str(value).split("-")
            if len(parts) != 3:
                m = re.match(r"\A(02|0[0-9]{2,3})([0-9]{3,4})([0-9]{4})\Z", re.sub(r"[^0-9]", "", str(value)))
                parts = list(m.groups()) if m else parts
            out.append(format_html('<div class="hpc-phone-parts" role="group" aria-label="{}" style="display:flex;align-items:center;'
                                   'gap:8px;max-width:440px">', T("t4edc94394feec0a6ca6b")))
            for n in (1, 2, 3):
                if n > 1:
                    out.append(mark_safe('<span aria-hidden="true">-</span>'))
                part = d.get("phone_%d" % n, parts[n - 1] if len(parts) >= n else "")
                out.append(format_html('<input style="min-width:0;flex:1" id="{}" name="phone_{}" type="tel" inputmode="numeric" '
                                       'maxlength="4" pattern="[0-9]{{{}}}" aria-label="전화번호 {}" value="{}" required>',
                                       "phone" if n == 1 else "phone_%d" % n, n, {1: "2,4", 2: "3,4", 3: "4"}[n], part_names[n], part))
            out.append(mark_safe("</div>"))
        elif kind == "textarea":
            out.append(format_html('<textarea id="{k}" name="{k}" maxlength="{m}" rows="4" required>{v}</textarea>', k=key, m=spec[1],
                                   v=str(value)))
        elif key in ("account1", "account2"):
            out.append(format_html('<input id="{k}" name="{k}" type="text" {a} value="{v}" required>', k=key, a=account_attrs(),
                                   v=str(value)))
        else:
            limits = format_html('min="1" max="{}"', spec[1]) if kind == "number" else format_html('maxlength="{}"', spec[1])
            out.append(format_html('<input id="{k}" name="{k}" type="{t}" {l} value="{v}" {r}>', k=key, t=kind, l=limits, v=str(value),
                                   r=EMPTY if key == "project_no" else "required"))
        if key == "nodes":
            out.append(over_reason_field(d.get("nodes_over_reason", "")))
    out.append(format_html("<p>{}</p>", rules.account_help_text()))
    privacy_note = rules.copy(
        "tfdeef333a3062728f136",
        "입력한 기관·성명·연락처·연구내용·계정명은 사이트 DB와 생성 문서에 저장됩니다. 보유기간: "
        + rules.RETENTION_TEXT + ". 원본 양식의 개인정보 안내와 보안 규정은 다운로드 문서에 유지됩니다.",
        r"6\s*개월|1\s*년|180\s*일|14일 뒤 사이트에서")
    out.append(format_html("<details><summary>{}</summary><p>{}</p></details>", T("tce832265f7525fb026eb"), privacy_note))
    out.append(format_html('<label class="inline"><input name="privacy" type="checkbox" value="1" required {}>{}</label>'
                           '<label class="inline"><input name="security" type="checkbox" value="1" required {}>{}</label>',
                           CHECKED if d.get("privacy") is True else EMPTY, T("t6a2a158a1fba2ce34f0a"),
                           CHECKED if d.get("security") is True else EMPTY, T("tdfc0c00412be95b6274d")))
    out.append(format_html('<h3>{}</h3><label for="date">{}</label><input id="date" name="date" type="date" value="{}" required>'
                           '<label for="approver">{}</label><input id="approver" name="approver" maxlength="40" value="{}" required>',
                           T("t7a27e494d9af23fbdd4d"), T("t26c8f2fa225e672cd5da"), d.get("date") or today,
                           T("t491b7bb17adb7a6b12fb"), str(d.get("approver", ""))))
    fee = d.get("fee", "")
    out.append(format_html('<label for="fee">{}</label><select id="fee" name="fee" required><option value="">{}</option>'
                           '<option value="paid" {}>{}</option><option value="free" {}>{}</option></select>',
                           T("t1e433ffe7877b7f75026"), T("t8d1a750c9351d1b803fc"), SELECTED if fee == "paid" else EMPTY,
                           T("t552ed35d5e3b059da789"), SELECTED if fee == "free" else EMPTY, T("t5d2cca472caed36d134c")))
    out.append(format_html('<p class="hpc-fee-note" id="fee-note">{}.</p>', rules.FEE_NOTE))
    show, url = dup or (False, "")
    out.append(cat(usage_rules_ui(usage_checked), dup_confirm(show, url),
                   format_html("<button>{}</button></form>", T("t8b659c6131297fb0daee"))))
    return cat(*out)


def live_preview_ui(app=None):
    cfg = {"ajax": "/application/preview/", "nonce": "", "id": app.pk if app else 0,
           "template": formtpl.for_data(app.data).pk if app else formtpl.active_id(),
           "base": static("applications/")}
    return format_html('<script type="application/json" id="hpc-preview-config">{}</script><link rel="stylesheet" href="{}">'
                       '<script type="module" src="{}"></script>', mark_safe(texts.js_json(cfg)),
                       static("applications/live-preview.css"), static("applications/live-preview.js"))


# ── 상세 화면 ───────────────────────────────────────────────────────────

DETAIL_LABEL_KEYS = {
    "account_type": "t00cc3812550592399248", "organization": "ta84fa7935b5b6c90bb70", "department": "t57bcfb6e119961a2aa23",
    "position": "t5c05f87e7706f0856162", "name": "t5aa32deffdf1362feb45", "email": "t3b7dbc4c0c4cebcaa2ed",
    "phone": "t4edc94394feec0a6ca6b", "project": "tdd1954eb2a453614f1f7", "project_no": "t15c02897a5714b8a9ea7",
    "purpose": "ta0fbc067cebc8ba7fa81", "method": "t00cdcd621625e722da5c", "nodes": "t59c0b0969500e51dbed5",
    "disk": "t0fe281a7fb7c7c765bd6", "programs": "t77c7f1ae6af5405d7e79", "account1": "t9c2e9371265ffd35d5ae",
    "account2": "t9816c9050da591941a75", "approver": "t9c0c0a2bdb749ceff0ca", "date": "t26c8f2fa225e672cd5da",
    "domains": "t1a3d1e3e27421b55a1ed", "fee": "t1e433ffe7877b7f75026", "privacy": "te58b9176ea29bd0a2e42",
    "security": "t7728b31bb32be7c68140", "consent_version": "t434230da93c946dbf8a7", "consented_at": "t9b95db9064fd48a73ac7",
}


def detail_labels(template=None):
    labels = {k: T(v) for k, v in DETAIL_LABEL_KEYS.items()}
    labels["fee"] += " (신청 희망)"
    labels["nodes_over_reason"] = "100노드 초과 사유"
    if template is not None and not formtpl.is_legacy(template):  # 판 2부터는 그 판에 적힌 항목 이름을 쓴다
        for spec in formtpl.fields(template):
            labels[spec["key"]] = str(spec.get("label") or spec["key"])
        labels.update({"period_start": "사용 기간 시작일", "period_end": "사용 기간 종료일", "disk_unit": "DISK 사용량 단위"})
    return labels


def staff_block(ctx, app):
    d = app.data or {}
    s = rules.staff_values(d)
    show = ctx.admin or app.state == "selected"
    desired = rules.fee_label(d.get("fee", ""))
    final = rules.fee_label(s["fee_final"]) if show and s["fee_final"] != "" else "심사 결과 확정 후 안내"
    if "fee" in d or formtpl.is_legacy(formtpl.for_data(d)):
        out = format_html('<section class="hpc-fee-final"><h3>사용료 구분</h3><p>신청 희망: <strong>{}</strong> · 최종 적용: <strong>{}</strong></p>'
                          "<p>{}.</p></section>", desired if desired != "" else "—", final, rules.FEE_NOTE)
    else:  # 판 2부터는 신청 때 사용료 희망을 받지 않는다. 최종 선발 때 알린다(결정 P018).
        out = format_html('<section class="hpc-fee-final"><h3>사용료 구분</h3><p>최종 적용: <strong>{}</strong></p><p>{}</p></section>',
                          final, NEW_FEE_AT_SELECTION)
    if show and (s["alloc_nodes"] is not None or s["alloc_disk"] is not None or s["issued_account"] != ""):
        nodes = f'{s["alloc_nodes"]} 노드' if s["alloc_nodes"] is not None else "노드 미정"
        disk = f'{s["alloc_disk"]} GB' if s["alloc_disk"] is not None else "디스크 미정"
        account = format_html("<dt>발급 계정명</dt><dd>{}</dd>", s["issued_account"]) if s["issued_account"] != "" else EMPTY
        out = cat(out, format_html('<section class="hpc-staff-values"><h3>담당자 확정 값</h3><dl><dt>배정 승인량</dt><dd>{} (신청한 예상 '
                                   "사용량과 별개)</dd>{}</dl></section>",
                                   f"{nodes} · {disk}", account))
    return out


def _show(value, yes="예", no="아니요"):
    if isinstance(value, bool):
        return yes if value else no
    return ", ".join(str(v) for v in value) if isinstance(value, list) else str(value)


def versions_html(ctx, app, labels):
    versions = (app.data or {}).get("_versions")
    if not isinstance(versions, list) or not versions:
        return EMPTY
    out = [mark_safe('<section class="hpc-versions"><h3>제출본 기록</h3><ol>')]
    for v in versions:
        n = int(v.get("n", 0))
        names = [labels.get(k, k) for k in v.get("changed") or []]
        what = "처음 제출" if n == 1 else ("바뀐 항목: " + ", ".join(names) if names else "바뀐 항목 없음")
        out.append(format_html("<li>제출본 {} · {} · {}", n, rules.kst_history(v.get("at", "")), what))
        if ctx.admin:
            out.append(format_html("<details><summary>제출본 {} 내용 보기(관리자)</summary><dl>", n))
            for key, value in (v.get("data") or {}).items():
                out.append(format_html("<dt>{}</dt><dd>{}</dd>", labels.get(key, key), _show(value)))
            out.append(mark_safe("</dl></details>"))
        out.append(mark_safe("</li>"))
    out.append(mark_safe("</ol><p>제출할 때마다 그때의 내용을 따로 보존합니다(보완·수정본은 새 제출본으로 쌓임).</p></section>"))
    return cat(*out)


def notify_target(app):
    if app.owner is None:
        return EMPTY
    mail = config.notify_settings()["receipt_mail"]  # 접수 확인 메일 설정(기본 꺼짐)에 따라 문구가 갈린다
    return format_html('<p class="notice-box hpc-notify-target" role="note">알림 받는 곳: <strong>{}</strong> (회원 가입 때 인증한 계정 이메일). '
                       "신청서에 적은 이메일이 아니라 이 주소로 처리 상태 안내를 보냅니다. {} 메일에는 신청서·첨부파일·비밀번호를 넣지 않습니다.</p>",
                       app.owner.email,
                       "제출하면 이 주소로 「제출 완료」 안내 메일이 갑니다." if mail
                       else "지금은 제출 안내 메일을 보내지 않으며, 처리 상태가 바뀌면 이 주소로 안내합니다.")


EXTRA_HELP = "연구계획서·증빙자료 등 추가로 요구된 자료가 있을 때 첨부하세요. 추가파일은 1개입니다."


def submit_form(ctx, app):
    mb = {"{MB}": str(config.upload_max_mb())}
    top = config.upload_max_bytes()
    # P030: 신청인이 내는 것은 최종 신청서와 추가파일(선택)뿐이다.
    return cat(
        format_html('<h3>{}</h3><form method="post" enctype="multipart/form-data">', T("t6fd19ee67fd83c1e4a66")),
        nonce(ctx, "submit", app),
        format_html('<label for="signed">{}</label><input id="signed" type="file" name="signed" accept=".hwp,.hwpx,.pdf" '
                    'data-max-bytes="{top}" required><label for="extra">{}</label><input id="extra" type="file" '
                    'name="extra" accept=".pdf,.hwp,.hwpx,.jpg,.jpeg" aria-describedby="extra-help" data-max-bytes="{top}">'
                    '<p id="extra-help">{}</p><p class="hpc-upload-limit">파일당 {mb}MB는 이 사이트의 업로드 설정값이며 기관 기준이 아닙니다. '
                    "서명 신청서는 PDF를 권장합니다.</p>",
                    rules.copy("t7fb611083753f2afcb71", "최종 신청서 (PDF 권장 · HWP·HWPX 가능, {MB}MB 이하)", r"[0-9]+\s*MB", mb),
                    rules.copy("t91d3c1fffd5e5092c7ab", "추가파일 (선택, PDF·HWP·HWPX·JPEG, 파일당 {MB}MB 이하)", r"[0-9]+\s*MB", mb),
                    EXTRA_HELP, top=top, mb=config.upload_max_mb()),
        notify_target(app),
        format_html('<label class="inline"><input type="checkbox" name="attest" value="1" required>{}</label><button>{}</button></form>',
                    T("tdc1953d0798136dff542"), T("t052b10c850a7268e8d56")),
    )


def owner_actions(ctx, app):
    """신청인의 철회(요청)·작성 중 삭제 양식."""
    if not ctx.owns(app) or rules.is_purged(app):
        return EMPTY
    out = []
    mode = rules.withdraw_mode(app)
    reason = format_html('<label for="withdraw-reason-{id}">철회 사유 (선택, 500자 이내)</label><textarea id="withdraw-reason-{id}" '
                         'name="reason" maxlength="500" rows="3"></textarea>', id=app.pk)
    if mode == "now":
        out += [format_html('<details class="hpc-withdraw"><summary>신청 철회</summary><p>접수 확인 전에는 바로 철회할 수 있습니다. 철회하면 되돌릴 '
                            "수 없고 기록은 지우지 않습니다. 철회한 신청은 14일 뒤 센터 보관소(K8)로 사본을 옮깁니다(사이트 자료 보관: {}).</p>"
                            '<form method="post">', rules.RETENTION_TEXT),
                nonce(ctx, "withdraw", app), reason,
                mark_safe('<label class="inline"><input type="checkbox" name="confirm_withdraw" value="1" required>철회하면 되돌릴 수 없음을 '
                          "확인했습니다.</label><button>신청 철회</button></form></details>")]
    elif mode == "request":
        out += [mark_safe('<details class="hpc-withdraw hpc-withdraw-request"><summary>철회 요청</summary><p>접수 확인 뒤에는 철회를 요청하면 '
                          "담당자가 확인한 뒤 「철회」로 바뀝니다. 요청하는 동안에는 신청을 고칠 수 없고, 담당자가 요청을 반려하면 이전 단계로 돌아갑니다. "
                          '기록은 지우지 않습니다.</p><form method="post">'),
                nonce(ctx, "withdraw", app), reason,
                mark_safe('<label class="inline"><input type="checkbox" name="confirm_withdraw" value="1" required>철회를 요청합니다. 담당자가 '
                          "확인해 철회되면 되돌릴 수 없음을 확인했습니다.</label><button>철회 요청</button></form></details>")]
    if app.state == "selected":
        out.append(mark_safe('<p class="notice-box hpc-use-end">선정 뒤 이용을 그만두는 일(발급된 계정의 이용 종료)은 신청 철회와 다른 절차입니다. '
                             "필요하면 Q&amp;A로 문의해 주세요.</p>"))
    if rules.deletable(app):
        out += [mark_safe('<details class="hpc-delete"><summary>작성 중 신청 삭제</summary><p>한 번도 제출하지 않은 신청만 삭제할 수 있습니다. '
                          '삭제하면 작성 내용과 올린 파일이 모두 지워지고 되돌릴 수 없습니다.</p><form method="post">'),
                nonce(ctx, "delete", app),
                mark_safe('<label class="inline"><input type="checkbox" name="confirm_delete" value="1" required>삭제하면 되돌릴 수 없음을 '
                          "확인했습니다.</label><button>작성 중 신청 삭제</button></form></details>")]
    return cat(*out)


def correction_section(ctx, app):
    """상세 화면의 「결과 정정」(hpc_correction_section): 신청인·담당자는 요청, 사이트 관리자는 승인·반려."""
    if rules.is_purged(app) or app.state not in rules.RESULT_STATES:
        return EMPTY
    owner = ctx.owns(app)
    if not owner and not ctx.admin:
        return EMPTY
    pending = rules.correction_pending(app)
    days = config.app_settings()["correction_days"]
    out = [format_html('<section class="hpc-correction"><h3>결과 정정</h3><p>결과가 정해진 뒤에는 신청 내용과 결과를 바로 고칠 수 없습니다. 정정은 '
                       "「정정 요청 → 사이트 관리자 승인 → 신청인 재통지」 순서로 하며, 바뀌기 전·후와 사유를 기록합니다. 정정 요청 기간: {}.</p>",
                       f"결과 뒤 {days}일" if days > 0 else "제한 없음")]
    if pending:
        out.append(format_html('<p class="notice-box hpc-correction-pending">처리를 기다리는 정정 요청이 있습니다({} · {}) — 사유: {}</p>',
                               "신청인" if pending.get("role") == "applicant" else "담당자",
                               rules.kst_history(str(pending.get("at", ""))), str(pending.get("reason", ""))))
        if ctx.site_admin:  # 승인·반려는 사이트 관리자만(Q2). 본인이 요청한 정정의 승인은 서버가 거절한다.
            labels = rules.state_labels()
            options = [format_html('<option value="{}">{}</option>', t, f"{labels[app.state]} → {labels[t]}")
                       for t in rules.correction_targets(app)]
            out += [mark_safe('<form method="post" class="hpc-correction-decide">'), nonce(ctx, "correction_decide", app),
                    mark_safe('<fieldset><legend>정정 요청 처리 (사이트 관리자)</legend><label class="inline"><input type="radio" '
                              'name="decision" value="approve" required> 승인 — 결과를 바꾸고 신청인에게 정정 안내</label><label '
                              'class="inline"><input type="radio" name="decision" value="decline"> 반려</label></fieldset>'),
                    format_html('<label for="correction_to">바꿀 결과 (승인일 때)</label><select id="correction_to" name="correction_to">{}'
                                "</select>", cat(*options)),
                    mark_safe('<label for="correction_note">처리 사유 (신청인에게 보임, 필수, 1,000자 이내)</label><textarea '
                              'id="correction_note" name="correction_note" rows="3" maxlength="1000" required></textarea>'
                              "<button>정정 요청 처리</button></form>")]
    elif rules.correction_open(app):
        out += [mark_safe('<details class="hpc-correction-request"><summary>결과 정정 요청</summary><form method="post">'),
                nonce(ctx, "correction_request", app),
                mark_safe('<label for="correction_reason">정정 요청 사유 (필수, 1,000자 이내)</label><textarea id="correction_reason" '
                          'name="correction_reason" rows="3" maxlength="1000" required></textarea><button>정정 요청</button></form>'
                          "</details>")]
    else:
        out.append(mark_safe("<p>정정 요청 기간이 지났습니다.</p>"))
    out.append(mark_safe("</section>"))
    return cat(*out)


def staff_form(ctx, app):
    """담당자 확정 값 양식(hpc_staff_form). 심사 담당 이상만. 작성 중·철회·보관 완료 신청에는 없다."""
    if not ctx.admin or rules.is_purged(app) or app.state in ("draft", "withdrawn"):
        return EMPTY
    d = app.data or {}
    s = rules.staff_values(d)
    over = (format_html(" — <strong>초과 요청</strong>(사유: {}). 자동 승인하지 않으며, 선정하려면 배정 승인량(노드)을 먼저 적어야 합니다.",
                        str(d.get("nodes_over_reason", "") or "")) if rules.over_request(d) else EMPTY)
    wanted = (str(d.get("account1", "") or "") + " / " + str(d.get("account2", "") or "")).strip(" /")
    out = [mark_safe('<h3 id="staff-values">담당자 확정 값 (관리자만 입력)</h3>'),
           format_html("<p>신청인이 적은 예상 사용량과 따로 기록합니다. 신청 노드 수: <strong>{}</strong>{} · 신청 디스크: <strong>{}</strong> GB · "
                       "희망 계정명: {}</p>", str(d.get("nodes", "—")), over, str(d.get("disk", "—")), wanted),
           mark_safe('<form method="post" class="hpc-staff-form">'), nonce(ctx, "staff", app),
           format_html('<input type="hidden" name="staff_at" value="{}">', str(s.get("at") or "")),
           format_html('<label for="alloc_nodes">배정 승인량 — 노드 (비우면 미정)</label><input id="alloc_nodes" name="alloc_nodes" '
                       'type="number" min="1" max="{}" value="{}">', rules.NODES_CAP, "" if s["alloc_nodes"] is None else s["alloc_nodes"]),
           format_html('<label for="alloc_disk">배정 승인량 — 디스크 GB (비우면 미정)</label><input id="alloc_disk" name="alloc_disk" '
                       'type="number" min="1" max="{}" value="{}">', rules.DISK_CAP, "" if s["alloc_disk"] is None else s["alloc_disk"]),
           format_html('<label for="fee_final">최종 사용료 구분</label><select id="fee_final" name="fee_final"><option value="">심사 후 '
                       '결정(미정)</option><option value="paid" {}>유상사용</option><option value="free" {}>무상사용</option></select>',
                       SELECTED if s["fee_final"] == "paid" else EMPTY, SELECTED if s["fee_final"] == "free" else EMPTY),
           format_html('<label for="issued_account">발급 계정명 (중복·예약어 확인 뒤 확정, 비우면 미정)</label><input id="issued_account" '
                       'name="issued_account" {} value="{}">', account_attrs(), s["issued_account"])]
    out.append(mark_safe("<button>담당자 확정 값 저장</button></form>"))
    return cat(*out)


def decision_fields(targets):
    """처리 사유·신청인에게 보내는 메시지·내부 메모 칸(hpc_decision_fields). 사유는 단계별 묶음으로 보여 주고 서버에서 다시 확인한다."""
    labels = {"needs_revision": "보완 요청 사유", "rejected": "미선정 사유"}
    groups = [state for state in rules.REASON_STATES if state in targets]
    out = []
    if groups:
        out.append(mark_safe('<div class="hpc-reason-field"><label for="reason">처리 사유 (보완 요청·미선정은 꼭 고르기)</label>'
                             '<select name="reason" id="reason"><option value="">고르지 않음 (보완 요청·미선정이 아닐 때)</option>'))
        for state in groups:
            options = [format_html('<option value="{}">{}</option>', r, r) for r in config.decision_reasons(state)]
            out.append(format_html('<optgroup label="{}" data-state="{}">{}</optgroup>', labels[state], state, cat(*options)))
        out.append(mark_safe("</select></div>"))
    out.append(mark_safe('<label for="note">신청인에게 보내는 메시지 (선택, 사유가 「기타」이면 꼭 적기, 1,000자 이내)</label><textarea name="note" '
                         'id="note" maxlength="1000" rows="4" aria-describedby="hpc-note-help"></textarea>'
                         '<label for="memo">내부 메모 (신청인에게 보이지 않음, 선택, 1,000자 이내)</label><textarea name="memo" id="memo" '
                         'maxlength="1000" rows="3" aria-describedby="hpc-memo-help"></textarea><p id="hpc-memo-help">내부 메모는 관리자 '
                         "화면과 센터 보관 자료에만 남고, 신청인 화면·메일·신청서 문서에는 나가지 않습니다.</p>"))
    return cat(*out)


def transition_form(ctx, app):
    """처리 상태 변경 양식(lab.php hpc_detail의 담당자 부분). 심사 담당 이상이고 다음 단계가 있을 때만."""
    from . import service

    if not ctx.admin or any(check(app) for check in service.archive_started_checks):
        return EMPTY
    targets = rules.next_states(app)
    if not targets:
        return EMPTY
    labels = rules.state_labels()
    requested = app.state == "withdraw_requested"
    options = []
    for target in targets:
        if requested:
            label = "철회 (철회 요청 확인)" if target == "withdrawn" else "철회 요청 반려 → " + labels[target]
        else:
            label = labels[target]
        options.append(format_html('<option value="{}">{}</option>', target, label))
    out = [format_html('<h3>{}</h3><form method="post">', T("t46eb27d02e7abe1f5e20")), nonce(ctx, "transition", app),
           format_html('<label for="next">{}</label><select name="next" id="next" required><option value="" selected disabled>선택하세요'
                       "</option>{}</select>", T("t7ff6390c3baa42126f0e"), cat(*options)),
           decision_fields([] if requested else targets)]
    if not requested and "needs_revision" in targets:  # 보완 기한·돌아갈 단계
        back = (mark_safe('<option value="submitted">제출 완료(접수 확인부터 다시)</option>') if app.state != "submitted" else EMPTY)
        out.append(format_html('<div class="hpc-revision-fields"><label for="revision_due">보완 제출 기한 (보완 요청일 때, 선택)</label>'
                               '<input type="date" id="revision_due" name="revision_due" min="{}"><label for="revision_return">다시 제출한 뒤 '
                               '돌아갈 단계 (보완 요청일 때)</label><select id="revision_return" name="revision_return"><option value="{}" '
                               "selected>지금 단계(「{}」)로 — 심사를 처음으로 되돌리지 않음</option>{}</select></div>",
                               timezone.localdate().isoformat(), app.state, labels[app.state], back))
    out.append(format_html("<button>{}</button></form>", T("t22916f6e066b6b04adc1")))
    return cat(*out)


def actor_labels(ctx, history):
    ids = {e.get("by") for e in history if e.get("by")}
    users = {u.pk: u for u in User.objects.filter(pk__in=ids)}

    def label(by):
        actor = users.get(by)
        if not actor:
            return "탈퇴한 사용자"
        return "센터 담당자" if not ctx.admin and actor.is_staff else actor.display_name

    return label


def detail_html(ctx, app):
    """신청 상세(hpc_detail)."""
    title = summary(app, "title")
    if rules.is_purged(app):
        return cat(format_html("<h2>{}</h2>", title), decision_banner(ctx, app), archive_banner(app))
    out = [decision_banner(ctx, app), archive_banner(app)]
    mine = ctx.owns(app)
    if app.state == "amending" and (mine or ctx.admin):
        out += [mark_safe('<p role="status">수정 내용을 저장했습니다. 재제출해야 접수가 완료됩니다.</p><form method="post">'),
                nonce(ctx, "cancel_amend", app), mark_safe("<button>수정 취소 · 이전 제출본 복원</button></form>")]
    d = app.data or {}
    labels = detail_labels(formtpl.for_data(d))
    out.append(format_html("<h2>{}{}{}</h2><p><strong>{}{}</strong> / {}{}</p>{}", title, over_badge(app), dup_badge(ctx, app),
                           T("t24aec271b9e2c194d08c"), rules.state_label(app.state), app.receipt or T("t8ad65ef22bc8fbd09190"),
                           T("tad1011c4a51c1afff927") + str(app.version) if ctx.admin else "",
                           format_html("<p>{}{}{}{})</p>", T("t37993e0bb406d3106764"), formtpl.for_data(d).name,
                                       T("t211639425338c187c6cb"), formtpl.for_data(d).pk) if ctx.admin else EMPTY))
    if app.state != "draft":
        out.append(format_html('<p class="hpc-state-help" role="note">{}</p>', rules.STATE_HELP.get(app.state, "")))
    if app.state == "selected":
        out.append(format_html('<aside class="notice-box hpc-next-steps" role="note"><strong>선정 뒤 다음 단계</strong><p>{}</p><ol><li>승인 '
                               '조건 확인</li><li>계정 발급 안내 확인</li><li>교육 및 접속 준비 (<a href="/usage-training/">사용 교육·PBS 작업 '
                               "제출 학습 자료</a>)</li><li>작업 제출 연습</li></ol><p>발급 안내를 확인한 뒤 접속 준비를 진행하십시오. 발급일은 이 "
                               "화면에서 약속하지 않으며, 비밀번호는 이 사이트나 메일로 보내지 않습니다.</p></aside>", rules.NEXT_STEPS))
    # F12: 내려받기 주소에 확인값을 싣지 않는다. 로그인과 소유자(또는 담당자) 검사로 막는다.
    downloads = [link(fmt.upper() + T("t25b6984fee7d2c98dc1a"), "download", id=app.pk, format=fmt) for fmt in ("hwpx", "hwp", "pdf")]
    out.append(format_html('<div class="actions hpc-doc-downloads">{} {} {}</div>{}', *downloads,
                           format_html("<p>{}</p>", T("t1b3feeea949abba14338")) if app.state in rules.SUBMITTABLE else EMPTY))
    if mine and app.state in rules.SUBMITTABLE:
        out.append(esign_ui(app))
    out.append(format_html("<details><summary>{}</summary><dl>", T("t4d327df387def21505ca")))
    for key, value in d.items():
        if str(key).startswith("_"):
            continue
        if key == "fee":
            value = T("t552ed35d5e3b059da789") if value == "paid" else T("t5d2cca472caed36d134c")
        out.append(format_html("<dt>{}</dt><dd>{}</dd>", labels.get(key, key),
                               _show(value, T("t051a33c2b3a71197783e"), T("t1c15cddb3f52a6e5e3ce"))))
    out.append(mark_safe("</dl></details>"))
    out.append(staff_block(ctx, app))
    out.append(versions_html(ctx, app, labels))
    edit_link = format_html("<p>{}</p>", link(T("tbdbf893a9f68b47896da"), "apply", id=app.pk))
    if mine and app.state in rules.SUBMITTABLE:
        if not app.receipt and not config.intake_open():  # 처음 제출은 접수 기간에만
            out += [edit_link, closed_notice()]
        else:
            out += [edit_link, submit_form(ctx, app)]
    if mine and app.state == "submitted":  # 직접 수정은 제출 완료까지
        out += [format_html('<h3 id="edit-application">{}</h3><p>{}</p><form method="post">', T("t97a3a9567c727e960b7d"),
                            T("t4578581a12cf092ecc29")),
                nonce(ctx, "reopen", app), format_html("<button>{}</button></form>", T("tf5f5165a7b11cc103caa"))]
    elif app.state == "amending":
        out.append(format_html('<p class="notice-box">{}</p>', T("ta616efaaa68329cb2ed0")))
    elif mine and app.state == "received":
        out.append(format_html('<p class="notice-box" id="edit-application">{}</p>', rules.RECEIVED_EDIT))
    elif mine and app.state == "withdrawn":
        out.append(mark_safe('<p class="notice-box">철회한 신청입니다. 철회는 되돌릴 수 없습니다. 같은 과제로 다시 신청하려면 새 신청을 작성해 주세요.</p>'))
    elif mine and app.state not in ("draft", "needs_revision"):
        out.append(format_html('<p class="notice-box">{}</p>', T("t87439649e278878591fe")))
    out.append(owner_actions(ctx, app))
    out.append(staff_form(ctx, app))  # 심사 담당 이상만
    out.append(correction_section(ctx, app))  # 결과 정정 요청·승인
    out.append(format_html("<h3>{}</h3><ul>", T("te48d9d1b3cdeb947b9f7")))
    kinds = {"signed": T("td756749ae151055bb3f2"), "official": T("t09b0af75c2f621090745"), "extra": T("t109b1e1344016faf6513")}
    for f in app.files or []:
        out.append(format_html("<li>{} {}</li>",
                               f'{f.get("at", "")} / {kinds.get(f.get("type"), T("t0e89a5d4dfa949efca3d"))} / {uploads.scan_label(f)}',
                               link(f.get("name", ""), "download", id=app.pk, file=f.get("token", ""))))
    out.append(mark_safe("</ul>"))
    out.append(transition_form(ctx, app))
    history = app.history or []
    actor = actor_labels(ctx, history)
    out.append(format_html("<h3>{}</h3><ol>", T("t4458424e5c32e78e846d")))
    for e in history:
        if e.get("type") == "staff" and not ctx.admin:  # 담당자 확정 값 기록은 담당자에게만
            continue
        line = f'{rules.kst_history(e.get("at", ""))} / {rules.event_label(str(e.get("type", "")))} / {actor(e.get("by"))} / {e.get("text", "")}'
        out.append(format_html("<li>{}{}</li>", nl2br(line), internal_memo(ctx, e)))
    out.append(mark_safe("</ol>"))
    return cat(*out)


# ── 목록 ────────────────────────────────────────────────────────────────

def edit_action(ctx, app):
    if not ctx.owns(app):
        return "—"
    if app.state in rules.SUBMITTABLE:
        return format_html('<a class="button secondary" href="{}">{}</a>', app_url("apply", id=app.pk), T("t3537f0cc3ec9fa10bc0d"))
    if app.state == "submitted":  # 접수 확인부터는 변경 문의
        return format_html('<a class="button secondary" href="{}#edit-application">수정</a>', app_url("detail", id=app.pk))
    if app.state == "withdrawn":
        return "—"
    return format_html('<a href="/qna/">{}</a>', T("t742444b4c27fc0a177ec"))


def _query_value(request, key):
    from . import sanitize

    return sanitize.text_field(request.GET.get(key, ""))


def search_form(request, label):
    state = _query_value(request, "state")
    options = [format_html('<option value="{}" {}>{}</option>', k, SELECTED if state == k else EMPTY, v)
               for k, v in rules.state_labels().items()]
    return format_html('<form class="portal-search" method="get"><label for="portal-q">{}</label><select name="state" aria-label="{}">'
                       '<option value="">{}</option>{}</select><input id="portal-q" name="q" maxlength="100" placeholder="{}" value="{}">'
                       '<button type="submit">{}</button></form>', label, T("t3114a9d2f4c852497824"), T("t87947923d48aec693e91"),
                       cat(*options), T("tfb6d5363977c73b6221f"), _query_value(request, "q"), T("t4b8d541ebe6d9003aba3"))


def pagination(request, total, page):
    if total <= PAGE_SIZE:
        return EMPTY
    last = -(-total // PAGE_SIZE)

    def href(n):
        query = request.GET.copy()
        query["list_page"] = str(n)
        return request.path + "?" + query.urlencode()

    out = [format_html('<nav class="pagination" aria-label="{}">', T("t30f5e15c8dc320fbf341"))]
    if page > 1:
        out.append(format_html('<a href="{}">{}</a>', href(page - 1), T("tda7e61c67cc5a90f0630")))
    for i in range(max(1, page - 2), min(last, page + 2) + 1):
        out.append(format_html('<a {} href="{}">{}</a>', mark_safe('aria-current="page"') if i == page else EMPTY, href(i), i))
    if page < last:
        out.append(format_html('<a href="{}">{}</a>', href(page + 1), T("taef613c6612d424ab454")))
    out.append(mark_safe("</nav>"))
    return cat(*out)


def listing_html(ctx, own_only=False):
    """신청 목록(hpc_portal_applications): 안내 상자, 검색, 건수, 표, 쪽 나눔. 담당자는 신청현황에서 전체를 본다."""
    from . import sanitize

    request = ctx.request
    everyone = ctx.admin and not own_only
    rows = Application.objects.select_related("owner").order_by("-pk")
    if not everyone:
        rows = rows.filter(owner_id=ctx.user.pk)
    state = _query_value(request, "state")
    if state in rules.STATES:
        rows = rows.filter(state=state)
    rows = list(rows)
    q = _query_value(request, "q")[:100]
    if q != "":
        needle = q.lower()
        rows = [a for a in rows if needle in f'{summary(a, "title")} {a.receipt}'.lower()]
    total = len(rows)
    page = max(1, min(max(1, -(-total // PAGE_SIZE)), sanitize.absint(request.GET.get("list_page", "1")) or 1))
    out = [format_html('<p class="notice-box">{}</p>', T("tba1dd07145fbe124c68a")), search_form(request, T("t5e81c919a49ea90ef426")),
           format_html('<p class="list-count">{}<strong>{}</strong>{}{}</p><div class="table-scroll" role="region" aria-label="{}" '
                       'tabindex="0"><table><caption class="screen-reader-text">{}</caption><thead><tr><th scope="col">{}</th>'
                       '<th scope="col">{}</th><th scope="col">{}</th><th scope="col">{}</th><th scope="col">{}</th><th scope="col">{}</th>'
                       "</tr></thead><tbody>", T("t90252b07abe2958686a5"), total, T("t0d7c778eaf2555f796f4"),
                       T("teeafcfed11e74f393a88") if everyone else T("te115dfe1893276efcac0"), T("tfc6dff2bc16e59e08a66"),
                       T("t9b6e3b1d8e5df61aa49b"), T("tb736160e9f7f0d321a2b"), T("tdd1954eb2a453614f1f7"), T("tef1661bfe1d0b773aea1"),
                       T("te10195a1239fb321327b"), T("t1f1d2ebd2f600897cde6"), T("t3537f0cc3ec9fa10bc0d"))]
    shown = list(rows[(page - 1) * PAGE_SIZE:page * PAGE_SIZE])
    archived = {r.pk: r for r in Archive.objects.filter(pk__in=[a.pk for a in shown])}
    for a in shown:
        out.append(format_html('<tr><td>{}</td><td class="title-cell">{}{}{}{}{}</td><td>{}</td><td><span class="status-badge state-{}">{}'
                               "</span></td><td>{}</td><td>{}</td></tr>", a.receipt or T("t6ac6b84288d94618443b") + str(a.pk),
                               link(summary(a, "title"), "detail", id=a.pk), over_badge(a), dup_badge(ctx, a), decision_summary(a),
                               archive_badge(a, archived.get(a.pk)),
                               applicant_cell(a), a.state, rules.state_label(a.state),
                               timezone.localtime(a.updated).strftime("%Y-%m-%d"), edit_action(ctx, a)))
    if not total:
        out.append(format_html('<tr><td colspan="6" class="empty-state">{}<br><small>{}</small></td></tr>', T("td11dc31d6894a73a1bfe"),
                               T("t697a5c3f9885108a99f4")))
    out.append(mark_safe("</tbody></table></div>"))
    out.append(pagination(request, total, page))
    return cat(*out)


RESULT_MESSAGES = {
    "delete": "작성 중인 신청을 삭제했습니다.",
    "submit": "신청을 제출했습니다(제출 완료). 「제출 완료」는 담당자가 확인하기 전 단계이며, 담당자가 서류를 "
              "확인하면 「접수 확인」으로 바뀝니다. 「선정」은 심사가 끝난 뒤의 결과입니다. 신청현황에서 처리 상태를 확인할 수 있습니다.",
    "staff": "담당자 확정 값을 저장했습니다.",
    "withdraw": "신청을 철회했습니다. 철회는 되돌릴 수 없고 기록은 지우지 않습니다. 철회한 신청은 14일 뒤 센터 보관소(K8)로 사본을 옮깁니다. "
                "사이트 자료 보관: " + rules.RETENTION_TEXT + ".",
    "withdraw_request": "철회를 요청했습니다. 담당자가 확인하면 「철회」로 바뀝니다. 요청하는 동안에는 신청을 고칠 수 없습니다.",
    "correction_request": "결과 정정을 요청했습니다. 사이트 관리자가 승인하면 결과가 바뀌고 안내 메일이 갑니다.",
    "correction_declined": "정정 요청을 반려했습니다.",
    "corrected": "결과를 정정했습니다. 신청인에게 정정 안내 메일을 예약했습니다.",
    "save": "작성 내용을 저장했습니다. 제출 또는 재제출은 별도로 진행해 주세요.",
    "cancel_amend": "수정을 취소하고 이전 제출본으로 복원했습니다.",
    "transition": "신청 처리 상태를 변경했습니다.",
    "reopen": "신청 내용을 수정할 수 있습니다.",
}


def result_message(kind):
    return RESULT_MESSAGES.get(kind, "저장했습니다.")


# ── 판 2부터의 입력 화면(mapped, 결정 P018) ─────────────────────────────────────────────
# 항목·이름·선택지·도움말은 판의 schema에서 읽는다(관리 화면에서 고칠 수 있다). 화면의 틀(fieldset·label·.inline)은 판 1과 같다.
NEW_FEE_AT_SELECTION = "사용료는 신청 때 받지 않습니다. 유상·무상 여부는 최종 선발 때 안내합니다."
NEW_NOTICE_SUMMARY = "안내문 전문 보기"
NEW_PERIOD_NO_ROUND = "접수 회차가 정해지지 않아 사용 기간의 범위를 확인할 수 없습니다."


def notice_html(template):
    """출력 문서 2쪽의 안내 표(개인정보 수집·이용 안내, 제18조·제21조)를 문서에 적힌 글자 그대로 접어서 보여 준다."""
    from . import mapped

    try:
        tables = mapped.notices(formtpl.file_path(template), template.sha256, template.schema)
    except Exception:  # noqa: BLE001 - 안내문을 못 읽어도 입력 화면은 그린다(출력 문서에는 들어 있다)
        return EMPTY
    out = []
    for rows in tables:
        title = rows[0][0][0] if rows and len(rows[0]) == 1 and rows[0][0] else NEW_NOTICE_SUMMARY
        body = rows[1:] if rows and len(rows[0]) == 1 else rows
        out.append(format_html('<details class="hpc-form-notice"><summary>{}</summary><table><tbody>', title))
        for cells in body:
            out.append(mark_safe("<tr>"))
            for n, lines in enumerate(cells):
                out.append(format_html("<{0}>{1}</{0}>", "th" if n == 0 and len(cells) > 1 else "td",
                                       format_html_join(mark_safe("<br>"), "{}", ((line,) for line in lines))))
            out.append(mark_safe("</tr>"))
        out.append(mark_safe("</tbody></table></details>"))
    return cat(*out)


def form_mapped(ctx, app, posted, dup, template):  # noqa: C901 - 항목 종류마다 한 갈래
    d = dict(app.data or {}) if app else {}
    today = timezone.localdate().isoformat()
    if posted is not None:
        from . import sanitize

        usage_checked = posted("usage_rules") == "1"
        for key in posted.post:
            value = posted.post.get(key)
            if isinstance(value, str) and not key.endswith("[]"):
                d[key] = sanitize.textarea_field(value)
        for spec in formtpl.fields(template):
            if spec.get("type") == "multicheck":
                d[spec["key"]] = [v for v in formtpl.options(template, spec["key"]) if v in posted.list(spec["key"])]
            if spec.get("type") == "consent":
                d[spec["key"]] = True if posted.raw(spec["key"]) == "1" else False if posted.raw(spec["key"]) == "0" else None
    else:
        usage_checked = bool(app and (app.data or {}).get("_usage_rules_version"))
    schema = template.schema or {}
    out = [format_html('<h2>{}</h2><p>{} {}</p><form method="post">', T("t4e6a3c83c8330450932b"), schema.get("form_no", ""), schema.get("title", "")),
           nonce(ctx, "save", app), format_html('<input type="hidden" name="template_id" value="{}">', template.pk)]
    part_names = ["", T("tf107ef18851de1c9c119"), T("t89c9ab91ab96a5d98e54"), T("tfb89e74d52334b038ec8")]
    from . import validation

    low, high = validation.period_limits()
    for spec in formtpl.fields(template):
        key, kind, label = spec["key"], spec.get("type", "text"), str(spec.get("label") or spec["key"])
        required = mark_safe(" required") if spec.get("required") else EMPTY
        help_id = f"{key}-help"
        help_html = format_html('<p class="hpc-field-help" id="{}">{}</p>', help_id, spec["help"]) if spec.get("help") else EMPTY
        described = format_html(' aria-describedby="{}"', help_id) if spec.get("help") else EMPTY
        if spec.get("section"):
            out.append(format_html("<h3>{}</h3>", spec["section"]))
        value = d.get(key, "")
        if kind == "radio":
            chosen = str(value or "")
            out.append(format_html('<fieldset class="hpc-account-type"><legend>{}</legend>', label))
            for option in spec.get("options") or []:
                out.append(format_html('<label class="inline"><input type="radio" name="{}" value="{}"{} {}>{}</label>', key, option["value"],
                                       required, CHECKED if chosen == str(option["value"]) else EMPTY, option.get("label", option["value"])))
            out.append(cat(help_html, mark_safe("</fieldset>")))
        elif kind == "multicheck":
            picked = value if isinstance(value, list) else []
            out.append(format_html("<fieldset><legend>{}</legend>", label))
            for option in spec.get("options") or []:
                out.append(format_html('<label class="inline"><input type="checkbox" name="{}[]" value="{}" {}>{}</label>', key,
                                       option["value"], CHECKED if option["value"] in picked else EMPTY, option.get("label", option["value"])))
            out.append(cat(help_html, mark_safe("</fieldset>")))
        elif kind == "consent":
            out.append(format_html('<fieldset class="hpc-consent"><legend>{}</legend><p>{}</p>'
                                   '<label class="inline"><input type="radio" name="{k}" value="1"{r} {a}>동의</label>'
                                   '<label class="inline"><input type="radio" name="{k}" value="0"{r} {b}>미동의</label></fieldset>',
                                   label, spec.get("text", ""), k=key, r=required, a=CHECKED if value is True else EMPTY,
                                   b=CHECKED if value is False else EMPTY))
        elif kind == "phone":
            parts = str(value).split("-")
            if len(parts) != 3:
                m = re.match(r"\A(02|0[0-9]{2,3})([0-9]{3,4})([0-9]{4})\Z", re.sub(r"[^0-9]", "", str(value)))
                parts = list(m.groups()) if m else parts
            out.append(format_html('<label for="phone">{}</label><div class="hpc-phone-parts" role="group" aria-label="{}">', label, label))
            for n in (1, 2, 3):
                if n > 1:
                    out.append(mark_safe('<span aria-hidden="true">-</span>'))
                part = d.get("phone_%d" % n, parts[n - 1] if len(parts) >= n else "")
                out.append(format_html('<input id="{}" name="phone_{}" type="tel" inputmode="numeric" maxlength="4" pattern="[0-9]{{{}}}" '
                                       'aria-label="{} {}" value="{}"{}>', "phone" if n == 1 else "phone_%d" % n, n,
                                       {1: "2,4", 2: "3,4", 3: "4"}[n], label, part_names[n], part, required))
            out.append(mark_safe("</div>"))
        elif kind == "period":
            limits = format_html(' min="{}" max="{}"', low, high) if low and high else EMPTY
            # 기간 글자가 이미 「30.」처럼 마침표로 끝난다(마침표를 더 붙이지 않는다)
            note = f"접수 회차의 사용 기간: {config.usage_period_text()} 이 기간을 넘을 수 없습니다." if low and high else NEW_PERIOD_NO_ROUND
            out.append(format_html('<fieldset class="hpc-period"><legend>{}</legend><div class="hpc-period-parts">'
                                   '<label for="period_start">시작일</label><input id="period_start" name="period_start" type="date" value="{}"{l}{r}>'
                                   '<span aria-hidden="true">~</span>'
                                   '<label for="period_end">종료일</label><input id="period_end" name="period_end" type="date" value="{}"{l}{r}>'
                                   '</div><p class="hpc-field-help">{}</p></fieldset>', label, str(d.get("period_start", "")),
                                   str(d.get("period_end", "")), note, l=limits, r=required))
        elif kind == "nodes":
            out.append(format_html('<label for="{k}">{}</label><input id="{k}" name="{k}" type="number" min="1" max="{}" value="{}"{}>',
                                   label, rules.NODES_CAP, str(value), required, k=key))
            out.append(over_reason_field(d.get("nodes_over_reason", "")))
        elif kind == "disk":
            units = [str(u) for u in spec.get("units") or ["GB"]]
            unit = str(d.get("disk_unit") or units[0])
            out.append(format_html('<label for="{k}">{}</label><div class="hpc-disk-parts"><input id="{k}" name="{k}" type="number" min="1" '
                                   'max="{}" value="{}"{}><select name="disk_unit" aria-label="{} 단위">', label, rules.DISK_CAP, str(value),
                                   required, label, k=key))
            out.append(format_html_join("", '<option value="{}"{}>{}</option>', ((u, SELECTED if u == unit else EMPTY, u) for u in units)))
            out.append(mark_safe("</select></div>"))
        elif kind == "textarea":
            out.append(format_html('<label for="{k}">{}</label><textarea id="{k}" name="{k}" maxlength="{}" rows="4"{}{}>{}</textarea>{}',
                                   label, int(spec.get("max") or 1500), required, described, str(value), help_html, k=key))
        elif kind == "account":
            out.append(format_html('<label for="{k}">{}</label><input id="{k}" name="{k}" type="text" {} value="{}"{}{}>{}', label,
                                   account_attrs(), str(value), required, described, help_html, k=key))
        elif kind == "date":
            out.append(format_html('<label for="{k}">{}</label><input id="{k}" name="{k}" type="date" value="{}"{}>', label,
                                   str(value) or today, required, k=key))
        else:  # text, email
            out.append(format_html('<label for="{k}">{}</label><input id="{k}" name="{k}" type="{}" maxlength="{}" value="{}"{}{}>{}', label,
                                   "email" if kind == "email" else "text", int(spec.get("max") or 200), str(value), required, described,
                                   help_html, k=key))
        if key == "account2":
            out.append(format_html("<p>{}</p>", rules.account_help_text()))
        if key == "security":
            out.append(notice_html(template))
    out.append(format_html('<p class="hpc-fee-note" id="fee-note">{}</p>', NEW_FEE_AT_SELECTION))
    show, url = dup or (False, "")
    out.append(cat(usage_rules_ui(usage_checked), dup_confirm(show, url),
                   format_html("<button>{}</button></form>", T("t8b659c6131297fb0daee"))))
    return cat(*out)


# ── 이미지 전자서명(선택 사용, 결정 P018) ───────────────────────────────────────────────
# 서명 그림은 브라우저 안에서만 PDF에 얹는다(static/applications/esign.js). 아래 칸들은 어떤 <form>에도 넣지 않고 name도 주지 않는다 —
# 신청 저장·제출 요청에 실려 서버로 가는 일이 없게. 서버가 주는 것은 서명 없는 PDF와 「(날인)」의 자리뿐이다.
def esign_ui(app):
    return format_html(
        '<section class="hpc-esign" data-mode="off" data-pdf="{pdf}" data-slots="{slots}" data-lib="{lib}" data-name="{name}">'
        "<h3>전자서명 (선택)</h3>"
        "<p>서명·날인을 그림 파일로 갖고 있으면 이 브라우저 안에서 PDF의 「(날인)」 자리에 얹어 내려받을 수 있습니다. "
        "<strong>서명 그림은 서버로 보내지 않습니다.</strong> 서명을 넣은 PDF도 서버에 저장되지 않으므로, 내려받아 확인한 뒤 아래 "
        "서명본 제출 칸에 직접 첨부해 제출합니다.</p>"
        '<div class="hpc-esign-modes" role="radiogroup" aria-label="전자서명 사용 여부">'
        '<label class="inline"><input type="radio" data-esign-mode value="off" checked> 전자서명 미사용 (출력해 날인한 뒤 스캔 — 기존 방식)</label>'
        '<label class="inline"><input type="radio" data-esign-mode value="on"> 이미지 전자서명 사용 (브라우저 안에서만 처리)</label></div>'
        '<div class="hpc-esign-panel" hidden>'
        '<div class="hpc-esign-slot"><label for="hpc-esign-applicant">신청인 (날인) 칸에 넣을 그림</label>'
        '<input id="hpc-esign-applicant" type="file" accept="image/png,image/jpeg" data-esign-file="applicant">'
        '<canvas data-esign-preview="applicant" hidden aria-label="신청인 서명 그림 미리보기"></canvas></div>'
        '<div class="hpc-esign-slot"><label for="hpc-esign-approver">확인자(부서장) (날인) 칸에 넣을 그림</label>'
        '<input id="hpc-esign-approver" type="file" accept="image/png,image/jpeg" data-esign-file="approver">'
        '<canvas data-esign-preview="approver" hidden aria-label="확인자 서명 그림 미리보기"></canvas></div>'
        '<p class="hpc-field-help">PNG 또는 JPG, 파일당 2MB 이하. 한 칸만 넣어도 됩니다.</p>'
        '<label class="inline"><input type="checkbox" data-esign-clear checked> 흰 배경 투명 처리 (글자와 표 선을 가리지 않게)</label>'
        '<label class="inline"><input type="checkbox" data-esign-trim checked> 여백 자동 잘라내기 (서명이 칸 크기에 맞게 들어가게)</label>'
        '<p class="hpc-esign-buttons"><button type="button" data-esign-run="preview">서명 넣은 PDF 미리 보기 (새 탭)</button> '
        '<button type="button" data-esign-run="download">서명 넣은 PDF 내려받기</button></p></div>'
        '<p class="hpc-esign-status" role="status"></p></section><script src="{js}" defer></script>',
        pdf=f"/application-status/?view=download&id={app.pk}&format=pdf",
        slots=f"/application-status/?view=signslots&id={app.pk}", lib=static("applications/vendor/pdf-lib/pdf-lib.min.js"),
        name=f"application-{app.pk}-v{app.version}-signed.pdf", js=static("applications/esign.js"))
