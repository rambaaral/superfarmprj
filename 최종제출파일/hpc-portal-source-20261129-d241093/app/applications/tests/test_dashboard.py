"""관리 화면 첫 쪽의 운영 대시보드(결정 P021): 역할마다 보이는 숫자와 메뉴가 정해져 있고, 역할 밖의 것은 응답에 없다.

- 심사 담당: 심사 대기, 보완·철회 요청 + 신청현황·알림 기록
- 내용 담당: 답변 대기 Q&A + 글·문의 메뉴
- 사이트 관리자: 위 전부 + 신청서 보관·예약 작업·AI 챗봇 사용량·운영 경고 + 회원·권한·시스템 메뉴
- 역할 없는 담당자 계정: 아무것도 없다. 일반 회원: 관리 화면에 들어오지 못한다.
화면만 바꾼 것이다 — 대시보드는 읽기만 하고, 값은 자동 이스케이프된다.
"""
import re
from datetime import datetime, timezone

from django.utils import timezone as dj_timezone

from applications import dashboard
from applications.models import Application, Archive, Setting
from chat import service as chat_service
from chat.models import Usage
from qna.models import HIDDEN, Question
from core import assets

from .test_manage import ManageBase

REVIEW_KPIS, EDITOR_KPIS, ADMIN_KPIS = {"review", "requests"}, {"qna"}, {"archive", "cron", "chat"}
ADMIN_ONLY_LINKS = ["/manage/hpc/bulk-mail/", "/manage/hpc/archive/", "/manage/hpc/operations/", "/manage/hpc/intake-round/", "/manage/hpc/templates/",
                    "/manage/hpc/notify-settings/", "/manage/hpc/app-settings/", "/manage/accounts/user/", "/manage/accounts/iprule/",
                    "/manage/forum/forumsuspension/", "/manage/chat/usage/", "/manage/hpc/mail/"]
REVIEW_LINKS = ["/application-status/", "/manage/hpc/notice-log/"]
CONTENT_LINKS = ["/manage/content/notice/", "/manage/content/faq/", "/manage/content/faqcategory/", "/manage/qna/question/", "/manage/forum/forumpost/"]


def kpis(html):
    return set(re.findall(r'data-kpi="([a-z]+)"', html))


def value(html, key):
    return re.search(r'data-kpi="%s".*?<span class="hpc-kpi-value">([^<]*)' % key, html, re.S).group(1).strip()


