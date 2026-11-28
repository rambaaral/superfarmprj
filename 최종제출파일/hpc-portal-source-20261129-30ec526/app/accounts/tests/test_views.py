"""회원 화면 시험. 기준: docs/m0/parts/A-회원.md 1절·2절(2-7 상태×동작 표)·5절·6절, 결정 D037·D038.

메일은 보내지 않는다(locmem). 시험 자료는 가상 자료(example.org)만 쓴다.
2-7 표의 상태 가운데 「선」(선정 신청 있음)·「정」(이용 정지)·「탈」(탈퇴 대기)은 새 사이트에 없다:
포럼과 이용 정지는 나중에 만들고(D038), 탈퇴는 계정을 바로 닫아서(D040) 대기 상태가 없다. 그래서 비·미·회·관만 시험한다.
"""
from core.testsupport import modern_markup
import re
from datetime import timedelta
from io import StringIO
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from django.contrib.sessions.models import Session
from django.core import mail
from django.core.management import call_command
from django.http import HttpResponse
from django.test import Client, RequestFactory, TestCase, override_settings
from django.utils import timezone
from django.utils.html import escape

from accounts import copy, guard, keys, signup
from accounts.access import member_required
from accounts.middleware import BLOCKED_MESSAGE
from accounts.models import IpRule, LoginLock, PendingSignup, RateBucket, User
from core import texts

PW = "correct horse battery staple"
TESTDATA = Path(__file__).resolve().parent / "testdata"
EXPIRED = "화면이 만료되었습니다. 새로고침 후 다시 진행해 주세요."
NO_CACHE = "no-cache, must-revalidate, max-age=0, no-store, private"
_counter = iter(range(1, 10_000))


class FrozenLimitClock:
    """횟수 제한(고정 창)이 쓰는 시계를 분·15분·시간 창의 한가운데에 멈춘다.

    시험이 창 경계(예: 매 분 0초)에 걸치면 「60초에 1회」 같은 검사가 흔들리기 때문이다. accounts.limits의 시계만 바꾼다.
    """

    def setUp(self):
        import time
        from types import SimpleNamespace
        from unittest import mock

        self.limit_now = int(time.time()) // 3600 * 3600 + 450 + 30  # 시간 창의 7분 30초: 15분 창과 1분 창의 가운데
        patcher = mock.patch("accounts.limits.time", SimpleNamespace(time=lambda: self.limit_now))
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()


def new_ip():
    """요청마다 다른 IP(횟수 제한 통이 시험 사이에 섞이지 않게). 문서용 대역 198.51.100.0/24, 203.0.113.0/24."""
    n = next(_counter)
    return f"198.51.{100 + n // 250}.{1 + n % 250}"


def member(email, verified=True, **extra):
    u = User(username="hpc_" + keys.new_token()[:24], email=email, name="가상 회원", **extra)
    u.set_password(PW)
    if verified:
        u.verified_email_key, u.verified_at = keys.email_key(email), timezone.now()
    u.save()
    return u


def make_state(state, tag):
    """2-7 표의 상태 하나를 만든다: (클라이언트, 계정 또는 None)."""
    client = Client()
    if state == "비":
        return client, None
    user = {
        "미": lambda: member(f"unverified-{tag}@example.org", verified=False),
        "회": lambda: member(f"member-{tag}@example.org"),
        "관": lambda: member(f"staff-{tag}@example.org", verified=False, is_staff=True, is_superuser=True),
    }[state]()
    client.force_login(user)
    return client, user


def link_cookie(client, email):
    """그 이메일로 온 마지막 인증 메일의 링크를 열어 쿠키에 담는다."""
    body = [m for m in mail.outbox if m.to == [email]][-1].body
    path = re.search(r"http://testserver(/join/\?verify=[a-f0-9]{64}&key=[a-f0-9]{64})", body).group(1)
    response = client.get(path)
    assert response.status_code == 302 and response["Location"] == "/join/"


STATES = ("비", "미", "회", "관")
ASCII = {"비": "anon", "미": "unverified", "회": "member", "관": "staff"}  # 이메일 주소에 쓸 이름


