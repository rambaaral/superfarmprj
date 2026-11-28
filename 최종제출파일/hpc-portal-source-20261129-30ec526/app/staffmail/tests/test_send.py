"""담당자 메일함의 보내기(결정 P022): 새 메일·답장, 한 번만 보내기, 실패 기록과 다시 보내기, 머리글 주입 거절, 상한, 기록에 남는 것."""
import smtplib
from datetime import timedelta
from unittest import mock

from django.core import mail as outbox
from django.test import Client

from accounts.models import RateBucket
from staffmail import send
from staffmail.models import MailMessage

from .base import NOW, PASSWORD_MARK, MailCase, make

BASE = "/manage/hpc/mail/"


class SendCase(MailCase):
    def setUp(self):
        super().setUp()
        RateBucket.objects.all().delete()
        self.imap.add(1, make(subject="자원 문의", body="첫 줄\n둘째 줄", sender="홍길동 <hong@example.org>", message_id="<q1@example.org>",
                              headers={"References": "<root@example.org>"}), NOW - timedelta(hours=1))
        self.sync()
        self.question = MailMessage.objects.get(uid=1)
        self.c = Client()
        self.c.force_login(self.admin)
        outbox.outbox = []

    def form(self, url=BASE + "compose/"):
        html = self.c.get(url).content.decode()
        token = html.split('name="token" value="', 1)[1].split('"', 1)[0]
        return html, token

    def post(self, url=BASE + "compose/", **fields):
        _html, token = self.form(url)
        data = {"to": "user@example.org", "cc": "", "subject": "안내드립니다", "body": "본문입니다.", "token": token, **fields}
        return self.c.post(url, data)


class ComposeTests(SendCase):
    def test_new_mail_is_sent_once_and_recorded(self):
        html, token = self.form()
        self.assertIn("가상 센터 &lt;center@example.org&gt;", html)
        self.assertIn("되돌릴 수 없습니다", html)
        data = {"to": "User@Example.org, 김 <kim@example.org>", "cc": "cc@example.org", "subject": " 안내드립니다 ", "body": "첫 줄\r\n둘째 줄", "token": token}
        response = self.c.post(BASE + "compose/", data)
        sent = MailMessage.objects.get(direction="out")
        self.assertEqual((response.status_code, response["Location"]), (302, f"{BASE}{sent.pk}/"))
        self.assertEqual((sent.state, sent.error_code, sent.to_text, sent.cc_text, sent.subject, sent.body, sent.sender_id, sent.seen),
                         ("sent", "", "user@example.org, kim@example.org", "cc@example.org", "안내드립니다", "첫 줄\n둘째 줄", self.admin.pk, True))
        self.assertEqual(len(outbox.outbox), 1)
        message = outbox.outbox[0]
        self.assertEqual((message.from_email, message.to, message.cc, message.subject, message.body),
                         ("가상 센터 <center@example.org>", ["user@example.org", "kim@example.org"], ["cc@example.org"], "안내드립니다", "첫 줄\n둘째 줄"))
        self.assertEqual(message.extra_headers["Message-ID"], sent.message_id)
        self.assertRegex(sent.message_id, r"^<[0-9a-f]{32}@example\.org>$")
        self.assertEqual(message.attachments, [])
        self.assertEqual(message.content_subtype, "plain")
        page = self.c.get(response["Location"]).content.decode()
        self.assertIn("메일을 보냈습니다.", page)
        self.assertIn("보냄", page)
        # 같은 작성 화면에서 다시 보내도(두 번 누름·새로고침) 한 번만 나간다
        again = self.c.post(BASE + "compose/", data)
        self.assertEqual((again["Location"], len(outbox.outbox), MailMessage.objects.filter(direction="out").count()), (f"{BASE}{sent.pk}/", 1, 1))
        listing = self.c.get(BASE + "sent/").content.decode()
        self.assertIn("안내드립니다", listing)
        self.assertIn("user@example.org", listing)

    def test_validation_keeps_the_input_and_sends_nothing(self):
        cases = [({"to": ""}, "받는 사람을 입력"), ({"to": "주소아님"}, "주소 모양이 아닙니다"), ({"to": "a@example.org", "cc": "b@"}, "참조 주소"),
                 ({"subject": ""}, "제목을 입력"), ({"body": "  "}, "내용을 입력"), ({"subject": "가" * 201}, "제목은 200자"),
                 ({"body": "가" * 20001}, "20,000자"), ({"to": ", ".join(f"u{n}@example.org" for n in range(11))}, "10명까지"),
                 ({"token": "짧음"}, "다시 열어")]
        for fields, message in cases:
            response = self.post(**fields)
            html = response.content.decode()
            self.assertEqual(response.status_code, 400, fields)
            self.assertIn(message, html)
        self.assertIn('value="남긴 제목"', self.post(subject="남긴 제목", body="").content.decode())
        self.assertEqual((len(outbox.outbox), MailMessage.objects.filter(direction="out").count()), (0, 0))

    def test_header_injection_is_refused(self):
        for fields in ({"subject": "제목\r\nBcc: victim@example.org"}, {"to": "a@example.org\r\nBcc: victim@example.org"},
                       {"to": "a@example.org\nb@example.org", "subject": "줄바꿈으로 나눈 주소는 주소 둘이다"}):
            response = self.post(**fields)
            if response.status_code == 302:   # 줄바꿈으로 나눈 주소 둘: 받는 사람 둘로 읽는다(머리글이 늘지 않는다)
                message = outbox.outbox[-1]
                self.assertEqual(message.to, ["a@example.org", "b@example.org"])
                self.assertNotIn("Bcc", message.message().as_string())
            else:
                self.assertEqual(response.status_code, 400)
        for message in outbox.outbox:
            self.assertNotIn("victim@example.org", message.message().as_string())

    def test_hourly_limit_per_admin(self):
        with mock.patch.object(send, "HOUR_MAX", 2):
            self.assertEqual(self.post().status_code, 302)
            self.assertEqual(self.post().status_code, 302)
            response = self.post()
            self.assertEqual(response.status_code, 429)
            self.assertIn("한 시간에 보낼 수 있는", response.content.decode())
        self.assertEqual(len(outbox.outbox), 2)