class DashboardTests(ManageBase):
    def page(self, who):
        response = self.client_for(self.people[who]).get("/manage/")
        self.assertEqual(response.status_code, 200, who)
        return response.content.decode()

    def test_cards_and_links_by_role(self):
        expected = {
            "심사 담당": (REVIEW_KPIS, REVIEW_LINKS, CONTENT_LINKS + ADMIN_ONLY_LINKS),
            "내용 담당": (EDITOR_KPIS, CONTENT_LINKS, REVIEW_LINKS + ADMIN_ONLY_LINKS),
            "사이트 관리자": (REVIEW_KPIS | EDITOR_KPIS | ADMIN_KPIS, REVIEW_LINKS + CONTENT_LINKS + ADMIN_ONLY_LINKS, []),
            "superuser": (REVIEW_KPIS | EDITOR_KPIS | ADMIN_KPIS, REVIEW_LINKS + CONTENT_LINKS + ADMIN_ONLY_LINKS, []),
            "그룹 없는 is_staff": (set(), [], REVIEW_LINKS + CONTENT_LINKS + ADMIN_ONLY_LINKS),
        }
        for who, (cards, shown, hidden) in expected.items():
            with self.subTest(who=who):
                html = self.page(who)
                self.assertEqual(kpis(html), cards)
                for url in shown:
                    self.assertIn(f'href="{url}"', html)
                for url in hidden:
                    self.assertNotIn(f'href="{url}', html)
        self.assertIn("할 수 있는 일이 없습니다", self.page("그룹 없는 is_staff"))
        # 관리 화면의 모든 모델이 이름 붙은 묶음에 들어 있다(새 화면이 생기면 「그 밖」으로 떨어진다 — 2026-11-26 전수 점검에서 「FAQ 분류」가 그랬다)
        self.assertNotIn("<h3>그 밖</h3>", self.page("superuser"))
        html = self.page("내용 담당")
        self.assertLess(html.index("<h3>글·문의</h3>"), html.index('href="/manage/content/faqcategory/"'))

    def test_member_cannot_open_it(self):
        response = self.client_for(self.people["회원"]).get("/manage/")
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("hpc-kpi", self.client_for(None).get("/manage/", follow=True).content.decode())

    def test_section_titles_and_labels_stay_inside_the_role(self):
        reviewer, editor = self.page("심사 담당"), self.page("내용 담당")
        for text in ("답변 대기 Q&A", "신청서 보관", "예약 작업", "오늘 AI 챗봇", 'id="hpc-dash-system"', "회원·권한"):
            self.assertNotIn(text, reviewer)
        for text in ("심사 대기", "보완·철회 요청", "신청서 보관", "예약 작업", "오늘 AI 챗봇", 'id="hpc-dash-system"', "이용신청·심사", "회원·권한"):
            self.assertNotIn(text, editor)

    def test_review_numbers(self):
        self.build("submitted", project_no="PJ-D1")
        self.build("review", project_no="PJ-D2")
        self.build("committee", project_no="PJ-D3")
        self.build("needs_revision", project_no="PJ-D4")
        self.build("withdraw_requested", received=True, project_no="PJ-D5")
        self.build("selected", project_no="PJ-D6")
        self.build("draft", project_no="PJ-D7")
        html = self.page("심사 담당")
        self.assertEqual((value(html, "review"), value(html, "requests")), ("3", "2"))
        for state, count in (("submitted", 1), ("received", 0), ("review", 1), ("committee", 1), ("needs_revision", 1), ("withdraw_requested", 1)):
            self.assertRegex(html, r'<span class="hpc-badge hpc-state-%s">[^<]+ <b>%d</b></span>' % (state, count))
        self.assertIn('data-kpi="review" data-tone="attention"', html)
        Application.objects.all().delete()
        html = self.page("심사 담당")
        self.assertEqual((value(html, "review"), value(html, "requests")), ("0", "0"))
        self.assertNotIn('data-kpi="review" data-tone', html)

    def test_unanswered_questions(self):
        now = dj_timezone.now()

        def ask(title, **fields):
            Question.objects.create(author=None, author_name="가상 회원", title=title, body="본문", created=now, updated=now, **fields)

        ask("답변 없는 공개 글", secret=False)
        ask("답변 없는 비밀 글", secret=True)
        ask("답변한 글", secret=False, answer="답", answer_version=1)
        ask("숨긴 글", secret=False, status=HIDDEN)
        html = self.page("내용 담당")
        self.assertEqual(value(html, "qna"), "2")
        self.assertIn('href="/manage/qna/question/?status=unanswered"', html)
        self.assertNotIn("답변 없는 비밀 글", html)   # 숫자만 낸다. 글 제목은 내지 않는다

    def test_system_cards(self):
        app = self.build("selected", project_no="PJ-D8")
        other = self.build("rejected", project_no="PJ-D9")
        Archive.objects.all().delete()
        Archive.objects.create(app=app, state="waiting")
        Archive.objects.create(app=other, state="needs_admin")
        Usage.objects.create(day=chat_service.seoul_day(), calls=18, input_tokens=91000, output_tokens=2100, failures=1)
        html = self.page("사이트 관리자")
        self.assertEqual(value(html, "archive"), "1")
        self.assertIn("확인 필요 1건", html)
        self.assertIn('data-kpi="archive" data-tone="bad"', html)
        self.assertEqual(value(html, "chat"), "18")
        self.assertIn("/ 100건", html)
        self.assertIn("토큰 93,100 · 연결 실패 1", html)
        # 예약 작업: 성공 기록이 없으면 경고(띠 + 카드), 있으면 정상
        self.assertEqual(value(html, "cron"), "경고")
        self.assertIn('class="hpc-dash-warnings"', html)
        self.assertIn("5분 예약 작업(hpc_tick)", html)
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
        for name in ("tick", "hourly"):
            Setting.objects.update_or_create(key=f"ops_{name}_ok", defaults={"value": {"at": now}})
        html = self.page("사이트 관리자")
        self.assertEqual(value(html, "cron"), "정상")
        self.assertIn('data-kpi="cron" data-tone="ok"', html)
        self.assertIn("5분 작업 방금", html)
        self.assertNotIn("hpc-dash-warnings", html)
        # 경고 띠와 시스템 칸은 다른 역할에게 가지 않는다
        Setting.objects.filter(key__startswith="ops_").delete()
        for who in ("심사 담당", "내용 담당"):
            self.assertNotIn("hpc-dash-warnings", self.page(who))

    def test_build_gives_nothing_outside_the_role(self):
        """템플릿으로 넘어가는 값 자체에 역할 밖의 것이 없다."""
        data = dashboard.build(self.people["심사 담당"], [])
        self.assertEqual(({card["key"] for card in data["todo"]}, data["system"], data["warnings"]), (REVIEW_KPIS, [], []))
        data = dashboard.build(self.people["내용 담당"], [])
        self.assertEqual(({card["key"] for card in data["todo"]}, data["system"], data["warnings"], data["groups"]), (EDITOR_KPIS, [], [], []))
        data = dashboard.build(self.people["그룹 없는 is_staff"], [])
        self.assertEqual(data, {"warnings": [], "todo": [], "system": [], "groups": []})
        data = dashboard.build(self.people["회원"], [])
        self.assertEqual(data, {"warnings": [], "todo": [], "system": [], "groups": []})

    def test_a_failing_card_does_not_break_the_page(self):
        from unittest import mock

        with mock.patch("applications.dashboard._archive_card", side_effect=RuntimeError("가상 오류")), self.assertLogs("applications.dashboard", level="ERROR"):
            html = self.page("사이트 관리자")
        self.assertEqual(kpis(html), REVIEW_KPIS | EDITOR_KPIS | {"cron", "chat"})

    def test_mailbox_card_only_when_configured_and_only_for_the_site_admin(self):
        from datetime import timedelta
        from django.test import override_settings
        from staffmail.models import MailMessage, MailSyncState

        self.assertNotIn("mail", kpis(self.page("사이트 관리자")))   # 메일함 설정이 없으면 칸이 없다
        now = dj_timezone.now()
        box = {"host": "mail.example.org", "user": "center@example.org", "password": "zz-not-real", "address": "center@example.org", "name": "가상 센터"}
        with override_settings(HPC_MAILBOX=box, DEBUG=False):
            MailSyncState.objects.create(folder="INBOX", uidvalidity=1, last_uid=2, last_ok=now - timedelta(minutes=3))
            for uid, seen in ((1, False), (2, True)):
                MailMessage.objects.create(direction="in", uidvalidity=1, uid=uid, subject="비밀 제목 ZZQ", from_addr="hong@example.org", date=now, created=now, seen=seen)
            html = self.page("사이트 관리자")
            self.assertEqual(value(html, "mail"), "1")
            self.assertIn("동기화 3분 전", html)
            self.assertIn('data-kpi="mail" data-tone="attention"', html)
            self.assertNotIn("비밀 제목 ZZQ", html)        # 숫자만 낸다
            self.assertNotIn("zz-not-real", html)
            for who in ("심사 담당", "내용 담당"):
                page = self.page(who)
                self.assertNotIn("mail", kpis(page))
                self.assertNotIn("/manage/hpc/mail/", page)
            MailSyncState.objects.update(last_ok=now - timedelta(hours=2), error_code="login_failed")
            html = self.page("사이트 관리자")
            self.assertIn('data-kpi="mail" data-tone="bad"', html)
            self.assertIn("담당자 메일함이", html)          # 경고 띠

    def test_theme_and_no_inline_code(self):
        html = self.page("사이트 관리자")
        self.assertIn(f'href="/static/theme/admin.css?v={assets.version()}"', html)
        self.assertIn(f'href="/static/theme/assets/fonts/pretendard-gov-dynamic-subset.css?v={assets.version()}"', html)
        self.assertIn("슈퍼컴퓨팅센터", html)
        self.assertNotIn("Django 관리", html)
        self.assertNotIn("dark_mode.css", html)
        self.assertIn("<strong>가상 담당자</strong>", html)                 # 임의 사용자명 대신 이름
        self.assertNotIn(self.admin.username, html)
        self.assertNotIn(" style=", html)
        self.assertNotIn("<style", html)
        self.assertNotRegex(html, r"<script(?![^>]*\bsrc=)")                 # 인라인 스크립트 없음
        self.assertNotRegex(html, r'(?:href|src)="https?://')               # 바깥 주소 없음
        # 이용신청 운영 화면도 인라인 스타일 없이 같은 CSS를 쓴다
        page = self.client_for(self.admin).get("/manage/hpc/operations/").content.decode()
        self.assertIn(f'href="/static/theme/admin.css?v={assets.version()}"', page)
        self.assertNotIn("<style", page)
        self.assertIn('class="hpc-manage wrap"', page)

    def test_dashboard_values_are_escaped(self):
        from accounts.models import User

        User.objects.filter(pk=self.admin.pk).update(name='<b>굵게</b><script>x()</script>')
        html = self.page("사이트 관리자")
        self.assertNotIn("<script>x()", html)
        self.assertIn("&lt;b&gt;굵게&lt;/b&gt;", html)