class StateActionMatrixTests(FrozenLimitClock, TestCase):
    """docs/m0/parts/A-회원.md 2-7 표: 상태(비·미·회·관) × 동작 전수."""

    def test_join_screen(self):
        expected = {
            "비": ("회원가입", True, False, False),  # (제목, 폼, 이메일 고정, 이용 가능 안내)
            "미": ("기존 계정 이메일 인증", True, True, False),
            "회": ("기존 계정 이메일 인증", False, False, True),
            "관": ("기존 계정 이메일 인증", False, False, True),
        }
        for state in STATES:
            with self.subTest(state=state):
                client, user = make_state(state, "screen")
                response = client.get("/join/")
                html = response.content.decode()
                heading, form, fixed, usable = expected[state]
                self.assertEqual(response.status_code, 200)
                self.assertIn(f'<h1 id="title">{heading}</h1>', html)
                self.assertEqual('<form method="post" action="/join/">' in html, form)
                self.assertEqual("readonly" in html, fixed)
                if fixed:
                    self.assertIn(f'value="{user.email}" required readonly', html)
                self.assertEqual("이 계정은 서비스를 이용할 수 있습니다. 새 회원가입은 로그아웃 후 진행해 주세요." in html, usable)
                # 아래 링크: 비로그인은 로그인·비밀번호 찾기, 확인 회원은 마이페이지, 미확인 회원은 메인만
                # 카드 아래 링크만 본다(P026부터 사이트 메뉴에도 마이페이지가 있다)
                links = re.search(r'<div class="hpc-member-links">(.*?)</div>', html, re.S).group(1)
                self.assertEqual(">비밀번호 찾기</a>" in links, state == "비")
                self.assertEqual('<a href="/my-page/">마이페이지</a>' in links, state in ("회", "관"))

    def test_request_verification(self):
        notice = "인증 또는 기존 계정 이용 안내 메일의 발송 요청을 완료했습니다."
        for state in STATES:
            with self.subTest(state=state):
                client, user = make_state(state, "request")
                own = user.email if user else "anyone-request@example.org"
                mail.outbox.clear()
                response = client.post("/join/", {"op": "request", "email": own, "agree": "yes"}, REMOTE_ADDR=new_ip())
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, notice)  # 어느 경우든 같은 문구
                self.assertEqual(len(mail.outbox), 1)
                self.assertEqual(mail.outbox[0].to, [own])
                if state in ("회", "관"):  # 이미 확인된 계정: 안내 메일만, 대기 행 없음
                    self.assertEqual(mail.outbox[0].subject, "[슈퍼컴퓨팅센터] 계정 이용 안내")
                    self.assertFalse(PendingSignup.objects.filter(email_key=keys.email_key(own)).exists())
                else:
                    self.assertEqual(mail.outbox[0].subject, "[슈퍼컴퓨팅센터] 회원가입 이메일 인증")
                    row = PendingSignup.objects.get(email_key=keys.email_key(own))
                    self.assertEqual(row.user_id, user.pk if user else None)
                if user:  # 로그인한 사람은 자기 이메일만
                    mail.outbox.clear()
                    response = client.post("/join/", {"op": "request", "email": f"other-{ASCII[state]}@example.org", "agree": "yes"},
                                           REMOTE_ADDR=new_ip())
                    self.assertEqual(response.status_code, 400)
                    self.assertContains(response, "현재 로그인한 계정의 이메일로 인증해 주세요.", status_code=400)
                    self.assertEqual(mail.outbox, [])

    def test_complete_new_account(self):
        """가입 완료(새 계정): 비로그인만 된다."""
        form = {"op": "complete", "member_name": "가상 신청인", "password": PW, "confirm": PW, "agree": "yes"}
        for state in STATES:
            with self.subTest(state=state):
                client, user = make_state(state, "complete")
                email = f"fresh-{ASCII[state]}@example.org"
                # 인증 메일은 비로그인 상태의 다른 브라우저에서 요청한 것으로 한다.
                Client().post("/join/", {"op": "request", "email": email, "agree": "yes"}, REMOTE_ADDR=new_ip())
                link_cookie(client, email)
                screen = client.get("/join/").content.decode()
                self.assertIn('<h1 id="title">인증 계속하기</h1>', screen)
                # 확인 회원·담당자에게는 폼 대신 「이용할 수 있습니다」 안내가 나온다(지금 사이트와 같음). 직접 보낸 요청도 거절된다.
                self.assertEqual('name="op" value="complete"' in screen, state in ("비", "미"))
                response = client.post("/join/", form, REMOTE_ADDR=new_ip())
                created = User.objects.filter(email=email).first()
                if state == "비":
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, '<h1 id="title">인증 완료</h1>')
                    self.assertContains(response, "이메일 인증이 완료되었습니다. 이메일 주소와 비밀번호로 로그인해 주세요.")
                    self.assertTrue(created.is_email_verified)
                    self.assertEqual(created.name, "가상 신청인")
                    self.assertNotIn("_auth_user_id", client.session)  # 자동 로그인 없음
                    self.assertEqual(response.cookies["hpcm_link"].value, "")  # 쿠키 삭제
                    self.assertNotContains(response, "<form")
                else:
                    self.assertEqual(response.status_code, 400)
                    self.assertContains(response, "이미 가입된 계정은 로그인 후 이메일 인증을 진행해 주세요.", status_code=400)
                    self.assertIsNone(created)

    def test_complete_existing_account(self):
        """기존 계정 확인 완료: 그 계정으로 로그인한 미확인 회원만 된다."""
        target = member("pending-owner@example.org", verified=False)
        Client().post("/join/", {"op": "request", "email": target.email, "agree": "yes"}, REMOTE_ADDR=new_ip())
        for state in ("비", "회", "관"):
            with self.subTest(state=state):
                client, _ = make_state(state, "existing")
                link_cookie(client, target.email)
                response = client.post("/join/", {"op": "complete", "agree": "yes"}, REMOTE_ADDR=new_ip())
                self.assertEqual(response.status_code, 400)
                self.assertContains(response, "인증을 요청한 기존 계정으로 먼저 로그인해 주세요.", status_code=400)
                target.refresh_from_db()
                self.assertFalse(target.is_email_verified)
        with self.subTest(state="미"):
            client = Client()
            client.force_login(target)
            link_cookie(client, target.email)
            screen = client.get("/join/").content.decode()
            self.assertIn("기존 계정은 해당 계정으로 로그인한 상태에서 인증을 완료해 주세요. 기존 비밀번호는 바뀌지 않습니다.", screen)
            self.assertNotIn('name="member_name"', screen)  # 이름·비밀번호는 묻지 않는다
            response = client.post("/join/", {"op": "complete", "agree": "yes"}, REMOTE_ADDR=new_ip())
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, '<h1 id="title">인증 완료</h1>')
            self.assertContains(response, '<a href="/my-page/">마이페이지</a>')
            target.refresh_from_db()
            self.assertTrue(target.is_email_verified)
            self.assertTrue(target.check_password(PW))
            self.assertEqual(client.get("/my-page/").status_code, 200)  # 이제 마이페이지가 열린다

    def test_login(self):
        """로그인: 비로그인 상태에서 미확인·확인·담당자 계정 모두 된다(미확인도 로그인은 된다)."""
        for state in ("미", "회", "관"):
            with self.subTest(account=state):
                _, user = make_state(state, "login")
                client = Client()
                response = client.post("/login/", {"log": user.email.upper(), "pwd": PW}, REMOTE_ADDR=new_ip())
                self.assertEqual((response.status_code, response["Location"]), (302, "/my-page/"))
                self.assertEqual(client.session["_auth_user_id"], str(user.pk))
        with self.subTest(account="없는 계정"):
            client = Client()
            response = client.post("/login/", {"log": "nobody@example.org", "pwd": PW}, REMOTE_ADDR=new_ip())
            self.assertEqual((response.status_code, response["Location"]), (302, "/my-page/?login_status=failed"))
            self.assertNotIn("_auth_user_id", client.session)

    def test_my_page(self):
        for state in STATES:
            with self.subTest(state=state):
                client, user = make_state(state, "mypage")
                response = client.get("/my-page/")
                if state == "비":
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, '<section class="hpc-member-login" aria-labelledby="member-login-title">')
                    self.assertNotContains(response, "portal-service")
                elif state == "미":
                    self.assertEqual((response.status_code, response["Location"]), (302, "/join/"))
                else:
                    self.assertEqual(response.status_code, 200)
                    html = response.content.decode()
                    self.assertIn(f"<h2>가상 회원 님</h2><p>{user.email}</p>", html)
                    self.assertIn('<span class="account-avatar" aria-hidden="true">가</span>', html)
                    badge = "관리자" if state == "관" else "일반 회원"
                    self.assertIn(f'<span class="status-badge">{badge}</span>', html)
                    self.assertEqual("회원 탈퇴 안내 및 본인 확인" in html, state == "회")  # 담당자에게는 탈퇴 링크가 없다
                    self.assertEqual("신청 양식 관리 →" in html, state == "관")
                    self.assertNotIn("hpc-member-login", html)

    def test_withdrawal(self):
        for state in STATES:
            with self.subTest(state=state):
                client, user = make_state(state, "withdraw")
                response = client.get("/withdrawal/")
                if state == "비":
                    self.assertEqual(response.status_code, 302)
                    self.assertEqual(response["Location"], "/my-page/?redirect_to=http%3A%2F%2Ftestserver%2Fwithdrawal%2F")
                    self.assertEqual(Client().post("/withdrawal/", {"current_password": PW, "erase_confirm": "yes"}).status_code, 302)
                    continue
                form = {"current_password": PW, "erase_confirm": "yes"}
                if state == "관":
                    self.assertContains(response, "일반 회원 계정만 직접 탈퇴할 수 있습니다. 운영 계정은 관리자에게 문의해 주세요.")
                    self.assertNotContains(response, "<form")
                    response = client.post("/withdrawal/", form)
                    self.assertEqual(response.status_code, 400)
                    user.refresh_from_db()
                    self.assertIsNone(user.withdrawn_at)
                else:  # 미확인 회원도 탈퇴할 수 있다
                    self.assertContains(response, '<form method="post" action="/withdrawal/">')
                    response = client.post("/withdrawal/", form)
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, "<h2>탈퇴가 완료되었습니다.</h2>")
                    user.refresh_from_db()
                    self.assertIsNotNone(user.withdrawn_at)  # 계정은 지우지 않고 닫는다(D040)
                    self.assertFalse(user.is_active)

    def test_manage_screen(self):
        expected = {"비": "/my-page/?redirect_to=", "미": "/my-page/", "회": "/my-page/", "관": None}
        for state in STATES:
            for path in ("/manage/", "/manage/accounts/user/", "/manage/login/"):
                with self.subTest(state=state, path=path):
                    client, _ = make_state(state, "manage" + path.replace("/", "-"))
                    response = client.get(path)
                    if state == "비":  # 연 주소를 그대로 싣는다(2026-11-27 최종 점검 C4)
                        target = expected[state] + quote("http://testserver" + path, safe="")
                        self.assertEqual((response.status_code, response["Location"]), (302, target))
                    elif expected[state]:
                        self.assertEqual((response.status_code, response["Location"]), (302, expected[state]))
                    elif path == "/manage/login/":
                        self.assertEqual(response.status_code, 302)  # 이미 로그인한 담당자는 관리 화면 첫 쪽으로
                    else:
                        self.assertEqual(response.status_code, 200)

    def test_staff_enters_through_portal_login(self):
        staff = member("staff-entry@example.org", is_staff=True, is_superuser=True)
        client = Client()
        response = client.post("/login/", {"log": staff.email, "pwd": PW, "redirect_to": "/manage/"}, REMOTE_ADDR=new_ip())
        self.assertEqual(response["Location"], "/manage/")
        self.assertEqual(client.get("/manage/").status_code, 200)

    def test_deep_manage_link_returns_there_after_login(self):
        """비로그인으로 관리 화면 깊은 주소를 열면 로그인 뒤 그 주소(쿼리 포함)로 돌아간다(2026-11-27 최종 점검 C4)."""
        staff = member("staff-deep@example.org", is_staff=True, is_superuser=True)
        client = Client()
        deep = "/manage/accounts/user/?q=staff-deep&o=1"
        response = client.get(deep)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Cache-Control"], NO_CACHE)
        location = response["Location"]
        self.assertEqual(location, "/my-page/?redirect_to=" + quote("http://testserver" + deep, safe=""))
        redirect_to = parse_qs(urlsplit(location).query)["redirect_to"][0]
        panel = client.get(location)  # 로그인 패널이 그 값을 safe_redirect_target으로 걸러 폼에 싣는다
        self.assertContains(panel, 'value="%s"' % escape(redirect_to))
        response = client.post("/login/", {"log": staff.email, "pwd": PW, "redirect_to": redirect_to}, REMOTE_ADDR=new_ip())
        self.assertEqual(response["Location"], "http://testserver" + deep)
        self.assertEqual(client.get(response["Location"]).status_code, 200)

    def test_manage_redirect_target_stays_on_site(self):
        """바깥 주소처럼 보이는 경로도 같은 사이트 주소로만 실린다. 로그인 처리는 바깥 주소를 버린다."""
        response = Client().get("/manage//evil.example/")
        target = parse_qs(urlsplit(response["Location"]).query)["redirect_to"][0]
        self.assertTrue(target.startswith("http://testserver/"), target)
        staff = member("staff-evil@example.org", is_staff=True, is_superuser=True)
        response = Client().post("/login/", {"log": staff.email, "pwd": PW, "redirect_to": "https://evil.example/manage/"},
                                 REMOTE_ADDR=new_ip())
        self.assertEqual(response["Location"], "/my-page/")

    def test_logged_in_non_staff_still_goes_to_my_page(self):
        client, _ = make_state("회", "manage-deep-member")
        response = client.get("/manage/hpc/mail/?folder=inbox")
        self.assertEqual((response.status_code, response["Location"]), (302, "/my-page/"))


