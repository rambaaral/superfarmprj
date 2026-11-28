"""본문 HTML 다루기(M6).

- clean(): 저장할 때 거른다. 허용 목록에 있는 요소·속성만 남기고 스크립트·이벤트 속성·위험한 주소를 뺀다
  (지금 사이트의 wp_kses_post 자리). 모델의 save()가 부르므로 관리 화면·가상 자료 명령·자료 이전(M8)이 모두 지난다.
- autop(): 화면에 낼 때 빈 줄로 나뉜 글을 문단으로 싼다(wpautop의 줄인 판).
- strip_tags(): wp_strip_all_tags() — 태그와 스크립트·스타일 내용을 뺀 글자.
- excerpt_words(): wp_trim_words() — 공백으로 나눈 낱말 N개 + 「…」.
"""
import html as html_lib
import re

import lxml.html
from lxml import etree

ALLOWED = {
    "p", "br", "hr", "strong", "b", "em", "i", "u", "s", "del", "ins", "mark", "small", "sub", "sup", "span", "div", "a", "img",
    "ul", "ol", "li", "dl", "dt", "dd", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "code", "kbd", "abbr", "cite",
    "table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption", "colgroup", "col", "figure", "figcaption", "details", "summary",
}
# 내용까지 통째로 버리는 요소
DROP = {"script", "style", "iframe", "frame", "frameset", "object", "embed", "applet", "form", "input", "button", "textarea",
        "select", "option", "svg", "math", "noscript", "template", "link", "meta", "base", "head", "title", "audio", "video",
        "source", "track", "canvas", "dialog", "slot", "portal", "xml"}
# 내용이 없는 요소인데 파서가 뒤의 글을 그 안에 넣을 수 있는 것: 요소만 지우고 안에 들어간 글은 남긴다
VOID_DROP = {"embed", "input", "link", "meta", "base", "source", "track"}
GLOBAL_ATTRS = {"class", "id", "title", "lang", "dir", "style"}
TAG_ATTRS = {
    "a": {"href", "target", "rel"},
    "img": {"src", "alt", "width", "height", "loading", "decoding"},
    "td": {"colspan", "rowspan", "scope"}, "th": {"colspan", "rowspan", "scope"},
    "ol": {"start", "type", "reversed"}, "col": {"span"}, "colgroup": {"span"}, "details": {"open"},
}
URL_ATTRS = {"href", "src"}
LINK_SCHEMES = {"http", "https", "mailto", "tel"}
IMG_SCHEMES = {"http", "https"}
STYLE_PROPS = {
    "text-align", "vertical-align", "width", "height", "min-width", "max-width", "color", "background-color", "font-weight",
    "font-style", "font-size", "text-decoration", "line-height", "margin", "margin-top", "margin-right", "margin-bottom",
    "margin-left", "padding", "padding-top", "padding-right", "padding-bottom", "padding-left", "border", "border-top",
    "border-right", "border-bottom", "border-left", "border-collapse", "border-color", "border-style", "border-width", "white-space",
}
_STYLE_BAD = re.compile(r"url|expression|javascript|import|behavior|binding|[\\@<>&]", re.I)
_SCHEME = re.compile(r"^([a-z][a-z0-9+.\-]*):", re.I)
_SKIP_IN_URL = re.compile(r"[\x00-\x20\x7f-\x9f​-‏  ﻿]")


def safe_url(value, schemes):
    """주소가 허용된 종류면 다듬은 값을, 아니면 None. 주소 안의 공백·제어문자는 브라우저가 무시하므로 빼고 본다."""
    probe = _SKIP_IN_URL.sub("", value or "")
    if not probe:
        return None
    match = _SCHEME.match(probe)
    if match and match.group(1).lower() not in schemes:
        return None
    return probe if match else value.strip()  # 종류가 붙은 주소는 다듬은 값으로, 사이트 안 주소(/…, #…, ?…)는 그대로


