from django import template
from django.utils import timezone
from django.utils.html import format_html, format_html_join

from core import texts

from .. import access

register = template.Library()
T = texts.text
# 새로 쓴 문구(docs/m6/기록.md)
HEADING = "내가 쓴 Q&A 질문"
CAPTION = "내가 쓴 Q&A 질문 목록"
COL_DATE = "작성일"
WRITE = "문의 작성"  # 문구 자료의 t5471163fa6f01a0cd447과 같은 글자


@register.simple_tag(takes_context=True)
def my_questions(context):
    """마이페이지의 「내가 쓴 Q&A 질문」(새 기능, 기능 목록 Q4). 「나의 신청 내역」 표와 같은 부품(건수 줄 + .table-scroll 표)을 쓴다.

    숨기지 않은 자기 글만 나온다(공개·비밀 모두). 담당자가 숨긴 글은 글쓴이도 볼 수 없으므로 여기에도 없다.
    """
    rows = list(access.mine(context["request"].user).order_by("-pk")[:100])
    body = format_html_join("", '<tr><td class="title-cell"><a href="{}">{}</a></td><td>{}</td><td><span class="status-badge">{}</span></td><td>{}</td></tr>', (
        (q.url, q.title, T("te79eae03696aad798bb1") if q.secret else T("t9d1ba9f49a6e6992f15d"),
         T("t69b0fad0fe5bd72b257d") if q.answered else T("td953c55f09131cfe7c55"), timezone.localtime(q.created).strftime("%Y-%m-%d"))
        for q in rows))
    if not rows:
        body = format_html('<tr><td colspan="4" class="empty-state">{}</td></tr>', T("t3898da832b6d1a921791"))  # 등록된 문의가 없습니다.
    return format_html(
        '<h2>{}</h2><p class="list-count">{}<strong>{}</strong>{}</p><div class="table-scroll" role="region" aria-label="{}" tabindex="0">'
        '<table><caption class="screen-reader-text">{}</caption><thead><tr><th scope="col">{}</th><th scope="col">{}</th>'
        '<th scope="col">{}</th><th scope="col">{}</th></tr></thead><tbody>{}</tbody></table></div>'
        '<p><a class="button secondary" href="/qna/?mod=editor">{}</a></p>',
        HEADING, T("t90252b07abe2958686a5"), len(rows), T("tf5fd44f22ad30ad631dc"), CAPTION, CAPTION, T("t08b17e433630742bc700"),
        T("t50cee238f4b72d21cadd"), T("te10195a1239fb321327b"), COL_DATE, body, T("t5471163fa6f01a0cd447"))
