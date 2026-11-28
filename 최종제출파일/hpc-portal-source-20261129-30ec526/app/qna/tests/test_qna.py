"""Q&A(M6) 시험: 비밀 질문 접근 차단 전수, 쓰기·수정·삭제 규칙, 답변(길이·잠금·판), 답변 메일, 횟수 제한, 탈퇴 연결, 마이페이지.

자료는 모두 가상 자료다(example.org).
"""
import json
import re
import time
from pathlib import Path

from django.core import mail
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts import withdrawal
from accounts.models import RateBucket
from applications import mailer
from applications.models import Mail
from applications.tests.base import member, role_member
from qna import access, service
from qna.models import HIDDEN, TRASH, VISIBLE, Question

TESTDATA = Path(__file__).resolve().parent / "testdata"
PASSWORD = "correct horse battery staple"
DENIED = "글을 볼 권한이 없거나 존재하지 않는 글입니다. 비공개 글은 작성자와 관리자만 볼 수 있습니다."
SUBJECT = "[슈퍼컴퓨팅센터] 문의에 답변이 등록되었습니다."


def question(author, title, *, secret=False, status=VISIBLE, answer="", body="가상 본문"):
    now = timezone.now()
    return Question.objects.create(author=author, author_name=author.display_name if author else "가상 글쓴이", title=title, body=body,
                                   secret=secret, status=status, answer=answer, answer_version=1 if answer else 0, created=now, updated=now)


class QnaTestCase(TestCase):
    def setUp(self):
        super().setUp()
        self.author = member("author@example.org", name="가상 글쓴이")
        self.other = member("other@example.org", name="다른 회원")
        self.content = role_member("content@example.org", "내용 담당")
        self.reviewer = role_member("reviewer@example.org", "심사 담당")
        self.admin = role_member("admin@example.org", "사이트 관리자")

    def as_(self, user):
        client = Client()
        if user is not None:
            client.force_login(user)
        return client

    def page(self, user, url):
        response = self.as_(user).get(url)
        return response.status_code, response.content.decode()


# ── 비밀 질문 접근 차단 전수 ─────────────────────────────────────────────

class AccessMatrixTests(QnaTestCase):
    """역할(비로그인·다른 회원·글쓴이·내용 담당·심사 담당·사이트 관리자) × 화면(목록, 상세, 게시판 검색, 사이트 검색, 마이페이지, 답변 화면)
    × 글(공개, 비밀, 숨김 공개, 숨김 비밀, 지운 글)."""

    def setUp(self):
        super().setUp()
        self.posts = {
            "공개": question(self.author, "표식공개글", answer="표식공개답변"),
            "비밀": question(self.author, "표식비밀글", secret=True, answer="표식비밀답변", body="표식비밀본문"),
            "숨김": question(self.author, "표식숨김글", status=HIDDEN, answer="표식숨김답변"),
            "숨김 비밀": question(self.author, "표식숨김비밀글", secret=True, status=HIDDEN),
            "지운 글": question(self.author, "표식지운글", status=TRASH),
        }
        self.people = {"비로그인": None, "다른 회원": self.other, "글쓴이": self.author, "내용 담당": self.content,
                       "심사 담당": self.reviewer, "사이트 관리자": self.admin}
        # 누가 무엇을 읽는가(기대값). 담당자는 지운 글만 빼고 전부, 글쓴이는 숨기지 않은 자기 글, 나머지는 숨기지 않은 공개 글.
        staff = {"공개", "비밀", "숨김", "숨김 비밀"}
        self.readable = {"비로그인": {"공개"}, "다른 회원": {"공개"}, "심사 담당": {"공개"}, "글쓴이": {"공개", "비밀"},
                         "내용 담당": staff, "사이트 관리자": staff}

    def test_matrix(self):
        checked = 0
        for who, user in self.people.items():
            client = self.as_(user)
            listing = client.get("/qna/").content.decode()
            searched = client.get("/qna/?mod=list&keyword=표식").content.decode()
            by_content = client.get("/qna/?mod=list&target=content&keyword=표식비밀본문").content.decode()
            site_search = client.get("/?s=표식").content.decode()
            my_page = client.get("/my-page/").content.decode() if user else ""
            for kind, post in self.posts.items():
                can = kind in self.readable[who]
                label = (who, kind)
                # 목록과 「전체 N」
                self.assertEqual(post.title in listing, can, label)
                # 게시판 안 검색(제목·내용)
                self.assertEqual(post.title in searched, can, label)
                # 상세: 못 보는 글은 없는 글과 똑같이 답한다(404, 같은 문구, 제목·본문·답변 없음)
                response = client.get(post.url)
                page = response.content.decode()
                self.assertEqual(response.status_code, 200 if can else 404, label)
                self.assertEqual(post.title in page, can, label)
                self.assertEqual(DENIED in page, not can, label)
                if post.answer:
                    self.assertEqual(post.answer in page, can, label)
                if not can:
                    self.assertIn("<title>Q&amp;A 게시판 - 슈퍼컴퓨팅센터</title>", page, label)
                    self.assertNotIn("hkb-answer", page, label)
                # 사이트 검색에는 Q&A 글이 아예 없다
                self.assertNotIn(post.title, site_search, label)
                # 마이페이지: 글쓴이 본인의 숨기지 않은 글만
                if user:
                    self.assertEqual(post.title in my_page, who == "글쓴이" and kind in ("공개", "비밀"), label)
                # 답변 화면(양식)은 담당자에게만, 볼 수 있는 글에서만
                self.assertEqual('name="answer_version"' in page, can and who in ("내용 담당", "사이트 관리자"), label)
                # 답변 저장 요청
                before = Question.objects.get(pk=post.pk).answer
                response = client.post("/qna/", {"op": "answer", "uid": post.pk, "answer_version": service.answer_hash(before),
                                                 "answer": f"{who}가 쓴 가상 답변"})
                after = Question.objects.get(pk=post.pk).answer
                if who in ("내용 담당", "사이트 관리자") and kind != "지운 글":
                    self.assertEqual((response.status_code, after), (302, f"{who}가 쓴 가상 답변"), label)
                    Question.objects.filter(pk=post.pk).update(answer=before)
                else:
                    self.assertEqual(after, before, label)
                    self.assertEqual(response.status_code, 403 if who not in ("내용 담당", "사이트 관리자") else 400, label)
                    self.assertNotIn(post.title, response.content.decode(), label)
                checked += 1
            # 「전체 N」은 그 사람에게 보이는 글 수다
            self.assertIn(f"전체 {len(self.readable[who])}\t", listing.replace("\n", "").replace("\t\t\t", "\t"), who)
            # 내용으로 찾아도 남의 비밀 글은 나오지 않는다
            self.assertEqual("표식비밀글" in by_content, "비밀" in self.readable[who], who)
        self.assertEqual(checked, 6 * 5)

    def test_previous_and_next_links_skip_what_the_reader_cannot_see(self):
        newest = question(self.author, "표식맨끝공개글")
        page = self.page(None, newest.url)[1]
        navi = page[page.index('<div class="hpc-board-document-navi">'):page.index('<div class="hpc-board-control">')]
        self.assertIn("표식공개글 [답변 완료]", navi)  # 사이의 비밀·숨김·지운 글은 건너뛴다
        for hidden in ("표식비밀글", "표식숨김글", "표식지운글"):
            self.assertNotIn(hidden, navi)
        page = self.page(self.author, newest.url)[1]
        self.assertIn("표식비밀글 [답변 완료]", page[page.index('<div class="hpc-board-document-navi">'):])

    def test_visible_queryset_and_can_read_agree(self):
        for who, user in self.people.items():
            ids = set(access.visible(user).values_list("pk", flat=True)) if user else set(access.visible(self.client.get("/").wsgi_request.user).values_list("pk", flat=True))
            actor = user if user else self.client.get("/").wsgi_request.user
            for kind, post in self.posts.items():
                self.assertEqual(post.pk in ids, access.can_read(actor, post), (who, kind))
                self.assertEqual(access.can_read(actor, post), kind in self.readable[who], (who, kind))
                self.assertEqual(access.readable(actor, post.pk) is not None, kind in self.readable[who], (who, kind))

    def test_staff_without_role_or_closed_accounts_are_ordinary_readers(self):
        plain = member("plain@example.org", verified=False)
        plain.is_staff = True
        plain.save()
        closed = role_member("closed@example.org", "내용 담당")
        closed.is_active = False
        closed.save()
        for user in (plain, closed):
            self.assertEqual(set(access.visible(user).values_list("title", flat=True)), {"표식공개글"})
            with self.assertRaises(service.Refused) as caught:
                service.save_answer(user, self.posts["공개"].pk, service.answer_hash("표식공개답변"), "가상 답변")
            self.assertEqual((caught.exception.status, caught.exception.message), (403, "관리자만 답변할 수 있습니다."))

    def test_admin_screen_is_for_content_editors_only(self):
        post = self.posts["비밀"]
        for who, user in self.people.items():
            client = self.as_(user)
            for url in ("/manage/qna/question/", f"/manage/qna/question/{post.pk}/change/"):
                response = client.get(url)
                if who in ("내용 담당", "사이트 관리자"):
                    self.assertEqual(response.status_code, 200, (who, url))
                else:
                    self.assertIn(response.status_code, (302, 403), (who, url))
                    self.assertNotIn("표식비밀글", response.content.decode(), (who, url))


