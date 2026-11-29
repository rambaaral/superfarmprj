"""담당자 메일함 운영 기능(결정 P027): 지금 새로고침(쿨다운·잠금·나눠 가져오기), DMARC 리포트 자동 분류, 답장 완료 표시, 보낸 메일 경고."""
from datetime import timedelta
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from applications import scanner
from staffmail import actions, send, sync
from staffmail.models import MailMessage, MailSyncState

from .base import MAILBOX, NOW, MailCase, make
from .test_views import BASE, client_for

def top(page):
    """작성 화면의 양식 위(경고가 나오는 자리)."""
    text = page if isinstance(page, str) else page.content.decode()
    return text.split('id="content-main"', 1)[1].split('<form method="post" action="/manage/hpc/mail/', 1)[0]


REPORT_SUBJECT = "Report Domain: example.org Submitter: google.com Report-ID: <1234567890>"


class ManualSyncTests(MailCase):
    def setUp(self):
        super().setUp()
        self.c = client_for(self.admin)

    def test_button_fetches_now_with_cooldown(self):
        self.imap.add(1, make(subject="새 문의", message_id="<s1@example.org>"), timezone.now() - timedelta(minutes=5))
        page = self.c.get(BASE).content.decode()
        self.assertIn('<form method="post" action="/manage/hpc/mail/sync/">', page)
        response = self.c.post(BASE + "sync/", follow=True)
        self.assertContains(response, "새 메일 1통을 가져왔습니다.")
        self.assertEqual(MailMessage.objects.count(), 1)
        self.imap.add(2, make(subject="둘째 문의", message_id="<s2@example.org>"), timezone.now() - timedelta(minutes=1))
        response = self.c.post(BASE + "sync/", follow=True)   # 30초 안에 다시
        self.assertContains(response, "방금 동기화했습니다.")
        self.assertEqual(MailMessage.objects.count(), 1)
        MailSyncState.objects.update(last_try=timezone.now() - timedelta(seconds=31))
        self.c.post(BASE + "sync/")
        self.assertEqual(MailMessage.objects.count(), 2)

    def test_manual_run_takes_a_small_batch(self):
        for n in range(1, 26):
            self.imap.add(n, make(subject=f"묶음 {n}", message_id=f"<b{n}@example.org>"), timezone.now() - timedelta(minutes=30 - n))
        response = self.c.post(BASE + "sync/", follow=True)
        self.assertContains(response, "새 메일 20통을 가져왔습니다. 남은 5통은 다음 5분 작업에서 가져옵니다.")
        self.assertEqual(MailMessage.objects.count(), 20)

    def test_same_lock_as_the_five_minute_job(self):
        with scanner.file_lock(sync.LOCK) as held:
            self.assertIsNotNone(held)
            self.assertEqual(sync.run(manual=True), {"mailbox": "busy"})
            self.assertEqual(sync.run(), {"mailbox": "busy"})   # 5분 작업도 같은 잠금
            response = self.c.post(BASE + "sync/", follow=True)
            self.assertContains(response, "지금 다른 동기화가 돌고 있습니다.")
        self.assertEqual(sync.run()["mailbox"], "ok")

    def test_button_respects_backoff_without_pushing_it(self):
        """잇달아 세 번 실패해 쉬는 중이면 눌러도 연결하지 않고, 물러서기 기준 시각(last_try)도 밀지 않는다. 남은 분을 사실대로 알린다."""
        self.imap.add(1, make(subject="쉬는 동안 온 메일", message_id="<w1@example.org>"), timezone.now() - timedelta(minutes=5))
        tried = timezone.now() - timedelta(minutes=2)
        MailSyncState.objects.create(folder=sync.FOLDER, failures=3, error_code="connect_failed", last_try=tried)
        for _ in range(3):   # 30초 쿨다운과 무관하게 여러 번 눌러도
            response = self.c.post(BASE + "sync/", follow=True)
            self.assertContains(response, "메일 서버 연결이 잇달아 실패해(연결 실패)")
            self.assertContains(response, "약 3분 뒤에 다시 시도합니다.")
        state = MailSyncState.objects.get(folder=sync.FOLDER)
        self.assertEqual((state.last_try, state.failures), (tried, 3))   # 누른 횟수만큼 물러서기가 늘지 않는다
        self.assertEqual((self.imap.commands, MailMessage.objects.count()), ([], 0))   # 메일 서버에 연결하지 않았다
        # 쿨다운은 별도 행에 적는다: 통과해도 INBOX 행의 last_try는 그대로이고, 그 뒤의 수동 실행도 물러서기를 지킨다
        self.assertTrue(sync.manual_allowed())
        self.assertFalse(sync.manual_allowed())
        self.assertEqual(sync.run(manual=True), {"mailbox": "waiting", "error": "connect_failed"})
        state.refresh_from_db()
        self.assertEqual(state.last_try, tried)
        # 물러서기가 끝나면 5분 작업이 실제로 다시 시도한다(누른 것 때문에 늦춰지지 않는다)
        self.assertEqual(sync.run(now=tried + timedelta(minutes=5, seconds=1))["mailbox"], "ok")
        self.assertEqual(MailMessage.objects.count(), 1)

    def test_button_tries_once_the_backoff_is_over(self):
        self.imap.add(1, make(subject="다시 연결", message_id="<w2@example.org>"), timezone.now() - timedelta(minutes=5))
        MailSyncState.objects.create(folder=sync.FOLDER, failures=3, error_code="connect_failed", last_try=timezone.now() - timedelta(minutes=6))
        self.assertEqual(sync.backoff_minutes_left(), 0)
        response = self.c.post(BASE + "sync/", follow=True)
        self.assertContains(response, "새 메일 1통을 가져왔습니다.")
        self.assertEqual(MailSyncState.objects.get(folder=sync.FOLDER).failures, 0)

    def test_post_only_admin_only_and_off_in_dev(self):
        self.assertEqual(self.c.get(BASE + "sync/").status_code, 405)
        for user, code in ((self.reviewer, 403), (self.editor, 403), (self.plain, 302), (None, 302)):
            self.assertEqual(client_for(user).post(BASE + "sync/").status_code, code)
        self.assertEqual(client_for(self.admin, enforce_csrf_checks=True).post(BASE + "sync/").status_code, 403)
        with override_settings(DEBUG=True):
            with mock.patch.object(sync, "run") as run:
                response = self.c.post(BASE + "sync/", follow=True)
                run.assert_not_called()
            self.assertContains(response, "메일 서버에 연결하지 않습니다.")


