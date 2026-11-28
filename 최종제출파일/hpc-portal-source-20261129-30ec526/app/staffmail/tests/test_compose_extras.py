"""담당자 메일함 작성 편의(결정 P027): 서명 미리 넣기, 보낼 때 첨부(개수·크기·종류 검사, 보관, 다시 보내기, 지우기). 실제로 보내지 않는다(메모리 메일함)."""
import os
from datetime import timedelta
from unittest import mock

from django.core import mail as outbox
from django.core.files.uploadedfile import SimpleUploadedFile

from applications.models import SettingLog
from staffmail import actions, send, sync
from staffmail.models import MailAttachment, MailMessage

from .base import NOW, MailCase, make
from .test_views import BASE, client_for

MB = 1024 * 1024


def upload(name="안내.pdf", data=b"%PDF-1.4 fake", size=None):
    return SimpleUploadedFile(name, data if size is None else b"a" * size, content_type="application/octet-stream")


class SignatureTests(MailCase):
    def setUp(self):
        super().setUp()
        self.imap.add(1, make(subject="문의", body="원문 줄", message_id="<g1@example.org>"), NOW - timedelta(hours=1))
        self.sync()
        self.c = client_for(self.admin)
        self.mail = MailMessage.objects.get()

    def test_signature_is_prefilled(self):
        self.assertNotIn("슈퍼컴퓨팅센터 드림", self.c.get(BASE + "compose/").content.decode())
        response = self.c.post(BASE + "signature/", {"signature": "슈퍼컴퓨팅센터 드림\n문의 메일 주소"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(SettingLog.objects.filter(key=send.SIGNATURE_KEY).last().entry, {"chars": len("슈퍼컴퓨팅센터 드림\n문의 메일 주소")})
        compose = self.c.get(BASE + "compose/").content.decode()
        self.assertIn(">\n\n슈퍼컴퓨팅센터 드림\n문의 메일 주소</textarea>", compose)
        reply = self.c.get(f"{BASE}{self.mail.pk}/reply/").content.decode()
        body = reply.split('name="body"', 1)[1]
        self.assertLess(body.index("슈퍼컴퓨팅센터 드림"), body.index("&gt; 원문 줄"))   # 서명이 인용문 위
        self.c.post(BASE + "signature/", {"signature": "   "})
        self.assertEqual(send.signature(), "")

    def test_limits_and_access(self):
        self.assertEqual(self.c.post(BASE + "signature/", {"signature": "가" * 1001}).status_code, 400)
        self.assertEqual(send.signature(), "")
        for user, code in ((self.reviewer, 403), (self.editor, 403), (self.plain, 302), (None, 302)):
            self.assertEqual(client_for(user).post(BASE + "signature/", {"signature": "x"}).status_code, code)
        self.assertEqual(send.signature(), "")
        self.assertEqual(client_for(self.admin, enforce_csrf_checks=True).post(BASE + "signature/", {"signature": "x"}).status_code, 403)

    def test_signature_is_not_added_again_when_sending(self):
        send.save_signature("서명 한 줄", self.admin)
        sent = send.send(self.admin, {"to": "a@example.org", "subject": "제목", "body": "본문만", "token": send.new_token()})
        self.assertEqual(sent.body, "본문만")
        self.assertEqual(outbox.outbox[-1].body, "본문만")


class AttachmentTests(MailCase):
    def setUp(self):
        super().setUp()
        self.c = client_for(self.admin)

    def post(self, files, token=None):
        return self.c.post(BASE + "compose/", {"to": "a@example.org", "subject": "첨부 메일", "body": "본문", "token": token or send.new_token(),
                                               "files": files})

    def test_send_with_files(self):
        response = self.post([upload("안내.pdf", b"%PDF one"), upload("표.xlsx", b"PK two")])
        self.assertEqual(response.status_code, 302)
        sent = MailMessage.objects.get(direction="out")
        self.assertEqual(sent.state, "sent")
        message = outbox.outbox[-1]
        self.assertEqual([(name, data) for name, data, _kind in message.attachments], [("안내.pdf", b"%PDF one"), ("표.xlsx", b"PK two")])
        rows = list(sent.attachments.all())
        self.assertEqual([(r.name, r.state, r.result) for r in rows], [("안내.pdf", "clean", "outgoing"), ("표.xlsx", "clean", "outgoing")])
        paths = [sync.file_path(r) for r in rows]
        self.assertTrue(all(p and os.path.isfile(p) for p in paths))
        page = self.c.get(f"{BASE}{sent.pk}/").content.decode()
        self.assertIn("보낸 첨부", page)
        self.assertEqual(self.c.get(f"{BASE}attachment/{rows[0].pk}/").status_code, 200)
        # 완전 삭제하면 보관한 파일도 지운다
        actions.to_trash(MailMessage.objects.filter(pk=sent.pk))
        actions.hard_delete(MailMessage.objects.filter(pk=sent.pk))
        self.assertFalse(any(os.path.exists(p) for p in paths))

    def test_rejected_files_send_nothing(self):
        cases = [([upload(f"f{n}.pdf") for n in range(6)], "첨부는 5개까지입니다."),
                 ([upload("big.pdf", size=10 * MB + 1)], "하나에 10MB까지"),
                 ([upload("a.pdf", size=8 * MB), upload("b.pdf", size=8 * MB)], "합쳐 15MB까지"),
                 ([upload("run.exe", b"MZ")], "첨부할 수 없는 파일 종류입니다: run.exe"),
                 ([upload("모음.zip", b"PK")], "첨부할 수 없는 파일 종류입니다: 모음.zip"),
                 ([upload("../../etc/passwd.pdf", b"%PDF")], None)]
        for files, text in cases:
            with self.subTest(text=text):
                before = len(outbox.outbox)
                response = self.post(files)
                if text is None:   # 경로 글자는 떼고 이름만 남긴다
                    self.assertEqual(response.status_code, 302)
                    self.assertEqual(outbox.outbox[-1].attachments[0][0], "passwd.pdf")
                    continue
                self.assertEqual(response.status_code, 400)
                self.assertContains(response, text, status_code=400)
                self.assertEqual(len(outbox.outbox), before)
        self.assertEqual(MailMessage.objects.filter(direction="out").count(), 1)
        self.assertEqual(len(os.listdir(os.path.join(self.private, "staffmail"))), 1)

    def test_same_token_does_not_send_twice_and_retry_reuses_files(self):
        token = send.new_token()
        with mock.patch("django.core.mail.EmailMessage.send", side_effect=OSError("down")):
            self.post([upload("안내.pdf", b"%PDF keep")], token)
        failed = MailMessage.objects.get(direction="out")
        self.assertEqual((failed.state, failed.error_code), ("failed", "connect"))
        self.post([upload("다른.pdf", b"%PDF other")], token)   # 새로고침: 다시 보내지 않고 파일도 다시 받지 않는다
        self.assertEqual(MailAttachment.objects.count(), 1)
        self.c.post(f"{BASE}{failed.pk}/retry/")
        failed.refresh_from_db()
        self.assertEqual(failed.state, "sent")
        self.assertEqual(outbox.outbox[-1].attachments[0][:2], ("안내.pdf", b"%PDF keep"))

    def test_missing_stored_file_fails_cleanly(self):
        with mock.patch("django.core.mail.EmailMessage.send", side_effect=OSError("down")):
            self.post([upload("안내.pdf")])
        failed = MailMessage.objects.get(direction="out")
        os.remove(sync.file_path(failed.attachments.get()))
        self.c.post(f"{BASE}{failed.pk}/retry/")
        failed.refresh_from_db()
        self.assertEqual((failed.state, failed.error_code), ("failed", "file"))
        self.assertContains(self.c.get(f"{BASE}{failed.pk}/"), "보관한 첨부 파일을 찾지 못함")

    def test_attachment_store_failure_marks_failed_and_cleans_up(self):
        """첨부를 비공개 폴더에 쓰다 실패하면 보내지 않고 「실패」로 남긴다. 이미 쓴 파일은 치우고, 첨부 없이 나가지 않게 다시 보내기를 막는다."""
        calls = []

        def flaky(fd, mode):   # 두 번째 첨부는 파일이 생긴 뒤 쓰다가 실패한다(디스크 가득 참)
            calls.append(1)
            if len(calls) > 1:
                os.close(fd)
                raise OSError("disk full")
            return open(fd, mode)

        with mock.patch("staffmail.sync.open", create=True, side_effect=flaky), \
                self.assertLogs("staffmail.send", level="WARNING") as logs:
            response = self.c.post(BASE + "compose/", {"to": "a@example.org", "subject": "첨부 메일", "body": "본문", "token": send.new_token(),
                                                       "files": [upload("하나.pdf", b"%PDF one"), upload("둘.pdf", b"%PDF two")]}, follow=True)
        self.assertNotIn("disk full", "\n".join(logs.output))
        failed = MailMessage.objects.get(direction="out")
        self.assertEqual((failed.state, failed.error_code), ("failed", "store"))
        self.assertContains(response, "메일을 보내지 못했습니다(첨부 파일을 저장하지 못함).")
        self.assertContains(response, "새 메일로 첨부를 다시 붙여 보내 주세요.")
        self.assertNotContains(response, 'value="다시 보내기"')
        self.assertEqual(MailAttachment.objects.count(), 0)
        self.assertEqual(len(calls), 2)
        self.assertEqual(os.listdir(os.path.join(self.private, "staffmail")), [])   # 먼저 쓴 첨부와 쓰다 만 파일을 모두 치웠다
        self.assertEqual(len(outbox.outbox), 0)
        response = self.c.post(f"{BASE}{failed.pk}/retry/")
        self.assertContains(response, "다시 보낼 수 없습니다", status_code=400)
        failed.refresh_from_db()
        self.assertEqual((failed.state, len(outbox.outbox)), ("failed", 0))

    def test_compose_form_is_multipart(self):
        page = self.c.get(BASE + "compose/").content.decode()
        self.assertIn('enctype="multipart/form-data"', page)
        self.assertIn('<input id="hpc-mail-files" type="file" name="files" multiple accept=".csv,.doc,', page)
        self.assertNotIn(".zip", page.split('id="hpc-mail-files"')[1].split(">")[0])