# ── 화면 ────────────────────────────────────────────────────────────────

class ScreenTests(QnaTestCase):
    def test_list_markup_numbers_and_title_tags(self):
        first = question(self.author, "가상 첫 질문", answer="가상 답변")
        second = question(self.author, "가상 둘째 <질문>")
        Question.objects.filter(pk=first.pk).update(created=timezone.now() - timezone.timedelta(days=3), views=5)
        code, page = self.page(None, "/qna/")
        self.assertEqual(code, 200)
        rows = re.findall(r'<td class="hpc-board-list-uid">(\d+)</td>\s*<td class="hpc-board-list-title">\s*<a href="([^"]+)">\s*<div class="hpc-board-default-cut-strings">\s*(.*?)\s*<span', page, re.S)
        self.assertEqual(rows, [("2", f"/qna/?mod=document&amp;uid={second.pk}", "가상 둘째 &lt;질문&gt; [답변 대기]"),
                                ("1", f"/qna/?mod=document&amp;uid={first.pk}", "가상 첫 질문 [답변 완료]")])
        dates = re.findall(r'<td class="hpc-board-list-date">(.*?)</td>', page)
        self.assertRegex(dates[0], r"^\d{2}:\d{2}$")  # 오늘 쓴 글은 시각
        self.assertRegex(dates[1], r"^\d{4}\.\d{2}\.\d{2}$")
        # 표 머리글은 th다(QA 2026-11-26: td였다)
        self.assertEqual(re.findall(r'<th scope="col" class="hpc-board-list-[a-z]+">([^<]+)</th>', page), ["번호", "제목", "작성자", "작성일", "조회"])
        self.assertNotIn('<td class="hpc-board-list-uid">번호</td>', page)
        # 글 내용 점검 24번(2026-11-25): 위 안내 두 문단을 지웠다. 2026-11-26 UI 다듬기 1번: 모의 문의 문장도 지우고 보안 안내만 남김
        self.assertNotIn("공개 문의는 누구나 볼 수 있습니다.", page)
        self.assertNotIn("이용 방법이나 신청 과정에서 궁금한 내용을 문의해 주세요.", page)
        self.assertIn('<p class="notice-box hpc-qna-note" role="note">글에 비밀번호·인증코드·원자료(연구 데이터)·개인정보를 쓰지 마세요.</p>', page)
        self.assertNotIn("모의 문의", page)
        self.assertNotIn("글쓰기", page)  # 비로그인에게는 글쓰기 단추가 없다
        self.assertNotIn("추천", page)
        self.assertIn('<a href="/qna/?mod=editor" class="hpc-board-default-button-small">글쓰기</a>', self.page(self.other, "/qna/")[1])
        response = self.client.get("/qna/")
        self.assertEqual(response["Cache-Control"], "no-cache, must-revalidate, max-age=0, no-store, private")

    def test_list_pages_sort_and_search_targets(self):
        for i in range(23):
            question(self.author, f"쪽나눔 질문 {i:02d}")
        Question.objects.filter(title="쪽나눔 질문 03").update(views=99)
        question(self.other, "다른 사람 질문", body="찾을내용")
        page1 = self.page(None, "/qna/")[1]
        self.assertEqual(len(re.findall(r'<tr class="">', page1)), 10)
        self.assertIn('<li class="active"><a href="?pageid=1&amp;mod=list" aria-current="page">1</a></li><li><a href="?pageid=2&amp;mod=list">2</a></li>'
                      '<li><a href="?pageid=3&amp;mod=list">3</a></li>', page1)
        page3 = self.page(None, "/qna/?mod=list&pageid=3")[1]
        self.assertEqual(re.findall(r'<td class="hpc-board-list-uid">(\d+)</td>', page3), ["4", "3", "2", "1"])
        self.assertEqual(self.page(None, "/qna/?pageid=99")[0], 200)
        viewed = self.page(None, "/qna/?mod=list&sort=viewed")[1]
        self.assertIn("쪽나눔 질문 03", viewed[:viewed.index("</tr>", viewed.index("<tbody>"))])
        self.assertIn('<option value="viewed" selected>조회순</option>', viewed)
        for target, keyword, expected in (("", "찾을내용", 1), ("title", "찾을내용", 0), ("content", "찾을내용", 1),
                                          ("member_display", "다른 회원", 1), ("member_display", "가상 글쓴이", 23), ("title", "쪽나눔 질문 1", 10)):
            page = self.page(None, f"/qna/?mod=list&target={target}&keyword={keyword}")[1]
            self.assertIn(f"전체 {expected}\t", page.replace("\n", "").replace("\t\t\t", "\t"), (target, keyword))

    def test_document_shows_text_literally(self):
        post = question(self.author, "가상 <b>제목</b>", body="첫 줄 <script>alert(1)</script>\n둘째 줄 & 끝",
                        answer="답변 <b>굵게</b>\n같은 문단\n\n둘째 문단")
        Question.objects.filter(pk=post.pk).update(created=timezone.datetime(2026, 11, 2, 6, 57, tzinfo=timezone.get_current_timezone()))
        code, page = self.page(None, post.url)
        self.assertEqual(code, 200)
        self.assertIn("<h1>가상 &lt;b&gt;제목&lt;/b&gt; [답변 완료]</h1>", page)
        self.assertIn("첫 줄 &lt;script&gt;alert(1)&lt;/script&gt;<br />\n둘째 줄 &amp; 끝<section class=\"hkb-answer\"><h2>관리자 답변</h2>"
                      "<p>답변 &lt;b&gt;굵게&lt;/b&gt;<br />\n같은 문단</p>\n<p>둘째 문단</p>\n</section>", page)
        self.assertIn('<div class="detail-value">가상 글쓴이</div>', page)
        self.assertIn('<div class="detail-value">2026-11-02 06:57</div>', page)
        self.assertIn("<title>가상 &lt;b&gt;제목&lt;/b&gt; - 슈퍼컴퓨팅센터</title>", page)
        self.assertNotIn("answer_version", page)
        self.assertNotIn("글수정", page)
        waiting = question(self.author, "답 없는 가상 질문")
        self.assertIn('<section class="hkb-answer"><h2>관리자 답변</h2><p>답변을 기다리고 있습니다.</p></section>', self.page(None, waiting.url)[1])

    def test_secret_document_keeps_the_board_title_and_staff_author_is_masked(self):
        secret = question(self.author, "가상 비밀 제목", secret=True)
        page = self.page(self.author, secret.url)[1]
        self.assertIn("<h1>가상 비밀 제목 [답변 대기]</h1>", page)
        self.assertIn("<title>Q&amp;A 게시판 - 슈퍼컴퓨팅센터</title>", page)
        by_staff = question(self.content, "담당자가 쓴 가상 글")
        self.assertEqual(by_staff.author_name, "가상 담당자")
        for user in (None, self.other, self.content):
            page = self.page(user, by_staff.url)[1]
            self.assertIn('<div class="detail-value">센터 담당자</div>', page)
            self.assertNotIn(">가상 담당자<", page)
            self.assertIn('<td class="hpc-board-list-user">센터 담당자</td>', self.page(user, "/qna/")[1])

    def test_view_count_goes_up_once_per_visit(self):
        post = question(self.author, "가상 조회수 질문")
        client = Client()
        for _ in range(3):
            client.get(post.url)
        self.assertEqual(Question.objects.get(pk=post.pk).views, 1)
        Client().get(post.url)
        self.assertEqual(Question.objects.get(pk=post.pk).views, 2)
        secret = question(self.author, "가상 비밀", secret=True)
        Client().get(secret.url)
        self.assertEqual(Question.objects.get(pk=secret.pk).views, 0)  # 못 보는 글은 세지 않는다

    def test_anonymous_view_makes_no_session_row(self):
        """P031: 비로그인 방문은 세션 행을 만들지 않는다. 본 글은 서명한 쿠키에 적는다(쿠키 없는 요청·가짜 쿠키로 행을 쌓을 수 없다)."""
        from django.contrib.sessions.models import Session

        post, other = question(self.author, "가상 쿠키 질문"), question(self.author, "가상 쿠키 질문 2")
        client = Client()
        response = client.get(post.url)
        cookie = response.cookies["hpc_qna_seen"]
        self.assertEqual((cookie["path"], cookie["httponly"], cookie["samesite"], cookie["max-age"]), ("/qna/", True, "Lax", ""))
        self.assertNotIn("sessionid", response.cookies)
        self.assertNotIn("hpc_qna_seen", client.get(post.url).cookies)  # 이미 본 글: 다시 적지 않는다
        client.get(other.url)
        client.get(post.url)
        self.assertEqual([Question.objects.get(pk=q.pk).views for q in (post, other)], [1, 1])
        for n in range(3):  # 가짜 세션 쿠키·손댄 조회 쿠키
            fake = Client()
            fake.cookies["sessionid"] = f"bogus{n:03d}" + "a" * 24
            fake.cookies["hpc_qna_seen"] = f"{post.pk}:forged"
            self.assertEqual(fake.get(post.url).status_code, 200)
        self.assertEqual(Session.objects.count(), 0)
        self.assertEqual(Question.objects.get(pk=post.pk).views, 4)  # 서명이 틀린 쿠키는 처음 온 방문으로 센다

    def test_member_view_count_still_uses_the_session(self):
        post = question(self.author, "가상 회원 조회")
        client = Client()
        client.force_login(self.other)
        for _ in range(3):
            self.assertNotIn("hpc_qna_seen", client.get(post.url).cookies)
        self.assertEqual((Question.objects.get(pk=post.pk).views, client.session["qna_seen"]), (1, [post.pk]))

    def test_bad_addresses(self):
        for url in ("/qna/?mod=document", "/qna/?mod=document&uid=abc", "/qna/?mod=document&uid=0", "/qna/?mod=document&uid=-1",
                    "/qna/?mod=document&uid=99999999999999999999"):
            code, page = self.page(None, url)
            self.assertEqual(code, 404, url)
            self.assertIn(DENIED, page)
        self.assertEqual(self.page(None, "/qna/?mod=nothing")[0], 200)
        self.assertEqual(self.client.put("/qna/").status_code, 405)
        self.assertEqual(self.as_(self.other).post("/qna/", {"op": "nothing"}).status_code, 302)


