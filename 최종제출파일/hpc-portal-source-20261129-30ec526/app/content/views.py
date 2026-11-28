"""방문자 화면(M6): 공지 목록·상세, FAQ, 홈의 공지·알림판·일정 자료. 사이트 검색은 글 내용 점검 23번(2026-11-25)에서 지웠다.

테마 center-content.php([hpc_notices]·[hpc_home_updates]·[hpc_calendar]), 플러그인 hpc-faq-browser.php를 옮겼다(테마 search.php에서 옮긴 사이트 검색은 지웠다).
"""
import re
from urllib.parse import quote

from django.conf import settings
from django.http import HttpResponsePermanentRedirect
from django.shortcuts import render
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_safe

from accounts import roles
from core import texts

from . import html, paging
from .models import PUBLISH, Banner, Event, Faq, FaqCategory, Notice

NOTICES_PER_PAGE = 10
SIZES_LARGE = "auto, (max-width: 1024px) 100vw, 1024px"
# 운영 페이지 설정값(SEO 설명). 페이지 본문을 옮기는 M7에서 페이지 자료로 간다.
DESCRIPTIONS = {
    "notices": "슈퍼컴퓨팅센터의 공지사항입니다. 초고성능컴퓨터 활용 수요조사와 교육 과정 안내 등 센터 소식을 확인할 수 있습니다.",
    "faq": "슈퍼컴퓨터 이용신청과 이용 방법에 관해 자주 묻는 질문과 답변을 모았습니다. 검색으로 찾아보고, 찾는 답이 없으면 Q&A 게시판으로 문의해 주세요.",
}


def _int(value):
    value = value if isinstance(value, str) else ""
    digits = ""
    for char in value.strip():
        if not (char.isascii() and char.isdigit()):
            break
        digits += char
    return int(digits[:9]) if digits else 0


BLOCK_END = re.compile(r"</(?:p|li|div|h[1-6]|td|th|tr|dt|dd|blockquote)>|<br\s*/?>", re.I)


def description_from(body):
    """상세 화면의 설명 메타: 본문 글자 앞 150자(넘으면 …)."""
    # 문단·줄·칸이 끝나는 자리에 빈칸을 넣고 뗀다 — 그냥 떼면 「…합니다.</p><p>다음…」의 글자가 붙는다(QA 2026-11-26).
    # 글자 속 요소(<a>·<strong>)는 건드리지 않는다(「신청서</a>를」이 「신청서 를」이 되지 않게).
    text = " ".join(html.strip_tags(BLOCK_END.sub(r" \g<0>", str(body))).split())
    return text[:150] + "…" if len(text) > 150 else text


# ── 홈 ──────────────────────────────────────────────────────────────────

def _media(path):
    return settings.MEDIA_URL + quote(path)


def banner_slides():
    """홈 알림판의 그림들. 순서 값 오름차순 → 만든 때 최신순. 연결 공지가 공개가 아니거나 그림이 없으면 건너뛴다."""
    slides = []
    for banner in Banner.objects.filter(status=PUBLISH).select_related("notice"):
        notice = banner.notice
        if not banner.image or notice is None or notice.status != PUBLISH:
            continue
        variants = [v for v in banner.variants or [] if v.get("file") and v.get("w")]
        large = next((v for v in variants if v["w"] == 1024), None)
        slide = {"url": notice.url, "alt": banner.title or notice.title, "srcset": "", "sizes": ""}
        if large:  # 워드프레스의 「large」 크기와 srcset
            slide.update(src=_media(large["file"]), width=large["w"], height=large.get("h", 0), sizes=SIZES_LARGE,
                         srcset=", ".join(f'{_media(v["file"])} {v["w"]}w' for v in variants))
        else:
            slide.update(src=_media(banner.image.name), width=banner.width, height=banner.height)
        slides.append(slide)
    return slides


def calendar_events():
    """홈 달력의 일정: 공개이고 날짜가 맞는 것 전부, 제목순. 설명은 태그를 뺀 글자."""
    return [{"title": e.title, "start": e.start.isoformat(), "end": e.end.isoformat(), "description": html.strip_tags(e.body)}
            for e in Event.objects.filter(status=PUBLISH) if e.end >= e.start]