class JoinScreenTests(FrozenLimitClock, TestCase):
    def test_headers_match_live(self):
        response = self.client.get("/join/")
        self.assertEqual(response["Cache-Control"], NO_CACHE)
        self.assertEqual(response["Expires"], "Wed, 11 Jan 1984 05:00:00 GMT")
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")
        self.assertEqual(response["X-Frame-Options"], "DENY")
        # 운영 값은 no-referrer. Django CSRF 출처 검사 때문에 same-origin으로 했다(docs/m2/기록.md 「다르게 한 곳」).
        self.assertEqual(response["Referrer-Policy"], "same-origin")
        # 2026-11-26(P026): 사이트 틀 안의 화면이지만 회원 화면 전용의 엄격한 CSP를 받는다(시험 설정은 report 모드).
        policy = response["Content-Security-Policy-Report-Only"]
        nonce = re.search(r"'nonce-([^']+)'", policy).group(1)
        self.assertEqual(policy, "default-src 'none'; script-src 'self' 'nonce-" + nonce + "'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data:; font-src 'self' data:; connect-src 'none'; object-src 'none'; base-uri 'none'; "
                         "form-action 'self'; frame-ancestors 'none'")
        html = response.content.decode()
        self.assertIn(f'<script id="hpct-screen-texts" nonce="{nonce}">', html)  # 인라인 하나는 같은 nonce
        self.assertNotRegex(html, r'<script[^>]+src="(?!/static/)')  # 스크립트는 같은 사이트 파일만
        self.assertIn('class="gov_top"', html)  # 맨 위 고지
        self.assertIn('<footer id="footer"', html)  # 맨 아래 고지

    def test_anonymous_screen_keeps_form_in_site_layout(self):
        """가입 화면(비로그인). 예전에는 운영 사본(live-join-20261123.html)과 요소가 같은지 견줬다. 2026-11-26 UI 다듬기(P026)에서
        사이트 틀(왼쪽 메뉴 「이용자 지원」, 경로 마이페이지 아래)로 옮겼으므로 양식의 칸·값과 글자만 본다."""
        html = self.client.get("/join/").content.decode()
        self.assertIn('<h1 id="title">회원가입</h1>', html)
        self.assertRegex(html, r'<a href="/my-page/">마이페이지</a><span aria-hidden="true">›</span><strong>회원가입</strong>')
        for part in ('<form method="post" action="/join/">', '<input type="hidden" name="op" value="request">',
                     '<input type="email" id="member-email" name="email" maxlength="254" autocomplete="email" value="" required >',
                     '<label class="check"><input type="checkbox" name="agree" value="yes" required> 위 개인정보 수집·이용에 동의합니다.',
                     f"</summary><p>{copy.signup_privacy_text()}</p></details>", "이메일 확인 → 비밀번호 설정 → 가입 완료",
                     "메일함 인증은 실명 또는 기관 소속 확인을 대신하지 않습니다.", 'href="/password-reset/"'):
            self.assertIn(part, html)
        self.assertNotIn("시험 운영", html.split('class="gov_top"')[1].split("</div></div>", 1)[1].split('<footer')[0])

    def test_mail_link_goes_to_cookie_and_clean_address(self):
        self.client.post("/join/", {"op": "request", "email": "link@example.org", "agree": "yes"}, REMOTE_ADDR=new_ip())
        link = re.search(r"http://testserver(/join/\?verify=([a-f0-9]{64})&key=([a-f0-9]{64}))", mail.outbox[0].body)
        response = self.client.get(link.group(1))
        self.assertEqual((response.status_code, response["Location"]), (302, "/join/"))  # 주소에서 토큰이 빠진다
        cookie = response.cookies["hpcm_link"]
        self.assertEqual(cookie.value, f"{link.group(3)}.{link.group(2)}")
        self.assertEqual(cookie["max-age"], 1800)
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")
        self.assertEqual(cookie["path"], "/")
        self.assertFalse(cookie["secure"])
        self.assertEqual(response["Referrer-Policy"], "same-origin")  # 토큰이 든 주소는 다른 사이트로 나가지 않는다
        self.assertEqual(PendingSignup.objects.count(), 1)  # 링크를 열기만 해서는 토큰을 쓰지 않는다
        self.assertEqual(User.objects.count(), 0)
        self.assertContains(self.client.get("/join/"), '<h1 id="title">인증 계속하기</h1>')

    def test_link_cookie_is_secure_on_https(self):
        response = self.client.get("/join/?verify=" + "a" * 64 + "&key=" + "b" * 64, secure=True)
        self.assertTrue(response.cookies["hpcm_link"]["secure"])

    def test_malformed_link_sets_no_cookie_but_still_cleans_address(self):
        response = self.client.get("/join/?verify=xyz&key=" + "b" * 64)
        self.assertEqual((response.status_code, response["Location"]), (302, "/join/"))
        self.assertNotIn("hpcm_link", response.cookies)

    def test_used_or_expired_link_shows_request_form_with_notice(self):
        self.client.cookies["hpcm_link"] = "a" * 64 + "." + "b" * 64
        response = self.client.get("/join/")
        self.assertContains(response, '<p class="error">이전 링크가 만료되었거나 이미 사용되었습니다. 인증 메일을 다시 요청해 주세요.</p>')
        self.assertContains(response, 'name="op" value="request"')

    def test_old_addresses_move_to_new_ones(self):
        cases = {
            "/?hpc_member=join": "/join/",
            "/?hpc_member=1": "/join/",
            "/?hpc_member=join&verify=" + "a" * 64 + "&key=" + "b" * 64: "/join/?verify=" + "a" * 64 + "&key=" + "b" * 64,
            "/?hpc_withdrawal=1": "/withdrawal/",
            "/wp-login.php": "/my-page/",
            "/wp-login.php?action=register": "/join/",
            "/wp-login.php?action=lostpassword": "/password-reset/",
            "/wp-login.php?redirect_to=%2Fapplication%2F": "/my-page/?redirect_to=%2Fapplication%2F",
        }
        for old, new in cases.items():
            with self.subTest(old=old):
                response = self.client.get(old)
                self.assertEqual((response.status_code, response["Location"]), (301, new))
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_request_rules(self):
        cases = [
            ({"op": "request", "email": "a@example.org"}, "개인정보 수집·이용 안내를 확인해 주세요."),
            ({"op": "request", "email": "not-an-email", "agree": "yes"}, "올바른 이메일 주소를 입력해 주세요."),
            ({"op": "complete", "agree": "yes"}, "링크가 만료되었거나 이미 사용되었습니다. 인증 메일을 다시 요청해 주세요."),
            ({"op": "complete"}, "개인정보 수집·이용 안내를 확인해 주세요."),
            ({"op": "delete"}, "잘못된 요청입니다."),
            ({}, "잘못된 요청입니다."),
        ]
        for data, message in cases:
            with self.subTest(data=data):
                response = self.client.post("/join/", data, REMOTE_ADDR=new_ip())
                self.assertEqual(response.status_code, 400)
                self.assertContains(response, f'<p class="error" role="alert">{message}</p>', status_code=400)
        self.assertEqual(mail.outbox, [])

    def test_resend_within_a_minute_is_refused(self):
        ip = new_ip()
        data = {"op": "request", "email": "again@example.org", "agree": "yes"}
        self.assertEqual(self.client.post("/join/", data, REMOTE_ADDR=ip).status_code, 200)
        response = self.client.post("/join/", data, REMOTE_ADDR=ip)
        self.assertContains(response, "재발송은 60초 후 다시 시도해 주세요.", status_code=400)
        self.assertEqual(len(mail.outbox), 1)

    def test_complete_is_limited_per_ip(self):
        ip = new_ip()
        for _ in range(30):
            self.client.post("/join/", {"op": "complete", "agree": "yes"}, REMOTE_ADDR=ip)
        response = self.client.post("/join/", {"op": "complete", "agree": "yes"}, REMOTE_ADDR=ip)
        self.assertContains(response, "요청이 많습니다. 잠시 후 다시 시도해 주세요.", status_code=400)

    def test_password_rule_on_complete(self):
        self.client.post("/join/", {"op": "request", "email": "short@example.org", "agree": "yes"}, REMOTE_ADDR=new_ip())
        link_cookie(self.client, "short@example.org")
        for password, confirm in (("short", "short"), (PW, PW + "x"), ("가" * 129, "가" * 129)):
            response = self.client.post("/join/", {"op": "complete", "member_name": "가", "password": password,
                                                   "confirm": confirm, "agree": "yes"}, REMOTE_ADDR=new_ip())
            self.assertContains(response, "비밀번호는 15~128자로 입력하고 확인란과 같게 입력해 주세요.", status_code=400)
            self.assertContains(response, 'name="op" value="complete"', status_code=400)  # 같은 화면에 머문다
        self.assertEqual(User.objects.count(), 0)

    def test_privacy_notice_uses_new_wording(self):
        # P007·P009(앞선 문안은 D040·D041): 운영 사본(texts.json)은 그대로 두고 덮어쓰기 파일(texts_override.json)의 새 문안을 쓴다.
        notice = (
            "목적: 회원 식별, 이메일 인증, 로그인 및 신청 내역 연결. 항목: 이메일, 이름, 비밀번호 해시, 인증 시각. "
            "미완료 인증 요청은 30분 후 만료되며 정기 정리 시 삭제됩니다. 회원 정보는 탈퇴한 날부터 1년 동안 보관한 뒤 삭제합니다. "
            "신청 기록은 서명본을 제출하면 센터 보관 자료로 옮겨 3년 동안 보관하며, 결과가 확정된 신청의 내용은 해당 접수 회차가 끝나면 "
            "사이트에서 삭제합니다(접수번호와 처리 상태 기록은 남습니다). "
            "동의를 거부할 수 있으나 회원가입과 회원 전용 서비스는 이용할 수 없습니다."
        )
        self.assertEqual(texts.text(copy.SIGNUP_PRIVACY_KEY), notice)
        self.assertIn("14일 뒤 사이트에서", texts._texts()[copy.SIGNUP_PRIVACY_KEY]["text"])  # 운영 사본은 고치지 않았다
        # 덮어쓴 키: 이것과 신청현황 안내 상자(글 내용 점검 21번)·수정 거절 문구(마무리 4, 2026-11-26) — 접수 확인 뒤 문의는 메일만
        self.assertEqual(sorted(texts._override()), sorted([copy.SIGNUP_PRIVACY_KEY, "tba1dd07145fbe124c68a", "tdd467a725f4f2726ea19",
                                                         "t43956fd6ae3eb89e82e3", "t648278e2b154c1ebf1db",  # 이 둘: 「(시험 운영)」 뺌(P026)
                                                         # 아래 넷: 판 1 신청서의 시험·가상 문구 뺌(2026-11-27 최종 점검)
                                                         "t6d7b941f1f15faf35ffe", "tce832265f7525fb026eb",
                                                         "t6a2a158a1fba2ce34f0a", "tdfc0c00412be95b6274d"]))
        self.assertContains(self.client.get("/join/"), f"</summary><p>{notice}</p></details>")


