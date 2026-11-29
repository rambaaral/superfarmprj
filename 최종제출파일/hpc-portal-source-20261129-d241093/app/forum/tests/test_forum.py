"""이용자 포럼(결정 P019): 최종 선정 회원만 읽고 쓴다.

- 자격 경계: 비로그인, 이메일 미확인, 선정 전의 모든 상태, 선정, 선정 → 정정으로 취소, 이용 정지·해제, 보관 완료, 탈퇴, 담당자 역할.
- 비노출: 자격 없는 응답에는 글·댓글·글 수가 없고, 있는 글 번호와 없는 글 번호가 똑같이 403이다.
- 소유권: 남의 글·댓글은 고치거나 지울 수 없다. 숨김·삭제된 글과 그 댓글은 회원에게 없는 글이다.
- 쓰기: POST만, CSRF, 쓰고 나면 다른 주소로(PRG), 글자 그대로(태그 무효), 횟수 제한.
- 격리: 통합검색·챗봇 근거에 포럼 글이 없다. 모든 응답이 no-store. 포럼이 꺼져 있으면 없는 주소.
"""
from django.contrib.auth.models import Permission
from django.test import Client, override_settings
from django.utils import timezone

from accounts import withdrawal
from accounts.models import RateBucket
from applications.models import Application
from applications.tests.base import AppTestCase, member, role_member
from forum import access, service
from forum.models import HIDDEN, TRASH, VISIBLE, ForumComment, ForumPost, ForumSuspension, ForumSuspensionLog

SECRET_TITLE, SECRET_BODY, SECRET_COMMENT = "선정자만 보는 제목 QZX", "선정자만 보는 본문 WVK", "선정자만 보는 댓글 JPT"
DENIED = "최종 선정된 이용자만 이용할 수 있습니다."
PASSWORD = "correct horse battery staple"


def client_for(user=None, **kwargs):
    client = Client(**kwargs)
    if user is not None:
        client.force_login(user)
    return client


def post_by(user, title=SECRET_TITLE, body=SECRET_BODY, status=VISIBLE):
    now = timezone.now()
    return ForumPost.objects.create(author=user, author_name=user.display_name[:60], title=title, body=body, status=status,
                                    created=now, updated=now)


def comment_by(user, post, body=SECRET_COMMENT, status=VISIBLE):
    now = timezone.now()
    return ForumComment.objects.create(post=post, author=user, author_name=user.display_name[:60], body=body, status=status,
                                       created=now, updated=now)


@override_settings(HPC_FORUM_ENABLED=True)
class ForumCase(AppTestCase):
    """owner·other는 선정 회원, outsider는 신청이 없는 회원."""

    def setUp(self):
        super().setUp()
        self.app = self.build("selected")
        self.other_app = self.build("selected", user=self.other, project_no="PJ-OTHER")
        self.outsider = member("outsider@example.org", name="미선정 회원")
        self.admin = role_member("admin@example.org", "사이트 관리자")
        self.reviewer = role_member("reviewer@example.org", "심사 담당")
        self.editor = role_member("editor@example.org", "내용 담당")
        self.post = post_by(self.other)
        self.comment = comment_by(self.other, self.post)
        self.c = client_for(self.owner)

    def urls(self):
        """포럼의 모든 주소(방식, 주소)."""
        p, c = self.post.pk, self.comment.pk
        return [("get", "/forum/"), ("get", f"/forum/{p}/"), ("get", "/forum/write/"), ("post", "/forum/write/"),
                ("get", f"/forum/{p}/edit/"), ("post", f"/forum/{p}/edit/"), ("post", f"/forum/{p}/delete/"), ("post", f"/forum/{p}/hide/"),
                ("post", f"/forum/{p}/comment/"), ("get", f"/forum/comment/{c}/edit/"), ("post", f"/forum/comment/{c}/edit/"),
                ("post", f"/forum/comment/{c}/delete/"), ("post", f"/forum/comment/{c}/hide/")]

    def assert_shut(self, user, label):
        """그 회원에게 포럼의 모든 주소가 403이고 글·댓글이 전혀 나오지 않는다. 아무것도 바뀌지 않는다."""
        client = client_for(user)
        before = (ForumPost.objects.count(), ForumComment.objects.count(), self.post.status, self.comment.status)
        for method, url in self.urls() + [("get", "/forum/999999/"), ("get", "/forum/comment/999999/edit/"), ("get", "/forum/?keyword=QZX")]:
            with self.subTest(who=label, method=method, url=url):
                response = getattr(client, method)(url, {"title": "t", "body": "b"} if method == "post" else {})
                html = response.content.decode()
                self.assertEqual(response.status_code, 403, html[:200])
                self.assertIn(DENIED, html)
                for text in (SECRET_TITLE, SECRET_BODY, SECRET_COMMENT, "전체 ", "댓글 "):
                    self.assertNotIn(text, html)
                self.assertIn("no-store", response["Cache-Control"])
        self.post.refresh_from_db()
        self.comment.refresh_from_db()
        self.assertEqual((ForumPost.objects.count(), ForumComment.objects.count(), self.post.status, self.comment.status), before)


