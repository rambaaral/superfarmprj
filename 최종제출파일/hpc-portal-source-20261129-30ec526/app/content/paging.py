"""쪽 번호 링크. 워드프레스 paginate_links()가 내던 모양(공지 목록, 검색 결과)."""
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe


def links(current, total, href, *, mid_size=2, end_size=1, prev_text="« 이전", next_text="다음 »"):
    """<a class="page-numbers">… 묶음(줄바꿈으로 이은 것). href(n) → n쪽 주소."""
    if total < 2:
        return ""
    parts = []
    if current > 1:
        parts.append(format_html('<a class="prev page-numbers" href="{}">{}</a>', href(current - 1), prev_text))
    dots = False
    for n in range(1, total + 1):
        if n == current:
            parts.append(format_html('<span aria-current="page" class="page-numbers current">{}</span>', n))
            dots = True
        elif n <= end_size or (current - mid_size <= n <= current + mid_size) or n > total - end_size:
            parts.append(format_html('<a class="page-numbers" href="{}">{}</a>', href(n), n))
            dots = True
        elif dots:
            parts.append(mark_safe('<span class="page-numbers dots">…</span>'))
            dots = False
    if current < total:
        parts.append(format_html('<a class="next page-numbers" href="{}">{}</a>', href(current + 1), next_text))
    return format_html_join("\n", "{}", ((p,) for p in parts))