# ── 쓰기·수정·삭제 ──────────────────────────────────────────────────────

class WriteTests(QnaTestCase):
    def post(self, user, **data):
        return self.as_(user).post("/qna/", data)

    def test_only_verified_members_reach_the_editor(self):
        response = self.client.get("/qna/?mod=editor")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/my-page/?redirect_to=http%3A%2F%2Ftestserver%2Fqna%2F%3Fmod%3Deditor")
        unverified = member("unverified@example.org", verified=False)
        self.assertEqual(self.as_(unverified).get("/qna/?mod=editor")["Location"], "/join/")
        self.assertEqual(self.post(unverified, op="save", title="가상", content="가상")["Location"], "/join/")
        self.assertEqual(self.post(None, op="save", title="가상", content="가상").status_code, 302)
        self.assertFalse(Question.objects.exists())
        with self.assertRaises(service.Refused) as caught:
            service.create(unverified, "가상", "가상", "public")
        self.assertEqual((caught.exception.status, caught.exception.message), (403, "작성 권한이 없습니다."))
        page = self.as_(self.author).get("/qna/?mod=editor").content.decode()
        self.assertIn('<select name="hkb_visibility"><option value="private" selected>비공개 — 작성자와 관리자만 확인</option>'
                      '<option value="public">공개 — 누구나 확인</option></select>', page)
        self.assertIn("관리자가 비공개로 전환한 문의는 작성자가 다시 공개할 수 없습니다. 답변이 등록되면 가입 이메일로 알림을 보냅니다.", page)

    def test_new_question_is_secret_unless_public_is_chosen(self):
        response = self.post(self.author, op="save", title="  가상 <b>질문</b>  ", content="첫 줄\n<i>둘째</i> 줄")
        post = Question.objects.get()
        self.assertEqual(response["Location"], post.url)
        self.assertEqual((post.title, post.body, post.secret, post.status, post.author, post.author_name),
                         ("가상 질문", "첫 줄\n둘째 줄", True, VISIBLE, self.author, "가상 글쓴이"))
        client = self.as_(self.author)
        client.post("/qna/", {"op": "save", "title": "가상 공개 질문", "content": "본문", "hkb_visibility": "public"})
        self.assertFalse(Question.objects.get(title="가상 공개 질문").secret)
        self.assertIn('<p role="status" class="notice-box">글을 저장했습니다.</p>', client.get("/qna/").content.decode())
        self.assertNotIn("글을 저장했습니다.", client.get("/qna/").content.decode())  # 한 번만 보인다
        client.post("/qna/", {"op": "save", "title": "가상 이상한 값", "content": "본문", "hkb_visibility": "everyone"})
        self.assertTrue(Question.objects.get(title="가상 이상한 값").secret)

    def test_validation_keeps_the_typed_text(self):
        for data, message in (({"title": "", "content": "본문"}, "제목을 입력해 주세요."),
                              ({"title": "<b></b>", "content": "본문"}, "제목을 입력해 주세요."),
                              ({"title": "제목", "content": "  "}, service.NEW_BODY_REQUIRED),
                              ({"title": "가" * 128, "content": "본문"}, service.NEW_TOO_LONG),
                              ({"title": "제목", "content": "가" * 20001}, service.NEW_TOO_LONG)):
            response = self.post(self.author, op="save", hkb_visibility="public", **data)
            page = response.content.decode()
            self.assertEqual(response.status_code, 400, data)
            self.assertIn(f'<p class="notice-box" role="alert">{message}</p>', page)
            self.assertIn('<option value="public" selected>', page)
        self.assertFalse(Question.objects.exists())
        self.assertEqual(self.post(self.author, op="save", title="가" * 127, content="나" * 20000).status_code, 302)

    def test_ten_questions_an_hour_per_member(self):
        for i in range(10):
            self.assertEqual(self.post(self.author, op="save", title=f"가상 질문 {i}", content="본문").status_code, 302, i)
        response = self.post(self.author, op="save", title="가상 질문 열하나", content="본문")
        self.assertEqual(response.status_code, 429)
        self.assertContains(response, service.NEW_RATE, status_code=429)
        self.assertEqual(Question.objects.count(), 10)
        # 잘못 쓴 요청은 횟수에 들지 않는다. 다른 회원은 따로 센다.
        RateBucket.objects.all().delete()
        for _ in range(12):
            self.post(self.author, op="save", title="", content="본문")
        self.assertEqual(self.post(self.author, op="save", title="가상 질문", content="본문").status_code, 302)
        self.assertEqual(self.post(self.other, op="save", title="다른 회원 질문", content="본문").status_code, 302)

    def test_csrf_is_enforced(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.author)
        self.assertEqual(client.post("/qna/", {"op": "save", "title": "가상", "content": "본문"}).status_code, 403)
        post = question(self.author, "가상 질문")
        self.assertEqual(client.post("/qna/", {"op": "delete", "uid": post.pk}).status_code, 403)
        staff = Client(enforce_csrf_checks=True)
        staff.force_login(self.content)
        self.assertEqual(staff.post("/qna/", {"op": "delete", "uid": post.pk}).status_code, 403)  # 담당자도 CSRF 토큰 없이는 못 지운다
        self.assertEqual(Question.objects.get(pk=post.pk).status, VISIBLE)
        staff = Client(enforce_csrf_checks=True)
        staff.force_login(self.content)
        self.assertEqual(staff.post("/qna/", {"op": "answer", "uid": post.pk, "answer_version": service.answer_hash(""), "answer": "가상"}).status_code, 403)
        self.assertEqual((Question.objects.count(), Question.objects.get().answer, Question.objects.get().status), (1, "", VISIBLE))
        page = client.get("/qna/?mod=editor").content.decode()
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page).group(1)
        self.assertEqual(client.post("/qna/", {"op": "save", "title": "가상 둘", "content": "본문", "csrfmiddlewaretoken": token}).status_code, 302)

    def test_owner_edits_own_question_even_after_an_answer(self):
        post = question(self.author, "가상 질문", secret=True, answer="가상 답변")
        page = self.as_(self.author).get(f"/qna/?mod=editor&uid={post.pk}").content.decode()
        self.assertIn('name="title" class="required" value="가상 질문"', page)
        self.assertIn('<option value="private" selected>', page)
        client = self.as_(self.author)
        response = client.post("/qna/", {"op": "save", "uid": post.pk, "title": "고친 가상 질문", "content": "고친 본문", "hkb_visibility": "public",
                                         "author": self.other.pk, "status": "hidden", "answer": "글쓴이가 넣은 답", "private_lock": "1"})
        self.assertEqual(response["Location"], post.url)
        post.refresh_from_db()
        self.assertEqual((post.title, post.body, post.secret, post.author, post.status, post.answer, post.private_lock),
                         ("고친 가상 질문", "고친 본문", False, self.author, VISIBLE, "가상 답변", False))
        self.assertIn("글을 수정했습니다.", client.get(post.url).content.decode())
        # 공개 여부 값이 안 오면 그대로 둔다
        client.post("/qna/", {"op": "save", "uid": post.pk, "title": "고친 가상 질문", "content": "또 고친 본문"})
        self.assertFalse(Question.objects.get(pk=post.pk).secret)

    def test_others_cannot_edit(self):
        post = question(self.author, "가상 질문", secret=False)
        hidden = question(self.author, "숨긴 가상 질문", status=HIDDEN)
        for user in (self.other, self.reviewer, self.content, self.admin):
            response = self.post(user, op="save", uid=post.pk, title="남이 고친 제목", content="남이 고친 본문")
            self.assertEqual(response.status_code, 403, user.email)
            self.assertContains(response, "수정 권한이 없습니다.", status_code=403)
            self.assertEqual(self.as_(user).get(f"/qna/?mod=editor&uid={post.pk}").status_code, 403)
        self.assertEqual(self.post(None, op="save", uid=post.pk, title="남이 고친 제목", content="본문").status_code, 302)
        # 숨긴 글은 글쓴이도 볼 수 없으므로 고칠 수도 없다
        self.assertEqual(self.post(self.author, op="save", uid=hidden.pk, title="고친 제목", content="본문").status_code, 403)
        self.assertEqual(self.post(self.author, op="save", uid=999999, title="고친 제목", content="본문").status_code, 403)
        self.assertEqual(sorted(Question.objects.values_list("title", flat=True)), ["가상 질문", "숨긴 가상 질문"])

    def test_private_lock_keeps_the_question_secret(self):
        post = question(self.author, "가상 질문", secret=True)
        Question.objects.filter(pk=post.pk).update(private_lock=True)
        page = self.as_(self.author).get(f"/qna/?mod=editor&uid={post.pk}").content.decode()
        self.assertIn('<select name="hkb_visibility" disabled><option value="private" selected>', page)
        self.post(self.author, op="save", uid=post.pk, title="가상 질문", content="본문", hkb_visibility="public")
        self.assertTrue(Question.objects.get(pk=post.pk).secret)

    def test_delete_only_by_editors(self):
        """2026-11-26 사이트 보완 1번: 글 삭제는 「내용 담당」「사이트 관리자」만. 글쓴이 본인·다른 회원·심사 담당·비로그인은 403."""
        from applications.models import Mail
        from chat.models import ChatChunk

        post = question(self.author, "지울 가상 질문", secret=False)
        answered = question(self.author, "답변 달린 가상 질문", secret=False, answer="가상 답변")
        page = self.as_(self.author).get(post.url).content.decode()
        self.assertIn("글수정", page)  # 수정은 그대로 된다
        self.assertNotIn('name="op" value="delete"', page)  # 글쓴이에게 삭제 단추는 없다
        for user in (self.author, self.other, self.reviewer, None):
            response = self.post(user, op="delete", uid=post.pk)
            self.assertEqual(response.status_code, 403, user)
            self.assertNotIn("글삭제", self.as_(user).get(post.url).content.decode())
        self.assertEqual(Question.objects.get(pk=post.pk).status, VISIBLE)
        for editor in (self.content, self.admin):
            self.assertIn('<input type="hidden" name="op" value="delete">', self.as_(editor).get(post.url).content.decode())
        # 답변이 달린 글도 담당자는 지운다. 아직 보내지 않은 답변 메일은 취소되고 챗봇 색인 조각도 사라진다.
        mail = Mail.objects.create(kind=Mail.QNA, user=self.author, subject="s", body="b", next_try=timezone.now(), created=timezone.now(), updated=timezone.now(),
                                   dedupe=f"qna:{answered.pk}:1", meta={"question": answered.pk})
        ChatChunk.objects.create(doc_key=f"qna:{answered.pk}", seq=0, title="t", content="x", url=answered.url, kind="qna",
                                 content_hash="h", doc_updated="1", updated_at=timezone.now())
        client = self.as_(self.content)
        response = client.post("/qna/", {"op": "delete", "uid": answered.pk})
        self.assertEqual(response["Location"], "/qna/?mod=list")
        self.assertEqual(Question.objects.get(pk=answered.pk).status, TRASH)  # 행은 남기고 상태만 바꾼다
        self.assertEqual(Mail.objects.get(pk=mail.pk).status, Mail.CANCELLED)
        self.assertFalse(ChatChunk.objects.filter(doc_key=f"qna:{answered.pk}").exists())
        listing = client.get("/qna/").content.decode()
        self.assertIn("글을 삭제했습니다.", listing)
        self.assertNotIn("답변 달린 가상 질문", listing)
        for user in (self.author, self.content, None):
            self.assertEqual(self.as_(user).get(answered.url).status_code, 404)
        self.assertNotIn("답변 달린 가상 질문", self.as_(self.author).get("/my-page/").content.decode())
        self.assertEqual(self.post(self.content, op="delete", uid=answered.pk).status_code, 403)  # 이미 지운 글
        self.assertNotIn("답변 달린 가상 질문", client.get("/manage/qna/question/").content.decode())

    def test_admin_delete_button_and_bulk_delete(self):
        """관리 화면에서 지운다(글 고치기 화면의 「삭제」 단추, 목록의 「선택한 Q&A 삭제」). 실제로는 「삭제」 상태로 바뀌고 되살릴 수 있다."""
        one = question(self.author, "단추로 지울 글", secret=False)
        two = question(self.author, "목록에서 지울 글", secret=False)
        three = question(self.author, "함께 지울 글", secret=False)
        client = self.as_(self.content)
        url = "/manage/qna/question/"
        change = client.get(f"{url}{one.pk}/change/").content.decode()
        self.assertIn(f"{url}{one.pk}/delete/", change)  # 「삭제」 단추
        self.assertContains(client.get(f"{url}{one.pk}/delete/"), "단추로 지울 글")  # 확인 화면
        response = client.post(f"{url}{one.pk}/delete/", {"post": "yes"}, follow=True)
        self.assertContains(response, "되살릴 수 있습니다")
        self.assertEqual(Question.objects.get(pk=one.pk).status, TRASH)  # 행은 남는다
        self.assertEqual(self.as_(None).get(one.url).status_code, 404)
        self.assertIn('value="delete_selected"', client.get(url).content.decode())
        client.post(url, {"action": "delete_selected", "_selected_action": [two.pk, three.pk], "post": "yes"})
        self.assertEqual(set(Question.objects.filter(pk__in=[two.pk, three.pk]).values_list("status", flat=True)), {TRASH})
        # 지운 글: 목록에서 빠지고 「삭제됨」 거름에서만 보이며, 다시 지울 수 없다
        listing = client.get(url).content.decode()
        self.assertNotIn("단추로 지울 글", listing)
        self.assertIn("단추로 지울 글", client.get(url + "?status=trash").content.decode())
        self.assertNotIn('value="delete_selected"', client.get(url + "?status=trash").content.decode())
        response = client.post(f"{url}{one.pk}/delete/", {"post": "yes"}, follow=True)  # 지운 글은 「없는 글」로 돌려보낸다
        self.assertNotContains(response, "되살릴 수 있습니다")
        self.assertEqual(Question.objects.get(pk=one.pk).status, TRASH)
        # 되살리기
        response = client.post(url + "?status=trash", {"action": "restore_selected", "_selected_action": [one.pk]}, follow=True)
        self.assertContains(response, "1개 글을 숨김 상태로 되살렸습니다.")
        # 최종 점검 C8: 지우기 전 숨김 여부가 남지 않으므로 「숨김」으로 되살린다(공개는 담당자가 다시 정한다)
        self.assertEqual(Question.objects.get(pk=one.pk).status, HIDDEN)
        self.assertEqual(self.as_(None).get(one.url).status_code, 404)
        # 심사 담당은 관리 화면에서도 못 지운다
        reviewer = self.as_(self.reviewer)
        self.assertIn(reviewer.post(f"{url}{one.pk}/delete/", {"post": "yes"}).status_code, (302, 403))
        self.assertEqual(Question.objects.get(pk=one.pk).status, HIDDEN)

    def test_restore_hidden_post_stays_hidden(self):
        """최종 점검 C8: 숨김이던 글을 지웠다 되살려도 공개되지 않는다."""
        post = question(self.author, "숨겼다 지운 가상 글", secret=False, status=HIDDEN)
        service.delete(self.content, post.pk)
        self.assertEqual(Question.objects.get(pk=post.pk).status, TRASH)
        service.restore(self.content, post.pk)
        self.assertEqual(Question.objects.get(pk=post.pk).status, HIDDEN)
        self.assertEqual(self.as_(None).get(post.url).status_code, 404)
        self.assertNotIn("숨겼다 지운 가상 글", self.as_(None).get("/qna/").content.decode())