class StandingTests(ForumCase):
    def test_selected_member_and_staff_roles_are_ok(self):
        for user in (self.owner, self.other, self.admin, self.reviewer, self.editor, self.staff):
            self.assertEqual(access.standing(user), access.OK, user.email)
        for user in (self.owner, self.reviewer):
            html = client_for(user).get("/forum/").content.decode()
            self.assertIn(SECRET_TITLE, html)

    def test_anonymous_goes_to_login_and_cannot_write(self):
        anon = Client()
        for method, url in self.urls():
            with self.subTest(method=method, url=url):
                response = getattr(anon, method)(url, {"title": "t", "body": "b"} if method == "post" else {})
                if method == "get":
                    self.assertEqual(response.status_code, 302)
                    self.assertTrue(response["Location"].startswith("/my-page/?redirect_to="), response["Location"])
                else:
                    self.assertEqual(response.status_code, 403)
                    self.assertNotIn(SECRET_TITLE, response.content.decode())
                self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(ForumPost.objects.count(), 1)

    def test_unverified_member_goes_to_join(self):
        user = member("unverified@example.org", verified=False)
        response = client_for(user).get("/forum/")
        self.assertEqual((response.status_code, response["Location"]), (302, "/join/"))
        self.assertEqual(client_for(user).post("/forum/write/", {"title": "t", "body": "b"}).status_code, 403)

    def test_member_without_any_application_is_shut_out(self):
        self.assert_shut(self.outsider, "신청 없음")

    def test_every_state_before_selection_is_shut_out(self):
        for index, state in enumerate(("draft", "amending", "submitted", "received", "review", "committee", "rejected", "needs_revision",
                                       "withdraw_requested", "withdrawn")):
            user = member(f"state-{index}@example.org", name=f"회원 {state}")
            self.build(state, user=user, project_no=f"PJ-STATE-{index}", received=True if state == "withdraw_requested" else None)
            self.assertEqual(access.standing(user), access.DENIED, state)
        self.assert_shut(user, "철회")

    def test_correction_that_cancels_selection_closes_the_forum_at_once(self):
        self.assertEqual(self.c.get("/forum/").status_code, 200)
        self.act(self.owner, "correction_request", self.app, correction_reason="가상 정정 요청")
        self.assertEqual(access.standing(self.owner), access.OK)   # 요청만으로는 바뀌지 않는다
        self.act(self.admin, "correction_decide", self.app, decision="approve", correction_to="rejected", correction_note="가상 처리 사유")
        self.assertEqual(self.fresh(self.app).state, "rejected")
        self.assert_shut(self.owner, "정정으로 미선정")

    def test_correction_back_to_review_also_closes_it(self):
        self.act(self.owner, "correction_request", self.app, correction_reason="가상 정정 요청")
        self.act(self.admin, "correction_decide", self.app, decision="approve", correction_to="review", correction_note="가상 처리 사유")
        self.assertEqual(self.fresh(self.app).state, "review")
        self.assertEqual(access.standing(self.owner), access.DENIED)

    def test_one_of_two_selected_applications_is_enough(self):
        second = self.build("selected", project_no="PJ-SECOND")
        self.act(self.owner, "correction_request", self.app, correction_reason="가상 정정 요청")
        self.act(self.admin, "correction_decide", self.app, decision="approve", correction_to="rejected", correction_note="가상 처리 사유")
        self.assertEqual(access.standing(self.owner), access.OK)
        Application.objects.filter(pk=second.pk).update(state="rejected")
        self.assertEqual(access.standing(self.owner), access.DENIED)

    def test_purged_selected_application_does_not_count(self):
        app = self.fresh(self.app)
        app.data = {**app.data, "_purged": True}
        app.save(update_fields=["data"])
        self.assert_shut(self.owner, "보관 완료")

    def test_suspension_closes_and_lifting_reopens(self):
        service.suspend(self.owner, self.admin, "이용 기간 종료")
        self.assert_shut(self.owner, "이용 정지")
        service.lift(self.owner, self.admin, "다시 선정")
        self.assertEqual(self.c.get("/forum/").status_code, 200)
        log = list(ForumSuspensionLog.objects.order_by("pk").values_list("action", "user_ref", "reason", "by_id"))
        self.assertEqual(log, [("suspend", self.owner.pk, "이용 기간 종료", self.admin.pk), ("lift", self.owner.pk, "다시 선정", self.admin.pk)])

    def test_suspension_rules(self):
        for bad in ("", "   "):
            with self.assertRaises(service.Refused):
                service.suspend(self.owner, self.admin, bad)
        with self.assertRaises(service.Refused):
            service.suspend(self.reviewer, self.admin, "담당자")   # 담당자는 정지 대상이 아니다
        service.suspend(self.owner, self.admin, "사유")
        with self.assertRaises(service.Refused):
            service.suspend(self.owner, self.admin, "두 번")
        with self.assertRaises(service.Refused):
            service.lift(self.other, self.admin)
        self.assertEqual(ForumSuspensionLog.objects.count(), 1)

    def test_closed_account_is_shut_out(self):
        self.owner.is_active = False
        self.owner.save()
        self.assertEqual(access.standing(self.owner), access.DENIED)

    @override_settings(HPC_FORUM_ENABLED=False)
    def test_switch_off_means_no_such_address_for_everyone(self):
        for user in (None, self.owner, self.admin):
            client = client_for(user)
            for method, url in self.urls():
                with self.subTest(user=getattr(user, "email", "anon"), url=url):
                    response = getattr(client, method)(url)
                    self.assertEqual(response.status_code, 404)
                    self.assertNotIn(SECRET_TITLE, response.content.decode())
        self.assertNotIn("/forum/", self.c.get("/").content.decode())