class ReplyTests(SendCase):
    def test_reply_keeps_the_thread(self):
        url = f"{BASE}{self.question.pk}/reply/"
        html, token = self.form(url)
        self.assertIn('value="hong@example.org"', html)
        self.assertIn('value="Re: 자원 문의"', html)
        self.assertIn("&gt; 첫 줄\n&gt; 둘째 줄", html)
        self.assertIn("홍길동 님이 쓴 글:", html)
        response = self.c.post(url, {"to": "hong@example.org", "cc": "", "subject": "Re: 자원 문의", "body": "답변드립니다.", "token": token})
        sent = MailMessage.objects.get(direction="out")
        self.assertEqual(response.status_code, 302)
        self.assertEqual((sent.parent_id, sent.in_reply_to, sent.references), (self.question.pk, "<q1@example.org>", "<root@example.org> <q1@example.org>"))
        headers = outbox.outbox[0].extra_headers
        self.assertEqual((headers["In-Reply-To"], headers["References"]), ("<q1@example.org>", "<root@example.org> <q1@example.org>"))
        self.assertEqual(outbox.outbox[0].subject, "Re: 자원 문의")
        detail = self.c.get(f"{BASE}{self.question.pk}/").content.decode()
        self.assertIn("이 메일의 답장", detail)
        self.assertIn(f'href="{BASE}{sent.pk}/"', detail)
        self.assertIn(f'href="{BASE}{self.question.pk}/"', self.c.get(f"{BASE}{sent.pk}/").content.decode())

    def test_re_is_added_once_and_sent_mail_cannot_be_replied_to(self):
        self.question.subject = "RE: 이미 붙은 제목"
        self.assertEqual(send.reply_defaults(self.question)["subject"], "RE: 이미 붙은 제목")
        self.post()
        sent = MailMessage.objects.get(direction="out")
        self.assertEqual(self.c.get(f"{BASE}{sent.pk}/reply/").status_code, 404)
        self.assertEqual(self.c.get(BASE + "999999/reply/").status_code, 404)


