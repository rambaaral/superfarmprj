"""담당자 메일함 정리(결정 P027): 휴지통·복원·완전 삭제(첨부 파일까지)·지운 메일 흔적·이전/다음·일괄 처리·메뉴 배지."""
import os
from datetime import timedelta

from django.utils import timezone

from staffmail import actions, sync
from staffmail.models import MailAttachment, MailDeleted, MailMessage

from .base import NOW, MailCase, make
from .test_views import BASE, client_for


class ManageCase(MailCase):
    def setUp(self):
        super().setUp()
        self.imap.add(1, make(subject="문의 하나", body="본문 하나", sender="a@example.org", message_id="<m1@example.org>"), NOW - timedelta(hours=4))
        self.imap.add(2, make(subject="첨부 문의", body="본문 둘", sender="b@example.org", message_id="<m2@example.org>",
                              attachments=[("자료.pdf", b"%PDF fake"), ("표.xlsx", b"PK fake")]), NOW - timedelta(hours=3))
        self.imap.add(3, make(subject="문의 셋 검색어", body="본문 셋", sender="c@example.org", message_id="<m3@example.org>"), NOW - timedelta(hours=2))
        self.imap.add(4, make(subject="문의 넷", body="본문 넷", sender="d@example.org", message_id="<m4@example.org>"), NOW - timedelta(hours=1))
        self.sync()
        self.c = client_for(self.admin)
        self.m1, self.m2, self.m3, self.m4 = MailMessage.objects.order_by("uid")

    def fresh(self, mail):
        return MailMessage.objects.get(pk=mail.pk)

    def stored_paths(self, mail):
        return [sync.file_path(a) for a in mail.attachments.all() if a.stored]

    def out_mail(self, **over):
        values = {"direction": "out", "subject": "보낸 메일", "to_text": "x@example.org", "from_addr": "center@example.org", "date": NOW,
                  "created": NOW, "state": MailMessage.SENT, "seen": True}
        values.update(over)
        return MailMessage.objects.create(**values)


class TrashTests(ManageCase):
    def test_trash_and_restore_go_back_to_the_previous_box(self):
        self.c.post(f"{BASE}{self.m1.pk}/flag/", {"op": "archive"})
        self.c.post(f"{BASE}{self.m1.pk}/flag/", {"op": "trash"})
        self.c.post(f"{BASE}{self.m2.pk}/flag/", {"op": "trash"})
        self.assertEqual((self.fresh(self.m1).box, self.fresh(self.m1).prev_box), ("trash", "archive"))
        self.assertIsNotNone(self.fresh(self.m1).trashed_at)
        page = self.c.get(BASE + "?box=trash").content.decode()
        self.assertIn("문의 하나", page)
        self.assertIn("휴지통 비우기", page)
        self.assertNotIn("문의 하나", self.c.get(BASE).content.decode())
        self.c.post(f"{BASE}{self.m1.pk}/flag/", {"op": "restore"})
        self.c.post(f"{BASE}{self.m2.pk}/flag/", {"op": "restore"})
        self.assertEqual([(self.fresh(m).box, self.fresh(m).prev_box, self.fresh(m).trashed_at) for m in (self.m1, self.m2)],
                         [("archive", "", None), ("inbox", "", None)])

    def test_sent_mail_can_go_to_trash_and_back(self):
        out = self.out_mail()
        self.c.post(f"{BASE}{out.pk}/flag/", {"op": "trash"})
        self.assertEqual(self.fresh(out).box, "trash")
        self.assertNotIn("보낸 메일</a>", self.c.get(BASE + "sent/").content.decode().split("<tbody>")[1])
        self.assertIn("받는 사람: x@example.org", self.c.get(BASE + "?box=trash").content.decode())
        self.c.post(f"{BASE}{out.pk}/flag/", {"op": "restore"})
        self.assertEqual(self.fresh(out).box, "inbox")
        self.assertIn(f'/manage/hpc/mail/{out.pk}/', self.c.get(BASE + "sent/").content.decode())
        # 보낸 메일에는 읽음·보관 표시가 없다
        self.assertEqual(self.c.post(f"{BASE}{out.pk}/flag/", {"op": "archive"}).status_code, 400)