class ReadTests(ForumCase):
    def test_left_menu_is_user_support_on_every_forum_screen(self):
        # 글 보기·쓰기·고치기 주소도 「이용자 지원」 묶음(포럼 항목이 지금 위치의 상위)으로 — 전에는 사이트 메뉴 전체가 펼쳐졌다(2026-11-29)
        p = self.post.pk
        for url in ("/forum/", f"/forum/{p}/", "/forum/write/", f"/forum/{p}/edit/"):
            with self.subTest(url=url):
                html = self.c.get(url).content.decode()
                side = html[html.index('id="lnb"'):]
                side = side[:side.index("</nav>")] if "</nav>" in side else side[:4000]
                self.assertIn("이용자 지원", side)
                self.assertIn("/forum/", side)
                self.assertNotIn("/center/", side)   # 다른 묶음(센터 소개)은 펼치지 않는다

    def test_list_and_detail(self):
        html = self.c.get("/forum/").content.decode()
        self.assertIn("전체 1", html)
        self.assertIn(f'<a href="/forum/{self.post.pk}/">', html)
        self.assertIn('<td class="hpc-board-list-view">1</td>', html)   # 댓글 수
        self.assertIn('<a href="/forum/write/" class="hpc-board-default-button-small">글쓰기</a>', html)
        detail = self.c.get(f"/forum/{self.post.pk}/").content.decode()
        for text in (SECRET_TITLE, SECRET_BODY, SECRET_COMMENT, "댓글 1", "다른 회원"):
            self.assertIn(text, detail)
        for private in (self.other.email, self.other.username):   # 이메일·아이디는 나오지 않는다
            self.assertNotIn(private, html + detail)
        self.assertNotIn(f"/forum/{self.post.pk}/edit/", detail)   # 남의 글에는 수정·삭제·숨김 단추가 없다
        self.assertNotIn(f"/forum/{self.post.pk}/delete/", detail)
        self.assertNotIn("/hide/", detail)

    def test_headers_on_every_kind_of_response(self):
        responses = [self.c.get("/forum/"), self.c.get(f"/forum/{self.post.pk}/"), self.c.get("/forum/999999/"),
                     self.c.post("/forum/write/", {"title": "머리말", "body": "본문"}), self.c.get(f"/forum/{self.post.pk}/delete/"),
                     self.c.post(f"/forum/{self.post.pk}/edit/", {"title": "t", "body": "b"}), client_for(self.outsider).get("/forum/")]
        self.assertEqual([r.status_code for r in responses], [200, 200, 404, 302, 405, 403, 403])
        for response in responses:
            self.assertIn("no-store", response["Cache-Control"])
            self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")

    def test_search_and_pagination(self):
        for index in range(12):
            post_by(self.owner, title=f"가상 글 {index:02d}", body="바나나" if index == 3 else "사과")
        first = self.c.get("/forum/").content.decode()
        self.assertIn("전체 13", first)
        self.assertEqual(first.count('<td class="hpc-board-list-uid">'), 10)   # 10건(머리글은 th)
        self.assertEqual(first.count('<th scope="col"'), 5)
        self.assertIn('href="?pageid=2"', first)
        self.assertEqual(self.c.get("/forum/?pageid=2").content.decode().count('<td class="hpc-board-list-uid">'), 3)
        found = self.c.get("/forum/?keyword=바나나").content.decode()
        self.assertIn("전체 1", found)
        self.assertIn("가상 글 03", found)
        self.assertIn("전체 0", self.c.get("/forum/?target=title&keyword=바나나").content.decode())
        self.assertIn("전체 1", self.c.get("/forum/?target=author&keyword=다른").content.decode())

    def test_hidden_and_deleted_are_gone_for_members_but_moderators_see_hidden(self):
        hidden = post_by(self.owner, title="숨긴 글 HHH", status=HIDDEN)
        gone = post_by(self.owner, title="지운 글 TTT", status=TRASH)
        comment_by(self.other, self.post, body="숨긴 댓글 HCC", status=HIDDEN)
        comment_by(self.other, self.post, body="지운 댓글 TCC", status=TRASH)
        html = self.c.get("/forum/").content.decode()
        self.assertNotIn("HHH", html)     # 숨김 글은 글쓴이도 못 본다
        self.assertNotIn("TTT", html)
        self.assertEqual(self.c.get(f"/forum/{hidden.pk}/").status_code, 404)
        self.assertEqual(self.c.get(f"/forum/{gone.pk}/").status_code, 404)
        detail = self.c.get(f"/forum/{self.post.pk}/").content.decode()
        self.assertNotIn("댓글 HCC", detail)
        self.assertNotIn("댓글 TCC", detail)   # 세 글자만 찾으면 화면의 임의 값(nonce·토큰)에 우연히 걸린다
        for moderator in (self.admin, self.editor):
            client = client_for(moderator)
            html = client.get("/forum/").content.decode()
            self.assertIn("[숨김]", html)
            self.assertIn("HHH", html)
            self.assertNotIn("TTT", html)
            self.assertEqual(client.get(f"/forum/{hidden.pk}/").status_code, 200)
            self.assertEqual(client.get(f"/forum/{gone.pk}/").status_code, 404)
            detail = client.get(f"/forum/{self.post.pk}/").content.decode()
            self.assertIn("HCC", detail)
            self.assertNotIn("댓글 TCC", detail)   # 세 글자만 찾으면 화면의 임의 값(nonce·토큰)에 우연히 걸린다
        # 심사 담당은 일반 참여자처럼 본다
        self.assertNotIn("HHH", client_for(self.reviewer).get("/forum/").content.decode())

    def test_comment_count_ignores_hidden_and_deleted(self):
        comment_by(self.owner, self.post, status=HIDDEN)
        comment_by(self.owner, self.post, status=TRASH)
        self.assertIn('<td class="hpc-board-list-view">1</td>', self.c.get("/forum/").content.decode())

    def test_staff_author_is_shown_as_center_staff(self):
        post_by(self.admin, title="담당자 글")
        html = self.c.get("/forum/").content.decode()
        self.assertIn("센터 담당자", html)
        self.assertNotIn("가상 담당자", html)