# ── 답변 ────────────────────────────────────────────────────────────────

class AnswerTests(QnaTestCase):
    def answer(self, user, post, text, version=None):
        current = Question.objects.get(pk=post.pk).answer
        return self.as_(user).post("/qna/", {"op": "answer", "uid": post.pk, "answer": text,
                                             "answer_version": service.answer_hash(current) if version is None else version})

    def test_inline_form_and_save(self):
        post = question(self.author, "가상 질문", secret=True)
        page = self.as_(self.content).get(post.url).content.decode()
        self.assertIn('<details class="hpc-inline-answer"><summary>이 화면에서 답변 작성·수정</summary><form method="post" action="/qna/">', page)
        self.assertIn(f'<input type="hidden" name="answer_version" value="{service.answer_hash("")}">', page)
        self.assertIn('<textarea id="hpc-inline-answer" name="answer" rows="6" maxlength="10000" required></textarea>'
                      "<p>답변이 변경되면 문의 작성자의 등록 이메일로 확인 링크를 보냅니다.</p><button type=\"submit\">답변 저장</button>", page)
        self.assertIn(f'<a class="button" href="/manage/qna/question/{post.pk}/change/">관리자 답변 작성·수정</a>', page)
        client = self.as_(self.content)
        response = client.post("/qna/", {"op": "answer", "uid": post.pk, "answer": "  가상 <b>답변</b>\r\n둘째 줄  ", "answer_version": service.answer_hash("")})
        self.assertEqual(response["Location"], post.url)
        post.refresh_from_db()
        self.assertEqual((post.answer, post.answer_version, post.answered_by, post.answer_lock_at), ("가상 답변\r\n둘째 줄", 1, self.content, 0))
        page = client.get(post.url).content.decode()
        self.assertIn('<p role="status" class="notice-box">답변을 저장했습니다.</p>', page)
        self.assertIn("<h1>가상 질문 [답변 완료]</h1>", page)
        self.assertIn(f'name="answer_version" value="{service.answer_hash(post.answer)}"', page)

    def test_length_is_one_to_ten_thousand(self):
        post = question(self.author, "가상 질문")
        for text in ("", "   ", "<b></b>", "가" * 10001):
            response = self.answer(self.content, post, text)
            self.assertEqual(response.status_code, 400, text[:10])
            self.assertContains(response, "답변을 10,000자 이내로 입력해 주세요.", status_code=400)
        self.assertEqual(Question.objects.get(pk=post.pk).answer, "")
        self.assertEqual(self.answer(self.content, post, "가" * 10000).status_code, 302)
        self.assertEqual(len(Question.objects.get(pk=post.pk).answer), 10000)
        self.assertEqual(self.answer(self.content, post, "").status_code, 400)  # 있는 답변을 비울 수 없다
        self.assertEqual(Question.objects.get(pk=post.pk).answer_lock_at, 0)  # 거절해도 잠금은 풀린다

    def test_stale_version_is_refused(self):
        post = question(self.author, "가상 질문", answer="처음 답변")
        stale = service.answer_hash("처음 답변")
        self.assertEqual(self.answer(self.admin, post, "관리자가 고친 답변").status_code, 302)
        response = self.answer(self.content, post, "내용 담당이 옛 화면에서 쓴 답변", version=stale)
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "다른 담당자가 답변을 변경했습니다. 새로고침 후 확인해 주세요.", status_code=400)
        self.assertEqual(Question.objects.get(pk=post.pk).answer, "관리자가 고친 답변")
        self.assertEqual(self.answer(self.content, post, "x", version="").status_code, 400)

    def test_lock_blocks_for_two_minutes_then_is_taken_over(self):
        post = question(self.author, "가상 질문")
        now = int(time.time())
        Question.objects.filter(pk=post.pk).update(answer_lock_at=now - 30)  # 다른 담당자가 30초 전에 잡았다
        with self.assertRaises(service.Refused) as caught:
            service.save_answer(self.content, post.pk, service.answer_hash(""), "가상 답변", now=now)
        self.assertEqual(caught.exception.message, "다른 담당자가 처리 중입니다. 잠시 후 다시 시도해 주세요.")
        self.assertEqual((Question.objects.get(pk=post.pk).answer, Question.objects.get(pk=post.pk).answer_lock_at), ("", now - 30))
        response = self.answer(self.content, post, "가상 답변")
        self.assertContains(response, "다른 담당자가 처리 중입니다. 잠시 후 다시 시도해 주세요.", status_code=400)
        Question.objects.filter(pk=post.pk).update(answer_lock_at=now - 119)
        with self.assertRaises(service.Refused):
            service.save_answer(self.content, post.pk, service.answer_hash(""), "가상 답변", now=now)
        Question.objects.filter(pk=post.pk).update(answer_lock_at=now - 120)  # 2분이 된 잠금은 넘겨받는다
        self.assertTrue(service.save_answer(self.content, post.pk, service.answer_hash(""), "가상 답변", now=now))
        self.assertEqual((Question.objects.get(pk=post.pk).answer, Question.objects.get(pk=post.pk).answer_lock_at), ("가상 답변", 0))

    def test_missing_question(self):
        gone = question(self.author, "지운 가상 질문", status=TRASH)
        for uid in (gone.pk, 999999, 0):
            with self.assertRaises(service.Refused) as caught:
                service.save_answer(self.content, uid, service.answer_hash(""), "가상 답변")
            self.assertEqual(caught.exception.message, "문의를 찾을 수 없습니다.")

    def test_admin_screen_follows_the_same_rules(self):
        post = question(self.author, "가상 질문", secret=False)
        client = self.as_(self.content)
        url = f"/manage/qna/question/{post.pk}/change/"

        def submit(**over):
            page = client.get(url).content.decode()
            version = re.search(r'name="version" value="([0-9a-f]{64})"', page).group(1)
            current = Question.objects.get(pk=post.pk)
            data = {"title": current.title, "body": current.body, "answer": current.answer, "version": version}
            if current.secret:
                data["secret"] = "on"
            if current.status == HIDDEN:
                data["hidden"] = "on"
            data.update(over)
            return client.post(url, {k: v for k, v in data.items() if v is not None})

        page = client.get(url).content.decode()
        self.assertIn("새 답변을 저장하면 작성자의 가입 이메일로 알림을 보냅니다. 동일 답변을 다시 저장하면 중복 발송하지 않습니다.", page)
        self.assertIn("발송 이력 없음", page)
        # 답변 없이 숨김·비공개만 바꿀 수 있다
        self.assertEqual(submit(secret="on", hidden="on").status_code, 302)
        post.refresh_from_db()
        self.assertEqual((post.secret, post.private_lock, post.status, post.answer, Mail.objects.count()), (True, True, HIDDEN, "", 0))
        self.assertEqual(self.page(self.author, post.url)[0], 404)  # 숨긴 글은 글쓴이도 못 본다
        # 길이 규칙은 글 보기 화면과 같다
        response = submit(answer="가" * 10001)
        self.assertContains(response, "답변을 10,000자 이내로 입력해 주세요.")
        self.assertEqual(Question.objects.get(pk=post.pk).answer, "")
        self.assertEqual(submit(answer="관리 화면에서 쓴 가상 답변", hidden=None, secret=None).status_code, 302)
        post.refresh_from_db()
        self.assertEqual((post.answer, post.answer_version, post.status, post.secret, post.private_lock), ("관리 화면에서 쓴 가상 답변", 1, VISIBLE, False, False))
        self.assertEqual(Mail.objects.filter(kind=Mail.QNA).count(), 1)
        self.assertContains(submit(answer=""), "답변을 10,000자 이내로 입력해 주세요.")  # 있는 답변을 비울 수 없다
        self.assertEqual(submit(title="").status_code, 200)  # 제목 필수
        self.assertEqual(submit().status_code, 302)  # 같은 내용 다시 저장
        self.assertEqual(Mail.objects.filter(kind=Mail.QNA).count(), 1)
        self.assertIn("발송 대기", client.get(url).content.decode())
        # 다른 곳에서 바뀌었으면 거절
        page = client.get(url).content.decode()
        version = re.search(r'name="version" value="([0-9a-f]{64})"', page).group(1)
        Question.objects.filter(pk=post.pk).update(answer="그 사이 다른 담당자가 바꾼 답변")
        response = client.post(url, {"title": post.title, "body": post.body, "answer": "내가 쓴 답변", "version": version})
        self.assertContains(response, "다른 곳에서 변경되었습니다. 최신 내용을 확인하고 다시 저장해 주세요.")
        self.assertEqual(Question.objects.get(pk=post.pk).answer, "그 사이 다른 담당자가 바꾼 답변")
        # 만들기는 없다. 지우기는 「삭제」 상태로 바꾼다(test_admin_delete_button_and_bulk_delete)
        self.assertEqual(client.get("/manage/qna/question/add/").status_code, 403)

    def test_admin_list_filters(self):
        question(self.author, "가상 공개 답변 없음")
        question(self.author, "가상 비밀 답변 있음", secret=True, answer="가상 답변")
        question(self.author, "가상 숨김", status=HIDDEN)
        question(self.author, "가상 지운 글", status=TRASH)
        client = self.as_(self.content)

        def titles(query=""):
            return set(re.findall(r'<th class="field-title"><a href="[^"]+">(.*?)</a></th>', client.get("/manage/qna/question/" + query).content.decode()))

        self.assertEqual(titles(), {"가상 공개 답변 없음", "가상 비밀 답변 있음", "가상 숨김"})
        self.assertEqual(titles("?status=private"), {"가상 비밀 답변 있음"})
        self.assertEqual(titles("?status=hidden"), {"가상 숨김"})
        self.assertEqual(titles("?status=unanswered"), {"가상 공개 답변 없음", "가상 숨김"})
        self.assertEqual(titles("?q=비밀"), {"가상 비밀 답변 있음"})


