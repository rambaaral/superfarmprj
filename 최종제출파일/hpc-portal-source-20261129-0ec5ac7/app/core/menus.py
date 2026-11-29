"""메뉴. 원본은 data/menus.json. 테마 navigation.php의 규칙을 옮겼다.

- 회원 전용 항목(members_only: 사용 교육·사용 모의)도 누구에게나 그린다(2026-11-26 사이트 보완 7번). 볼 수 없는 사람이 누르면
  training.access가 로그인 화면(/my-page/?redirect_to=…, 이메일 확인 전이면 /join/)으로 보낸다. 본문·챗봇 근거는 그대로 막힌다.
  장별 하위 페이지는 그 페이지를 볼 때만 왼쪽 메뉴에 펼쳐지므로(_mark_page_context) 볼 수 없는 사람에게는 나오지 않는다.
- feature 표시가 있는 항목은 그 기능이 켜져 있을 때만 그린다.
  forum: 설정 HPC_FORUM_ENABLED(이용자 포럼, P019. 기본 꺼짐 — 운영은 켜져 있다).
"""
import json
from functools import lru_cache
from urllib.parse import unquote

from django.conf import settings

from . import pages
from .texts import DATA_DIR, text

LOCATIONS = ("primary", "footer_links")


@lru_cache(maxsize=None)
def _raw():
    return json.loads((DATA_DIR / "menus.json").read_text(encoding="utf-8"))


def enabled_features():
    features = set()
    if getattr(settings, "HPC_FORUM_ENABLED", False):
        features.add("forum")
    return features


def is_label(item):
    """주소가 「#」이거나 빈 항목은 링크가 아닌 글자(묶음 제목)다."""
    return item.get("url", "").strip() in ("", "#")


def _build(items, member, features, path):
    nodes = []
    for item in items:
        if item.get("feature") and item["feature"] not in features:
            continue
        node = {k: v for k, v in item.items() if k != "children"}
        node["is_label"] = is_label(item)
        # 지금 보는 페이지의 항목(hp_menu_current). 글 주소만 견준다(「#header」 같은 것은 제외).
        node["current"] = not node["is_label"] and item["url"].startswith("/") and unquote(item["url"]) == path
        # also(menus.json): 메뉴에 없는 화면(회원가입·비밀번호 찾기 등)은 이 항목을 지금 위치의 상위로 쓴다.
        node["current_parent"] = not node["current"] and any(path.startswith(p) for p in item.get("also", ()))
        node["pages"] = []
        node["children"] = _build(item.get("children", []), member, features, path)
        nodes.append(node)
    return nodes


def flat(nodes):
    items = []
    for node in nodes:
        items.append(node)
        items.extend(flat(node["children"]))
    return items


def menus_for(request):
    user = getattr(request, "user", None)
    member = pages.can_view_restricted(user)
    features = enabled_features()
    path = unquote(request.path)
    raw = _raw()
    menus = {name: _build(raw[name], member, features, path) for name in LOCATIONS}
    primary = menus["primary"]
    menus["search"] = [n for n in flat(primary) if not n["is_label"]]
    menus["footer_links"] = flat(menus["footer_links"])
    _mark_page_context(primary, path)
    # 왼쪽 메뉴(hp_menu_context): 지금 페이지(또는 메뉴에 있는 가장 가까운 상위 페이지)가 든 묶음, 없으면 사이트 이름 + 위 메뉴 전체.
    context = {"title": text("t26bd551efdba9b898efe"), "nodes": primary, "parent": None}
    for node in primary:
        hit = next((n for n in flat([node]) if n["current"] or n["current_parent"]), None)
        if hit:
            context = {"title": node["title"], "nodes": node["children"] or [node], "parent": hit if hit["current_parent"] else None}
            break
    menus["context"] = context
    return menus


def _mark_page_context(primary, path):
    """테마 0.8.4·0.8.5의 페이지 규칙을 위 메뉴 항목에 표시한다(왼쪽 메뉴와 경로가 쓴다).

    - 0.8.4(hp_menu_parent_id): 자기 메뉴 항목이 없는 페이지는 위 메뉴에 있는 가장 가까운 상위 페이지를 「지금 위치」로 쓴다.
    - 0.8.5(hp_menu_child_pages): 그 항목(지금 페이지이거나 그 상위)에 하위 메뉴가 없으면 그 페이지의 하위 페이지를 펼친다.
    - anchors(menus.json): 지금 페이지의 항목이면 그 본문 목차(#절 링크)를 하위 페이지 뒤에 펼친다.
    """
    page = pages.by_path(path)
    items = [n for n in flat(primary) if not n["is_label"]]
    if page and not any(n["current"] for n in items):
        by_url = {unquote(n["url"]): n for n in items}
        for ancestor in pages.ancestors(page):
            if ancestor["path"] in by_url:
                by_url[ancestor["path"]]["current_parent"] = True
                break
    above = {p["id"] for p in pages.ancestors(page)} if page else set()
    for node in items:
        if (node["current"] or node["current_parent"]) and not node["children"]:
            owner = pages.by_path(unquote(node["url"]))
            node["pages"] = [
                {"title": kid["title"], "url": kid["url"], "current": kid is page, "on": kid is page or kid["id"] in above}
                for kid in (pages.children(owner) if owner else [])
            ]
            if node["current"]:
                node["pages"] += [{"title": a["title"], "url": a["url"], "current": False, "on": False} for a in node.get("anchors", [])]