class WriteTests(ForumCase):
    def test_write_then_redirect_then_message(self):
        response = self.c.post("/forum/write/", {"title": "  첫 글  ", "body": "첫 줄\n둘째 줄"})
        post = ForumPost.objects.latest("pk")
        self.assertEqual((response.status_code, response["Location"]), (302, f"/forum/{post.pk}/"))
        self.assertEqual((post.title, post.body, post.author_id, post.author_name, post.status), ("첫 글", "첫 줄\n둘째 줄", self.owner.pk, "가상 회원", VISIBLE))
        html = self.c.get(response["Location"]).content.decode()
        self.assertIn('<p role="status" class="notice-box">글을 등록했습니다.</p>', html)
        self.assertIn("첫 줄<br>둘째 줄", html)
        self.assertNotIn("글을 등록했습니다.", self.c.get(response["Location"]).content.decode())   # 알림은 한 번만
        self.assertIn(f'href="/forum/{post.pk}/edit/"', html)     # 자기 글에는 수정·삭제가 있다
        self.assertIn(f'action="/forum/{post.pk}/delete/"', html)
        self.assertNotIn(f'action="/forum/{post.pk}/hide/"', html)

    def test_text_is_kept_as_typed_and_shown_as_text(self):
        """입력은 글자 그대로 남고(태그를 걷어내지 않는다) 화면에는 이스케이프돼 나간다."""
        payload = '<script>alert(1)</script><img src=x onerror=alert(2)> &amp; "따옴표"'
        code = "#include <mpi.h>\nqsub < job.sh > out.log\nif (a<b && c>d) {}"
        self.c.post("/forum/write/", {"title": "<b>굵게</b> a<b " + payload, "body": code + "\n" + payload})
        post = ForumPost.objects.latest("pk")
        self.assertEqual((post.title, post.body), ("<b>굵게</b> a<b " + payload, code + "\n" + payload))
        self.c.post(f"/forum/{post.pk}/comment/", {"body": code + "\n" + payload})
        self.assertEqual(ForumComment.objects.latest("pk").body, code + "\n" + payload)
        detail = self.c.get(f"/forum/{post.pk}/").content.decode()
        for shown in ("#include &lt;mpi.h&gt;<br>qsub &lt; job.sh &gt; out.log<br>if (a&lt;b &amp;&amp; c&gt;d) {}",
                      "&lt;script&gt;alert(1)&lt;/script&gt;", "&lt;b&gt;굵게&lt;/b&gt; a&lt;b"):
            self.assertIn(shown, detail)
        self.assertEqual(detail.count("#include &lt;mpi.h&gt;"), 2)   # 본문과 댓글
        edit = self.c.get(f"/forum/{post.pk}/edit/").content.decode()
        self.assertIn("#include &lt;mpi.h&gt;\nqsub &lt; job.sh &gt; out.log", edit)   # 고치는 칸에도 그대로 다시 나온다
        for url, html in (("list", self.c.get("/forum/").content.decode()), ("detail", detail), ("edit", edit)):
            self.assertNotIn("<script>alert", html, url)
            self.assertNotIn("<img src=x", html, url)
            self.assertNotIn("<b>굵게", html, url)
        # 고쳐 저장해도 그대로다
        self.c.post(f"/forum/{post.pk}/edit/", {"title": post.title, "body": post.body})
        post.refresh_from_db()
        self.assertEqual(post.body, code + "\n" + payload)

    def test_input_cleaning(self):
        self.assertEqual(service.plain_text("  한 줄\r\n두 줄\t끝\x00\x07  ", True), "한 줄\n두 줄\t끝")
        self.assertEqual(service.plain_text(" 제목\n둘째 줄\t 끝 ", False), "제목 둘째 줄 끝")
        self.assertEqual(service.plain_text("짝 없는 " + chr(0xD800) + " 대리 문자", True), "짝 없는  대리 문자")
        self.assertEqual(service.plain_text(None, True), "")

    def test_member_without_a_name_is_not_shown_by_login_id(self):
        self.owner.name = ""
        self.owner.save()
        self.c.post("/forum/write/", {"title": "이름 없는 회원의 글", "body": "본문"})
        post = ForumPost.objects.latest("pk")
        self.c.post(f"/forum/{post.pk}/comment/", {"body": "댓글"})
        self.assertEqual((post.author_name, ForumComment.objects.latest("pk").author_name), ("이용자", "이용자"))
        html = self.c.get("/forum/").content.decode() + self.c.get(f"/forum/{post.pk}/").content.decode()
        self.assertNotIn(self.owner.username, html)

    def test_validation_keeps_the_input(self):
        for data, message in (({"title": "", "body": "본문"}, "제목을 입력해 주세요."), ({"title": "제목", "body": "  "}, "내용을 입력해 주세요."),
                              ({"title": "가" * 128, "body": "본문"}, "제목은 127자"), ({"title": "제목", "body": "가" * 20001}, "20,000자까지")):
            response = self.c.post("/forum/write/", data)
            html = response.content.decode()
            self.assertEqual(response.status_code, 400)
            self.assertIn(message, html)
        self.assertIn('value="남긴 제목"', self.c.post("/forum/write/", {"title": "남긴 제목", "body": ""}).content.decode())
        self.assertEqual(ForumPost.objects.count(), 1)

    def test_writing_needs_post_and_csrf(self):
        self.assertEqual(self.c.get("/forum/write/?title=x&body=y").status_code, 200)
        self.assertEqual(ForumPost.objects.count(), 1)
        for url in (f"/forum/{self.post.pk}/delete/", f"/forum/{self.post.pk}/hide/", f"/forum/{self.post.pk}/comment/",
                    f"/forum/comment/{self.comment.pk}/delete/", f"/forum/comment/{self.comment.pk}/hide/"):
            self.assertEqual(self.c.get(url).status_code, 405, url)
        strict = client_for(self.owner, enforce_csrf_checks=True)
        for url in ("/forum/write/", f"/forum/{self.post.pk}/comment/", f"/forum/{self.post.pk}/delete/"):
            self.assertEqual(strict.post(url, {"title": "t", "body": "b"}).status_code, 403, url)
        self.assertEqual((ForumPost.objects.count(), ForumComment.objects.count()), (1, 1))
        self.assertIn('name="csrfmiddlewaretoken"', self.c.get("/forum/write/").content.decode())

    def test_edit_and_delete_own_post(self):
        mine = post_by(self.owner, title="내 글", body="내 본문")
        comment_by(self.other, mine, body="남이 단 댓글")
        self.assertIn('value="내 글"', self.c.get(f"/forum/{mine.pk}/edit/").content.decode())
        response = self.c.post(f"/forum/{mine.pk}/edit/", {"title": "고친 글", "body": "고친 본문"})
        self.assertEqual((response.status_code, response["Location"]), (302, f"/forum/{mine.pk}/"))
        mine.refresh_from_db()
        self.assertEqual((mine.title, mine.body), ("고친 글", "고친 본문"))
        self.assertIn("(수정 ", self.c.get(f"/forum/{mine.pk}/").content.decode())
        self.assertEqual(self.c.post(f"/forum/{mine.pk}/edit/", {"title": "", "body": "x"}).status_code, 400)
        response = self.c.post(f"/forum/{mine.pk}/delete/")
        self.assertEqual((response.status_code, response["Location"]), (302, "/forum/"))
        mine.refresh_from_db()
        self.assertEqual(mine.status, TRASH)     # 행은 남고 화면에서 사라진다. 남의 댓글도 그대로다
        self.assertEqual(ForumComment.objects.filter(post=mine).count(), 1)
        self.assertEqual(self.c.get(f"/forum/{mine.pk}/").status_code, 404)
        self.assertEqual(self.c.post(f"/forum/{mine.pk}/edit/", {"title": "t", "body": "b"}).status_code, 404)

    def test_someone_elses_post_cannot_be_changed(self):
        for method, url, data in (("get", f"/forum/{self.post.pk}/edit/", {}), ("post", f"/forum/{self.post.pk}/edit/", {"title": "뺏기", "body": "x"}),
                                  ("post", f"/forum/{self.post.pk}/delete/", {}), ("post", f"/forum/{self.post.pk}/hide/", {})):
            response = getattr(self.c, method)(url, data)
            self.assertEqual(response.status_code, 403, url)
        self.post.refresh_from_db()
        self.assertEqual((self.post.title, self.post.status), (SECRET_TITLE, VISIBLE))
        # 심사 담당도 남의 글을 숨기거나 지우지 못한다
        reviewer = client_for(self.reviewer)
        self.assertEqual(reviewer.post(f"/forum/{self.post.pk}/hide/").status_code, 403)
        self.assertEqual(reviewer.post(f"/forum/{self.post.pk}/delete/").status_code, 403)

    def test_moderator_hides_shows_and_deletes(self):
        for moderator in (self.admin, self.editor):
            client = client_for(moderator)
            self.assertIn(f'action="/forum/{self.post.pk}/hide/"', client.get(f"/forum/{self.post.pk}/").content.decode())
            self.assertEqual(client.post(f"/forum/{self.post.pk}/hide/").status_code, 302)
            self.post.refresh_from_db()
            self.assertEqual(self.post.status, HIDDEN)
            self.assertEqual(client_for(self.other).get(f"/forum/{self.post.pk}/").status_code, 404)   # 글쓴이도 못 본다
            self.assertEqual(client_for(self.other).post(f"/forum/{self.post.pk}/edit/", {"title": "t", "body": "b"}).status_code, 404)
            self.assertEqual(client.post(f"/forum/{self.post.pk}/hide/").status_code, 302)
            self.post.refresh_from_db()
            self.assertEqual(self.post.status, VISIBLE)
        self.assertEqual(client.post(f"/forum/{self.post.pk}/edit/", {"title": "담당자가 고침", "body": "b"}).status_code, 403)  # 고치기는 관리 화면에서
        self.assertEqual(client.post(f"/forum/{self.post.pk}/delete/").status_code, 302)
        self.post.refresh_from_db()
        self.assertEqual(self.post.status, TRASH)

    def test_post_rate_limit(self):
        RateBucket.objects.all().delete()
        for index in range(service.POST_MAX):
            self.assertEqual(self.c.post("/forum/write/", {"title": f"글 {index}", "body": "본문"}).status_code, 302)
        response = self.c.post("/forum/write/", {"title": "넘침", "body": "본문"})
        self.assertEqual(response.status_code, 429)
        self.assertIn("너무 많이 작성", response.content.decode())
        self.assertFalse(ForumPost.objects.filter(title="넘침").exists())
        self.assertEqual(client_for(self.other).post("/forum/write/", {"title": "다른 회원", "body": "본문"}).status_code, 302)   # 회원마다 따로 센다