def safe_style(value):
    kept = []
    for part in (value or "").split(";"):
        if ":" not in part:
            continue
        name, _, prop_value = part.partition(":")
        name, prop_value = name.strip().lower(), prop_value.strip()
        if name in STYLE_PROPS and prop_value and not _STYLE_BAD.search(prop_value):
            kept.append(f"{name}:{prop_value}")
    return ";".join(kept)


def _remove(node):
    """요소를 내용까지 지운다. 뒤에 붙은 글자(tail)는 남긴다."""
    parent = node.getparent()
    if node.tail:
        previous = node.getprevious()
        if previous is not None:
            previous.tail = (previous.tail or "") + node.tail
        else:
            parent.text = (parent.text or "") + node.tail
    parent.remove(node)


def _walk(node):
    for child in list(node):
        if not isinstance(child.tag, str):  # 주석, 처리 명령
            _remove(child)
            continue
        tag = child.tag.lower()
        if tag in VOID_DROP:
            _walk(child)
            child.drop_tag()
            continue
        if tag in DROP or ":" in tag:
            _remove(child)
            continue
        _walk(child)
        if tag not in ALLOWED:
            child.drop_tag()  # 요소만 벗기고 안의 글자·자식은 남긴다
            continue
        allowed = GLOBAL_ATTRS | TAG_ATTRS.get(tag, set())
        for name in list(child.attrib):
            lower = name.lower()
            value = child.attrib[name]
            if lower not in allowed or lower.startswith("on"):
                del child.attrib[name]
            elif lower in URL_ATTRS:
                cleaned = safe_url(value, IMG_SCHEMES if tag == "img" else LINK_SCHEMES)
                if cleaned is None:
                    del child.attrib[name]
                else:
                    child.attrib[name] = cleaned
            elif lower == "style":
                cleaned = safe_style(value)
                if cleaned:
                    child.attrib[name] = cleaned
                else:
                    del child.attrib[name]
        if tag == "a" and "target" in child.attrib:
            if child.get("target") == "_blank":
                child.set("rel", "noopener noreferrer")
            elif child.get("target") != "_self":
                del child.attrib["target"]


def clean(value):
    """허용 목록으로 거른 HTML. 태그·글자 참조가 없는 글자만 있는 글은 그대로 돌려준다(줄바꿈 글자도 그대로)."""
    value = (value or "").replace("\0", "")
    if "<" not in value and "&" not in value:
        return value
    try:
        root = lxml.html.fragment_fromstring(value, create_parent="div")
    except (etree.ParserError, ValueError):
        return html_lib.escape(value)
    _walk(root)
    out = html_lib.escape(root.text or "", quote=False)
    for child in root:
        out += lxml.html.tostring(child, encoding="unicode", method="html")
    return out


_BLOCK = re.compile(r"<(?:p|div|ul|ol|li|table|thead|tbody|tr|td|th|h[1-6]|blockquote|pre|figure|details|dl|hr)\b", re.I)


def autop(value):
    """빈 줄로 나뉜 글을 <p>로 싼다. 이미 문단·목록·표 같은 덩어리 요소가 있으면 그대로 둔다."""
    value = (value or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not value:
        return ""
    if _BLOCK.search(value):
        return value
    parts = [p.strip() for p in re.split(r"\n\s*\n", value) if p.strip()]
    return "\n".join("<p>" + p.replace("\n", "<br />\n") + "</p>" for p in parts)


_SCRIPT_STYLE = re.compile(r"<(script|style)[^>]*?>.*?</\1>", re.S | re.I)
_TAG = re.compile(r"<[^>]*>", re.S)


def strip_tags(value):
    value = value or ""
    if "<" not in value and "&" not in value:
        return value.strip()
    return html_lib.unescape(_TAG.sub("", _SCRIPT_STYLE.sub("", value))).strip()


def excerpt_words(text, count=40, more="…"):
    words = [w for w in re.split(r"[\n\r\t ]+", (text or "").strip()) if w != ""]
    return " ".join(words[:count]) + more if len(words) > count else " ".join(words)
