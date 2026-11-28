"""M7: 안내 페이지, 하위 페이지 틀(제목 줄·상위 페이지 경로·하위 페이지 펼침), 페이지 목록 자료, 옛 주소, 메뉴 연결, 포럼, 검색의 페이지 본문."""
from core.testsupport import modern_markup
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import unquote

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from accounts import keys

from . import menus, pages
from .plaintext import plain

ROOT = Path(__file__).resolve().parent
FRAMES = json.loads(modern_markup((ROOT / "testdata" / "m7-live-frames.json").read_text(encoding="utf-8")))  # 운영 비로그인 화면(2026-11-24)의 틀


def _support_order(lnb):
    """「이용자 지원」 왼쪽 메뉴 순서는 2026-11-26 UI 다듬기 3번(P026)에서 바꿨다: 마이페이지 → FAQ → Q&A → 포럼 → 이용 수칙.
    운영 사본의 항목(글자·모양)은 그대로 두고 순서만 새 순서로 맞춘다."""
    items = re.findall(r'<li(?: class="[^"]*")?><a href="(/[^"]*)"[^>]*>.*?</li>', lnb)
    blocks = re.findall(r'<li(?: class="[^"]*")?><a href="/[^"]*"[^>]*>.*?</li>', lnb)
    order = ["/my-page/", "/faq/", "/qna/", "/forum/", "/usage-rules/"]
    if sorted(items) != sorted(order):
        return lnb
    joined = "".join(blocks)
    return lnb.replace(joined, "".join(b for u in order for b, i in zip(blocks, items) if i == u))


for _frame in FRAMES.values():
    _frame["lnb"] = _support_order(_frame["lnb"])
INFO = {"center": "center", "application-training": "application-training", "usage-rules": "usage-rules",
        "use": "research-use", "guide": "guide"}  # 받은 화면 이름 → 페이지 이름
FORBIDDEN = re.compile("moba" + "xterm|mo" + "batek|Mo" + "ba", re.I)


def user(email, verified=True, **flags):
    account = get_user_model().objects.create_user(username=email.split("@")[0], email=email, password="x", **flags)
    if verified:  # 이메일 확인을 마친 회원(P011: 사용 교육·사용 모의는 이들만 본다)
        account.verified_email_key = keys.email_key(email)
        account.save()
    return account