class CommentTests(ForumCase):
    def test_add_edit_delete_own_comment(self):
        response = self.c.post(f"/forum/{self.post.pk}/comment/", {"body": " 첫 댓글\n둘째 줄 "})
        self.assertEqual((response.status_code, response["Location"]), (302, f"/forum/{self.post.pk}/#comments"))
        mine = ForumComment.objects.latest("pk")
        self.assertEqual((mine.body, mine.author_id, mine.post_id), ("첫 댓글\n둘째 줄", self.owner.pk, self.post.pk))
        html = self.c.get(f"/forum/{self.post.pk}/").content.decode()
        self.assertIn("댓글을 등록했습니다.", html)
        self.assertIn("첫 댓글<br>둘째 줄", html)
        self.assertIn("댓글 2", html)
        self.assertIn(f'href="/forum/comment/{mine.pk}/edit/"', html)
        self.assertNotIn(f'href="/forum/comment/{self.comment.pk}/edit/"', html)   # 남의 댓글에는 단추가 없다
        self.assertIn("첫 댓글", self.c.get(f"/forum/comment/{mine.pk}/edit/").content.decode())
        response = self.c.post(f"/forum/comment/{mine.pk}/edit/", {"body": "고친 댓글"})
        self.assertEqual((response.status_code, response["Location"]), (302, f"/forum/{self.post.pk}/#comments"))
        mine.refresh_from_db()
        self.assertEqual(mine.body, "고친 댓글")
        self.assertEqual(self.c.post(f"/forum/comment/{mine.pk}/edit/", {"body": ""}).status_code, 400)
        self.assertEqual(self.c.post(f"/forum/comment/{mine.pk}/delete/").status_code, 302)
        mine.refresh_from_db()
        self.assertEqual(mine.status, TRASH)
        self.assertEqual(self.c.get(f"/forum/comment/{mine.pk}/edit/").status_code, 404)

    def test_comment_validation_shows_the_post_again(self):
        for body, message in (("", "댓글 내용을 입력해 주세요."), ("가" * 2001, "2,000자까지")):
            response = self.c.post(f"/forum/{self.post.pk}/comment/", {"body": body})
            html = response.content.decode()
            self.assertEqual(response.status_code, 400)
            self.assertIn(message, html)
            self.assertIn(SECRET_TITLE, html)
        self.assertEqual(ForumComment.objects.count(), 1)

    def test_someone_elses_comment_cannot_be_changed(self):
        for method, url in (("get", f"/forum/comment/{self.comment.pk}/edit/"), ("post", f"/forum/comment/{self.comment.pk}/edit/"),
                            ("post", f"/forum/comment/{self.comment.pk}/delete/"), ("post", f"/forum/comment/{self.comment.pk}/hide/")):
            self.assertEqual(getattr(self.c, method)(url, {"body": "뺏기"} if method == "post" else {}).status_code, 403, url)
        self.comment.refresh_from_db()
        self.assertEqual((self.comment.body, self.comment.status), (SECRET_COMMENT, VISIBLE))

    def test_comments_follow_their_post(self):
        """숨김·삭제된 글에는 댓글을 달 수 없고, 그 글의 댓글도 고치거나 지울 수 없다(회원에게는 없는 글이다)."""
        mine = comment_by(self.owner, self.post, body="내 댓글")
        for status in (HIDDEN, TRASH):
            ForumPost.objects.filter(pk=self.post.pk).update(status=status)
            self.assertEqual(self.c.post(f"/forum/{self.post.pk}/comment/", {"body": "달기"}).status_code, 404, status)
            self.assertEqual(self.c.get(f"/forum/comment/{mine.pk}/edit/").status_code, 404, status)
            self.assertEqual(self.c.post(f"/forum/comment/{mine.pk}/edit/", {"body": "고침"}).status_code, 404, status)
            self.assertEqual(self.c.post(f"/forum/comment/{mine.pk}/delete/").status_code, 404, status)
        self.assertEqual(self.c.post("/forum/999999/comment/", {"body": "없는 글"}).status_code, 404)
        mine.refresh_from_db()
        self.assertEqual((mine.body, mine.status, ForumComment.objects.count()), ("내 댓글", VISIBLE, 2))

    def test_moderator_hides_and_deletes_comments(self):
        client = client_for(self.editor)
        self.assertEqual(client.post(f"/forum/comment/{self.comment.pk}/hide/").status_code, 302)
        self.comment.refresh_from_db()
        self.assertEqual(self.comment.status, HIDDEN)
        self.assertNotIn(SECRET_COMMENT, self.c.get(f"/forum/{self.post.pk}/").content.decode())
        self.assertEqual(client_for(self.other).post(f"/forum/comment/{self.comment.pk}/edit/", {"body": "x"}).status_code, 404)
        self.assertIn("[숨김]", client.get(f"/forum/{self.post.pk}/").content.decode())
        self.assertEqual(client.post(f"/forum/comment/{self.comment.pk}/hide/").status_code, 302)
        self.assertEqual(client.post(f"/forum/comment/{self.comment.pk}/delete/").status_code, 302)
        self.comment.refresh_from_db()
        self.assertEqual(self.comment.status, TRASH)

    def test_comment_rate_limit(self):
        RateBucket.objects.all().delete()
        for index in range(service.COMMENT_LIMIT):
            self.assertEqual(self.c.post(f"/forum/{self.post.pk}/comment/", {"body": f"댓글 {index}"}).status_code, 302)
        self.assertEqual(self.c.post(f"/forum/{self.post.pk}/comment/", {"body": "넘침"}).status_code, 429)
        self.assertFalse(ForumComment.objects.filter(body="넘침").exists())