class HardDeleteTests(ManageCase):
    def test_delete_needs_trash_and_confirmation_and_removes_files(self):
        paths = self.stored_paths(self.m2)
        self.assertEqual(len(paths), 2)
        self.assertTrue(all(os.path.isfile(p) for p in paths))
        self.assertEqual(self.c.post(f"{BASE}{self.m2.pk}/delete/", {"confirm": "1"}).status_code, 400)   # 휴지통이 아니면 안 된다
        self.c.post(f"{BASE}{self.m2.pk}/flag/", {"op": "trash"})
        page = self.c.get(f"{BASE}{self.m2.pk}/delete/")   # 확인 화면
        self.assertContains(page, "1통을 완전히 지웁니다. 되돌릴 수 없습니다.")
        self.assertTrue(MailMessage.objects.filter(pk=self.m2.pk).exists())
        self.c.post(f"{BASE}{self.m2.pk}/delete/")   # confirm 없이 보낸 POST도 확인 화면
        self.assertTrue(MailMessage.objects.filter(pk=self.m2.pk).exists())
        response = self.c.post(f"{BASE}{self.m2.pk}/delete/", {"confirm": "1"})
        self.assertEqual((response.status_code, response["Location"]), (302, BASE + "?box=trash"))
        self.assertFalse(MailMessage.objects.filter(pk=self.m2.pk).exists())
        self.assertFalse(MailAttachment.objects.filter(message_id=self.m2.pk).exists())
        self.assertFalse(any(os.path.exists(p) for p in paths))
        self.assertTrue(MailDeleted.objects.filter(key=actions.tomb_key("<m2@example.org>")).exists())

    def test_reply_keeps_living_without_its_parent(self):
        reply = self.out_mail(parent=self.m1, in_reply_to="<m1@example.org>", subject="Re: 문의 하나")
        actions.to_trash(MailMessage.objects.filter(pk=self.m1.pk))
        actions.hard_delete(MailMessage.objects.filter(pk=self.m1.pk))
        self.assertIsNone(self.fresh(reply).parent)
        self.assertContains(self.c.get(f"{BASE}{reply.pk}/"), "원본 메일은 지웠습니다.")

    def test_stuck_sending_mail_cannot_be_deleted(self):
        stuck = self.out_mail(state=MailMessage.SENDING, subject="보내는 중")
        self.c.post(f"{BASE}{stuck.pk}/flag/", {"op": "trash"})
        self.assertEqual(self.c.post(f"{BASE}{stuck.pk}/delete/", {"confirm": "1"}).status_code, 400)
        self.c.post(BASE + "trash/empty/", {"confirm": "1"})
        self.assertTrue(MailMessage.objects.filter(pk=stuck.pk).exists())

    def test_empty_trash(self):
        self.assertEqual(self.c.get(BASE + "trash/empty/").status_code, 400)   # 비어 있다
        actions.to_trash(MailMessage.objects.filter(pk__in=[self.m1.pk, self.m2.pk]))
        self.assertContains(self.c.get(BASE + "trash/empty/"), "2통을 완전히 지웁니다.")
        self.c.post(BASE + "trash/empty/", {"confirm": "1"})
        self.assertEqual(sorted(MailMessage.objects.values_list("pk", flat=True)), sorted([self.m3.pk, self.m4.pk]))
        self.assertEqual(MailDeleted.objects.count(), 2)

    def test_deleted_mail_does_not_come_back_after_server_renumbering(self):
        actions.to_trash(MailMessage.objects.filter(pk__in=[self.m1.pk, self.m2.pk]))
        actions.hard_delete(MailMessage.objects.filter(box="trash"))
        self.sync()   # 평소: last_uid 다음부터라 다시 오지 않는다
        self.assertEqual(MailMessage.objects.count(), 2)
        self.imap.uidvalidity = 888   # 서버가 번호를 새로 매겼다 → 최근 30일을 다시 훑는다
        self.imap.add(5, make(subject="새 메일", body="새 본문", sender="e@example.org", message_id="<m5@example.org>"), NOW - timedelta(minutes=10))
        self.imap.add(6, make(subject="번호 없는 메일", body="본문", sender="f@example.org", message_id="<m6@example.org>"), NOW - timedelta(minutes=5))
        result = self.sync()
        self.assertEqual(result["mailbox"], "ok")
        self.assertEqual(sorted(MailMessage.objects.values_list("subject", flat=True)), sorted(["문의 셋 검색어", "문의 넷", "새 메일", "번호 없는 메일"]))

    def test_mail_without_message_id_uses_a_header_key(self):
        raw = make(subject="아이디 없음", body="본문", sender="g@example.org").replace(b"Message-ID: <", b"X-Old-ID: <")
        self.imap.add(7, raw, NOW - timedelta(minutes=30))
        self.sync()
        mail = MailMessage.objects.get(subject="아이디 없음")
        self.assertEqual(mail.message_id, "")
        actions.to_trash(MailMessage.objects.filter(pk=mail.pk))
        actions.hard_delete(MailMessage.objects.filter(pk=mail.pk))
        self.imap.uidvalidity = 999
        self.sync()
        self.assertFalse(MailMessage.objects.filter(subject="아이디 없음").exists())

    def test_old_tombstones_are_pruned(self):
        MailDeleted.objects.create(key="a" * 64, deleted=timezone.now() - timedelta(days=91))
        MailDeleted.objects.create(key="b" * 64, deleted=timezone.now() - timedelta(days=10))
        self.assertEqual(actions.prune_tombs(), 1)
        self.assertEqual(list(MailDeleted.objects.values_list("key", flat=True)), ["b" * 64])


