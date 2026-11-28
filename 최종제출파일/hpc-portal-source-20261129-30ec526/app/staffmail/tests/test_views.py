"""담당자 메일함 화면(결정 P022): 사이트 관리자만, 글자로만, 첨부는 검사 통과 뒤 내려받기로만, 상태 변경은 POST로만, 모든 응답 캐시 금지."""
from datetime import timedelta

from django.test import Client, override_settings
from django.utils import timezone

from applications.models import Application
from staffmail import sync
from staffmail.models import MailAttachment, MailMessage

from .base import MAILBOX, NOW, PASSWORD_MARK, MailCase, make

BASE = "/manage/hpc/mail/"
EVIL = '<script>alert("xss")</script><img src=x onerror=alert(1)>'


def client_for(user=None, **kwargs):
    client = Client(**kwargs)
    if user is not None:
        client.force_login(user)
    return client


class ViewCase(MailCase):
    def setUp(self):
        super().setUp()
        self.imap.add(1, make(subject="첫 문의 AAA", body="본문 하나 KKK", sender="홍길동 <hong@example.org>", message_id="<v1@example.org>"), NOW - timedelta(hours=3))
        self.imap.add(2, make(subject="첨부 문의 BBB", body="본문 둘", sender="kim@example.org", message_id="<v2@example.org>",
                              attachments=[("자료.pdf", b"%PDF fake"), ("run.exe", b"MZ")]), NOW - timedelta(hours=2))
        self.imap.add(3, make(subject="나쁜 메일 " + EVIL, body=None, html=f"<p>인사 {EVIL}</p><a href='https://evil.example.org/'>여기</a>",
                              sender=f'"{EVIL}" <bad@example.org>', message_id="<v3@example.org>"), NOW - timedelta(hours=1))
        self.sync()
        self.c = client_for(self.admin)
        self.first, self.second, self.third = MailMessage.objects.order_by("uid")
        self.file = MailAttachment.objects.get(name="자료.pdf")

    def urls(self):
        return [("get", BASE), ("get", BASE + "sent/"), ("get", f"{BASE}{self.first.pk}/"), ("get", BASE + "compose/"), ("post", BASE + "compose/"),
                ("get", f"{BASE}{self.first.pk}/reply/"), ("post", f"{BASE}{self.first.pk}/reply/"), ("post", f"{BASE}{self.first.pk}/flag/"),
                ("post", f"{BASE}{self.first.pk}/retry/"), ("get", f"{BASE}attachment/{self.file.pk}/")]


class AccessTests(ViewCase):
    def test_only_the_site_admin_gets_in(self):
        MailAttachment.objects.update(state="clean")
        for who, user, code in (("심사 담당", self.reviewer, 403), ("내용 담당", self.editor, 403), ("일반 회원", self.plain, 302), ("비로그인", None, 302)):
            client = client_for(user)
            for method, url in self.urls():
                with self.subTest(who=who, url=url):
                    response = getattr(client, method)(url, {"op": "read", "to": "x@example.org", "subject": "s", "body": "b"} if method == "post" else {})
                    self.assertEqual(response.status_code, code)
                    body = response.content.decode() if code == 403 else ""
                    for secret in ("첫 문의 AAA", "본문 하나 KKK", "hong@example.org", "%PDF"):
                        self.assertNotIn(secret, body)
                    self.assertIn("no-store", response["Cache-Control"])
        self.assertFalse(MailMessage.objects.filter(direction="out").exists())
        self.assertFalse(MailMessage.objects.filter(seen=True).exists())
        for method, url in self.urls():
            if method == "get":
                self.assertEqual(self.c.get(url).status_code, 200, url)

    def test_every_response_is_no_store(self):
        MailAttachment.objects.filter(pk=self.file.pk).update(state="clean")
        responses = [self.c.get(BASE), self.c.get(f"{BASE}{self.first.pk}/"), self.c.get(BASE + "999999/"), self.c.get(f"{BASE}{self.first.pk}/flag/"),
                     self.c.post(f"{BASE}{self.first.pk}/flag/", {"op": "read"}), self.c.get(f"{BASE}attachment/{self.file.pk}/"),
                     self.c.post(f"{BASE}{self.first.pk}/flag/", {"op": "bogus"})]
        self.assertEqual([r.status_code for r in responses], [200, 200, 404, 405, 302, 200, 400])
        for response in responses:
            self.assertIn("no-store", response["Cache-Control"])

    def test_state_changes_need_post_and_csrf(self):
        strict = client_for(self.admin, enforce_csrf_checks=True)
        for url, data in ((f"{BASE}{self.first.pk}/flag/", {"op": "trash"}), (BASE + "compose/", {"to": "a@example.org", "subject": "s", "body": "b"}),
                          (f"{BASE}{self.first.pk}/retry/", {})):
            self.assertEqual(strict.post(url, data).status_code, 403, url)
            self.assertEqual(self.c.get(url).status_code, 405 if "flag" in url or "retry" in url else 200, url)
        self.first.refresh_from_db()
        self.assertEqual((self.first.box, self.first.seen, MailMessage.objects.filter(direction="out").count()), ("inbox", False, 0))
        self.c.get(f"{BASE}{self.first.pk}/")   # 열어 보는 것만으로는 읽음이 되지 않는다(상태 변경은 POST로만)
        self.first.refresh_from_db()
        self.assertFalse(self.first.seen)


