"""페이지 목록(운영 워드프레스의 「페이지」 글에 해당). 원본은 data/pages.json(docs/m7/tools/build_pages.py가 만든다).

왼쪽 메뉴의 상위·하위 페이지 규칙(테마 0.8.4·0.8.5), 옛 주소(?page_id=N·?p=N) 이동, 챗봇 근거가 이 목록을 쓴다.
- members_only: 이메일 확인을 마친 회원에게만 보이고 찾아진다(교육 플러그인 access.php의 공개 범위 members — 운영 2026-11-24 D044 — 를
  새 사이트에서는 이메일 확인 회원으로 좁혔다. 결정 P010·P011. 담당자는 확인한 것으로 본다 — accounts.User.is_email_verified).
  「막힌 페이지인가」는 restricted(), 「누가 보는가」는 can_view_restricted() 한 곳에서 판정한다. 챗봇 근거에서는 보는 사람과 무관하게 뺀다(chat/search.py).
- feature: 그 기능이 켜졌을 때만 있는 페이지(forum = 설정 HPC_FORUM_ENABLED).
"""
import json
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

from django.conf import settings

from .texts import DATA_DIR

BODY_DIR = Path(__file__).resolve().parent / "templates" / "pages"


@lru_cache(maxsize=None)
def _all():
    pages = json.loads((DATA_DIR / "pages.json").read_text(encoding="utf-8"))["pages"]
    for page in pages:
        page["path"] = unquote(page["url"])
    return pages


def all_pages():
    return _all()


@lru_cache(maxsize=None)
def _index(key):
    return {page[key]: page for page in _all()}


def by_path(path):
    """주소(풀어 쓴 한글 주소)로 찾는다. 없으면 None."""
    return _index("path").get(path)


def by_id(number):
    return _index("id").get(number)


def by_name(name):
    return _index("name")[name]


def ancestors(page):
    """가까운 상위부터."""
    found = []
    while page and page.get("parent"):
        page = by_id(page["parent"])
        if page:
            found.append(page)
    return found


def children(page):
    """하위 페이지(순서 값 → 제목순). 테마 hp_menu_child_pages의 get_pages와 같은 순서."""
    kids = [p for p in _all() if p.get("parent") == page["id"]]
    return sorted(kids, key=lambda p: (p.get("menu_order", 0), p["title"]))


def can_view_restricted(user):
    """막힌 페이지(사용 교육·사용 모의)를 보는 사람: 이메일 확인을 마친 회원(P011. 역할과 무관, 담당자는 확인한 것으로 본다. 닫힌·탈퇴 계정 제외)."""
    return bool(user and user.is_authenticated and user.is_active and getattr(user, "is_email_verified", False))


def enabled(page):
    """기능 표시가 있는 페이지는 그 기능이 켜졌을 때만 있다."""
    return page.get("feature") != "forum" or bool(getattr(settings, "HPC_FORUM_ENABLED", False))


def restricted(page):
    """막힌 페이지인가(회원 전용). 상위 페이지가 막혀 있으면 하위도 막힌다(access.php: 하위 페이지 전부)."""
    return bool(page.get("members_only") or any(p.get("members_only") for p in ancestors(page)))


def visible_to(page, user):
    return enabled(page) and (not restricted(page) or can_view_restricted(user))


def body(page):
    """본문 HTML 파일을 글자 그대로 읽는다(템플릿으로 풀지 않는다)."""
    return (BODY_DIR / page["body"]).read_text(encoding="utf-8")