class NeighbourTests(ManageCase):
    def test_previous_and_next_in_the_same_box(self):
        # 목록 순서: m4(최근) m3 m2 m1 — 「이전」은 위(더 최근), 「다음」은 아래
        top = self.c.get(f"{BASE}{self.m4.pk}/").content.decode()
        self.assertNotIn('rel="prev"', top)
        self.assertIn(f'href="/manage/hpc/mail/{self.m3.pk}/" rel="next"', top)
        middle = self.c.get(f"{BASE}{self.m3.pk}/").content.decode()
        self.assertIn(f'href="/manage/hpc/mail/{self.m4.pk}/" rel="prev"', middle)
        self.assertIn(f'href="/manage/hpc/mail/{self.m2.pk}/" rel="next"', middle)
        bottom = self.c.get(f"{BASE}{self.m1.pk}/").content.decode()
        self.assertNotIn('rel="next"', bottom)

    def test_other_boxes_are_skipped_and_filters_carry(self):
        actions.to_trash(MailMessage.objects.filter(pk=self.m3.pk))
        page = self.c.get(f"{BASE}{self.m4.pk}/").content.decode()
        self.assertIn(f'href="/manage/hpc/mail/{self.m2.pk}/" rel="next"', page)   # 휴지통의 m3은 건너뛴다
        trash = self.c.get(f"{BASE}{self.m3.pk}/").content.decode()
        self.assertNotIn('rel="prev"', trash)
        self.assertNotIn('rel="next"', trash)   # 휴지통에는 m3 하나
        searched = self.c.get(f"{BASE}{self.m4.pk}/?q=%EB%AC%B8%EC%9D%98+%EB%84%B7").content.decode()   # 「문의 넷」
        self.assertNotIn('rel="next"', searched)
        self.assertIn('href="/manage/hpc/mail/?q=', searched)   # 목록으로: 검색어를 이어 간다