class ListTests(ViewCase):
    def test_inbox_list(self):
        html = self.c.get(BASE).content.decode()
        self.assertIn("안 읽음 <b>3</b>", html)
        self.assertIn("전체 3통", html)
        self.assertLess(html.index("나쁜 메일"), html.index("첨부 문의 BBB"))   # 새 메일이 위
        self.assertIn(f'<a href="{BASE}{self.first.pk}/">첫 문의 AAA</a>', html)
        self.assertIn("<td>2개</td>", html)   # 저장하지 않은 첨부(run.exe)도 「있었다」는 것은 보인다
        self.assertIn('class="hpc-mail-unread"', html)
        self.assertIn("마지막 동기화", html)
        self.assertIn("center@example.org", html)
        self.assertNotIn(PASSWORD_MARK, html)

    def test_search_filters_boxes_and_pages(self):
        self.assertIn("전체 1통", self.c.get(BASE, {"q": "KKK"}).content.decode())          # 본문
        self.assertIn("전체 1통", self.c.get(BASE, {"q": "kim@example"}).content.decode())   # 주소
        self.assertIn("전체 0통", self.c.get(BASE, {"q": "없는말"}).content.decode())
        self.assertIn("전체 1통", self.c.get(BASE, {"only": "files"}).content.decode())
        MailMessage.objects.filter(pk=self.first.pk).update(seen=True)
        self.assertIn("전체 2통", self.c.get(BASE, {"only": "unread"}).content.decode())
        MailMessage.objects.filter(pk=self.second.pk).update(box="archive")
        self.assertIn("전체 2통", self.c.get(BASE).content.decode())
        archive = self.c.get(BASE, {"box": "archive"}).content.decode()
        self.assertIn("첨부 문의 BBB", archive)
        self.assertNotIn("첫 문의 AAA", archive)
        self.assertIn("전체 2통", self.c.get(BASE, {"box": "nonsense"}).content.decode())   # 모르는 값은 받은편지함
        now = NOW + timedelta(days=1)   # 기존 메일보다 새 것
        MailMessage.objects.bulk_create([MailMessage(direction="in", uidvalidity=1, uid=1000 + n, subject=f"대량 {n}", date=now, created=now) for n in range(40)])
        first = self.c.get(BASE).content.decode()
        self.assertIn('href="?page=2"', first)
        self.assertEqual(first.count('/">대량 '), 30)   # 제목 링크(고르기 칸의 이름표 글자는 빼고 센다)

    def test_unconfigured_mailbox_shows_a_notice_and_no_compose(self):
        with override_settings(HPC_MAILBOX={**MAILBOX, "user": "", "password": ""}):
            html = self.c.get(BASE).content.decode()
            self.assertIn("메일함 설정이 없습니다", html)
            self.assertNotIn("compose/", html)
            self.assertEqual(self.c.get(BASE + "compose/").status_code, 400)
            self.assertEqual(self.c.post(BASE + "compose/", {"to": "a@example.org", "subject": "s", "body": "b"}).status_code, 400)


