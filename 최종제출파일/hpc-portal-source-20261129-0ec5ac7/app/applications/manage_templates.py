"""신청서 양식 관리 화면 /manage/hpc/templates/ (사이트 관리자 전용, 결정 P018). 규칙은 formtpl.py.

흐름: 목록 → 복제(초안) → 초안 편집(항목 이름·도움말·필수·선택지·글자 수, 양식 HWPX 교체, 칸 좌표) → 시험 출력 → 활성화.
게시된 판은 고치지 않는다. 이전에 게시한 판은 「다시 쓰기」로 되돌릴 수 있다. 새 신청만 바뀌고 기존 신청은 자기 판을 그대로 쓴다.
옛 사이트의 「신청 양식」 화면(templates.php)을 가볍게 되살린 것이다. 웹 문서 편집기(rhwp studio)는 되살리지 않았다 —
문서 모양은 한글에서 고쳐 HWPX로 올린다.
"""
import json

from django.http import HttpResponse, HttpResponseRedirect
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_http_methods

from accounts import roles
from accounts.access import no_cache
from accounts.errors import Refused

from . import formtpl, mapped, sanitize
from .manage_views import BASE, _csrf, _kst, _page, gate
from .models import ApplicationTemplate
from .render import CHECKED, EMPTY, cat

URL = BASE + "templates/"
TITLE = "신청서 양식"
STATE_LABELS = {"draft": "초안", "published": "게시됨"}
DONE = {"cloned": "초안을 만들었습니다. 고친 뒤 시험 출력을 통과하면 활성화할 수 있습니다.", "saved": "초안을 저장했습니다. 시험 출력을 다시 해 주세요.",
        "tested": "시험 출력을 통과했습니다. 아래에서 결과 문서를 받아 확인한 뒤 활성화해 주세요.",
        "published": "활성화했습니다. 지금부터 새 신청은 이 양식을 씁니다(기존 신청은 그대로).",
        "activated": "이 양식을 다시 쓰도록 했습니다. 지금부터 새 신청은 이 양식을 씁니다.", "deleted": "초안을 지웠습니다."}
EXTRA_ROWS = 3


def _url(template=None, **args):
    query = "&".join(f"{k}={v}" for k, v in ({"template": template.pk, **args} if template else args).items())
    return URL + ("?" + query if query else "")


def _action(request, op, template, label, css="button", extra=EMPTY):
    return cat(format_html('<form method="post" action="{}" class="hpc-template-action">', URL), _csrf(request),
               format_html('<input type="hidden" name="op" value="{}"><input type="hidden" name="template" value="{}">'
                           '<input type="hidden" name="revision" value="{}">', op, template.pk, template.revision),
               extra, format_html('<input type="submit" class="{}" value="{}"></form>', css, label))


def _schema_from_post(post, old):
    """편집 화면의 입력에서 항목 설정을 만든다. 칸 좌표(doc)·안내 표 번호는 JSON 글상자에서 읽는다."""
    schema = {"form_no": post.get("form_no", ""), "title": post.get("title", ""), "fields": []}
    for spec in old.get("fields") or []:
        key = spec["key"]
        if key not in formtpl.CORE_KEYS and post.get(f"remove_{key}") == "1":
            continue
        item = {"key": key, "type": spec.get("type"), "label": post.get(f"label_{key}", ""), "required": post.get(f"required_{key}") == "1"}
        for name in ("help", "section", "text"):
            if name in spec or post.get(f"{name}_{key}"):
                item[name] = post.get(f"{name}_{key}", "")
        if spec.get("type") in ("text", "email", "textarea"):
            item["max"] = post.get(f"max_{key}", "")
        if spec.get("type") in ("radio", "multicheck"):
            options = []
            for line in str(post.get(f"options_{key}", "")).replace("\r", "").split("\n"):
                if line.strip():
                    value, _, label = line.partition("|")
                    options.append({"value": value.strip(), "label": label.strip() or value.strip()})
            item["options"] = options
        if spec.get("type") == "disk":
            item["units"] = [u for u in ("GB", "TB") if post.get(f"unit_{key}_{u}") == "1"]
        schema["fields"].append(item)
    for n in range(EXTRA_ROWS):
        key = sanitize.text_field(post.get(f"new_key_{n}", ""))
        if key:
            schema["fields"].append({"key": key, "type": "text", "label": post.get(f"new_label_{n}", ""),
                                     "required": post.get(f"new_required_{n}") == "1", "max": post.get(f"new_max_{n}", "") or "200"})
    try:
        advanced = json.loads(post.get("advanced", "") or "{}")
    except ValueError:
        raise Refused("칸 좌표 설정(JSON)을 읽을 수 없습니다. 쉼표·따옴표를 확인해 주세요.")
    if not isinstance(advanced, dict):
        raise Refused("칸 좌표 설정(JSON)을 읽을 수 없습니다.")
    schema["doc"] = advanced.get("doc")
    schema["notice_tables"] = advanced.get("notice_tables") or []
    return schema