class IsolationTests(ForumCase):
    def test_old_search_address_shows_no_forum_posts(self):
        """사이트 검색 화면은 없어졌다(글 내용 점검 23번, 옛 주소 /?s=… 는 그냥 홈이다). 그 주소로 포럼 글이 나오지 않는 것만 본다."""
        for client in (Client(), client_for(self.outsider), self.c, client_for(self.admin)):
            response = client.get("/", {"s": "QZX"}, follow=True)
            self.assertEqual(response.status_code, 200)
            html = response.content.decode()
            for text in (SECRET_TITLE, SECRET_BODY, SECRET_COMMENT):
                self.assertNotIn(text, html)

    def test_chat_index_keeps_forum_chunks_at_the_forum_level(self):
        """챗봇 색인에서 포럼 글은 등급 2로만 들어간다(등급이 낮은 사람의 검색 대상에 없다). 임베딩 요청 없이 조각만 맞춰 본다."""
        from chat import index
        from chat.models import ChatChunk

        index.reindex(embed=False)
        self.addCleanup(index.forget)
        rows = list(ChatChunk.objects.filter(doc_key=f"forum:{self.post.pk}"))
        self.assertTrue(rows)
        self.assertEqual({row.access_level for row in rows}, {2})
        index.forget()
        for level in (0, 1):
            self.assertFalse(any(SECRET_TITLE in row["content"] or SECRET_COMMENT in row["content"] for row in index.for_level(level)))
        self.assertTrue(any(SECRET_COMMENT in row["content"] for row in index.for_level(2)))

    def test_chatbot_sources_have_no_forum_content(self):
        from chat import search

        self.assertFalse(search.still_allowed("forum:1"))
        self.assertFalse(search.still_allowed(f"forum:{self.post.pk}"))
        text = repr(search.search("선정자만 보는 제목 QZX 본문 WVK 댓글 JPT"))
        for secret in ("QZX", "WVK", "JPT"):
            self.assertNotIn(secret, text)

    def test_my_page_and_menu_link_only(self):
        html = self.c.get("/my-page/").content.decode()
        self.assertIn('href="/forum/"', html)
        self.assertNotIn(SECRET_TITLE, html)
        self.assertNotIn(SECRET_TITLE, self.c.get("/").content.decode())