class MessageTests(ViewCase):
    def test_detail_shows_text_only(self):
        html = self.c.get(f"{BASE}{self.third.pk}/").content.decode()
        for bad in ("<script>alert", "<img src=x", "onerror=alert(1)>", 'href="https://evil.example.org/', "<a href='https://evil"):
            self.assertNotIn(bad, html)
        self.assertIn("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;", html)   # 제목·보낸 사람의 태그는 글자로
        self.assertIn("HTML 메일을 글자로 바꿔", html)
        self.assertIn("인사", html)
        self.assertIn("bad@example.org", html)
        self.assertNotIn(" style=", html)
        self.assertNotRegex(html, r"<script(?![^>]*\bsrc=)")

    def test_detail_fields_and_line_breaks(self):
        MailMessage.objects.filter(pk=self.first.pk).update(body="첫 줄\n둘째 줄 https://example.org/a")
        html = self.c.get(f"{BASE}{self.first.pk}/").content.decode()
        self.assertIn("홍길동 &lt;hong@example.org&gt;", html)
        self.assertIn("첫 줄<br>둘째 줄 https://example.org/a", html)
        self.assertNotIn('href="https://example.org/a"', html)   # 본문 속 주소를 링크로 만들지 않는다
        self.assertIn(f'href="{BASE}{self.first.pk}/reply/"', html)
        self.assertIn('value="읽음으로 표시"', html)
        self.assertEqual(self.c.get(BASE + "999999/").status_code, 404)

    def test_flags(self):
        url = f"{BASE}{self.first.pk}/flag/"
        for op, expected in (("read", ("inbox", True)), ("unread", ("inbox", False)), ("archive", ("archive", False)), ("trash", ("trash", False)),
                             ("inbox", ("inbox", False))):
            response = self.c.post(url, {"op": op})
            self.assertEqual(response.status_code, 302)
            self.first.refresh_from_db()
            self.assertEqual((self.first.box, self.first.seen), expected, op)
        self.assertEqual(self.c.post(url, {"op": "trash", "next": "list"})["Location"], BASE)
        self.assertIn("휴지통으로 옮겼습니다.", self.c.get(BASE).content.decode())
        self.assertEqual(self.c.post(url, {"op": "delete"}).status_code, 400)
        self.assertEqual(self.c.post(BASE + "999999/flag/", {"op": "read"}).status_code, 404)
        self.assertEqual(self.imap.commands.count(("STORE",)), 0)
        self.assertEqual({c[0] for c in self.imap.commands}, {"SELECT", "SEARCH", "FETCH"})   # 표시를 바꿔도 메일 서버에는 아무 명령도 가지 않는다

    def test_member_and_application_links_are_reference_only(self):
        from accounts import keys
        from accounts.models import User

        user = User(username="hpc_" + keys.scoped_key("t", "hong@example.org")[:24], email="hong@example.org", name="홍길동 회원")
        user.save()
        now = timezone.now()
        app = Application.objects.create(owner=user, state="selected", receipt="HPC-2027-0007", data={}, created=now, updated=now)
        html = self.c.get(f"{BASE}{self.first.pk}/").content.decode()
        self.assertIn(f'href="/manage/accounts/user/{user.pk}/change/"', html)
        self.assertIn(f'href="/application-status/?view=detail&amp;id={app.pk}"', html)
        self.assertIn("참고용입니다", html)
        self.assertNotIn("같은 주소의 회원", self.c.get(f"{BASE}{self.second.pk}/").content.decode())


class AttachmentTests(ViewCase):
    def test_download_only_after_a_clean_scan_and_only_as_a_download(self):
        url = f"{BASE}attachment/{self.file.pk}/"
        for state in ("queued", "blocked", "error"):
            MailAttachment.objects.filter(pk=self.file.pk).update(state=state)
            response = self.c.get(url)
            self.assertEqual(response.status_code, 403, state)
            self.assertNotIn(b"%PDF", response.content)
        detail = self.c.get(f"{BASE}{self.second.pk}/").content.decode()
        self.assertNotIn(f'href="{url}"', detail)
        self.assertIn("저장 안 함 (허용하지 않는 종류)", detail)
        sync.scan_due()
        MailAttachment.objects.filter(pk=self.file.pk).update(state="clean")
        self.assertIn(f'href="{url}"', self.c.get(f"{BASE}{self.second.pk}/").content.decode())
        response = self.c.get(url)
        self.assertEqual((response.status_code, b"".join(response.streaming_content)), (200, b"%PDF fake"))
        self.assertEqual(response["Content-Type"], "application/octet-stream")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertTrue(response["Content-Disposition"].startswith("attachment; filename="))
        self.assertIn("filename*=UTF-8''%EC%9E%90%EB%A3%8C.pdf", response["Content-Disposition"])
        self.assertIn("no-store", response["Cache-Control"])

    def test_skipped_missing_and_odd_names(self):
        skipped = MailAttachment.objects.get(name="run.exe")
        self.assertEqual(self.c.get(f"{BASE}attachment/{skipped.pk}/").status_code, 403)
        self.assertEqual(self.c.get(BASE + "attachment/999999/").status_code, 404)
        MailAttachment.objects.filter(pk=self.file.pk).update(state="clean", name='evil"\r\nSet-Cookie: x=1.html')
        response = self.c.get(f"{BASE}attachment/{self.file.pk}/")
        self.assertNotIn("\n", response["Content-Disposition"])
        self.assertNotIn('evil"', response["Content-Disposition"])
        self.assertEqual(response["Content-Type"], "application/octet-stream")   # 이름이 .html이어도 종류는 고정
        import os
        os.remove(sync.file_path(self.file))
        self.assertEqual(self.c.get(f"{BASE}attachment/{self.file.pk}/").status_code, 404)