@gate(roles.is_site_admin, "신청서 양식을 관리할 권한이 없습니다.")
@require_http_methods(["GET", "HEAD", "POST"])
def templates_page(request):
    if request.method == "POST":
        op = request.POST.get("op", "")
        number, revision = sanitize.absint(request.POST.get("template", "")), sanitize.absint(request.POST.get("revision", ""))
        try:
            if op == "clone":
                row = formtpl.clone(number, request.user)
                return HttpResponseRedirect(_url(row, done="cloned"))
            if op == "save":
                old = formtpl.get(number)
                row = formtpl.save_draft(number, revision, request.POST.get("name", ""), _schema_from_post(request.POST, old.schema or {}),
                                         request.FILES.get("hwpx"))
                return HttpResponseRedirect(_url(row, done="saved"))
            if op == "test":
                return HttpResponseRedirect(_url(formtpl.run_test(number, revision), done="tested"))
            if op == "publish":
                return HttpResponseRedirect(_url(formtpl.publish(number, revision), done="published"))
            if op == "activate":
                return HttpResponseRedirect(_url(formtpl.activate(number), done="activated"))
            if op == "delete":
                formtpl.delete_draft(number, revision)
                return HttpResponseRedirect(_url(done="deleted"))
            raise Refused("알 수 없는 동작입니다.")
        except Refused as refused:
            row = ApplicationTemplate.objects.filter(pk=number).first()
            return _page(request, TITLE, cat(format_html('<p class="errornote">{}</p>', refused.message),
                                             _detail(request, row) if row else _listing(request)), 400)
    number = sanitize.absint(request.GET.get("template", ""))
    if number:
        row = ApplicationTemplate.objects.filter(pk=number).first()
        if row is None:
            return _page(request, TITLE, format_html('<p class="errornote">신청서 양식을 찾을 수 없습니다.</p><p><a href="{}">목록으로</a></p>', URL), 404)
        fmt = request.GET.get("download", "")
        if fmt:
            return _download(request, row, fmt)
        return _page(request, f"{TITLE} — {row.name}", cat(_done(request), _detail(request, row)))
    return _page(request, TITLE, cat(_done(request), _listing(request)))


def _done(request):
    text = DONE.get(request.GET.get("done", ""))
    return format_html('<p class="success">{}</p>', text) if text else EMPTY


def _download(request, row, fmt):
    """시험 출력 문서(가상 값)를 내려받는다. 시험을 통과한 상태(게시된 판 포함)에서만."""
    if fmt not in ("hwpx", "hwp", "pdf") or formtpl.is_legacy(row) or not formtpl.tested(row):
        return _page(request, TITLE, format_html('<p class="errornote">시험 출력을 통과한 양식만 결과 문서를 받을 수 있습니다.</p>'), 400)
    try:
        blob = formtpl.test_outputs(row, (fmt,))[fmt]
    except Refused as refused:
        return _page(request, TITLE, format_html('<p class="errornote">{}</p>', refused.message), 400)
    response = HttpResponse(blob, content_type="application/octet-stream")
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Disposition"] = f'attachment; filename="template-{row.pk}-r{row.revision}-test.{fmt}"'
    return no_cache(response)