def home_context(request):
    banners = banner_slides()
    selected = ""
    event_id = _int(request.GET.get("center_event"))
    if event_id:
        event = Event.objects.filter(pk=event_id, status=PUBLISH).first()
        if event and event.end >= event.start:
            selected = event.start.isoformat()
    return {
        "notices": list(Notice.objects.filter(status=PUBLISH)[:5]),
        "banners": banners,
        "slide_count": len(banners) + 1,  # 맨 앞 센터 소개 슬라이드 포함
        "calendar": {"today": timezone.localdate().isoformat(), "events": calendar_events(), "selected": selected},
        "content_editor": roles.is_content_editor(request.user),
    }


# ── 공지 ────────────────────────────────────────────────────────────────

@require_safe
def notices(request):
    site = texts.text("t26bd551efdba9b898efe")
    heading = "공지사항"
    context = {"heading": heading, "title": f"{heading} - {site}", "description": DESCRIPTIONS["notices"],
               "content_editor": roles.is_content_editor(request.user)}
    notice_id = _int(request.GET.get("notice_id"))
    if notice_id:
        notice = Notice.objects.filter(pk=notice_id, status=PUBLISH).first()
        context["mode"] = "detail"
        context["notice"] = notice
        if notice:
            context.update(title=f"{notice.title} - {site}", description=description_from(notice.body),
                           body=mark_safe(html.autop(notice.body)))
        return render(request, "content/notices.html", context)
    rows = Notice.objects.filter(status=PUBLISH)
    total = rows.count()
    pages = max(1, -(-total // NOTICES_PER_PAGE))
    page = max(1, _int(request.GET.get("notice_page")) or 1)
    context.update(mode="list", notices=list(rows[(page - 1) * NOTICES_PER_PAGE:page * NOTICES_PER_PAGE]),
                   pagination=paging.links(page, pages, lambda n: f"/notices/?notice_page={n}"))
    return render(request, "content/notices.html", context)


# ── FAQ ─────────────────────────────────────────────────────────────────

def _faq_note(faq):
    """배지 글자: 앞의 「FAQ n · 」는 지운다."""
    import re

    return re.sub(r"^FAQ\s*\d+\s*·\s*", "", faq.note or "")


@require_safe
def faq(request):
    rows = list(Faq.objects.filter(status=PUBLISH))
    groups = []
    for category in FaqCategory.objects.all():  # 분류 표의 순서대로(관리 화면에서 정한다). 글이 없는 분류는 화면이 숨긴다.
        items = [{"id": f.pk, "title": f.title, "note": _faq_note(f), "body": mark_safe(html.autop(f.body)),
                  "ask": "확인 필요" in _faq_note(f)} for f in rows if f.category_id == category.pk]
        groups.append({"key": f"c{category.pk}", "label": category.name, "intro": category.intro, "link_url": category.link_url,
                       "link_label": category.link_label, "count": len(items), "items": items})
    site = texts.text("t26bd551efdba9b898efe")
    context = {"heading": "자주 묻는 질문", "title": f"자주 묻는 질문 - {site}", "description": DESCRIPTIONS["faq"],
               "groups": groups, "total": len(rows)}
    return render(request, "content/faq.html", context)


def faq_single(request):
    """옛 FAQ 단일 글 주소(/?hkc_faq=<주소 이름>, /?post_type=hkc_faq&p=<번호>)는 FAQ 화면의 그 질문(/faq/#faq-N)으로 301 이동한다
    (2026-11-26 사이트 보완 6번 — 사이트 안에서는 이 주소로 가는 링크가 없고, 질문 하나만 따로 그리던 화면은 지웠다). 없는 글·초안은 404."""
    from core.views import not_found

    rows = Faq.objects.filter(status=PUBLISH)
    if "hkc_faq" in request.GET:
        slug = request.GET.get("hkc_faq", "").strip().lower()
        item = next((f for f in rows if slug and f.single_slug == slug), None)
    else:
        item = rows.filter(pk=_int(request.GET.get("p"))).first()
    if item is None:
        return not_found(request)
    return HttpResponsePermanentRedirect(f"/faq/#faq-{item.pk}")