# ── 답변 메일 ───────────────────────────────────────────────────────────

class AnswerMailTests(QnaTestCase):
    def save(self, post, text, by=None):
        current = Question.objects.get(pk=post.pk).answer
        return service.save_answer(by or self.content, post.pk, service.answer_hash(current), text)

    def rows(self):
        return list(Mail.objects.filter(kind=Mail.QNA).order_by("pk"))

    @override_settings(HPC_SITE_URL="https://portal.example.org/")
    def test_one_mail_per_change(self):
        post = question(self.author, "가상 질문", secret=True)
        self.assertTrue(self.save(post, "가상 답변 A"))
        self.assertEqual(len(self.rows()), 1)  # 쓰기 1통
        row = self.rows()[0]
        self.assertEqual((row.user, row.to, row.status, row.tries, row.subject), (self.author, "", Mail.QUEUED, 0, SUBJECT))
        self.assertEqual(row.body, "작성하신 Q&A 문의에 관리자 답변이 등록되었습니다.\n아래 링크에서 확인해 주세요. 비공개 문의는 로그인 후 확인할 수 있습니다.\n\n"
                                   f"https://portal.example.org/qna/?mod=document&uid={post.pk}\n\n슈퍼컴퓨팅센터")
        self.assertNotIn("가상 답변", row.body)  # 답변 내용은 메일에 넣지 않는다
        self.assertNotIn("모의", row.subject + row.body)  # 「·모의」 머리말은 이용신청 메일에만 붙는다
        self.assertEqual(row.meta, {"question": post.pk, "answer_version": 1})
        self.assertFalse(self.save(post, "가상 답변 A"))
        self.assertEqual(len(self.rows()), 1)  # 같은 내용 다시 저장 0통
        self.assertTrue(self.save(post, "가상 답변 B"))
        self.assertTrue(self.save(post, "가상 답변 A"))
        self.assertEqual([r.meta["answer_version"] for r in self.rows()], [1, 2, 3])  # A → B → A 각각 1통(F8)
        self.assertEqual(len({r.dedupe for r in self.rows()}), 3)
        self.assertEqual(mail.outbox, [])  # 웹 요청은 대기열에 넣기만 한다

    def test_matches_the_php_reference(self):
        ref = json.loads((TESTDATA / "php-qna-ref" / "qna-mail-ref.json").read_text(encoding="utf-8"))
        cases = {c["name"]: c for c in json.loads((TESTDATA / "mail-cases.json").read_text(encoding="utf-8"))["cases"]}
        self.assertEqual(len(ref["cases"]), 5)
        for case in ref["cases"]:
            source = cases[case["name"]]
            Mail.objects.all().delete()
            Question.objects.filter(pk=case["uid"]).delete()
            asker = self.author
            now = timezone.now()
            post = Question.objects.create(pk=case["uid"], author=asker, author_name="가상", title="가상 질문", body="가상", secret=source["secret"],
                                           created=now, updated=now)
            steps = []
            with self.settings(HPC_SITE_URL=ref["site"]):
                for text in source["answers"]:
                    before = len(self.rows())
                    try:
                        self.save(post, text)
                    except service.Refused:
                        pass
                    steps.append(len(self.rows()) - before)
            php = case["mails_per_step"]
            if case["name"] == "A → B → A":
                self.assertEqual((php, steps), ([1, 1, 0], [1, 1, 1]))  # F8: 지금 사이트는 세 번째를 보내지 않는다
            else:
                self.assertEqual(steps, php, case["name"])
            for sent, row in zip(case["mails"], self.rows()):
                self.assertEqual((row.subject, row.body), (sent["subject"], sent["body"]), case["name"])  # 글자까지 같다
                self.assertEqual(row.user.email, asker.email)

    def test_who_gets_no_mail(self):
        own = question(self.content, "담당자가 쓴 가상 질문")
        self.save(own, "자기 글에 쓴 답변", by=self.content)
        self.assertEqual(self.rows(), [])  # 자기 글에 자기가 답하면 보내지 않는다
        self.save(own, "다른 담당자가 쓴 답변", by=self.admin)
        self.assertEqual(len(self.rows()), 1)
        orphan = question(None, "글쓴이 없는 가상 질문")
        self.save(orphan, "가상 답변")
        gone = member("gone@example.org")
        post = question(gone, "탈퇴할 회원의 가상 질문")
        gone.withdrawn_at = timezone.now()
        gone.is_active = False
        gone.save()
        self.save(post, "가상 답변")
        self.assertEqual(len(self.rows()), 1)

    def test_queue_sends_to_the_authors_current_address(self):
        post = question(self.author, "가상 질문")
        self.save(post, "가상 답변")
        self.assertEqual(service.mail_state(post), "발송 대기")
        self.author.email = "moved@example.org"
        self.author.save()
        out = mailer.send_due()
        self.assertEqual((out["sent"], out["failed"]), (1, 0))
        self.assertEqual([(m.to, m.subject) for m in mail.outbox], [(["moved@example.org"], SUBJECT)])
        self.assertEqual(self.rows()[0].status, Mail.SENT)
        self.assertEqual(service.mail_state(post), "메일 시스템 접수 · 실제 수신 미확인")
        self.assertEqual(mailer.send_due()["sent"], 0)  # 다시 돌려도 또 나가지 않는다

    def test_failed_delivery_retries_three_times_five_minutes_apart(self):
        post = question(self.author, "가상 질문")
        self.save(post, "가상 답변")
        row = self.rows()[0]
        original = mailer._deliver
        mailer._deliver = lambda row, to: (_ for _ in ()).throw(OSError("가상 발송 오류"))
        try:
            now = timezone.now()
            mailer.send_due(now)
            row.refresh_from_db()
            self.assertEqual((row.status, row.tries, row.next_try), (Mail.QUEUED, 1, now + mailer.RETRY_DELAY))
            self.assertEqual(service.mail_state(post), "발송 실패 · 재시도 대기")
            self.assertEqual(mailer.send_due(now + timezone.timedelta(minutes=4))["failed"], 0)  # 5분 전에는 다시 시도하지 않는다
            mailer.send_due(now + timezone.timedelta(minutes=5))
            mailer.send_due(now + timezone.timedelta(minutes=10))
            row.refresh_from_db()
            self.assertEqual((row.status, row.tries), (Mail.FAILED, 3))
            self.assertEqual(service.mail_state(post), "발송 실패 · 관리자 확인 필요")
            self.assertEqual(mailer.send_due(now + timezone.timedelta(hours=1))["failed"], 0)
        finally:
            mailer._deliver = original
        self.assertEqual(mail.outbox, [])

    def test_withdrawn_author_gets_nothing_even_if_queued_before(self):
        post = question(self.author, "가상 질문")
        self.save(post, "가상 답변")
        Mail.objects.filter(kind=Mail.QNA).update(status=Mail.QUEUED)
        self.author.withdrawn_at = timezone.now()
        self.author.save()
        mailer.send_due()
        self.assertEqual(mail.outbox, [])

    def test_notice_log_screen_lists_the_row(self):
        post = question(self.author, "가상 질문")
        self.save(post, "가상 답변")
        page = self.as_(self.admin).get("/manage/hpc/notice-log/").content.decode()
        self.assertIn("Q&amp;A 답변 알림", page)
        self.assertIn(f"Q&amp;A {post.pk}", page)