def _listing(request):
    out = [mark_safe("<p>이용신청 화면과 출력 문서(HWPX·HWP·PDF)에 쓰는 신청서 양식입니다. 새 신청은 「새 신청에 쓰는 판」 하나를 쓰고, "
                     "이미 있는 신청은 처음 저장한 판을 그대로 씁니다. 게시된 판은 고칠 수 없습니다 — 복제해서 초안을 만든 뒤 고치고, "
                     "시험 출력을 통과하면 활성화합니다.</p>"),
           mark_safe('<table class="widefat striped"><thead><tr><th>번호</th><th>이름</th><th>상태</th><th>방식</th><th>신청 수</th>'
                     "<th>바뀐 때</th><th></th></tr></thead><tbody>")]
    for row in ApplicationTemplate.objects.all():
        state = STATE_LABELS.get(row.state, row.state) + (" · 새 신청에 쓰는 판" if row.is_active else "")
        actions = []
        if not formtpl.is_legacy(row):
            actions.append(_action(request, "clone", row, "복제해서 초안 만들기"))
        if row.state == ApplicationTemplate.PUBLISHED and not row.is_active:
            actions.append(_action(request, "activate", row, "이 양식을 다시 쓰기"))
        out.append(format_html('<tr><td>{}</td><td><a href="{}">{}</a></td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>',
                               row.pk, _url(row), row.name, format_html("<strong>{}</strong>", state) if row.is_active else state,
                               "예전 방식(고정)" if formtpl.is_legacy(row) else "칸 좌표", formtpl.usage_count(row.pk),
                               _kst(row.updated_at) + " KST", cat(*actions)))
    out.append(mark_safe("</tbody></table>"))
    return cat(*out)


def _detail(request, row):
    back = format_html('<p><a href="{}">← 양식 목록</a></p>', URL)
    state = STATE_LABELS.get(row.state, row.state) + (" · 새 신청에 쓰는 판" if row.is_active else "")
    head = format_html("<p>번호 {} · <strong>{}</strong> · {} · 고친 횟수 {} · 이 판으로 낸 신청 {}건 · 양식 파일 해시 <code>{}…</code></p>",
                       row.pk, state, "예전 방식(고정)" if formtpl.is_legacy(row) else "칸 좌표", row.revision, formtpl.usage_count(row.pk),
                       row.sha256[:16])
    if formtpl.is_legacy(row):
        note = mark_safe("<p>판 1은 옛 사이트와 같은 문서를 내는 예전 방식 전용입니다. 고치거나 복제할 수 없고, 이 판으로 낸 신청의 조회·문서 출력에 그대로 쓰입니다.</p>")
        again = _action(request, "activate", row, "이 양식을 다시 쓰기") if not row.is_active else EMPTY
        return cat(back, head, note, again)
    tested = formtpl.tested(row)
    downloads = EMPTY
    if tested:
        downloads = format_html("<p>시험 출력 문서(가상 값): {}</p>", format_html_join(
            " ", '<a class="button" href="{}">{}</a>', ((_url(row, download=fmt), fmt.upper()) for fmt in ("hwpx", "hwp", "pdf"))))
    if row.state == ApplicationTemplate.PUBLISHED:
        actions = [_action(request, "clone", row, "복제해서 초안 만들기")]
        if not row.is_active:
            actions.append(_action(request, "activate", row, "이 양식을 다시 쓰기"))
        return cat(back, head, mark_safe("<p>게시된 양식은 고칠 수 없습니다. 고치려면 복제해서 초안을 만드세요.</p>"), downloads, *actions,
                   _schema_table(row))
    status = (mark_safe('<p class="success">시험 출력을 통과했습니다. 결과 문서를 확인한 뒤 활성화할 수 있습니다.</p>') if tested
              else mark_safe('<p class="warning">아직 시험 출력을 통과하지 않았습니다. 저장한 뒤 「시험 출력」을 눌러 주세요.</p>'))
    actions = [_action(request, "test", row, "시험 출력")]
    if tested:
        actions.append(_action(request, "publish", row, "활성화(새 신청에 쓰기)", "button button-primary"))
    actions.append(_action(request, "delete", row, "초안 지우기", "button", mark_safe(
        '<label><input type="checkbox" name="confirm_delete" value="1" required> 지우는 것을 확인</label> ')))
    return cat(back, head, status, downloads, *actions, _edit_form(request, row))