class AuthScreenHeaderTests(TestCase):
    """회원 화면 7개(가입·비밀번호 찾기·재설정 4단계·로그아웃 확인·화면 만료)와 마이페이지의 보안 머리글(2026-11-26 P026 보강)."""

    def assert_strict(self, response):
        self.assertEqual(response["X-Frame-Options"], "DENY")
        self.assertEqual(response["Referrer-Policy"], "same-origin")
        self.assertIn("no-store", response["Cache-Control"])
        policy = response["Content-Security-Policy-Report-Only"]
        for part in ("default-src 'none'", "connect-src 'none'", "frame-ancestors 'none'", "base-uri 'none'"):
            self.assertIn(part, policy)
        self.assertNotIn("wasm-unsafe-eval", policy)
        self.assertNotIn("Content-Security-Policy", response)  # report 모드에서는 막는 머리글을 따로 붙이지 않는다

    def test_screens(self):
        member = User.objects.create_user(username="hdr", email="hdr@example.org", password="x" * 20)
        for url in ("/join/", "/password-reset/", "/password-reset/done/", "/password-reset/confirm/MQ/bad-token/",
                    "/password-reset/complete/"):
            with self.subTest(url=url):
                self.assert_strict(self.client.get(url))
        self.client.force_login(member)
        self.assert_strict(self.client.get("/logout/"))  # 확인값 없는 로그아웃 → 확인 화면
        csrf = Client(enforce_csrf_checks=True)
        self.assert_strict(csrf.post("/password-reset/", {"email": "a@example.org"}))  # 화면 만료(403)

    def test_my_page_both_states(self):
        # 마이페이지(로그인 칸·회원 화면)도 같은 정책(사용자 「진행해」, 2026-11-26)
        self.assert_strict(self.client.get("/my-page/"))
        member = User.objects.create_user(username="hdr2", email="hdr2@example.org", password="x" * 20)
        member.verified_email_key, member.verified_at = keys.email_key(member.email), timezone.now()  # 인증 전이면 가입 화면으로 넘어간다
        member.save()
        self.client.force_login(member)
        response = self.client.get("/my-page/")
        self.assertEqual(response.status_code, 200)
        self.assert_strict(response)
        self.assertContains(response, "accounts/portal-inline.js")

    def test_other_screens_keep_site_policy(self):
        response = self.client.get("/")
        self.assertIn("default-src 'self'", response["Content-Security-Policy-Report-Only"])
        self.assertEqual(response["X-Frame-Options"], "SAMEORIGIN")

    @override_settings(HPC_CSP_MODE="enforce")
    def test_enforce_mode(self):
        response = self.client.get("/join/")
        self.assertIn("default-src 'none'", response["Content-Security-Policy"])

    @override_settings(HPC_CSP_MODE="off", SECURE_CSP={}, SECURE_CSP_REPORT_ONLY={})
    def test_off_mode(self):
        response = self.client.get("/join/")
        self.assertNotIn("Content-Security-Policy", response)
        self.assertNotIn("Content-Security-Policy-Report-Only", response)