# ── 탈퇴 연결, 마이페이지 ───────────────────────────────────────────────

class WithdrawalTests(QnaTestCase):
    def test_withdrawal_replaces_author_title_body_and_drops_the_answer(self):
        self.assertIn("qna.withdrawal_hooks", [e.__module__ for e in withdrawal.erasers])
        public = question(self.author, "가상 공개 질문", answer="가상 답변")
        secret = question(self.author, "가상 비밀 질문", secret=True)
        Question.objects.filter(pk=secret.pk).update(private_lock=True)
        others = question(self.other, "다른 회원의 가상 질문", answer="남의 답변")
        service.save_answer(self.content, secret.pk, service.answer_hash(""), "비밀 글의 가상 답변")
        self.assertEqual(Mail.objects.filter(kind=Mail.QNA, status=Mail.QUEUED).count(), 1)
        withdrawal.withdraw(self.author, password=PASSWORD, confirmed=True)
        for post in (public, secret):
            post.refresh_from_db()
            self.assertEqual((post.author, post.author_name, post.title, post.body, post.answer, post.private_lock),
                             (None, "탈퇴한 회원", "탈퇴한 회원의 글", "탈퇴한 회원의 글입니다.", "", False))
        self.assertEqual((public.secret, secret.secret, public.status), (False, True, VISIBLE))  # 공개·비밀·상태는 그대로
        others.refresh_from_db()
        self.assertEqual((others.author, others.title, others.answer), (self.other, "다른 회원의 가상 질문", "남의 답변"))
        row = Mail.objects.get(kind=Mail.QNA)
        self.assertEqual((row.status, row.log[-1]["note"]), (Mail.CANCELLED, "보내지 않음(탈퇴)"))
        mailer.send_due()
        self.assertEqual(mail.outbox, [])
        page = self.page(None, public.url)[1]
        self.assertIn("<h1>탈퇴한 회원의 글 [답변 대기]</h1>", page)
        self.assertIn('<div class="detail-value">탈퇴한 회원</div>', page)
        self.assertNotIn("가상 공개 질문", page + self.page(None, "/qna/")[1])
        self.assertEqual(self.page(None, secret.url)[0], 404)
        self.assertEqual(self.page(self.content, secret.url)[0], 200)