class WithdrawalTests(ForumCase):
    def test_withdrawal_anonymizes_posts_and_comments(self):
        mine = post_by(self.owner, title="내 제목 MMM", body="내 본문 NNN")
        theirs = comment_by(self.other, mine, body="남의 댓글 OOO")
        my_comment = comment_by(self.owner, self.post, body="내 댓글 PPP")
        service.suspend(self.owner, self.admin, "가상 정지")
        ForumSuspension.objects.filter(user=self.owner).delete()   # 정지된 채로도 탈퇴는 된다 — 아래에서 다시 넣어 본다
        service.suspend(self.owner, self.admin, "가상 정지 2")
        self.assertIsNone(withdrawal.eligibility(self.owner))
        withdrawal.withdraw(self.owner, password=PASSWORD, confirmed=True)
        mine.refresh_from_db()
        my_comment.refresh_from_db()
        theirs.refresh_from_db()
        self.assertEqual((mine.author_id, mine.author_name, mine.title, mine.body, mine.status),
                         (None, "탈퇴한 회원", "탈퇴한 회원의 글", "탈퇴한 회원의 글입니다.", VISIBLE))
        self.assertEqual((my_comment.author_id, my_comment.author_name, my_comment.body), (None, "탈퇴한 회원", "탈퇴한 회원의 댓글입니다."))
        self.assertEqual((theirs.author_id, theirs.body), (self.other.pk, "남의 댓글 OOO"))
        self.assertFalse(ForumSuspension.objects.filter(user=self.owner).exists())
        self.assertEqual(ForumSuspensionLog.objects.filter(user_ref=self.owner.pk).count(), 2)   # 이력은 남는다
        html = client_for(self.other).get(f"/forum/{mine.pk}/").content.decode()
        self.assertIn("탈퇴한 회원의 글입니다.", html)
        self.assertNotIn("MMM", html)
        self.assertNotIn("가상 회원", html)
        self.owner.refresh_from_db()
        self.assertEqual(access.standing(self.owner), access.DENIED)


