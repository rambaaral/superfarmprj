from core.testsupport import modern_markup
import json
import re
from pathlib import Path

from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.template import Context, Template
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from . import texts
from .middleware import PERMISSIONS_POLICY, SecurityHeadersMiddleware

TESTDATA = Path(__file__).resolve().parent / "testdata"
LIVE_HOME = TESTDATA / "live-home-20261123.html"  # 운영 홈(비로그인, 2026-11-23) 사본
LIVE_COPY = TESTDATA / "live-hpct-copy-20261123.json"  # 그 화면의 window.hpctCopy

MEMBERS_ONLY = ("/usage-training/", "/usage-simulation/")  # 본문은 이메일 확인을 마친 회원에게만(운영 D044, P010·P011). 메뉴 링크는 누구에게나(사이트 보완 7번)


class SeededTestCase(TestCase):
    """홈의 공지·알림판·일정은 글 모델에서 온다(M6). M1의 고정 자료와 같은 내용의 가상 자료를 넣고 시험한다.

    그림 파일은 시험용 임시 미디어 폴더로 복사한다.
    """

    @classmethod
    def setUpClass(cls):
        import shutil
        import tempfile

        cls._media = tempfile.mkdtemp(prefix="hpc-test-media-")
        cls._media_override = override_settings(MEDIA_ROOT=cls._media)
        cls._media_override.enable()
        cls.addClassCleanup(shutil.rmtree, cls._media, True)
        cls.addClassCleanup(cls._media_override.disable)
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        from content import seed

        seed.run()


class HealthTests(TestCase):
    def test_healthz_reports_ok(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})


class TextTests(SimpleTestCase):
    def render(self, source):
        return Template("{% load portal %}" + source).render(Context())

    def test_known_key(self):
        self.assertEqual(texts.text("t26bd551efdba9b898efe"), "슈퍼컴퓨팅센터")
        self.assertEqual(self.render('{% t "site_brand_en" %}'), "SUPERCOMPUTING CENTER")

    def test_missing_key_is_empty(self):
        self.assertEqual(texts.text("없는키"), "")
        self.assertEqual(self.render('[{% t "t0000000000000000000x" %}]'), "[]")

    def test_spaces_are_kept(self):
        # 「☰ 메뉴」의 앞 공백처럼 앞뒤 공백도 문구의 일부다.
        self.assertEqual(self.render('<b>{% t "t22b9aee7bc5ce4f35ff0" %}</b>'), "<b> 메뉴</b>")

    def test_text_is_escaped(self):
        self.assertEqual(self.render('{% t "td43f0e91c65e26ebb432" %}'), "Q&amp;A 문의 작성")

    def test_count(self):
        self.assertEqual(len(texts._texts()), 719)

    def test_js_copy_matches_live(self):
        live = json.loads(LIVE_COPY.read_text(encoding="utf-8"))
        self.assertEqual(len(live), 45)
        self.assertEqual(texts.js_copy(), live)
        self.assertEqual(list(texts.js_copy()), list(live))  # 순서도 같다

    def test_js_script_is_safe_and_parses(self):
        html = self.render("{% hpct_copy_script %}")
        body = re.search(r"window\.hpctCopy=(\{.*?\});window\.hpctText=", html, re.S).group(1)
        self.assertEqual(json.loads(body), texts.js_copy())
        for char in "<>&'":
            self.assertNotIn(char, body)
        self.assertIn("window.hpctEscape=function(v)", html)

    def test_no_forbidden_names(self):
        blob = json.dumps(texts._texts(), ensure_ascii=False).lower()
        for word in ("mobaxterm", "moba", "mobatek"):
            self.assertNotIn(word, blob)