class LoginTests(TestCase):
    def setUp(self):
        self.user = member("login@example.org")
        self.ip = new_ip()

    def attempt(self, password=PW, ip=None, client=None, **data):
        client = client or self.client
        return client.post("/login/", {"log": self.user.email, "pwd": password, **data}, REMOTE_ADDR=ip or self.ip)

    def test_panel_markup_matches_live_copy(self):
        """운영 마이페이지(비로그인, 2026-11-23)의 본문 영역과 요소·id·class·글자가 같다(포럼 메뉴를 켠 상태)."""
        from lxml import html as lxml_html

        def skeleton(source):
            root = lxml_html.fromstring(source)
            main = root if root.get("id") == "container" else root.get_element_by_id("container")
            for gone in main.xpath('.//p[@class="hpc-member-trial"]'):  # 시험운영 문장: 2026-11-26 UI 다듬기 1번(P026)에서 지웠다
                gone.getparent().remove(gone)
            for lnb in main.xpath('.//aside[@id="lnb"]'):  # 왼쪽 메뉴는 글 내용 점검 1번(2026-11-25)에서 순서를 바꿨다(core MenuTests가 본다)
                lnb.getparent().remove(lnb)
            out = []
            for el in main.iter():
                if not isinstance(el.tag, str) or (el.tag == "input" and el.get("type") == "hidden"):
                    continue
                attrs = {k: v for k, v in el.attrib.items() if k not in ("href", "action")}
                out.append((el.tag, sorted(attrs.items()), (el.text or "").strip(), (el.tail or "").strip()))
            return out

        live = modern_markup((TESTDATA / "live-my-page-main-20261123.html").read_text(encoding="utf-8"))
        with override_settings(HPC_FORUM_ENABLED=True):
            html = self.client.get("/my-page/").content.decode()
        self.assertEqual(skeleton(html), skeleton(live))
        self.assertIn('id="hpc-member-login-css"', html)
        self.assertIn('<body class="page-template-default page page-id-15 hpc-portal', html)
        self.assertIn("<title>마이페이지 - 슈퍼컴퓨팅센터</title>", html)

    def test_panel_headers_and_links(self):
        response = self.client.get("/my-page/")
        self.assertEqual(response["Cache-Control"], NO_CACHE)
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")
        html = response.content.decode()
        self.assertIn('action="/login/" method="post"', html)
        self.assertIn('<input type="hidden" name="redirect_to" value="http://testserver/my-page/" />', html)
        self.assertIn('<a href="/join/">회원가입 · 이메일 인증</a><a href="/password-reset/">비밀번호 찾기</a>', html)
        self.assertIn('name="csrfmiddlewaretoken"', html)
        self.assertNotIn('role="alert"', html)

    def test_success_and_session_length(self):
        response = self.attempt()
        self.assertEqual((response.status_code, response["Location"]), (302, "/my-page/"))
        self.assertTrue(self.client.session.get_expire_at_browser_close())  # 체크하지 않으면 브라우저를 닫을 때까지
        self.assertEqual(response.cookies["sessionid"]["max-age"], "")
        other = Client()
        response = self.attempt(client=other, rememberme="forever")
        self.assertFalse(other.session.get_expire_at_browser_close())
        self.assertEqual(other.session.get_expiry_age(), 14 * 24 * 3600)  # 체크하면 14일
        self.assertEqual(response.cookies["sessionid"]["max-age"], 14 * 24 * 3600)

    def test_failure_messages_do_not_tell_the_cause(self):
        wrong = self.attempt("wrong password wrong password")
        missing = self.client.post("/login/", {"log": "nobody@example.org", "pwd": PW}, REMOTE_ADDR=self.ip)
        empty = self.client.post("/login/", {"log": "", "pwd": ""}, REMOTE_ADDR=self.ip)
        for response in (wrong, missing, empty):
            self.assertEqual((response.status_code, response["Location"]), (302, "/my-page/?login_status=failed"))
        page = self.client.get("/my-page/?login_status=failed")
        self.assertContains(page, '<p class="error" role="alert">로그인하지 못했습니다. 입력 내용을 확인해 주세요. '
                                  "반복해서 실패하면 잠시 후 다시 시도하거나 비밀번호 찾기를 이용해 주세요.</p>")

    def test_five_failures_lock_for_five_minutes(self):
        for n in range(5):
            response = self.attempt("wrong password wrong password")
            self.assertEqual(response["Location"], "/my-page/?login_status=failed", n)  # 다섯 번째까지는 실패 문구
        response = self.attempt()  # 맞는 비밀번호여도 잠긴 동안은 확인하지 않고 거절
        self.assertEqual((response.status_code, response["Location"]), (302, "/my-page/?login_status=locked"))
        self.assertNotIn("_auth_user_id", self.client.session)
        page = self.client.get("/my-page/?login_status=locked").content.decode()
        self.assertIn('<p class="error" role="alert">로그인 시도가 많아 잠시 제한되었습니다. 잠시 뒤 다시 시도해 주세요.</p>', page)
        self.assertIsNone(re.search(r"\d+\s*(분|초)", page.split('role="alert">')[1].split("</p>")[0]))  # 남은 시간은 보여 주지 않는다
        # 4분 59초 뒤에도 잠겨 있고, 5분이 지나면 풀린다.
        lock = LoginLock.objects.get(kind="pair")
        self.assertAlmostEqual((lock.locked_until - timezone.now()).total_seconds(), 300, delta=5)
        LoginLock.objects.filter(pk=lock.pk).update(locked_until=timezone.now() + timedelta(seconds=1))
        self.assertEqual(self.attempt()["Location"], "/my-page/?login_status=locked")
        LoginLock.objects.filter(pk=lock.pk).update(locked_until=timezone.now() - timedelta(seconds=1))
        response = self.attempt()
        self.assertEqual(response["Location"], "/my-page/")
        self.assertEqual(self.client.session["_auth_user_id"], str(self.user.pk))

    def test_ip_gets_a_limited_number_of_password_checks(self):
        """P031: 식별자를 바꿔 가며 보내도 IP 하나가 받는 비밀번호 검사 수에는 상한이 있다. 다른 IP와 허용 목록의 IP는 그대로다."""
        from unittest import mock

        import time
        from types import SimpleNamespace

        from accounts import views
        from accounts.models import IpRule

        frozen = int(time.time()) // 3600 * 3600 + 480   # 10분 창의 한가운데(창 경계에 걸쳐 흔들리지 않게)
        with (mock.patch.object(views, "LOGIN_IP_MAX", 3), mock.patch.object(views, "authenticate", wraps=views.authenticate) as check,
              mock.patch("accounts.limits.time", SimpleNamespace(time=lambda: frozen))):
            for n in range(3):
                response = self.client.post("/login/", {"log": f"nobody{n}@example.org", "pwd": PW}, REMOTE_ADDR=self.ip)
                self.assertEqual(response["Location"], "/my-page/?login_status=failed", n)
            self.assertEqual(check.call_count, 3)
            for n in range(3, 6):  # 상한을 넘으면 비밀번호를 확인하지 않는다(맞는 비밀번호여도)
                response = self.client.post("/login/", {"log": f"nobody{n}@example.org", "pwd": PW}, REMOTE_ADDR=self.ip)
                self.assertEqual(response["Location"], "/my-page/?login_status=locked", n)
            self.assertEqual(self.attempt()["Location"], "/my-page/?login_status=locked")
            self.assertEqual(check.call_count, 3)
            self.assertEqual(LoginLock.objects.count(), 3)  # 막힌 시도는 실패 기록도 늘리지 않는다
            self.assertEqual(self.attempt(ip=new_ip())["Location"], "/my-page/")  # 다른 IP는 그대로
            IpRule.objects.create(kind=IpRule.ALLOW, network=self.ip, reason="가상 허용")
            self.assertEqual(self.attempt(client=Client())["Location"], "/my-page/")  # 허용 목록의 IP는 상한에서 빠진다

    def test_locked_attempts_are_not_counted_and_password_is_not_checked(self):
        for _ in range(5):
            self.attempt("wrong password wrong password")
        before = LoginLock.objects.get(kind="pair")
        self.attempt("wrong password wrong password")
        after = LoginLock.objects.get(kind="pair")
        self.assertEqual((after.fails, after.locked_until), (before.fails, before.locked_until))

    def test_failures_from_another_ip_do_not_lock_the_member(self):
        attacker = new_ip()
        for _ in range(6):
            self.attempt("wrong password wrong password", ip=attacker)
        self.assertEqual(self.attempt("x" * 20, ip=attacker)["Location"], "/my-page/?login_status=locked")
        response = self.attempt()  # 본인은 자기 IP에서 그대로 로그인된다
        self.assertEqual(response["Location"], "/my-page/")
        self.assertEqual(self.client.session["_auth_user_id"], str(self.user.pk))

    def test_success_clears_the_failure_count(self):
        for _ in range(4):
            self.attempt("wrong password wrong password")
        self.assertEqual(self.attempt()["Location"], "/my-page/")
        for _ in range(4):
            self.assertEqual(self.attempt("wrong password wrong password", client=Client())["Location"],
                             "/my-page/?login_status=failed")
        self.assertEqual(self.attempt(client=Client())["Location"], "/my-page/")

    def test_redirect_to_accepts_only_this_site(self):
        cases = {
            "/application/": "/application/",
            "http://testserver/application-status/?view=detail&id=3": "http://testserver/application-status/?view=detail&id=3",
            "https://evil.example.org/": "/my-page/",
            "//evil.example.org/x": "/my-page/",
            "http://testserver.evil.example.org/": "/my-page/",
            "javascript:alert(1)": "/my-page/",
            "": "/my-page/",
        }
        for given, expected in cases.items():
            with self.subTest(given=given):
                response = self.attempt(client=Client(), redirect_to=given)
                self.assertEqual((response.status_code, response["Location"]), (302, expected))

    def test_failure_keeps_a_safe_redirect_to_and_drops_an_outside_one(self):
        response = self.attempt("wrong password wrong password", redirect_to="/application/")
        self.assertEqual(response["Location"], "/my-page/?redirect_to=http%3A%2F%2Ftestserver%2Fapplication%2F&login_status=failed")
        page = self.client.get(response["Location"]).content.decode()
        self.assertIn('name="redirect_to" value="http://testserver/application/"', page)
        # 이용신청에서 넘어온 이유 안내(지금 사이트는 자바스크립트로 넣던 것)
        self.assertIn('<p class="notice-box hpc-login-reason" role="status">이용신청은 로그인한 뒤 이용할 수 있습니다. '
                      "계정이 없으면 아래 「회원가입 · 이메일 인증」부터 진행해 주세요.</p>", page)
        response = self.attempt("wrong password wrong password", redirect_to="https://evil.example.org/")
        self.assertEqual(response["Location"], "/my-page/?login_status=failed")
        page = self.client.get("/my-page/?redirect_to=https%3A%2F%2Fevil.example.org%2F").content.decode()
        self.assertIn('name="redirect_to" value="http://testserver/my-page/"', page)
        self.assertNotIn("evil.example.org", page)

    def test_login_get_goes_to_panel(self):
        self.assertEqual(self.client.get("/login/")["Location"], "/my-page/")
        self.assertEqual(self.client.get("/login/?redirect_to=/application/")["Location"],
                         "/my-page/?redirect_to=http%3A%2F%2Ftestserver%2Fapplication%2F")
        self.assertEqual(self.client.get("/login/?redirect_to=https://evil.example.org/")["Location"], "/my-page/")

    def test_username_login_works(self):
        response = self.client.post("/login/", {"log": self.user.username, "pwd": PW}, REMOTE_ADDR=self.ip)
        self.assertEqual(response["Location"], "/my-page/")