class ReportFilterTests(MailCase):
    def add(self, uid, subject, attachments=(), headers=None):
        self.imap.add(uid, make(subject=subject, body="리포트", sender="noreply-dmarc-support@google.com", message_id=f"<r{uid}@example.org>",
                                attachments=attachments, headers=headers), NOW - timedelta(minutes=60 - uid))

    def test_dmarc_reports_go_to_archive(self):
        self.add(1, REPORT_SUBJECT, [("google.com!example.org!1700000000!1700086400.xml.gz", b"\x1f\x8b fake")])
        self.add(2, REPORT_SUBJECT)   # 첨부 없음 → 그대로
        self.add(3, "Report 문의드립니다", [("data.xml", b"<x/>")])   # 제목 모양이 아님 → 그대로
        self.add(4, "Report Domain: example.org Submitter: outlook.com Report-ID: <abc>", [("report.zip", b"PK fake")])
        self.sync()
        boxes = {m.uid: (m.box, m.note) for m in MailMessage.objects.all()}
        self.assertEqual(boxes[1], ("archive", "auto_report"))
        self.assertEqual(boxes[2][0], "inbox")
        self.assertEqual(boxes[3][0], "inbox")
        self.assertEqual(boxes[4], ("archive", "auto_report"))
        client = client_for(self.admin)
        self.assertIn("자동 분류", client.get(BASE + "?box=archive").content.decode())
        self.assertContains(client.get(f"{BASE}{MailMessage.objects.get(uid=1).pk}/"), "자동 분류: DMARC 리포트")

    def test_switch_off(self):
        self.add(1, REPORT_SUBJECT, [("a.xml.gz", b"fake")])
        with override_settings(HPC_MAILBOX={**MAILBOX, "auto_report": False}):
            self.sync()
        self.assertEqual((MailMessage.objects.get().box, MailMessage.objects.get().note), ("inbox", ""))