def _schema_table(row):
    out = [mark_safe('<h2>입력 항목</h2><table class="widefat striped"><thead><tr><th>항목</th><th>종류</th><th>이름</th><th>필수</th>'
                     "<th>도움말·선택지</th></tr></thead><tbody>")]
    for spec in formtpl.fields(row):
        extra = spec.get("help", "") or " / ".join(o.get("label", "") for o in spec.get("options") or [])
        out.append(format_html("<tr><td><code>{}</code></td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>", spec["key"], spec.get("type"),
                               spec.get("label"), "필수" if spec.get("required") else "선택", extra))
    out.append(mark_safe("</tbody></table>"))
    return cat(*out)


def _edit_form(request, row):
    schema = row.schema or {}
    try:
        shapes = mapped.hwpx_shape(formtpl.file_path(row))
    except Exception:  # noqa: BLE001
        shapes = []
    out = [format_html('<h2>초안 고치기</h2><form method="post" action="{}" enctype="multipart/form-data">', URL), _csrf(request),
           format_html('<input type="hidden" name="op" value="save"><input type="hidden" name="template" value="{}">'
                       '<input type="hidden" name="revision" value="{}"><table class="form-table" role="presentation">'
                       '<tr><th scope="row"><label for="tpl-name">양식 이름</label></th><td><input id="tpl-name" name="name" class="regular-text" '
                       'maxlength="120" required value="{}"></td></tr>'
                       '<tr><th scope="row"><label for="tpl-form-no">머리 문구</label></th><td><input id="tpl-form-no" name="form_no" '
                       'class="regular-text" maxlength="60" value="{}"></td></tr>'
                       '<tr><th scope="row"><label for="tpl-title">제목</label></th><td><input id="tpl-title" name="title" class="regular-text" '
                       'maxlength="120" required value="{}"><p class="description">머리 문구와 제목은 이용신청 화면 위쪽에 보입니다. '
                       "출력 문서의 글자는 양식 파일(HWPX)의 것입니다.</p></td></tr>"
                       '<tr><th scope="row"><label for="tpl-hwpx">양식 파일 바꾸기</label></th><td><input id="tpl-hwpx" name="hwpx" type="file" '
                       'accept=".hwpx"><p class="description">한글에서 고친 HWPX를 올립니다({}MB 이하). 지금 파일의 표 모양(행×열): {}. '
                       "표의 행·열이 달라지면 아래 「칸 좌표」도 맞게 고쳐야 시험 출력을 통과합니다.</p></td></tr></table>",
                       row.pk, row.revision, row.name, schema.get("form_no", ""), schema.get("title", ""),
                       formtpl.UPLOAD_MAX_BYTES // (1024 * 1024), ", ".join(f"{n}번 {r}×{c}" for n, (r, c) in enumerate(shapes)) or "읽을 수 없음"),
           mark_safe('<h3>입력 항목</h3><p>이름·도움말·필수 여부·글자 수·선택지를 고칠 수 있습니다. 기본 항목은 지우거나 종류를 바꿀 수 없습니다 '
                     "(검사·심사·중복 확인이 쓰는 항목입니다). 선택지는 한 줄에 하나, 「값|화면에 보일 이름」 모양으로 적습니다.</p>"
                     '<table class="widefat striped"><thead><tr><th>항목</th><th>이름</th><th>필수</th><th>글자 수</th><th>묶음 제목</th>'
                     "<th>도움말 / 선택지 / 동의 문장</th></tr></thead><tbody>")]
    for spec in formtpl.fields(row):
        key, kind = spec["key"], spec.get("type")
        core = key in formtpl.CORE_KEYS
        consent = kind == "consent"
        limit = (format_html('<input name="max_{}" type="number" min="1" max="4000" value="{}" class="small-text">', key, spec.get("max", 200))
                 if kind in ("text", "email", "textarea") else EMPTY)
        if kind in ("radio", "multicheck"):
            lines = "\n".join(f'{o.get("value", "")}|{o.get("label", "")}' for o in spec.get("options") or [])
            extra = format_html('<textarea name="options_{}" rows="{}" class="large-text" aria-label="{} 선택지">{}</textarea>', key,
                                min(10, max(3, lines.count("\n") + 1)), key, lines)
        elif consent:
            extra = format_html('<textarea name="text_{}" rows="2" class="large-text" maxlength="400" aria-label="{} 동의 문장">{}</textarea>',
                                key, key, spec.get("text", ""))
        elif kind == "disk":
            units = spec.get("units") or ["GB"]
            extra = format_html_join(" ", '<label><input type="checkbox" name="unit_{}_{}" value="1"{}> {}</label>',
                                     ((key, u, CHECKED if u in units else EMPTY, u) for u in ("GB", "TB")))
        else:
            extra = format_html('<input name="help_{}" class="large-text" maxlength="300" value="{}" aria-label="{} 도움말">', key,
                                spec.get("help", ""), key)
        if kind in ("radio", "multicheck") or consent or kind == "disk":
            extra = cat(extra, format_html('<input name="help_{}" type="hidden" value="{}">', key, spec.get("help", "")) if spec.get("help") else EMPTY)
        remove = EMPTY if core else format_html('<br><label><input type="checkbox" name="remove_{}" value="1"> 이 항목 지우기</label>', key)
        out.append(format_html(
            '<tr><td><code>{}</code><br>{}{}</td><td><input name="label_{}" class="regular-text" maxlength="120" required value="{}"></td>'
            '<td><input type="checkbox" name="required_{}" value="1"{}{} aria-label="{} 필수"></td><td>{}</td>'
            '<td><input name="section_{}" maxlength="120" value="{}" aria-label="{} 묶음 제목"></td><td>{}</td></tr>',
            key, kind, remove, key, spec.get("label", ""), key, CHECKED if spec.get("required") or consent else EMPTY,
            mark_safe(" disabled") if consent else EMPTY, key, limit, key, spec.get("section", ""), key, extra))
    out.append(mark_safe("</tbody></table><h3>새 항목 더하기 (글자 한 칸)</h3><p>이름은 <code>x_</code>로 시작하는 영문 소문자·숫자·밑줄입니다(예: "
                         "<code>x_team</code>). 문서에 인쇄하려면 아래 칸 좌표의 글자 틀에 <code>{x_team}</code>처럼 넣습니다.</p>"
                         '<table class="widefat"><thead><tr><th>이름</th><th>화면에 보일 이름</th><th>필수</th><th>글자 수</th></tr></thead><tbody>'))
    for n in range(EXTRA_ROWS):
        out.append(format_html('<tr><td><input name="new_key_{0}" maxlength="26" pattern="x_[a-z0-9_]{{1,24}}" aria-label="새 항목 {1} 이름"></td>'
                               '<td><input name="new_label_{0}" class="regular-text" maxlength="120" aria-label="새 항목 {1} 화면 이름"></td>'
                               '<td><input type="checkbox" name="new_required_{0}" value="1" aria-label="새 항목 {1} 필수"></td>'
                               '<td><input name="new_max_{0}" type="number" min="1" max="4000" value="200" class="small-text" '
                               'aria-label="새 항목 {1} 글자 수"></td></tr>', n, n + 1))
    advanced = json.dumps({"notice_tables": schema.get("notice_tables") or [], "doc": schema.get("doc") or {}}, ensure_ascii=False, indent=1)
    out.append(format_html(
        '</tbody></table><h3>칸 좌표 (고급)</h3><p>출력 문서의 어느 표·어느 칸에 무엇을 쓸지 정합니다. <code>doc.table</code>은 양식 파일의 '
        "표 번호(0부터), <code>cells</code>의 <code>cell</code>은 [행, 열]입니다. <code>kind</code>: <code>text</code>(글자 틀의 "
        "<code>{{항목}}</code>을 값으로 바꿈) · <code>choice</code>(□·■ 한 줄에 하나) · <code>multi</code>(□·■ 여러 개) · "
        "<code>consent</code>(동의·미동의) · <code>sign</code>(작성일·서명 줄). <code>notice_tables</code>는 이용신청 화면에 접어서 보여 줄 "
        '안내 표의 번호입니다.</p><textarea name="advanced" rows="18" class="large-text code" spellcheck="false" '
        'aria-label="칸 좌표 설정(JSON)">{}</textarea><p class="submit"><input type="submit" class="button button-primary" '
        'value="초안 저장"></p></form>', advanced))
    return cat(*out)