class HomeTests(SeededTestCase):
    def test_home_ok(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "pages/home.html")
        html = response.content.decode()
        self.assertIn('<meta name="robots" content="noindex, follow">', html)
        self.assertIn("<title>슈퍼컴퓨팅센터 | 시험 운영</title>", html)
        self.assertIn('<body class="home page-template-default page page-id-7 hpc-portal">', html)
        self.assertIn('<h1 class="hpc-block-heading v_txt">연구의 가능성을 넓히는,<br>함께 시작하는 <strong>슈퍼컴퓨팅센터</strong></h1>', html)
        self.assertIn("portal/custom-home.css", html)
        self.assertNotIn("portal/custom-subpage.css", html)
        self.assertNotIn("su-pa-fa-mu.com/wp-", html)

    def test_logged_out_account_menu(self):
        html = self.client.get("/").content.decode()
        self.assertIn(
            '<ul id="topMenu"><li><a href="/my-page/">마이페이지</a></li>'
            '<li><a href="/my-page/?redirect_to=http%3A%2F%2Ftestserver%2Fmy-page%2F">로그인</a></li>'
            '<li><a href="/join/">회원가입</a></li></ul>',
            html,
        )

    def test_logged_in_account_menu(self):
        user = get_user_model().objects.create_user("member", password="x")
        self.client.force_login(user)
        html = self.client.get("/").content.decode()
        # 로그아웃 링크에는 세션에 묶인 확인값이 붙는다(M2).
        token = self.client.session["hpc_logout_token"]
        logout = f'<li><a href="/logout/?token={token}">로그아웃</a></li></ul>'
        self.assertIn('<ul id="topMenu"><li><a href="/my-page/">마이페이지</a></li>' + logout, html)
        user.is_staff = True
        user.save()
        html = self.client.get("/").content.decode()
        self.assertIn('<li><a href="/manage/">관리자</a></li>' + logout, html)

    def test_calendar_data(self):
        html = self.client.get("/").content.decode()
        data = json.loads(re.search(r'<script type="application/json" class="hpcc-events">(.*?)</script>', html, re.S).group(1))
        self.assertRegex(data["today"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(len(data["events"]), 3)
        self.assertEqual(data["selected"], "")
        self.assertIn('<span class="hpcc-slide-count" data-slide-count aria-label="전체 3개 중 1번째 이미지">1/3</span>', html)

    @override_settings(HPC_FORUM_ENABLED=True)
    def test_body_matches_live_markup(self):
        """포럼을 켠 비로그인 홈의 <body> 뼈대(요소·id·class·글자)가 운영 사본과 같다.
        위 메뉴·메뉴 검색·바닥은 글 내용 점검 1번(2026-11-25)에서 바꿨으므로 빼고 견준다(MenuTests가 본다). 운영 사본의 「자주찾는 메뉴」(sec1)는 2번에서 뺐다."""
        from lxml import html as lxml_html

        def skeleton(source):
            body = lxml_html.fromstring(source).find("body")
            for el in body.xpath('.//script | .//nav[@id="primary-navigation"] | .//dialog[contains(@class,"menu-search-dialog")] | .//footer[@id="footer"] | .//section[contains(@class,"sec1")]'):
                el.getparent().remove(el)
            return [
                (el.tag, el.get("id"), el.get("class"), (el.text or "").strip(), (el.tail or "").strip())
                for el in body.iter()
                if isinstance(el.tag, str)
            ]

        self.assertEqual(skeleton(self.client.get("/").content.decode()), skeleton(modern_markup(LIVE_HOME.read_text(encoding="utf-8"))))


class MenuTests(TestCase):
    def hrefs(self, html):
        return re.findall(r'href="([^"]+)"', html)

    def section(self, html, start, end):
        return html[html.index(start):html.index(end)]

    def parts(self, html):
        return {
            "위 메뉴": self.section(html, '<nav id="primary-navigation"', "</nav>"),
            "메뉴 검색": self.section(html, '<dialog class="menu-search-dialog"', "</dialog>"),
            "바닥": self.section(html, '<footer id="footer"', "</footer>"),
        }

    def test_members_only_links_shown_to_visitor_and_lead_to_login(self):
        """2026-11-26 사이트 보완 7번: 사용 교육·사용 모의 링크는 누구에게나 보이고, 볼 수 없는 사람이 누르면 로그인 화면으로 간다."""
        html = self.client.get("/").content.decode()
        for href in MEMBERS_ONLY:
            self.assertIn(f'href="{href}"', html)
            response = self.client.get(href)
            self.assertEqual(response.status_code, 302)
            self.assertTrue(response["Location"].startswith("/my-page/?redirect_to="), href)
        self.assertIn("사용 교육", html)
        self.assertIn("사용 모의", html)
        for chapter in ("/usage-training/supercomputer/", "/usage-training/python-r/"):
            self.assertNotIn(chapter, self.client.get("/no-such-page/").content.decode())  # 장별 하위 페이지는 펼치지 않는다

    def test_members_only_links_shown_to_unverified_member_and_lead_to_join(self):
        self.client.force_login(get_user_model().objects.create_user("unverified", email="u@example.org", password="x"))
        html = self.client.get("/").content.decode()
        for href in MEMBERS_ONLY:
            self.assertIn(f'href="{href}"', html)
            self.assertEqual(self.client.get(href)["Location"], "/join/")

    def test_members_only_shown_to_member(self):
        from accounts import keys

        account = get_user_model().objects.create_user("member", email="m@example.org", password="x")
        account.verified_email_key = keys.email_key(account.email)
        account.save()
        self.client.force_login(account)
        html = self.client.get("/").content.decode()
        for href in MEMBERS_ONLY:
            self.assertIn(f'href="{href}"', html)
        missing = self.client.get("/no-such-page/").content.decode()  # 404의 왼쪽 메뉴
        for href in MEMBERS_ONLY:
            self.assertIn(f'href="{href}"', missing)

    def test_members_only_shown_to_staff(self):
        self.client.force_login(get_user_model().objects.create_user("staff", password="x", is_staff=True))
        parts = self.parts(self.client.get("/").content.decode())
        for name in ("위 메뉴", "메뉴 검색"):
            for href in MEMBERS_ONLY:
                self.assertIn(f'href="{href}"', parts[name], name)
        # 운영 순서: 신청 안내 → 사용 교육 → 사용 모의
        top = self.hrefs(parts["위 메뉴"])
        at = top.index("/application-training/")
        self.assertEqual(top[at:at + 3], ["/application-training/", "/usage-training/", "/usage-simulation/"])
        missing = self.client.get("/no-such-page/").content.decode()
        self.assertIn('href="/usage-training/"', self.section(missing, '<aside id="lnb"', "</aside>"))

    def test_forum_setting_defaults_to_off(self):
        """D038: 환경 변수가 없으면 꺼짐이다(설정 파일의 기본값)."""
        source = (Path(__file__).resolve().parents[1] / "config" / "settings.py").read_text(encoding="utf-8")
        self.assertIn('HPC_FORUM_ENABLED = env("HPC_FORUM_ENABLED", "0") == "1"', source)

    @override_settings(HPC_FORUM_ENABLED=False)
    def test_forum_hidden_when_disabled(self):
        """D038: 포럼은 닫아 둔다. 꺼져 있으면 어디에도 포럼 항목이 없다."""
        html = self.client.get("/").content.decode()
        self.assertNotIn("/forum/", html)
        self.assertNotIn("이용자 포럼", html)
        self.assertNotIn("/forum/", self.client.get("/no-such-page/").content.decode())

    @override_settings(HPC_FORUM_ENABLED=True)
    def test_forum_shown_when_enabled(self):
        parts = self.parts(self.client.get("/").content.decode())
        for name, part in parts.items():
            self.assertIn('href="/forum/"', part, name)

    @override_settings(HPC_FORUM_ENABLED=True)
    def test_menus_match_live_order(self):
        """포럼을 켠 비로그인 화면의 메뉴 순서·주소. 운영(2026-11-23)에서 옮긴 뒤 글 내용 점검 1번(2026-11-25)에서
        「이용자 지원」 순서를 바꾸고(2026-11-26 UI 다듬기 3번에서 다시 — 마이페이지·FAQ·Q&A·포럼·이용 수칙), 홈 「자주찾는 메뉴」를 빼고(2번), 바닥 빠른 메뉴를 위 메뉴와 같게 하고, 바닥 링크를 「맨 위로」만 남겼다."""
        parts = self.parts(self.client.get("/").content.decode())
        ko_research, ko_guide = "/research-use/", "/guide/"   # 2026-11-28 주소를 영어로 통일(옛 한글 주소는 301 — tests_pages)
        top = ["/center/", ko_research, ko_guide, "/notices/", "/application-training/", "/usage-training/", "/usage-simulation/",
               "/application/", "/application-status/", "/my-page/", "/faq/", "/qna/", "/forum/", "/usage-rules/", "/ai-chatbot/"]
        self.assertEqual(self.hrefs(parts["위 메뉴"]), top)
        self.assertEqual(self.hrefs(parts["메뉴 검색"]), top)
        self.assertEqual(
            re.findall(r'aria-controls="(nav-group-\d+)">([^<]+)<', parts["위 메뉴"]),
            [("nav-group-240", "센터 소개"), ("nav-group-245", "사용 안내"), ("nav-group-249", "이용신청"),
             ("nav-group-252", "이용자 지원"), ("nav-group-258", "AI 챗봇")],
        )
        self.assertEqual(
            self.hrefs(parts["바닥"]),
            top + ["/", "#header"],
        )
        self.assertEqual(
            re.findall(r'<button type="button" aria-expanded="false">([^<]+)</button>', parts["바닥"]),
            ["센터 소개", "사용 안내", "이용신청", "이용자 지원", "AI 챗봇"],
        )


class SecurityHeaderTests(TestCase):
    def assert_headers(self, response):
        self.assertEqual(response["X-Frame-Options"], "SAMEORIGIN")
        self.assertEqual(response["Referrer-Policy"], "strict-origin-when-cross-origin")
        self.assertEqual(
            response["Permissions-Policy"],
            "camera=(), microphone=(), geolocation=(), payment=(), usb=(), serial=(), bluetooth=(), midi=(), "
            "magnetometer=(), gyroscope=(), accelerometer=(), display-capture=(), fullscreen=(self)",
        )
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertNotIn("Cross-Origin-Opener-Policy", response)

    def test_home_headers(self):
        response = self.client.get("/")
        self.assert_headers(response)
        self.assertNotIn("Strict-Transport-Security", response)  # HTTP 요청에는 붙지 않는다

    def test_hsts_only_on_https(self):
        response = self.client.get("/", secure=True)
        self.assert_headers(response)
        self.assertEqual(response["Strict-Transport-Security"], "max-age=31536000")

    def test_404_and_healthz_headers(self):
        self.assert_headers(self.client.get("/no-such-page/"))
        self.assert_headers(self.client.get("/healthz"))

    def test_existing_values_are_kept(self):
        """이미 정해진 머리글은 건드리지 않는다(mu-plugin의 「없을 때만」 조건)."""
        def view(request):
            response = HttpResponse("ok")
            response["X-Frame-Options"] = "DENY"
            response["Referrer-Policy"] = "no-referrer"
            response["Permissions-Policy"] = "camera=(self)"
            return response

        response = SecurityHeadersMiddleware(view)(RequestFactory().get("/"))
        self.assertEqual(response["X-Frame-Options"], "DENY")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.assertEqual(response["Permissions-Policy"], "camera=(self)")
        self.assertEqual(PERMISSIONS_POLICY.count("=()"), 12)


class NotFoundTests(TestCase):
    def test_404_uses_common_frame(self):
        response = self.client.get("/no-such-page/")
        self.assertEqual(response.status_code, 404)
        self.assertTemplateUsed(response, "pages/not_found.html")
        self.assertTemplateUsed(response, "base.html")
        html = response.content.decode()
        self.assertIn("<title>페이지를 찾을 수 없습니다 - 슈퍼컴퓨팅센터</title>", html)
        self.assertIn("<h1>페이지를 찾을 수 없습니다</h1><p><a href=\"/\">메인페이지로 이동</a></p>", html)
        self.assertIn('<body class="error404 hpc-portal">', html)
        self.assertIn('<header id="header" class="site-header">', html)
        self.assertIn('<footer id="footer" class="site-footer">', html)
        self.assertIn('<meta name="robots" content="noindex, follow">', html)
        # 왼쪽 메뉴: 어느 묶음에도 없는 화면은 사이트 이름 + 위 메뉴 전체(묶음 제목은 글자)
        self.assertIn('<aside id="lnb" class="side-navigation"><h2 class="tit">슈퍼컴퓨팅센터</h2>', html)
        self.assertIn('<ul class="depth01"><li><span class="menu-label">센터 소개</span><ul><li><a href="/center/">센터 소개<span aria-hidden="true">›</span></a></li>', html)
        self.assertIn("portal/custom-subpage.css", html)
        self.assertNotIn("portal/custom-home.css", html)

    @override_settings(DEBUG=True)
    def test_404_same_with_debug(self):
        response = self.client.get("/no-such-page/")
        self.assertEqual(response.status_code, 404)
        self.assertTemplateUsed(response, "pages/not_found.html")

    def test_404_without_trailing_slash(self):
        self.assertEqual(self.client.get("/no-such-page").status_code, 404)

    def test_append_slash_still_redirects(self):
        response = self.client.get("/manage")
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], "/manage/")

    def test_post_to_unknown_is_404(self):
        from django.test import Client

        self.assertEqual(Client(enforce_csrf_checks=True).post("/no-such-page/").status_code, 404)