class ReplyMarkTests(MailCase):
    def setUp(self):
        super().setUp()
        self.imap.add(1, make(subject="답장 받을 문의", message_id="<q1@example.org>"), NOW - timedelta(hours=1))
        self.imap.add(2, make(subject="아직 답장 없음", message_id="<q2@example.org>"), NOW - timedelta(minutes=30))
        self.sync()
        self.c = client_for(self.admin)
        self.mail, self.other = MailMessage.objects.order_by("uid")

    def reply(self, **over):
        values = {**send.reply_defaults(self.mail), "token": send.new_token(), "body": "답장 본문", **over}
        return send.send(self.admin, values, self.mail)

    def test_sent_reply_is_marked_and_warned(self):
        sent = self.reply()
        self.assertEqual(sent.state, "sent")
        who = self.admin.display_name
        listing = self.c.get(BASE).content.decode()
        self.assertIn(f"답장 완료 · {who} · ", listing)
        self.assertEqual(listing.count("답장 완료 · "), 1)   # 답장 없는 메일에는 없다
        detail = self.c.get(f"{BASE}{self.mail.pk}/").content.decode()
        self.assertIn(f"<strong>답장 완료</strong> · {who} · ", detail)
        reply_page = self.c.get(f"{BASE}{self.mail.pk}/reply/").content.decode()
        when = timezone.localtime(sent.date).strftime("%Y-%m-%d %H:%M")
        self.assertIn(f"이미 {who} 관리자가 {when}에 답장했습니다.", reply_page)
        self.assertNotIn("관리자가 ", top(self.c.get(f"{BASE}{self.other.pk}/reply/")))

    def test_failed_reply_is_shown_as_failed(self):
        with mock.patch("django.core.mail.EmailMessage.send", side_effect=OSError("down")):
            failed = self.reply()
        self.assertEqual(failed.state, "failed")
        self.assertIn("답장 실패 · ", self.c.get(BASE).content.decode())
        page = self.c.get(f"{BASE}{self.mail.pk}/reply/").content.decode()
        self.assertIn("앞선 답장이 「답장 실패」 상태입니다", page)
        self.assertNotIn("관리자가 ", top(page))
        marks = actions.reply_marks([self.mail.pk])
        self.assertEqual(marks[self.mail.pk]["state"], "failed")
        self.reply()   # 다시 보내 성공하면 「답장 완료」가 이긴다
        self.assertEqual(actions.reply_marks([self.mail.pk])[self.mail.pk]["state"], "sent")


class SendWarningTests(MailCase):
    def out(self, state, minutes=0, box="inbox"):
        now = timezone.now() - timedelta(minutes=minutes)
        return MailMessage.objects.create(direction="out", subject="보낸 것", to_text="x@example.org", date=now, created=now, state=state, box=box)

    def test_failed_and_stuck_mail_on_the_dashboard(self):
        client = client_for(self.admin)
        self.assertNotIn("보내지 못한 메일이", client.get("/manage/").content.decode())
        self.out("failed")
        self.out("failed", box="trash")   # 휴지통의 것은 세지 않는다
        self.out("sending", minutes=3)   # 아직 10분이 안 됐다
        page = client.get("/manage/").content.decode()
        self.assertIn('<span>보내지 못한 메일이 1통 있습니다.', page)
        self.assertIn('<a href="/manage/hpc/mail/sent/?only=failed">보내지 못한 메일 보기</a>', page)
        self.assertNotIn("멈춘 메일", page)
        self.out("sending", minutes=11)
        self.assertIn("「보내는 중」에서 10분 넘게 멈춘 메일이 1통 있습니다.", client.get("/manage/").content.decode())
        # 예약 작업 카드는 메일 경고로 「경고」가 되지 않는다(예약 작업 경고와 따로 센다)
        self.assertEqual(sync.send_warnings()[0]["url"], "/manage/hpc/mail/sent/?only=failed")

    def test_not_for_other_roles_and_not_when_unconfigured(self):
        self.out("failed")
        self.assertNotIn("보내지 못한 메일이", client_for(self.reviewer).get("/manage/").content.decode())
        with override_settings(HPC_MAILBOX={**MAILBOX, "user": "", "password": ""}):
            self.assertEqual(sync.send_warnings(), [])