@override_settings(HPC_FORUM_ENABLED=True)  # 운영과 같은 조건(포럼 메뉴가 있다)
class InfoPageTests(TestCase):
    def test_frame_matches_live(self):
        """왼쪽 메뉴·경로·제목 줄·탭 제목·설명·body 클래스가 운영 화면과 글자까지 같다."""
        for live_name, name in INFO.items():
            frame, page = dict(FRAMES[live_name]), pages.by_name(name)
            # 운영 사본(2026-11-23)의 한글 주소 두 개는 2026-11-28에 영어 주소로 통일했다. 그 밖의 글자는 사본 그대로 견준다
            for key in ("lnb", "path", "heading"):
                frame[key] = (frame[key].replace("/%ec%9d%b4%ec%9a%a9-%ec%95%88%eb%82%b4/", "/guide/")
                              .replace("/%ec%97%b0%ea%b5%ac%c2%b7%ed%99%9c%ec%9a%a9-%ec%95%88%eb%82%b4/", "/research-use/"))
            with self.subTest(page=name):
                response = self.client.get(page["url"])
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                self.assertEqual(re.search(r'<aside id="lnb".*?</aside>', html, re.S).group(0), frame["lnb"])
                self.assertEqual(re.search(r'<div class="pageInfo">.*?</div>', html, re.S).group(0), frame["path"])
                self.assertEqual(re.search(r'<div class="page-heading">.*?</div>', html, re.S).group(0), frame["heading"])
                self.assertIn(f"<title>{frame['title']}</title>", html)
                self.assertIn('<meta name="description" content="%s">' % frame["description"].replace("&", "&amp;"), html)
                self.assertIn(f'<body class="{frame["body_class"]}"', html)
                moved = {"/이용-안내/": "/guide/", "/연구·활용-안내/": "/research-use/"}   # 2026-11-28 영어 주소로 통일
                self.assertEqual(unquote(page["url"]), moved.get(frame["url"], frame["url"]))

    def test_body_is_file_verbatim(self):
        """본문은 저장소 파일의 글자 그대로 들어간다(템플릿으로 풀리지 않는다)."""
        for name in INFO.values():
            page = pages.by_name(name)
            html = self.client.get(page["url"]).content.decode()
            body = re.search(r'<div class="conBody page-body">(.*)</div></div></main>', html, re.S).group(1)
            self.assertEqual(hashlib.sha256(body.encode()).hexdigest(), hashlib.sha256(pages.body(page).encode()).hexdigest(), name)
            self.assertNotIn("su-pa-fa-mu.com", body.replace("superfarm@su-pa-fa-mu.com", ""), name)

    def test_page_styles(self):
        html = self.client.get("/center/").content.decode()
        for needed in ("portal/block-details-inline.css", "portal/block-paragraph-inline.css", "theme/page-blocks.css"):
            self.assertIn(needed, html)
        self.assertNotIn("block-list-inline.css", html)
        self.assertIn("portal/block-list-inline.css", self.client.get("/application-training/").content.decode())
        self.assertIn("content/faq-page-inline.css", self.client.get("/usage-rules/").content.decode())

    def test_korean_address_both_spellings(self):
        # 2026-11-28 페이지 주소를 영어로 통일했다. 옛 한글 주소는 두 가지 표기 모두 새 주소로 301
        self.assertEqual((self.client.get("/guide/").status_code, self.client.get("/research-use/").status_code), (200, 200))
        for old, new in (("/이용-안내/", "/guide/"), ("/%EC%9D%B4%EC%9A%A9-%EC%95%88%EB%82%B4/", "/guide/"), ("/%ec%9d%b4%ec%9a%a9-%ec%95%88%eb%82%b4/", "/guide/"),
                         ("/이용-안내", "/guide/"), ("/연구·활용-안내/", "/research-use/"),
                         ("/%ec%97%b0%ea%b5%ac%c2%b7%ed%99%9c%ec%9a%a9-%ec%95%88%eb%82%b4/", "/research-use/")):
            response = self.client.get(old)
            self.assertEqual((response.status_code, response["Location"]), (301, new), old)
        self.assertEqual([p["url"] for p in pages.all_pages() if not p["url"].isascii() or "%" in p["url"]], [])   # 한글 주소는 남지 않았다
        # 글 내용 점검 5·6번에서 지운 페이지는 내용이 옮겨 간 페이지로 보낸다(QA 2026-11-26). 옛 첨부 주소는 새 경로로
        for old, new in (("/주요-장비/", "/center/"), ("/주요-장비", "/center/"), ("/주요-연구-성과/", pages.by_name("research-use")["url"]),
                         ("/wp-content/uploads/2026/10/가상-신청서.pdf", "/media/uploads/2026/10/%EA%B0%80%EC%83%81-%EC%8B%A0%EC%B2%AD%EC%84%9C.pdf")):
            response = self.client.get(old)
            self.assertEqual((response.status_code, response["Location"]), (301, new), old)
        self.assertEqual(self.client.get("/wp-content/uploads/").status_code, 404)
        self.assertEqual(self.client.get("/wp-content/themes/x/style.css").status_code, 404)

    def test_www_goes_to_the_bare_host(self):
        with self.settings(ALLOWED_HOSTS=["testserver", "www.testserver"]):
            response = self.client.get("/center/?a=1", HTTP_HOST="www.testserver")
            self.assertEqual((response.status_code, response["Location"]), (301, "http://testserver/center/?a=1"))
            self.assertEqual(self.client.post("/center/", HTTP_HOST="www.testserver").status_code, 405)   # 쓰기 요청은 옮기지 않는다
        self.assertEqual(self.client.get("/center/").status_code, 200)

    def test_blank_choice_label_is_korean(self):
        """Django의 한국어 번역에 없는 「- Select an option -」를 app/locale 로 채운다(관리 화면 목록의 「액션」 첫 줄)."""
        from django.db.models.fields import BLANK_CHOICE_LABEL

        self.assertEqual(str(BLANK_CHOICE_LABEL), "선택하세요")

    def test_robots_txt(self):
        response = self.client.get("/robots.txt")
        self.assertEqual((response.status_code, response["Content-Type"]), (200, "text/plain; charset=utf-8"))
        text = response.content.decode()
        self.assertIn("User-agent: *", text)
        for path in ("/manage/", "/my-page/", "/application-status/", "/forum/", "/usage-training/"):
            self.assertIn(f"Disallow: {path}", text)
        self.assertNotIn("Disallow: /", text.splitlines())   # 공개 화면은 열어 둔다(noindex를 읽을 수 있게)
        self.assertEqual(self.client.post("/robots.txt").status_code, 405)

    def test_trial_notice_is_a_named_landmark_and_step_titles_are_h2(self):
        html = self.client.get("/application-training/").content.decode()
        self.assertIn('<div class="gov_top" role="region" aria-label="사이트 안내">', html)
        self.assertEqual(html.count('<h2 class="hpc-block-heading hpc-step-title">'), 5)   # h1 다음이 h3이던 것(제목 단계)
        self.assertNotIn('<h3 class="hpc-block-heading">', html)

    def test_post_is_rejected(self):
        self.assertEqual(self.client.post("/center/").status_code, 405)


