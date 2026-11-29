from django import template
from django.middleware.csp import get_nonce
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe

from .. import assets, texts

register = template.Library()


@register.simple_tag
def asset(path):
    """자체 CSS·JS의 정적 주소 + ?v=판(core/assets.py)."""
    return assets.url(path)


@register.simple_tag
def t(key):
    """화면 문구. 없는 키는 빈 글자. 보통 글자로 돌려주므로 템플릿이 자동으로 이스케이프한다."""
    return texts.text(key)


@register.simple_tag(takes_context=True)
def hpct_copy_script(context):
    """<head> 맨 앞의 window.hpctCopy 스크립트(mu-plugin hpc-screen-copy.php와 같은 모양).
    사이트에 하나뿐인 인라인 스크립트라 CSP nonce를 붙인다(CSP 미들웨어가 없으면 붙이지 않는다)."""
    nonce = get_nonce(context.get("request")) if context.get("request") is not None else None
    attr = format_html(' nonce="{}"', str(nonce)) if nonce is not None else ""
    return mark_safe(
        '<script id="hpct-screen-texts"' + attr + '>window.hpctCopy=' + texts.js_json(texts.js_copy())
        + ';window.hpctText=function(k){return Object.prototype.hasOwnProperty.call(window.hpctCopy,k)?window.hpctCopy[k]:"";};'
        'window.hpctEscape=function(v){return String(v).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;")'
        '.replace(/"/g,"&quot;").replace(/\\x27/g,"&#39;");};</script>'
    )


@register.simple_tag
def js_json(value):
    return mark_safe(texts.js_json(value))


ICONS = {
    "arrow": "M5 12h14m-6-6 6 6-6 6",
    "file": "M14 2H5v20h14V7Zm0 0v5h5M8 12h8m-8 4h6",
    "home": "m2 11 10-9 10 9M5 9v13h14V9m-10 13v-8h6v8",
}


@register.simple_tag
def icon(name):
    """테마 functions.php의 hp_icon()."""
    return format_html(
        '<svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="{}"/></svg>',
        ICONS.get(name, ICONS["arrow"]),
    )


@register.simple_tag
def menu_link(item, before="", after=""):
    """테마 navigation.php의 hp_menu_link(). before·after는 템플릿이 주는 믿을 수 있는 HTML 조각이다."""
    before, after = mark_safe(before), mark_safe(after)
    if item["is_label"]:
        return format_html('<span class="menu-label">{}{}</span>', before, item["title"])
    target = mark_safe(' target="_blank" rel="noopener noreferrer"') if item.get("target") == "_blank" else ""
    current = mark_safe(' aria-current="page"') if item["current"] else ""
    return format_html('<a href="{}"{}{}>{}{}{}</a>', item["url"], target, current, before, item["title"], after)


def _child_pages(node):
    """테마 hp_menu_child_pages(): 왼쪽 메뉴에서만 그 페이지의 하위 페이지를 <ul class="depth02">로 펼친다."""
    if not node.get("pages"):
        return ""
    return format_html('<ul class="depth02">{}</ul>', format_html_join(
        "", '<li{}><a href="{}"{}>{}</a></li>',
        ((mark_safe(' class="on"') if kid["on"] else "", kid["url"], mark_safe(' aria-current="page"') if kid["current"] else "", kid["title"])
         for kid in node["pages"]),
    ))


@register.simple_tag
def menu_list(nodes, pages=False):
    """테마 navigation.php의 hp_menu_list(): <li>…</li> 묶음(하위가 있으면 <ul>로 품는다).

    pages=True는 왼쪽 메뉴에서만 쓴다: 하위 메뉴가 없는 페이지 항목 아래에 하위 페이지를 펼친다(0.8.5).
    """
    return format_html_join(
        "",
        "<li{}>{}{}</li>",
        (
            (
                mark_safe(' class="on"') if node["current"] or node.get("current_parent") else "",
                menu_link(node, "", '<span aria-hidden="true">›</span>'),
                format_html("<ul>{}</ul>", menu_list(node["children"], pages)) if node["children"] else (_child_pages(node) if pages else ""),
            )
            for node in nodes
        ),
    )