class FailureTests(SendCase):
    def failing(self, error):
        connection = mock.Mock()
        connection.send_messages.side_effect = error
        return mock.patch("staffmail.conf.smtp_connection", return_value=connection)

    def test_failure_is_recorded_by_code_only_and_can_be_retried(self):
        errors = [(smtplib.SMTPAuthenticationError(535, f"bad {PASSWORD_MARK}".encode()), "auth", "로그인 실패"),
                  (smtplib.SMTPRecipientsRefused({"secret-recipient@example.org": (550, b"no such user")}), "recipients", "거절"),
                  (smtplib.SMTPServerDisconnected("connection lost"), "smtp", "메일 서버 오류"), (OSError("timed out"), "connect", "연결 실패")]
        for error, code, label in errors:
            MailMessage.objects.filter(direction="out").delete()
            with self.failing(error), self.assertLogs("staffmail.send", level="WARNING") as logs:
                response = self.post(to="secret-recipient@example.org")
            failed = MailMessage.objects.get(direction="out")
            self.assertEqual((response.status_code, failed.state, failed.error_code), (302, "failed", code))
            text = "\n".join(logs.output)
            for secret in (PASSWORD_MARK, "secret-recipient@example.org", "no such user", "본문입니다"):
                self.assertNotIn(secret, text)
            page = self.c.get(f"{BASE}{failed.pk}/").content.decode()
            self.assertIn(label, page)
            self.assertIn('value="다시 보내기"', page)
            self.assertNotIn(PASSWORD_MARK, page)
        self.assertIn("실패", self.c.get(BASE + "sent/", {"only": "failed"}).content.decode())
        self.assertEqual(len(outbox.outbox), 0)
        response = self.c.post(f"{BASE}{failed.pk}/retry/")
        failed.refresh_from_db()
        self.assertEqual((response.status_code, failed.state, failed.error_code, len(outbox.outbox)), (302, "sent", "", 1))
        self.assertEqual(self.c.post(f"{BASE}{failed.pk}/retry/").status_code, 400)   # 이미 보낸 것은 다시 보내지 않는다
        self.assertEqual(len(outbox.outbox), 1)

    def test_a_row_stuck_in_sending_is_never_resent(self):
        """보내다 프로세스가 죽으면 「보내는 중」에 멈춘다 — 나갔는지 알 수 없으므로 다시 보내지 않는다."""
        class Crash(BaseException):
            pass

        _html, token = self.form()
        data = {"to": "user@example.org", "cc": "", "subject": "죽기 전", "body": "본문", "token": token}
        with self.failing(Crash()):
            with self.assertRaises(Crash):
                self.c.post(BASE + "compose/", data)
        stuck = MailMessage.objects.get(direction="out")
        self.assertEqual(stuck.state, "sending")
        self.assertEqual(self.c.post(BASE + "compose/", data)["Location"], f"{BASE}{stuck.pk}/")   # 같은 화면에서 다시 눌러도 보내지 않는다
        response = self.c.post(f"{BASE}{stuck.pk}/retry/")
        self.assertEqual(response.status_code, 400)
        self.assertIn("확인해 주세요", response.content.decode())
        self.assertEqual(len(outbox.outbox), 0)
        page = self.c.get(f"{BASE}{stuck.pk}/").content.decode()
        self.assertIn("보내는 중(확인 필요)", page)
        self.assertNotIn('value="다시 보내기"', page)

    def test_purged_mail_cannot_be_retried(self):
        """1년 정리로 본문·첨부를 지운 실패 메일은 다시 보내기 단추가 없고, 서버도 거절한다(빈 본문이 나가지 않게)."""
        with self.failing(OSError("timed out")), self.assertLogs("staffmail.send", level="WARNING"):
            self.post()
        failed = MailMessage.objects.get(direction="out")
        self.assertIn('value="다시 보내기"', self.c.get(f"{BASE}{failed.pk}/").content.decode())
        MailMessage.objects.filter(pk=failed.pk).update(body="", references="", purged=True)
        self.assertNotIn('value="다시 보내기"', self.c.get(f"{BASE}{failed.pk}/").content.decode())
        RateBucket.objects.all().delete()
        response = self.c.post(f"{BASE}{failed.pk}/retry/")
        self.assertEqual(response.status_code, 400)
        self.assertIn(send.PURGED_REFUSED, response.content.decode())
        failed.refresh_from_db()
        self.assertEqual((failed.state, len(outbox.outbox)), ("failed", 0))
        self.assertFalse(RateBucket.objects.exists())   # 거절은 시간당 상한을 쓰지 않는다

    def test_received_mail_cannot_be_retried(self):
        self.assertEqual(self.c.post(f"{BASE}{self.question.pk}/retry/").status_code, 404)

    def test_nothing_is_sent_or_stored_on_the_mail_server(self):
        self.post()
        self.assertEqual({c[0] for c in self.imap.commands}, {"SELECT", "SEARCH", "FETCH"})   # 보낸편지함에 넣지 않는다