class MyPageTests(QnaTestCase):
    def test_my_questions(self):
        page = self.page(self.author, "/my-page/")[1]
        self.assertIn('<h2>내가 쓴 Q&amp;A 질문</h2><p class="list-count">총 <strong>0</strong>건</p>', page)
        self.assertIn('<td colspan="4" class="empty-state">등록된 문의가 없습니다.</td>', page)
        self.assertLess(page.index("나의 신청 내역"), page.index("내가 쓴 Q&amp;A 질문"))
        public = question(self.author, "가상 공개 질문", answer="가상 답변")
        secret = question(self.author, "가상 <비밀> 질문", secret=True)
        question(self.author, "가상 숨김 질문", status=HIDDEN)
        question(self.author, "가상 지운 질문", status=TRASH)
        question(self.other, "남의 가상 질문", secret=True)
        page = self.page(self.author, "/my-page/")[1]
        table = page[page.index("<h2>내가 쓴 Q&amp;A 질문</h2>"):page.index('<a class="button secondary" href="/qna/?mod=editor">문의 작성</a>')]
        day = timezone.localdate().isoformat()
        self.assertIn('<p class="list-count">총 <strong>2</strong>건</p><div class="table-scroll" role="region" aria-label="내가 쓴 Q&amp;A 질문 목록" '
                      'tabindex="0"><table><caption class="screen-reader-text">내가 쓴 Q&amp;A 질문 목록</caption><thead><tr><th scope="col">제목</th>'
                      '<th scope="col">공개 여부</th><th scope="col">상태</th><th scope="col">작성일</th></tr></thead>', table)
        self.assertIn(f'<tr><td class="title-cell"><a href="/qna/?mod=document&amp;uid={secret.pk}">가상 &lt;비밀&gt; 질문</a></td><td>비공개</td>'
                      f'<td><span class="status-badge">답변 대기</span></td><td>{day}</td></tr>'
                      f'<tr><td class="title-cell"><a href="/qna/?mod=document&amp;uid={public.pk}">가상 공개 질문</a></td><td>공개</td>'
                      f'<td><span class="status-badge">답변 완료</span></td><td>{day}</td></tr>', table)
        for hidden in ("가상 숨김 질문", "가상 지운 질문", "남의 가상 질문"):
            self.assertNotIn(hidden, page)
        # 다른 회원과 담당자의 마이페이지에는 그 글이 없다
        for user in (self.other, self.content, self.reviewer):
            self.assertNotIn("가상 공개 질문", self.page(user, "/my-page/")[1])
        self.assertNotIn("내가 쓴 Q&amp;A 질문", self.page(None, "/my-page/")[1])  # 비로그인은 로그인 패널


class SeedTests(TestCase):
    def test_qna_seed_is_repeatable_and_uses_virtual_names(self):
        from qna import seed

        self.assertEqual(seed.run(), 7)
        self.assertEqual(seed.run(), 7)
        self.assertEqual(set(Question.objects.values_list("author_name", flat=True)), {"가상 회원 A", "가상 회원 B"})
        self.assertEqual(sorted(Question.objects.values_list("pk", flat=True)), [7, 15, 16, 17, 21, 22, 23])
        self.assertFalse(Question.objects.filter(secret=True).exists())
        page = self.client.get("/qna/?mod=document&uid=23").content.decode()
        self.assertIn("<h1>GPU 노드에서 Kraken2 / MetaPhlAn 사용 가능한가요? [답변 완료]</h1>", page)
        self.assertIn('<div class="detail-value">2026-11-02 06:57</div>', page)