class LogoutAndHeaderTests(TestCase):
    def setUp(self):
        self.user = member("header@example.org")

    def top_menu(self, client):
        return re.search(r'<ul id="topMenu">.*?</ul>', client.get("/").content.decode()).group(0)

    def test_header_follows_login_state(self):
        self.assertEqual(
            self.top_menu(self.client),
            '<ul id="topMenu"><li><a href="/my-page/">마이페이지</a></li>'
            '<li><a href="/my-page/?redirect_to=http%3A%2F%2Ftestserver%2Fmy-page%2F">로그인</a></li>'
            '<li><a href="/join/">회원가입</a></li></ul>',
        )
        self.client.force_login(self.user)
        menu = self.top_menu(self.client)
        token = self.client.session["hpc_logout_token"]
        self.assertEqual(menu, '<ul id="topMenu"><li><a href="/my-page/">마이페이지</a></li>'
                               f'<li><a href="/logout/?token={token}">로그아웃</a></li></ul>')
        staff = Client()
        staff.force_login(member("header-staff@example.org", is_staff=True))
        self.assertIn('<li><a href="/manage/">관리자</a></li><li><a href="/logout/?token=', self.top_menu(staff))

    def test_logout_link_ends_session_and_goes_home(self):
        self.client.force_login(self.user)
        href = re.search(r'href="(/logout/\?token=[^"]+)">로그아웃', self.client.get("/").content.decode()).group(1)
        response = self.client.get(href)
        self.assertEqual((response.status_code, response["Location"]), (302, "/"))
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertIn(">로그인</a>", self.top_menu(self.client))

    def test_logout_without_or_with_wrong_token_asks_first(self):
        self.client.force_login(self.user)
        self.client.get("/")  # 확인값을 만든다
        for url in ("/logout/", "/logout/?token=wrong", "/logout/?token="):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, '<form method="post" action="/logout/">')
            self.assertIn("_auth_user_id", self.client.session)  # 아직 로그인 상태
        # 다른 사람의 확인값으로도 안 된다.
        other = Client()
        other.force_login(member("other-token@example.org"))
        other.get("/")
        self.assertEqual(self.client.get("/logout/?token=" + other.session["hpc_logout_token"]).status_code, 200)
        self.assertIn("_auth_user_id", self.client.session)
        response = self.client.post("/logout/")
        self.assertEqual((response.status_code, response["Location"]), (302, "/"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_logout_when_not_logged_in_goes_home(self):
        self.assertEqual(self.client.get("/logout/")["Location"], "/")


class MyPageTests(TestCase):
    def setUp(self):
        self.user = member("mypage@example.org")
        self.client.force_login(self.user)

    def test_sections(self):
        response = self.client.get("/my-page/")
        self.assertEqual(response["Cache-Control"], NO_CACHE)
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")
        html = response.content.decode()
        order = ["account-summary", "<h2>나의 신청 내역</h2>", "표시할 신청 내역이 없습니다.",
                 "<h2>나의 교육 이력</h2>", "<hr><h2>회원 탈퇴</h2>", 'href="/withdrawal/"']
        positions = [html.index(part) for part in order]
        self.assertEqual(positions, sorted(positions))
        # 「이용자 지원」 칸(FAQ·Q&A·이용 수칙 단추)은 2026-11-26 사이트 보완 5번에서 지웠다
        self.assertNotIn("<h2>이용자 지원</h2>", html)
        self.assertNotIn("intro-panel", html)
        self.assertIn('</span></div></div><h2>나의 신청 내역</h2>', html)  # 계정 요약 바로 다음
        self.assertIn('<td colspan="6" class="empty-state">표시할 신청 내역이 없습니다.<br>'
                      "<small>이용신청에서 작성 내용을 저장하면 이곳에서 확인할 수 있습니다.</small></td>", html)
        self.assertIn("총 <strong>0</strong>건 · 본인 신청 목록", html)
        self.assertNotIn("M6", html)  # 내 Q&A 질문 자리는 템플릿 주석뿐이다
        self.assertNotIn("hpc-member-login-css", html)

    def test_forum_section_only_when_forum_is_on(self):
        self.assertNotContains(self.client.get("/my-page/"), "이용자 포럼")
        with override_settings(HPC_FORUM_ENABLED=True):
            response = self.client.get("/my-page/")
        self.assertContains(response, "<h2>이용자 포럼</h2><p>신청이 선정·이용 승인되면 포럼을 이용할 수 있습니다.</p>"
                                      '<a class="button secondary" href="/forum/">이용자 포럼 →</a>')

    def test_every_post_is_refused(self):
        for data in ({}, {"op": "save"}, {"op": "delete", "id": "1"}):
            response = self.client.post("/my-page/", data)
            self.assertEqual(response.status_code, 400)
            self.assertContains(response, '<p class="error" role="alert">이 화면에서 처리할 수 없는 요청입니다.</p>', status_code=400)

    def test_anonymous_post_shows_the_panel(self):
        # 비로그인이 보낸 POST는 지금 사이트처럼 아무 일도 하지 않고 로그인 패널을 그린다.
        response = Client().post("/my-page/", {"op": "save"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'section class="hpc-member-login"')

    def test_unverified_member_is_moved_before_the_post_check(self):
        client = Client()
        client.force_login(member("mypage-unverified@example.org", verified=False))
        response = client.post("/my-page/", {"op": "save"})
        self.assertEqual((response.status_code, response["Location"]), (302, "/join/"))

    def test_changed_email_makes_member_unverified_again(self):
        self.user.email = "changed@example.org"
        self.user.save()
        self.assertEqual(self.client.get("/my-page/")["Location"], "/join/")


class MemberRequiredTests(TestCase):
    """회원 전용 화면에 붙이는 데코레이터(이용신청·신청현황·Q&A 글쓰기가 쓸 것)."""

    def setUp(self):
        self.view = member_required(lambda request: HttpResponse("ok"))
        self.factory = RequestFactory()

    def call(self, user, path="/application/?view=apply&id=3"):
        from django.contrib.auth.models import AnonymousUser

        request = self.factory.get(path)
        request.user = user or AnonymousUser()
        return self.view(request)

    def test_anonymous_goes_to_login_panel_with_return_address(self):
        response = self.call(None)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"],
                         "/my-page/?redirect_to=http%3A%2F%2Ftestserver%2Fapplication%2F%3Fview%3Dapply%26id%3D3")
        self.assertEqual(response["Cache-Control"], NO_CACHE)

    def test_unverified_goes_to_join(self):
        response = self.call(member("gate-unverified@example.org", verified=False))
        self.assertEqual((response.status_code, response["Location"]), (302, "/join/"))

    def test_verified_and_staff_pass(self):
        self.assertEqual(self.call(member("gate-member@example.org")).content, b"ok")
        self.assertEqual(self.call(member("gate-staff@example.org", verified=False, is_staff=True)).content, b"ok")


class IpBlockTests(TestCase):
    def setUp(self):
        IpRule.objects.create(kind=IpRule.BLOCK, network="203.0.113.0/24", reason="시험")
        self.blocked = "203.0.113.9"
        self.user = member("blocked@example.org")

    def test_blocked_ip_cannot_write(self):
        posts = [
            ("/login/", {"log": self.user.email, "pwd": PW}),
            ("/join/", {"op": "request", "email": "x@example.org", "agree": "yes"}),
            ("/password-reset/", {"email": self.user.email}),
            ("/my-page/", {}),
            ("/no-such-page/", {}),
        ]
        for path, data in posts:
            with self.subTest(path=path):
                response = self.client.post(path, data, REMOTE_ADDR=self.blocked)
                self.assertEqual(response.status_code, 403)
                html = response.content.decode()
                self.assertIn(BLOCKED_MESSAGE, html)
                self.assertNotIn('id="header"', html)  # 공통 틀 없이
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(mail.outbox, [])
        # 2026-11-26: GET·HEAD·POST 밖의 메서드는 누구에게나 405(뷰·차단 검사까지 가지 않는다).
        self.assertEqual(self.client.put("/my-page/", REMOTE_ADDR=self.blocked).status_code, 405)
        self.assertEqual(self.client.delete("/", REMOTE_ADDR=self.blocked).status_code, 405)

    def test_blocked_ip_can_read(self):
        for path in ("/", "/my-page/", "/join/", "/password-reset/"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path, REMOTE_ADDR=self.blocked).status_code, 200)

    def test_other_ip_and_allow_list_and_expired_rule(self):
        response = self.client.post("/login/", {"log": self.user.email, "pwd": PW}, REMOTE_ADDR="198.51.100.200")
        self.assertEqual(response["Location"], "/my-page/")
        IpRule.objects.create(kind=IpRule.ALLOW, network=self.blocked, reason="시험")
        response = Client().post("/login/", {"log": self.user.email, "pwd": PW}, REMOTE_ADDR=self.blocked)
        self.assertEqual(response["Location"], "/my-page/")
        IpRule.objects.all().delete()
        IpRule.objects.create(kind=IpRule.BLOCK, network=self.blocked, reason="시험", expires=timezone.now() - timedelta(minutes=1))
        response = Client().post("/login/", {"log": self.user.email, "pwd": PW}, REMOTE_ADDR=self.blocked)
        self.assertEqual(response["Location"], "/my-page/")

    def test_block_comes_before_csrf_check(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post("/login/", {"log": self.user.email, "pwd": PW}, REMOTE_ADDR=self.blocked)
        self.assertContains(response, BLOCKED_MESSAGE, status_code=403)


class PasswordResetTests(FrozenLimitClock, TestCase):
    def setUp(self):
        super().setUp()
        self.user = member("reset@example.org")

    def request_reset(self, email="reset@example.org", ip=None, client=None):
        return (client or self.client).post("/password-reset/", {"email": email}, REMOTE_ADDR=ip or new_ip())

    def reset_link(self):
        return re.search(r"http://testserver(/password-reset/confirm/[^/\s]+/[^/\s]+/)", mail.outbox[-1].body).group(1)

    def test_mail_wording(self):
        response = self.request_reset("Reset@Example.org")
        self.assertEqual((response.status_code, response["Location"]), (302, "/password-reset/done/"))
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["reset@example.org"])
        self.assertEqual(message.subject, "[슈퍼컴퓨팅센터] 비밀번호 재설정 안내")
        link = "http://testserver" + self.reset_link()
        self.assertEqual(
            message.body,
            "슈퍼컴퓨팅센터 비밀번호 재설정 안내\n\n"
            "아래 링크를 열고 사이트에서 새 비밀번호를 설정해 주세요.\n"
            f"{link}\n\n"
            "유효시간은 30분이며 한 번만 사용할 수 있습니다.\n"
            "직접 요청하지 않았다면 이 메일을 무시해 주세요. 비밀번호는 변경되지 않았습니다.\n"
            "비밀번호나 신청서 내용을 메일로 보내지 마세요.",
        )
        self.assertEqual(message.alternatives, [])  # 일반 글만

    def test_unknown_email_gets_the_same_screen_and_no_mail(self):
        known = self.request_reset()
        unknown = self.request_reset("nobody@example.org")
        self.assertEqual((known.status_code, known["Location"]), (unknown.status_code, unknown["Location"]))
        self.assertEqual(len(mail.outbox), 1)
        done = self.client.get("/password-reset/done/")
        self.assertContains(done, copy.NEW_RESET_SENT)
        self.assertEqual(done["X-Robots-Tag"], "noindex, nofollow")

    def test_request_limits(self):
        ip = new_ip()
        self.assertEqual(self.request_reset(ip=ip).status_code, 302)
        again = self.request_reset(ip=ip)  # 같은 이메일 60초에 1회
        self.assertContains(again, "재발송은 60초 후 다시 시도해 주세요.", status_code=400)
        # 없는 이메일도 똑같이 센다(계정이 있는지 드러나지 않게)
        self.assertEqual(self.request_reset("ghost@example.org", ip=ip).status_code, 302)
        self.assertContains(self.request_reset("ghost@example.org", ip=ip), "재발송은 60초 후 다시 시도해 주세요.", status_code=400)
        self.assertEqual(len(mail.outbox), 1)
        # IP 시간당 20회
        ip = new_ip()
        for n in range(20):
            self.assertEqual(self.request_reset(f"many-{n}@example.org", ip=ip).status_code, 302)
        self.assertContains(self.request_reset("many-20@example.org", ip=ip), "요청이 많습니다. 잠시 후 다시 시도해 주세요.", status_code=400)

    def test_email_hourly_limit(self):
        key = keys.email_key("reset@example.org")
        for n in range(5):
            # 60초 제한에 걸리지 않게 분 단위 통만 지우고 시간 단위 통은 둔다.
            self.assertEqual(self.request_reset().status_code, 302, n)
            self._drop_minute_buckets(key)
        response = self.request_reset()
        self.assertContains(response, "이 이메일의 시간당 발송 요청 한도에 도달했습니다. 한 시간 후 다시 시도해 주세요.", status_code=400)
        self.assertEqual(len(mail.outbox), 5)

    def _drop_minute_buckets(self, key):
        RateBucket.objects.filter(bucket=keys.scoped_key("limit", "reset-email-minute", key, self.limit_now // 60)).delete()

    def test_invalid_email_is_refused_on_the_form(self):
        response = self.request_reset("not-an-email")
        self.assertContains(response, "올바른 이메일 주소를 입력해 주세요.", status_code=400)
        self.assertEqual(mail.outbox, [])

    def test_set_new_password_with_site_rule(self):
        self.request_reset()
        response = self.client.get(self.reset_link())
        self.assertEqual(response.status_code, 302)  # Django가 토큰을 세션에 담고 주소에서 뺀다
        form_url = response["Location"]
        self.assertNotIn(self.reset_link().rstrip("/").split("/")[-1], form_url)
        page = self.client.get(form_url)
        self.assertContains(page, 'name="new_password1" id="pass1" minlength="15" maxlength="128"')
        self.assertEqual(page["Referrer-Policy"], "same-origin")
        rule = "비밀번호는 15~128자로 입력하고 확인란과 같게 입력해 주세요. 긴 문장도 사용할 수 있습니다."
        for first, second in (("short", "short"), ("가" * 129, "가" * 129), ("new long passphrase here", "new long passphrase HERE"), ("", "")):
            response = self.client.post(form_url, {"new_password1": first, "new_password2": second})
            self.assertContains(response, f'<div id="login_error" role="alert">{rule}</div>', status_code=400)
        new = "new long passphrase here"
        response = self.client.post(form_url, {"new_password1": new, "new_password2": new})
        self.assertEqual((response.status_code, response["Location"]), (302, "/password-reset/complete/"))
        self.assertContains(self.client.get("/password-reset/complete/"), copy.NEW_RESET_COMPLETE)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(new))
        self.assertNotIn("_auth_user_id", self.client.session)  # 자동 로그인 없음
        # 쓴 링크는 다시 못 쓴다
        again = Client().get(self.reset_link())
        self.assertContains(again, copy.NEW_RESET_BAD_LINK)
        self.assertNotContains(again, "<form")
        # 새 비밀번호로 로그인된다
        self.assertEqual(Client().post("/login/", {"log": self.user.email, "pwd": new}, REMOTE_ADDR=new_ip())["Location"], "/my-page/")

    def test_link_expires_after_30_minutes(self):
        from django.conf import settings
        from django.contrib.auth.tokens import default_token_generator
        from unittest import mock

        self.assertEqual(settings.PASSWORD_RESET_TIMEOUT, 1800)
        self.request_reset()
        link = self.reset_link()
        from datetime import datetime

        for minutes, valid in ((29, True), (31, False)):
            with mock.patch.object(type(default_token_generator), "_now", return_value=datetime.now() + timedelta(minutes=minutes)):
                response = Client().get(link)
            self.assertEqual(response.status_code, 302 if valid else 200, minutes)
        with mock.patch.object(type(default_token_generator), "_now", return_value=datetime.now() + timedelta(minutes=31)):
            response = Client().get(link)
        self.assertContains(response, copy.NEW_RESET_BAD_LINK)

    def test_screens_use_auth_design(self):
        page = self.client.get("/password-reset/")
        # 2026-11-26(P026): 사이트 틀(맨 위·맨 아래 고지, 왼쪽 메뉴) 안에 마이페이지 로그인 칸과 같은 카드로 그린다.
        self.assertContains(page, '<body class="page-template-default page hpc-member-auth-page hpc-portal">')
        self.assertContains(page, "accounts/member-auth.css")
        self.assertNotContains(page, "theme/auth.css")
        self.assertContains(page, '<h1 id="title">비밀번호 찾기</h1>')
        self.assertContains(page, '<p class="hpc-member-lead">비밀번호를 잊으셨나요? 가입한 이메일로 비밀번호 재설정 안내를 받으세요.</p>')
        self.assertEqual(page["Cache-Control"], NO_CACHE)


class WithdrawalTests(FrozenLimitClock, TestCase):
    def setUp(self):
        super().setUp()
        self.user = member("leave@example.org")
        self.client.force_login(self.user)

    def test_screen_has_member_screen_headers(self):
        """다른 회원 화면과 같은 머리글(2026-11-27 최종 점검 C5). 화면은 인라인 style과 같은 사이트 폼만 쓴다."""
        for mode, header in (("enforce", "Content-Security-Policy"), ("report", "Content-Security-Policy-Report-Only")):
            with self.subTest(mode=mode), override_settings(HPC_CSP_MODE=mode):
                response = self.client.get("/withdrawal/")
                self.assertEqual(response["X-Frame-Options"], "DENY")
                self.assertEqual(response["Referrer-Policy"], "same-origin")  # no-referrer면 폼이 CSRF 출처 검사에 걸린다
                policy = response[header]
                self.assertIn("default-src 'none'", policy)
                self.assertIn("form-action 'self'", policy)
                self.assertIn("style-src 'self' 'unsafe-inline'", policy)
                html = response.content.decode()
                self.assertNotIn("<script", html)
                self.assertIn('<form method="post" action="/withdrawal/">', html)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)
        page = csrf_client.get("/withdrawal/", secure=True)
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode()).group(1)
        # 같은 사이트 리퍼러(same-origin이 보내는 값)로 HTTPS 폼 전송이 통과해 탈퇴가 끝난다
        response = csrf_client.post("/withdrawal/", {"csrfmiddlewaretoken": token, "current_password": PW, "erase_confirm": "yes"},
                                    secure=True, HTTP_REFERER="https://testserver/withdrawal/", HTTP_ORIGIN="https://testserver")
        self.assertEqual(response.status_code, 200)
        self.assertIn("<h2>탈퇴가 완료되었습니다.</h2>", response.content.decode())
        self.assertEqual(response["X-Frame-Options"], "DENY")

    def test_screen_wording_follows_new_rule(self):
        response = self.client.get("/withdrawal/")
        self.assertEqual(response["Cache-Control"], NO_CACHE)
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")
        html = response.content.decode()
        self.assertNotIn('id="header"', html)  # 단독 화면
        for part in (copy.NEW_WITHDRAWAL_INTRO, copy.NEW_WITHDRAWAL_SCOPE, copy.NEW_WITHDRAWAL_IRREVERSIBLE,
                     "현재 비밀번호", "위 삭제 범위와 복구 불가 안내를 확인했으며 회원 탈퇴에 동의합니다.", "메인으로 돌아가기"):
            self.assertIn(part, html)
        # 옛 규칙의 표현(대기·예약 작업·바로 삭제되는 신청서)이 남아 있지 않다
        for old in ("보관 유예", "K8", "정기 작업", "5분 이내", "탈퇴 요청이 접수", "신청서, 서명 첨부파일, 생성 문서와 본인 문의·답변이 삭제"):
            self.assertNotIn(old, html)
        # 네 가지(P005·P007·P009): 계정은 바로 닫힘 / 회원 정보 1년 / 신청 기록은 「탈퇴자」 표시로 남고 제출하면 보관 자료로 옮겨 3년,
        # 결과가 난 신청의 내용은 회차가 끝나면 삭제 / 되돌릴 수 없음
        for part in ("계정은 바로 닫히고 다시 로그인할 수 없습니다", "탈퇴한 날부터 1년 동안 보관한 뒤 삭제", "「탈퇴자」로 표시",
                     "서명본을 제출하면 센터 보관 자료로 옮겨 3년 동안 보관하며", "해당 접수 회차가 끝나면 사이트에서 삭제합니다"
                     "(접수번호와 처리 상태 기록은 남습니다)", "탈퇴는 되돌릴 수 없습니다"):
            self.assertIn(part, html)

    def test_withdraw_closes_account_and_ends_every_session(self):
        other = Client()  # 같은 계정의 다른 브라우저
        other.force_login(self.user)
        bystander = Client()
        bystander.force_login(member("stay@example.org"))
        response = self.client.post("/withdrawal/", {"current_password": PW, "erase_confirm": "yes"})
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("<h2>탈퇴가 완료되었습니다.</h2>", html)
        self.assertIn(copy.NEW_WITHDRAWAL_DONE_BODY, html)
        self.assertNotIn("<form", html)
        self.user.refresh_from_db()  # 계정은 지우지 않고 바로 닫는다(D040). 회원 정보는 1년 뒤 지운다.
        self.assertIsNotNone(self.user.withdrawn_at)
        self.assertFalse(self.user.is_active)
        self.assertFalse(self.user.has_usable_password())
        self.assertEqual(self.user.display_name, "탈퇴자")
        self.assertEqual(self.user.email, "leave@example.org")
        self.assertNotIn("_auth_user_id", self.client.session)
        for client in (self.client, other):  # 세션이 끊겨 로그인 패널이 나온다
            self.assertContains(client.get("/my-page/"), "hpc-member-login")
        self.assertEqual(bystander.get("/my-page/").status_code, 200)
        self.assertNotContains(bystander.get("/my-page/"), 'section class="hpc-member-login"')
        self.assertEqual(Session.objects.count(), 1 + sum(1 for c in (self.client, other) if c.session.session_key and
                                                          Session.objects.filter(pk=c.session.session_key).exists()))
        # 같은 이메일로 다시 로그인할 수 없고, 비밀번호 재설정 메일도 가지 않는다
        retry = Client().post("/login/", {"log": "leave@example.org", "pwd": PW}, REMOTE_ADDR=new_ip())
        self.assertEqual(retry["Location"], "/my-page/?login_status=failed")
        by_name = Client().post("/login/", {"log": self.user.username, "pwd": PW}, REMOTE_ADDR=new_ip())
        self.assertEqual(by_name["Location"], "/my-page/?login_status=failed")
        Client().post("/password-reset/", {"email": "leave@example.org"}, REMOTE_ADDR=new_ip())
        self.assertEqual(mail.outbox, [])
        # 같은 이메일로 다시 가입을 시작할 수 있다(인증 메일이 간다)
        again = Client().post("/join/", {"op": "request", "email": "leave@example.org", "agree": "yes"}, REMOTE_ADDR=new_ip())
        self.assertEqual(again.status_code, 200)
        self.assertEqual([m.subject for m in mail.outbox], ["[슈퍼컴퓨팅센터] 회원가입 이메일 인증"])

    def test_refusals_are_400_with_rule_wording(self):
        cases = [
            ({"current_password": PW}, "삭제 범위와 복구 불가 안내에 동의해 주세요."),
            ({"current_password": "wrong password wrong", "erase_confirm": "yes"}, "현재 비밀번호가 일치하지 않습니다."),
            ({"erase_confirm": "yes"}, "현재 비밀번호가 일치하지 않습니다."),
        ]
        for data, message in cases:
            with self.subTest(data=data):
                response = self.client.post("/withdrawal/", data)
                self.assertContains(response, f'<p class="error" role="alert">{message}</p>', status_code=400)
                self.assertContains(response, "<form", status_code=400)  # 다시 시도할 수 있다
        self.user.refresh_from_db()
        self.assertIsNone(self.user.withdrawn_at)
        self.assertIn("_auth_user_id", self.client.session)

    def test_password_attempts_are_limited(self):
        data = {"current_password": "wrong password wrong", "erase_confirm": "yes"}
        for _ in range(5):
            self.client.post("/withdrawal/", data)
        response = self.client.post("/withdrawal/", {"current_password": PW, "erase_confirm": "yes"})
        self.assertContains(response, "확인 시도가 많습니다. 15분 뒤 다시 시도해 주세요.", status_code=400)
        self.user.refresh_from_db()
        self.assertIsNone(self.user.withdrawn_at)

    def test_blocker_from_another_app_stops_withdrawal(self):
        from accounts import withdrawal

        reason = "진행 중인 신청이 있어 탈퇴할 수 없습니다."
        withdrawal.blockers.append(lambda user: reason)
        try:
            page = self.client.get("/withdrawal/")
            self.assertContains(page, f"<p>{reason}</p>")
            self.assertNotContains(page, "<form")
            response = self.client.post("/withdrawal/", {"current_password": PW, "erase_confirm": "yes"})
            self.assertContains(response, reason, status_code=400)
        finally:
            withdrawal.blockers.pop()
        self.user.refresh_from_db()
        self.assertIsNone(self.user.withdrawn_at)