class BulkTests(ManageCase):
    def post(self, op, ids, where="inbox", **more):
        return self.c.post(BASE + "bulk/", {"op": op, "ids": [str(i) for i in ids], "where": where, **more})

    def test_read_unread_archive_trash(self):
        self.post("read", [self.m1.pk, self.m2.pk])
        self.assertEqual(MailMessage.objects.filter(seen=True).count(), 2)
        self.post("unread", [self.m1.pk])
        self.assertFalse(self.fresh(self.m1).seen)
        self.post("archive", [self.m1.pk, self.m3.pk])
        self.assertEqual(set(MailMessage.objects.filter(box="archive").values_list("pk", flat=True)), {self.m1.pk, self.m3.pk})
        self.post("trash", [self.m1.pk], where="archive")
        self.assertEqual((self.fresh(self.m1).box, self.fresh(self.m1).prev_box), ("trash", "archive"))
        self.post("restore", [self.m1.pk], where="trash")
        self.assertEqual(self.fresh(self.m1).box, "archive")

    def test_ids_outside_the_list_are_ignored(self):
        actions.to_trash(MailMessage.objects.filter(pk=self.m1.pk))
        self.post("read", [self.m1.pk, self.m2.pk])   # m1은 받은편지함에 없다
        self.assertEqual((self.fresh(self.m1).seen, self.fresh(self.m2).seen), (False, True))
        self.post("delete", [self.m2.pk], where="trash", confirm="1")   # 휴지통에 없는 m2는 지우지 않는다
        self.assertTrue(MailMessage.objects.filter(pk=self.m2.pk).exists())

    def test_bad_requests(self):
        self.assertEqual(self.post("delete", [self.m1.pk]).status_code, 400)   # 받은편지함에서는 완전 삭제 없음
        self.assertEqual(self.post("bogus", [self.m1.pk]).status_code, 400)
        self.assertEqual(self.post("read", list(range(1, 103))).status_code, 400)   # 100통 넘음
        response = self.post("read", [])
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.c.get(BASE + "bulk/").status_code, 405)

    def test_bulk_delete_confirms_first(self):
        actions.to_trash(MailMessage.objects.filter(pk__in=[self.m1.pk, self.m2.pk]))
        paths = self.stored_paths(self.m2)
        page = self.post("delete", [self.m1.pk, self.m2.pk], where="trash")
        self.assertContains(page, "2통을 완전히 지웁니다.")
        self.assertEqual(MailMessage.objects.filter(box="trash").count(), 2)
        self.assertContains(page, f'<input type="hidden" name="ids" value="{self.m2.pk}">')
        self.post("delete", [self.m1.pk, self.m2.pk], where="trash", confirm="1")
        self.assertEqual(MailMessage.objects.filter(box="trash").count(), 0)
        self.assertFalse(any(os.path.exists(p) for p in paths))

    def test_list_has_pickers_and_script_file(self):
        page = self.c.get(BASE).content.decode()
        self.assertIn('<form method="post" action="/manage/hpc/mail/bulk/"', page)
        self.assertIn(f'<input type="checkbox" name="ids" value="{self.m1.pk}"', page)
        self.assertIn("staffmail/mail.js", page)
        self.assertNotIn("onclick", page)
        for op in ("read", "unread", "archive", "trash"):
            self.assertIn(f'name="op" value="{op}"', page)
        self.assertNotIn('value="delete"', page)
        trash = self.c.get(BASE + "?box=trash").content.decode()
        self.assertIn('name="op" value="restore"', trash)
        self.assertIn('name="op" value="delete"', trash)


class AccessAndBadgeTests(ManageCase):
    def test_new_endpoints_are_site_admin_only(self):
        actions.to_trash(MailMessage.objects.filter(pk=self.m1.pk))
        urls = [("get", f"{BASE}{self.m1.pk}/delete/"), ("post", f"{BASE}{self.m1.pk}/delete/"), ("get", BASE + "trash/empty/"),
                ("post", BASE + "trash/empty/"), ("post", BASE + "bulk/")]
        for who, user, code in (("심사 담당", self.reviewer, 403), ("내용 담당", self.editor, 403), ("일반 회원", self.plain, 302), ("비로그인", None, 302)):
            client = client_for(user)
            for method, url in urls:
                with self.subTest(who=who, url=url):
                    response = getattr(client, method)(url, {"confirm": "1", "op": "delete", "ids": [str(self.m1.pk)], "where": "trash"})
                    self.assertEqual(response.status_code, code)
                    self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(MailMessage.objects.count(), 4)
        strict = client_for(self.admin, enforce_csrf_checks=True)
        for url in (f"{BASE}{self.m1.pk}/delete/", BASE + "trash/empty/", BASE + "bulk/"):
            self.assertEqual(strict.post(url, {"confirm": "1"}).status_code, 403, url)
        self.assertEqual(MailMessage.objects.count(), 4)

    def test_dashboard_menu_badge(self):
        page = self.c.get("/manage/").content.decode()
        self.assertIn('담당자 메일함 <span class="hpc-badge hpc-state-submitted">안 읽음 <b>4</b></span>', page)
        MailMessage.objects.update(seen=True)
        self.assertNotIn("안 읽음 <b>", self.c.get("/manage/").content.decode())
