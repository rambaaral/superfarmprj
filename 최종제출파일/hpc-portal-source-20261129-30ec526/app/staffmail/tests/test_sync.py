"""메일함 동기화(결정 P022): 번호로 이어 가져오기, 서버를 바꾸지 않기, 깨진·큰 메일, 실패와 복구, 첨부 저장과 검사, 보관 기간, 경고."""
import os
from datetime import timedelta
from unittest import mock

from django.test import override_settings

from applications import ops
from staffmail import conf, parse, sync
from staffmail.models import MailAttachment, MailMessage, MailSyncState

from .base import MAILBOX, NOW, PASSWORD_MARK, FakeImap, MailCase, make

HTML = ('<html><head><style>p{color:red}</style><script>alert("x")</script></head><body><p onclick="steal()">안녕하세요 <b>홍길동</b>입니다.</p>'
        '<img src="https://tracker.example.org/pixel.gif"><a href="https://evil.example.org/">링크 글자</a><iframe src="//x"></iframe></body></html>')


class ParseTests(MailCase):
    def test_plain_text_and_headers(self):
        got = parse.parse(make(subject="한글 제목 문의", body="첫 줄\r\n둘째 줄", sender="홍길동 <Hong@Example.org>", message_id="<a1@example.org>",
                               headers={"In-Reply-To": "<p0@example.org>", "References": "<r1@example.org> <p0@example.org>", "Cc": "김 <kim@example.org>"}))
        self.assertEqual((got["subject"], got["from_name"], got["from_addr"]), ("한글 제목 문의", "홍길동", "hong@example.org"))
        self.assertEqual((got["message_id"], got["in_reply_to"], got["references"]), ("<a1@example.org>", "<p0@example.org>", "<r1@example.org> <p0@example.org>"))
        self.assertEqual((got["body"], got["cc_text"], got["note"]), ("첫 줄\n둘째 줄", "김 <kim@example.org>", ""))

    def test_html_becomes_text_and_nothing_executable_survives(self):
        got = parse.parse(make(body=None, html=HTML))
        self.assertEqual(got["note"], "html_only")
        self.assertIn("안녕하세요 홍길동입니다.", got["body"])
        self.assertIn("링크 글자", got["body"])
        for bad in ("<", ">", "alert(", "steal(", "tracker.example.org", "evil.example.org", "color:red"):
            self.assertNotIn(bad, got["body"])
        both = parse.parse(make(body="글자 본문", html=HTML))
        self.assertEqual((both["body"], both["note"]), ("글자 본문", ""))   # 글자 본문이 있으면 그것만 쓴다

    def test_html_text_follows_the_same_rules_as_plain(self):
        """P031 F1: 메일 전용 변환은 core.plaintext.plain과 같은 글자를 낸다(닫히지 않은 표시가 있어도)."""
        from core.plaintext import plain
        samples = [
            HTML, "", "글자만", "<p>가</p><script>x</script><STYLE>y</STYLE>나<br>다 &amp; 라<!-- c -->마", "<div>가</div><li>나</li><h2>다</h2>라<br/>마",
            "a < b 그리고 c", "<p>가</p>1 < 2", "가<!-- 닫히지 않은 주석 <b>나</b> 다", "가<script>닫히지 않음 <b>나</b>", "가<style>p{}</style>나<style>닫히지 않음",
            "<a href='https://evil.example.org'>링크</a> &lt;b&gt; &#44032;", "  \n<p> 가 </p>\n  ", "<!-- a --><!-- b -->가<!---->나",
        ]
        for source in samples:
            self.assertEqual(parse.html_text(source), plain(source), source)

    def test_html_bomb_is_parsed_in_linear_time(self):
        """P031 F1: 닫히지 않은 표시를 수십만 번 넣은 HTML 메일도 곧 끝난다(예전 정규식은 길이의 제곱으로 느려져 5분 작업이 멈췄다)."""
        import time
        for unit in ("<style>", "<script>", "<!--", "<", "<a ", "</", "<!", "&#", "<p>x</p>", "<style></style", "<!-- -"):
            with self.subTest(unit=unit):
                started = time.monotonic()
                got = parse.parse(make(body=None, html=unit * (3_000_000 // len(unit))))
                self.assertLess(time.monotonic() - started, 5.0)
                self.assertEqual(got["note"], "html_only")
                self.assertLessEqual(len(got["body"]), parse.BODY_MAX)

    def test_odd_encodings_and_long_or_dirty_headers(self):
        raw = ("From: =?euc-kr?B?" + __import__("base64").b64encode("홍길동".encode("euc-kr")).decode() + "?= <hong@example.org>\r\n"
               "Subject: =?unknown-charset-zz?B?7ZWc6riA?=\r\nContent-Type: text/plain; charset=no-such-charset\r\n\r\n").encode() + "본문 한글".encode("cp949")
        got = parse.parse(raw)
        self.assertEqual((got["from_name"], got["from_addr"]), ("홍길동", "hong@example.org"))
        self.assertEqual(got["body"], "본문 한글")
        long = parse.parse(make(subject="가" * 2000, sender="x" * 300 + " <a@example.org>"))
        self.assertEqual((len(long["subject"]), len(long["from_name"])), (500, 200))
        dirty = parse.parse(b"From: a@example.org\r\nSubject: one\x00two\x07\r\n\r\nbody\x00\x08end")
        self.assertEqual((dirty["subject"], dirty["body"]), ("onetwo", "bodyend"))
        self.assertEqual(parse.parse(b"")["from_addr"], "")

    def test_display_names_with_brackets_and_commas_survive(self):
        from email.utils import formataddr

        raw = make(sender=formataddr(("슈퍼컴퓨팅센터(아님)", "noreply@example.org")), to=formataddr(("김, 철수", "kim@example.org")) + ", lee@example.org")
        got = parse.parse(raw)
        self.assertEqual((got["from_name"], got["from_addr"]), ("슈퍼컴퓨팅센터(아님)", "noreply@example.org"))
        self.assertEqual(got["to_text"], "김, 철수 <kim@example.org>, lee@example.org")

    def test_attachment_names_are_flattened(self):
        got = parse.parse(make(attachments=[("../../etc/passwd", b"x"), ("..\\..\\boot.ini", b"y"), ("보고서.pdf", b"z"), ("", b"w")]))
        self.assertEqual([a["name"] for a in got["attachments"]][:3], ["passwd", "boot.ini", "보고서.pdf"])
        self.assertTrue(got["attachments"][3]["name"].startswith("attachment-"))


class SyncTests(MailCase):
    def test_first_run_takes_recent_mail_only_and_never_changes_the_server(self):
        self.imap.add(3, make(subject="오래된 메일"), NOW - timedelta(days=45))
        self.imap.add(7, make(subject="최근 메일 1", message_id="<m7@example.org>"), NOW - timedelta(days=3))
        self.imap.add(9, make(subject="최근 메일 2", message_id="<m9@example.org>"), NOW - timedelta(hours=2))
        result = self.sync()
        self.assertEqual((result["mailbox"], result["fetched"]), ("ok", 2))
        self.assertEqual(list(MailMessage.objects.order_by("uid").values_list("uid", "subject", "seen", "box", "direction")),
                         [(7, "최근 메일 1", False, "inbox", "in"), (9, "최근 메일 2", False, "inbox", "in")])
        self.assertEqual(MailMessage.objects.get(uid=9).date, NOW - timedelta(hours=2))   # 서버가 받은 때
        state = MailSyncState.objects.get()
        self.assertEqual((state.uidvalidity, state.last_uid, state.failures, state.error_code), (777, 9, 0, ""))
        self.assertIsNotNone(state.last_ok)
        # 읽기 전용으로 열고, 서버를 바꾸는 명령을 하나도 보내지 않았다. 본문은 PEEK로 읽었다
        self.assertTrue(self.imap.readonly)
        self.assertTrue(self.imap.logged_out)
        self.assertEqual({c[0] for c in self.imap.commands}, {"SELECT", "SEARCH", "FETCH"})
        self.assertTrue(all("PEEK" in c[2] or "RFC822.SIZE" in c[2] for c in self.imap.commands if c[0] == "FETCH"))

    def test_folder_without_uidvalidity_is_a_folder_failure(self):
        self.imap.uidvalidity = 0
        self.imap.add(1, make())
        with self.assertLogs("staffmail.sync", level="WARNING"):
            self.assertEqual(self.sync(), {"mailbox": "failed", "error": "folder_failed"})
        self.assertFalse(MailMessage.objects.exists())

    def test_incremental_and_no_duplicates(self):
        self.imap.add(5, make(subject="하나", message_id="<m5@example.org>"))
        self.assertEqual(self.sync()["fetched"], 1)
        again = self.sync()   # 새 메일이 없으면 서버는 가장 큰 번호를 다시 준다 — 다시 넣지 않는다
        self.assertEqual((again["fetched"], again["skipped"], MailMessage.objects.count()), (0, 0, 1))
        self.imap.add(6, make(subject="둘", message_id="<m6@example.org>"))
        self.imap.add(8, make(subject="셋", message_id="<m8@example.org>"))
        self.assertEqual(self.sync()["fetched"], 2)
        self.assertEqual(MailSyncState.objects.get().last_uid, 8)
        self.assertIn(("SEARCH", None, "UID 6:*"), self.imap.commands)

    def test_uidvalidity_change_restarts_without_duplicating(self):
        self.imap.add(5, make(subject="하나", message_id="<m5@example.org>"))
        self.sync()
        self.imap = FakeImap({1: (make(subject="하나", message_id="<m5@example.org>"), NOW - timedelta(hours=1)),
                              2: (make(subject="새 메일", message_id="<m-new@example.org>"), NOW - timedelta(minutes=5))}, uidvalidity=888)
        result = self.sync()
        self.assertEqual((result["fetched"], result["skipped"]), (1, 1))
        self.assertEqual(sorted(MailMessage.objects.values_list("subject", flat=True)), ["새 메일", "하나"])
        self.assertEqual((MailSyncState.objects.get().uidvalidity, MailSyncState.objects.get().last_uid), (888, 2))

    def test_uidvalidity_change_does_not_duplicate_mail_without_message_id(self):
        """Message-ID 없는 메일은 지운 메일 흔적과 같은 머리글 열쇠(보낸 주소·제목·받은 때·크기)로 겹침을 본다."""
        def no_id(subject, sender):
            return make(subject=subject, body="본문", sender=sender).replace(b"Message-ID: <", b"X-Old-ID: <")

        when = NOW - timedelta(hours=2)
        self.imap.add(1, no_id("아이디 없음", "g@example.org"), when)
        self.imap.add(2, no_id("자동 알림", "robot@example.org"), when)
        self.imap.add(3, no_id("자동 알림", "robot@example.org"), when)   # 같은 회차의 같은 모양 두 통은 서로 다른 메일이다
        self.sync()
        self.assertEqual(MailMessage.objects.filter(message_id="").count(), 3)
        self.imap = FakeImap({7: (no_id("아이디 없음", "g@example.org"), when), 8: (no_id("자동 알림", "robot@example.org"), when),
                              9: (no_id("아이디 없음", "g@example.org"), when + timedelta(minutes=1)),   # 받은 때가 다르면 다른 메일
                              10: (no_id("새 메일", "n@example.org"), NOW - timedelta(minutes=5))}, uidvalidity=888)
        result = self.sync()
        self.assertEqual((result["fetched"], result["skipped"]), (2, 2))
        self.assertEqual(sorted(MailMessage.objects.values_list("subject", flat=True)), ["새 메일", "아이디 없음", "아이디 없음", "자동 알림", "자동 알림"])
        self.assertEqual(MailMessage.objects.get(subject="아이디 없음", date=when).uidvalidity, 777)

    def test_batch_limit_continues_next_run(self):
        for uid in range(1, 8):
            self.imap.add(uid, make(subject=f"메일 {uid}", message_id=f"<b{uid}@example.org>"))
        with mock.patch.object(sync, "BATCH", 3):
            first = self.sync()
            self.assertEqual((first["fetched"], first["left"], MailSyncState.objects.get().last_uid), (3, 4, 3))
            self.sync()
            self.sync()
        self.assertEqual(MailMessage.objects.count(), 7)

    def test_broken_and_oversized_messages_do_not_stop_the_run(self):
        self.imap.add(1, make(subject="정상 1", message_id="<ok1@example.org>"))
        self.imap.add(2, make(subject="큰 메일", message_id="<big@example.org>", body="가" * 5000))
        self.imap.add(3, make(subject="깨질 메일", message_id="<bad@example.org>"))
        self.imap.add(4, make(subject="정상 2", message_id="<ok2@example.org>"))
        real = parse.parse

        def flaky(raw):
            if b"bad@example.org" in raw:
                raise ValueError("깨진 메일")
            return real(raw)

        with mock.patch.object(sync, "MAX_BYTES", 3000), mock.patch("staffmail.parse.parse", side_effect=flaky):
            result = self.sync()
        self.assertEqual(result["fetched"], 4)
        notes = dict(MailMessage.objects.values_list("uid", "note"))
        self.assertEqual(notes, {1: "", 2: "too_large", 3: "parse_failed", 4: ""})
        big = MailMessage.objects.get(uid=2)
        self.assertEqual((big.subject, big.body), ("큰 메일", ""))   # 머리글만 저장한다
        self.assertIn(("FETCH", "2", "(BODY.PEEK[HEADER])"), self.imap.commands)
        self.assertEqual(MailMessage.objects.get(uid=3).subject, "")

    def test_reply_is_linked_to_its_parent(self):
        self.imap.add(1, make(subject="문의", message_id="<q@example.org>"))
        self.imap.add(2, make(subject="Re: 문의", message_id="<r@example.org>", headers={"In-Reply-To": "<q@example.org>"}))
        self.sync()
        self.assertEqual(MailMessage.objects.get(uid=2).parent_id, MailMessage.objects.get(uid=1).pk)

    def test_failures_record_a_code_only_and_back_off(self):
        import imaplib

        self.imap.add(1, make())
        with mock.patch("staffmail.conf.open_imap", side_effect=imaplib.IMAP4.error(f"[AUTH] bad {PASSWORD_MARK} for center@example.org")), \
                self.assertLogs("staffmail.sync", level="WARNING") as logs:
            for _ in range(3):
                self.assertEqual(self.sync(), {"mailbox": "failed", "error": "login_failed"})
            self.assertEqual(self.sync(), {"mailbox": "waiting", "error": "login_failed"})   # 잇달아 세 번 실패하면 잠시 쉰다
        state = MailSyncState.objects.get()
        self.assertEqual((state.failures, state.error_code, state.last_ok), (3, "login_failed", None))
        text = "\n".join(logs.output)
        self.assertNotIn(PASSWORD_MARK, text)
        self.assertNotIn("center@example.org", text)
        with mock.patch("staffmail.conf.open_imap", side_effect=OSError("timed out")), self.assertLogs("staffmail.sync", level="WARNING"):
            self.assertEqual(sync.run(now=NOW + timedelta(hours=2))["error"], "connect_failed")
        self.assertEqual(sync.run(now=NOW + timedelta(hours=4))["mailbox"], "ok")   # 연결이 돌아오면 이어서 가져온다
        state.refresh_from_db()
        self.assertEqual((state.failures, state.error_code, MailMessage.objects.count()), (0, "", 1))

    def test_fetch_error_keeps_what_was_already_saved(self):
        self.imap.add(1, make(subject="하나", message_id="<f1@example.org>"))
        self.imap.add(2, make(subject="둘", message_id="<f2@example.org>"))
        self.imap.fail_fetch = {2}
        with self.assertLogs("staffmail.sync", level="WARNING"):
            self.assertEqual(self.sync(), {"mailbox": "failed", "error": "imap_error"})
        self.assertEqual((MailMessage.objects.count(), MailSyncState.objects.get().last_uid), (1, 1))
        self.imap.fail_fetch = set()
        self.assertEqual(sync.run(now=NOW + timedelta(minutes=5))["fetched"], 1)

    def test_off_when_unconfigured_or_in_debug(self):
        self.imap.add(1, make())
        for settings in ({"HPC_MAILBOX": {**MAILBOX, "password": ""}}, {"HPC_MAILBOX": {**MAILBOX, "user": ""}}, {"DEBUG": True}):
            with override_settings(**settings):
                self.assertEqual(sync.run(), {"mailbox": "off"})
                self.assertEqual(sync.tick(), "꺼짐")
                self.assertEqual(sync.warnings(), [])
                self.assertEqual(ops._inbox(), "꺼짐")
        self.assertEqual(self.imap.commands, [])
        self.assertFalse(MailMessage.objects.exists())
        with override_settings(DEBUG=True):
            self.assertTrue(conf.configured())
            self.assertFalse(conf.live())   # 개발 모드에서는 설정이 있어도 메일 서버에 연결하지 않는다
            self.assertIn("locmem", type(conf.smtp_connection()).__module__)


class AttachmentTests(MailCase):
    def test_allowed_files_are_stored_privately_and_scanned(self):
        self.imap.add(1, make(attachments=[("보고서.pdf", b"%PDF-1.4 fake"), ("run.exe", b"MZ"), ("page.html", b"<script>"), ("큰파일.zip", b"z" * 2000)]))
        with mock.patch.object(sync, "ATTACH_MAX", 1000):
            self.sync()
        rows = {a.name: a for a in MailAttachment.objects.all()}
        self.assertEqual({name: (a.state, a.result) for name, a in rows.items()},
                         {"보고서.pdf": ("queued", ""), "run.exe": ("skipped", "extension"), "page.html": ("skipped", "extension"),
                          "큰파일.zip": ("skipped", "too_large")})
        kept = rows["보고서.pdf"]
        self.assertRegex(kept.stored, r"^[0-9a-f]{40}\.bin$")   # 임의 이름. 원래 이름·확장자는 파일 이름에 쓰지 않는다
        path = sync.file_path(kept)
        self.assertTrue(path.startswith(self.private))
        self.assertEqual(open(path, "rb").read(), b"%PDF-1.4 fake")
        self.assertEqual(os.listdir(os.path.dirname(path)), [kept.stored])   # 저장하지 않은 것은 파일도 없다
        self.assertEqual(rows["run.exe"].stored, "")
        self.assertEqual(sync.scan_due(), 1)
        kept.refresh_from_db()
        self.assertEqual((kept.state, kept.result, self.scanned), ("clean", "scan_passed", [path]))

    def test_scan_outcomes(self):
        self.imap.add(1, make(attachments=[("a.pdf", b"aaa"), ("b.pdf", b"bbb"), ("c.pdf", b"ccc")]))
        self.sync()
        a, b, c = MailAttachment.objects.order_by("pk")
        self.scan_result = {"state": "blocked", "result": "scanner_alert"}
        self.assertEqual(sync.scan_due(), 2)   # 한 번에 두 건
        self.scan_result = {"state": "error", "result": "scanner_error"}
        sync.scan_due(now=1000)
        states = {x.name: (x.state, x.tries) for x in MailAttachment.objects.all()}
        self.assertEqual(states, {"a.pdf": ("blocked", 0), "b.pdf": ("blocked", 0), "c.pdf": ("error", 1)})
        self.assertEqual(sync.scan_due(now=1000 + 60), 0)             # 오류는 한 시간 뒤에 다시
        self.scan_result = {"state": "clean", "result": "scan_passed"}
        self.assertEqual(sync.scan_due(now=1000 + 3700), 1)
        c.refresh_from_db()
        self.assertEqual(c.state, "clean")
        # 파일이 바뀌었으면 차단, 검사기가 없으면 오류(내려받기는 계속 막힌다)
        MailAttachment.objects.filter(pk=c.pk).update(state="queued")
        open(sync.file_path(c), "wb").write(b"tampered")
        sync.scan_due()
        c.refresh_from_db()
        self.assertEqual((c.state, c.result), ("blocked", "hash_mismatch"))
        MailAttachment.objects.filter(pk=a.pk).update(state="queued")
        with mock.patch("applications.scanner.scanner", return_value=""):
            sync.scan_due()
        a.refresh_from_db()
        self.assertEqual((a.state, a.result), ("error", "scanner_unavailable"))

    def test_bad_stored_name_is_never_a_path(self):
        self.assertEqual(sync.file_path(MailAttachment(stored="../../etc/passwd")), "")
        self.assertEqual(sync.file_path(MailAttachment(stored="")), "")


class RetentionAndWarningTests(MailCase):
    def test_purge_after_a_year_removes_body_and_files_but_keeps_headers(self):
        self.imap.add(1, make(subject="오래 둔 메일", body="지워질 본문", attachments=[("a.pdf", b"aaa")]))
        self.imap.add(2, make(subject="최근 메일", message_id="<recent@example.org>", body="남을 본문"))
        self.sync()
        old = MailMessage.objects.get(uid=1)
        path = sync.file_path(old.attachments.get())
        MailMessage.objects.filter(pk=old.pk).update(date=NOW - timedelta(days=366))
        self.assertEqual(sync.purge_old(now=NOW), 1)
        old.refresh_from_db()
        self.assertEqual((old.purged, old.body, old.subject, old.from_addr, old.attachments.count()), (True, "", "오래 둔 메일", "hong@example.org", 0))
        self.assertFalse(os.path.exists(path))
        self.assertEqual(MailMessage.objects.get(uid=2).body, "남을 본문")
        self.assertEqual(sync.purge_old(now=NOW), 0)

    def test_warning_only_when_live_and_stale(self):
        self.assertEqual(len(sync.warnings(now=NOW)), 1)          # 켜져 있는데 한 번도 성공하지 못했다
        self.assertIn("한 번도 동기화되지", sync.warnings(now=NOW)[0])
        self.sync()
        self.assertEqual(sync.warnings(), [])
        MailSyncState.objects.update(last_ok=NOW - timedelta(minutes=45), error_code="login_failed")
        text = sync.warnings(now=NOW)[0]
        self.assertIn("로그인 실패", text)
        self.assertNotIn("center@example.org", text)
        from django.utils import timezone as dj_timezone

        MailSyncState.objects.update(last_ok=dj_timezone.now() - timedelta(minutes=45))
        self.assertTrue(any("담당자 메일함" in line and "로그인 실패" in line for line in ops.warnings()))   # 관리 화면의 운영 경고에 함께 나온다
        with override_settings(HPC_MAILBOX={**MAILBOX, "user": ""}):
            self.assertFalse(any("메일함" in line for line in ops.warnings()))

    def test_tick_runs_all_three(self):
        self.imap.add(1, make(attachments=[("a.pdf", b"aaa")]))
        from django.utils import timezone as dj_timezone

        self.imap.messages[1] = (self.imap.messages[1][0], dj_timezone.now() - timedelta(hours=1))
        result = sync.tick()
        self.assertEqual((result["mailbox"], result["fetched"], result["scanned"], result["purged"]), ("ok", 1, 1, 0))
        self.assertEqual(MailAttachment.objects.get().state, "clean")