class PageDataTests(TestCase):
    def test_text_matches_body_files(self):
        """pages.json의 본문 글자가 본문 파일에서 뽑은 것과 같다(파일을 고치면 docs/m7/tools/build_pages.py를 다시 돌린다)."""
        for page in pages.all_pages():
            if page.get("body"):
                self.assertEqual(page["text"], plain(pages.body(page)), page["name"])
        training = ROOT.parent / "training" / "pages"
        for name, file in (("usage-training", "home"), ("edu-ch1", "ch1"), ("edu-ch2", "ch2"), ("edu-ch3", "ch3"), ("edu-ch4", "ch4"), ("usage-simulation", "sim")):
            self.assertEqual(pages.by_name(name)["text"], plain((training / f"{file}.html").read_text(encoding="utf-8")), name)

    def test_all_live_pages_listed(self):
        """운영의 공개 페이지와 회원 전용 6개(운영 조회 2026-11-23 + 4장 글 384, 2026-11-24). 원격 접속 모의 확인용 글(370)과 임시글은 없다."""
        ids = sorted(p["id"] for p in pages.all_pages())
        self.assertEqual(ids, [7, 8, 9, 11, 12, 13, 14, 15, 16, 50, 55, 56, 57, 64, 167, 170, 372, 373, 374, 384])
        self.assertEqual(sorted(p["id"] for p in pages.all_pages() if pages.restricted(p)), [11, 12, 372, 373, 374, 384])
        self.assertEqual([p["id"] for p in pages.children(pages.by_id(11))], [372, 373, 374, 384])

    def test_no_forbidden_names(self):
        for page in pages.all_pages():
            self.assertIsNone(FORBIDDEN.search(page["text"] + page["title"] + page["excerpt"]), page["name"])
        for file in (ROOT / "templates" / "pages").glob("*.html"):
            self.assertIsNone(FORBIDDEN.search(file.read_text(encoding="utf-8")), file.name)


class LegacyUrlTests(TestCase):
    def test_public_page_ids_redirect(self):
        for query, target in (("page_id=8", "/center/"), ("p=8", "/center/"), ("page_id=64", "/notices/"), ("page_id=55", "/ai-chatbot/"),
                              ("page_id=170", pages.by_id(170)["url"])):
            response = self.client.get("/?" + query)
            self.assertEqual((response.status_code, response["Location"]), (301, target), query)

    def test_unknown_ids_are_404(self):
        for query in ("page_id=370", "p=370", "page_id=3", "page_id=999999", "p=abc", "page_id=", "page_id=50"):  # 50 = 포럼(꺼짐)
            self.assertEqual(self.client.get("/?" + query).status_code, 404, query)

    def test_members_only_ids_follow_page_access(self):
        response = self.client.get("/?page_id=11")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/my-page/?redirect_to=http%3A%2F%2Ftestserver%2Fusage-training%2F")
        self.assertEqual(self.client.get("/?p=384").status_code, 302)
        self.client.force_login(user("u@example.org", verified=False))  # 이메일 확인 전: 가입(확인) 화면으로
        response = self.client.get("/?page_id=372")
        self.assertEqual((response.status_code, response["Location"]), (302, "/join/"))
        for account in (user("m@example.org"), user("s@example.org", verified=False, is_staff=True)):  # 이메일 확인 회원과 담당자
            self.client.force_login(account)
            response = self.client.get("/?page_id=372")
            self.assertEqual((response.status_code, response["Location"]), (301, "/usage-training/supercomputer/"))
            response = self.client.get("/?page_id=384")
            self.assertEqual((response.status_code, response["Location"]), (301, "/usage-training/python-r/"))

    def test_search_argument_is_ignored(self):
        """사이트 검색을 지운 뒤(글 내용 점검 23번) 검색어 인자는 무시하고 옛 주소 이동을 한다."""
        response = self.client.get("/?s=VPN&page_id=8")
        self.assertEqual((response.status_code, response["Location"]), (301, "/center/"))