class CsrfTests(TestCase):
    """CSRF 값이 없는 POST는 거절한다(Django 기본 보호). 문구는 지금 사이트의 「화면이 만료되었습니다…」."""

    def setUp(self):
        self.user = member("csrf@example.org")
        self.client = Client(enforce_csrf_checks=True)

    def test_posts_without_token_are_refused(self):
        posts = [
            ("/join/", {"op": "request", "email": "csrf-new@example.org", "agree": "yes"}),
            ("/login/", {"log": self.user.email, "pwd": PW}),
            ("/password-reset/", {"email": self.user.email}),
        ]
        for path, data in posts:
            with self.subTest(path=path):
                response = self.client.post(path, data, REMOTE_ADDR=new_ip())
                self.assertContains(response, EXPIRED, status_code=403)
        self.assertEqual(mail.outbox, [])
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(PendingSignup.objects.count(), 0)

    def test_logged_in_posts_without_token_are_refused(self):
        self.client.force_login(self.user)
        for path, data in (("/withdrawal/", {"current_password": PW, "erase_confirm": "yes"}), ("/logout/", {}), ("/my-page/", {})):
            with self.subTest(path=path):
                self.assertContains(self.client.post(path, data), EXPIRED, status_code=403)
        self.user.refresh_from_db()
        self.assertIsNone(self.user.withdrawn_at)
        self.assertIn("_auth_user_id", self.client.session)

    def test_join_failure_keeps_the_join_screen(self):
        response = self.client.post("/join/", {"op": "request", "email": "x@example.org", "agree": "yes"})
        self.assertContains(response, f'<p class="error" role="alert">{EXPIRED}</p>', status_code=403)
        self.assertContains(response, '<form method="post" action="/join/">', status_code=403)
        self.assertEqual(response["X-Frame-Options"], "DENY")

    def test_browser_origin_header_is_checked(self):
        # 브라우저는 폼을 보낼 때 Origin을 붙인다. no-referrer 화면에서는 "null"이 와서 거절된다(그래서 가입 화면은 same-origin).
        page = self.client.get("/join/").content.decode()
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page).group(1)
        data = {"op": "request", "email": "origin@example.org", "agree": "yes", "csrfmiddlewaretoken": token}
        self.assertEqual(self.client.post("/join/", data, REMOTE_ADDR=new_ip(), HTTP_ORIGIN="null").status_code, 403)
        self.assertEqual(self.client.post("/join/", data, REMOTE_ADDR=new_ip(), HTTP_ORIGIN="https://evil.example.org").status_code, 403)
        self.assertEqual(self.client.post("/join/", data, REMOTE_ADDR=new_ip(), HTTP_ORIGIN="http://testserver").status_code, 200)

    def test_post_with_token_passes(self):
        page = self.client.get("/my-page/").content.decode()
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page).group(1)
        response = self.client.post("/login/", {"log": self.user.email, "pwd": PW, "csrfmiddlewaretoken": token},
                                    REMOTE_ADDR=new_ip())
        self.assertEqual(response["Location"], "/my-page/")