class AdminTests(ForumCase):
    def test_permissions_by_role(self):
        def names(user):
            return set(Permission.objects.filter(group__user=user, content_type__app_label="forum").values_list("codename", flat=True))

        content = {"change_forumpost", "view_forumpost", "delete_forumpost", "change_forumcomment", "view_forumcomment", "delete_forumcomment"}
        suspension = {"add_forumsuspension", "view_forumsuspension", "delete_forumsuspension", "view_forumsuspensionlog"}
        self.assertEqual(names(self.admin), content | suspension)
        self.assertEqual(names(self.editor), content)
        self.assertEqual(names(self.reviewer), set())

    def test_admin_pages_by_role(self):
        pages = ["/manage/forum/forumpost/", f"/manage/forum/forumpost/{self.post.pk}/change/", "/manage/forum/forumcomment/",
                 "/manage/forum/forumsuspension/", "/manage/forum/forumsuspension/add/", "/manage/forum/forumsuspensionlog/"]
        expected = {self.admin: [200, 200, 200, 200, 200, 200], self.editor: [200, 200, 200, 403, 403, 403],
                    self.reviewer: [403, 403, 403, 403, 403, 403]}
        for user, codes in expected.items():
            client = client_for(user)
            self.assertEqual([client.get(url).status_code for url in pages], codes, user.email)
        self.assertEqual(client_for(self.admin).get("/manage/forum/forumpost/add/").status_code, 403)   # 새 글은 관리 화면에서 만들지 않는다
        self.assertEqual(client_for(self.owner).get("/manage/forum/forumpost/").status_code, 302)

    def test_suspend_and_lift_through_the_admin_write_the_log(self):
        client = client_for(self.admin)
        response = client.post("/manage/forum/forumsuspension/add/", {"user": str(self.owner.pk), "reason": "이용 기간 종료"})
        self.assertEqual(response.status_code, 302, response.content.decode()[:300])
        row = ForumSuspension.objects.get(user=self.owner)
        self.assertEqual((row.reason, row.created_by_id), ("이용 기간 종료", self.admin.pk))
        self.assertEqual(access.standing(self.owner), access.DENIED)
        # 같은 회원을 두 번 정지하거나 담당자를 정지하려 하면 양식이 거절한다
        self.assertEqual(client.post("/manage/forum/forumsuspension/add/", {"user": str(self.owner.pk), "reason": "두 번"}).status_code, 200)
        self.assertEqual(client.post("/manage/forum/forumsuspension/add/", {"user": str(self.reviewer.pk), "reason": "담당자"}).status_code, 200)
        self.assertEqual(ForumSuspension.objects.count(), 1)
        self.assertEqual(client.post(f"/manage/forum/forumsuspension/{row.pk}/delete/", {"post": "yes"}).status_code, 302)
        self.assertEqual(access.standing(self.owner), access.OK)
        # 목록에서 여럿을 골라 지워도 이력이 남는다
        service.suspend(self.other, self.admin, "가상")
        other_row = ForumSuspension.objects.get(user=self.other)
        client.post("/manage/forum/forumsuspension/", {"action": "delete_selected", "_selected_action": [str(other_row.pk)], "post": "yes"})
        self.assertFalse(ForumSuspension.objects.exists())
        self.assertEqual(list(ForumSuspensionLog.objects.order_by("pk").values_list("action", "user_ref")),
                         [("suspend", self.owner.pk), ("lift", self.owner.pk), ("suspend", self.other.pk), ("lift", self.other.pk)])