class ForumTests(TestCase):
    def test_off_is_404(self):
        self.assertEqual(self.client.get("/forum/").status_code, 404)

    @override_settings(HPC_FORUM_ENABLED=True)
    def test_on_is_members_only(self):
        """켜면 forum 앱이 받는다(P019): 비로그인은 로그인 화면으로 간다. 화면과 자격 시험은 forum/tests에 있다."""
        response = self.client.get("/forum/")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/my-page/?redirect_to="))


class MenuLinkTests(TestCase):
    """메뉴의 모든 링크가 실제 화면으로 간다."""

    @override_settings(HPC_FORUM_ENABLED=True)
    def test_every_menu_link_resolves_for_staff(self):
        self.client.force_login(user("s@example.org", is_staff=True))
        raw = menus._raw()
        seen = set()
        for location in menus.LOCATIONS:
            for item in menus.flat([{**i, "children": [{**c, "children": []} for c in i.get("children", [])]} for i in raw[location]]):
                url = item["url"]
                if not url.startswith("/") or url in seen:
                    continue
                seen.add(url)
                # 포럼은 선정 회원과 역할이 있는 담당자만 쓴다(P019). 역할 그룹이 없는 담당자 계정에는 403 안내가 나온다.
                self.assertIn(self.client.get(url).status_code, (403,) if url == "/forum/" else (200, 302), url)
        self.assertIn("/usage-training/", seen)
        self.assertIn("/forum/", seen)

    def test_members_only_links_for_visitor_go_to_login(self):
        for url in ("/usage-training/", "/usage-simulation/"):
            self.assertEqual(self.client.get(url).status_code, 302)


class BodyLinkTests(TestCase):
    """본문 파일(안내 7개, 사용 교육 5개, 사용 모의 앞뒤 글) 안의 링크가 새 사이트의 실제 화면으로 간다."""

    def test_links_inside_bodies(self):
        files = [ROOT / "templates" / "pages" / p["body"] for p in pages.all_pages() if p.get("body")]
        files += sorted((ROOT.parent / "training" / "pages").glob("*.html"))
        relative, outside = set(), set()
        for file in files:
            for url in re.findall(r'(?:href|src)="([^"]+)"', file.read_text(encoding="utf-8")):
                if url.startswith("#"):
                    continue
                (outside if re.match(r"[a-z]+:", url) else relative).add(url)
        self.assertEqual(relative, {"/usage-rules/", "/guide/",  # 이용 안내 ↔ 이용 수칙(2026-11-25 리뉴얼)
                                    "/notices/", "/faq/", "/qna/", "/usage-training/", "/usage-training/supercomputer/",
                                    "/usage-training/linux-cli/", "/usage-training/pbs-alps/", "/usage-training/python-r/"})
        # 신청 안내의 「이용신청으로 이동 →」 단추(/application/)는 글 내용 점검 8번(2026-11-26)에서 지웠다.
        # 바깥 링크는 운영 본문에 있던 공개 자료 출처 셋 안에서만(운영 사이트 주소·워드프레스 주소 없음).
        # 글 내용 점검 3·4·7번에서 「출처 및 자료 기준」 칸을 지워 지금은 이용 수칙에만 남을 수 있다.
        self.assertLessEqual({re.match(r"https://([^/]+)/", url).group(1) for url in outside}, {"www.korea.kr", "www.rda.go.kr", "www.naas.go.kr"})
        self.client.force_login(user("s@example.org", is_staff=True))
        for url in sorted(relative):
            response = self.client.get(url)
            self.assertIn(response.status_code, (200, 302), url)  # 302 = 이용신청(이메일 확인 전 계정은 안내 화면으로)
            self.assertNotIn("error404", response.content.decode(), url)