class CleanupCommandTests(TestCase):
    def test_hpc_cleanup_removes_expired_rows_and_old_withdrawn_members(self):
        now = timezone.now()
        PendingSignup.objects.create(email="old@example.org", email_key="a" * 64, token_hash="b" * 64,
                                     expires=now - timedelta(minutes=1), created=now - timedelta(minutes=31))
        PendingSignup.objects.create(email="new@example.org", email_key="c" * 64, token_hash="d" * 64,
                                     expires=now + timedelta(minutes=10), created=now)
        RateBucket.objects.create(bucket="e" * 64, hits=1, expires=now - timedelta(seconds=1))
        LoginLock.objects.create(key="f" * 64, kind="pair", fails=1, last_fail=now - timedelta(days=3))
        old = member("left-long-ago@example.org")
        recent = member("left-recently@example.org")
        User.objects.filter(pk=old.pk).update(withdrawn_at=now - timedelta(days=366), is_active=False)
        User.objects.filter(pk=recent.pk).update(withdrawn_at=now - timedelta(days=364), is_active=False)
        out = StringIO()
        call_command("hpc_cleanup", stdout=out)
        self.assertEqual(out.getvalue().strip(), "정리: 가입 대기 1행, 횟수 제한 1행, 로그인 실패 기록 1행, 탈퇴 1년 지난 회원 정보 1건")
        self.assertEqual(list(User.objects.values_list("email", flat=True)), ["left-recently@example.org"])  # D040
        self.assertEqual(list(PendingSignup.objects.values_list("email", flat=True)), ["new@example.org"])
        self.assertEqual((RateBucket.objects.count(), LoginLock.objects.count()), (0, 0))


class WordingTests(TestCase):
    def test_no_forbidden_names_on_member_screens(self):
        user = member("words@example.org")
        pages = [self.client.get(p).content.decode() for p in ("/join/", "/my-page/", "/password-reset/", "/password-reset/done/")]
        self.client.force_login(user)
        pages += [self.client.get(p).content.decode() for p in ("/join/", "/my-page/", "/withdrawal/", "/logout/")]
        for html in pages:
            for word in ("mobaxterm", "moba", "mobatek"):
                self.assertNotIn(word, html.lower())
