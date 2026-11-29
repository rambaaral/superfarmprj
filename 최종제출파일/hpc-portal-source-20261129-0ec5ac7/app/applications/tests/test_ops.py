"""예약 작업 묶음(hpc_tick·hpc_hourly), 임시 파일 정리, 회원 정보 삭제 뒤에 남는 것, 운영 화면(M5) 시험."""
import fcntl
import io
import os
import time
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Group
from django.core import mail as django_mail
from django.core.management import call_command
from django.test import Client, override_settings
from django.utils import timezone

from accounts.models import IpRule, User
from applications import archive, cleanup, config, mailer, ops, scanner, uploads
from applications.models import Application, Archive, Mail, Scan, Setting, SettingLog

from .base import AppTestCase, role_member, set_settings, open_round
from .test_scanner import FAKE, script

SMTP = "django.core.mail.backends.smtp.EmailBackend"


class TickTests(AppTestCase):
    def run_tick(self):
        out = io.StringIO()
        call_command("hpc_tick", stdout=out)
        return out.getvalue().splitlines()

    def test_order_and_record(self):
        calls = []
        steps = [(key, label, (lambda key=key: calls.append(key) or {"n": 1})) for key, label, _fn in ops.TICK_STEPS]
        with mock.patch.object(ops, "TICK_STEPS", steps):
            lines = self.run_tick()
        self.assertEqual(calls, ["mail", "scan", "archive", "temp", "chat", "inbox", "watch"])  # 메일 대기열 → 첨부 검사 → 보관 → 임시 파일 정리 → 챗봇 색인(P020) → 담당자 메일함(P022)
        self.assertEqual([line.split(":")[0] for line in lines],
                         ["hpc_tick mail(메일 대기열)", "hpc_tick scan(첨부 검사)", "hpc_tick archive(신청서 보관)",
                          "hpc_tick temp(임시 파일 정리)", "hpc_tick chat(챗봇 색인)", "hpc_tick inbox(담당자 메일함)",
                          "hpc_tick watch(1시간 작업 감시)"])
        record = ops.last("tick")
        self.assertRegex(record["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00$")
        self.assertTrue(record["ok"])
        self.assertEqual([(s["key"], s["ok"], s["out"]) for s in record["steps"]],
                         [("mail", True, "n=1"), ("scan", True, "n=1"), ("archive", True, "n=1"), ("temp", True, "n=1"), ("chat", True, "n=1"), ("inbox", True, "n=1"),
                          ("watch", True, "n=1")])

    def test_a_failing_step_does_not_stop_the_rest(self):
        calls = []

        def boom():
            calls.append("scan")
            raise RuntimeError("가상 오류")

        steps = [("mail", "메일 대기열", lambda: calls.append("mail") or "ok"), ("scan", "첨부 검사", boom),
                 ("archive", "신청서 보관", lambda: calls.append("archive") or "ok"),
                 ("temp", "임시 파일 정리", lambda: calls.append("temp") or "ok")]
        with mock.patch.object(ops, "TICK_STEPS", steps), self.assertLogs("applications.ops", level="ERROR"):
            lines = self.run_tick()
        self.assertEqual(calls, ["mail", "scan", "archive", "temp"])
        self.assertIn("hpc_tick scan(첨부 검사): 실패 · 오류: RuntimeError", lines)
        record = ops.last("tick")
        self.assertFalse(record["ok"])
        self.assertEqual([s["ok"] for s in record["steps"]], [True, False, True, True])

    def test_real_steps_survive_each_others_failure(self):
        """진짜 단계로: 검사 단계가 터져도 보관·정리는 돈다."""
        with mock.patch("applications.scanner.tick", side_effect=OSError("가상")), self.assertLogs("applications.ops", level="ERROR"), \
                mock.patch("applications.archive.run", return_value={"exported": 0}) as archived, \
                mock.patch("applications.cleanup.run", return_value={"preview": 0}) as cleaned:
            self.run_tick()
        self.assertEqual((archived.call_count, cleaned.call_count), (1, 1))

    def test_no_overlap(self):
        calls = []
        steps = [("mail", "메일 대기열", lambda: calls.append("mail") or "ok")]
        fd = os.open(os.path.join(self.private, "hpc_tick.lock"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with mock.patch.object(ops, "TICK_STEPS", steps):
                self.assertEqual(self.run_tick(), [ops.LOCKED])
            self.assertEqual(calls, [])
            self.assertEqual(ops.last("tick"), {})  # 건너뛴 실행은 마지막 실행 기록을 바꾸지 않는다
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        with mock.patch.object(ops, "TICK_STEPS", steps):
            self.run_tick()
        self.assertEqual(calls, ["mail"])
        # 5분 작업과 1시간 작업은 서로를 막지 않는다
        fd = os.open(os.path.join(self.private, "hpc_tick.lock"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            out = io.StringIO()
            call_command("hpc_hourly", stdout=out)
            self.assertIn("hpc_hourly members(회원 정리)", out.getvalue())
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def test_local_mail_settings_skip_the_mail_step(self):
        app = self.build("received")  # 처리 상태 안내 한 통이 대기열에 있다
        row = Mail.objects.get(application=app)
        for backend in ("locmem", "filebased", "console", "dummy"):
            with override_settings(EMAIL_BACKEND=f"django.core.mail.backends.{backend}.EmailBackend", EMAIL_FILE_PATH=self.private), \
                    mock.patch("applications.mailer.run") as sender:
                lines = self.run_tick()
            self.assertEqual(lines[0], f"hpc_tick mail(메일 대기열): 건너뜀: 메일 발송 설정이 로컬 전용({backend})이라 메일 대기열을 "
                                       "보내지 않았습니다.")
            self.assertEqual(sender.call_count, 0)
        row.refresh_from_db()
        self.assertEqual((row.status, row.tries), (Mail.QUEUED, 0))  # 「보냄」으로 바뀌지 않는다
        self.assertEqual(django_mail.outbox, [])
        self.assertIn("건너뜀", ops.last("tick")["steps"][0]["out"])

    def test_real_mail_settings_run_the_mail_step(self):
        """SMTP 설정이면 메일 단계가 돈다. 시험에서는 실제로 접속하지 않도록 보내는 함수를 바꿔 둔다."""
        with override_settings(EMAIL_BACKEND=SMTP), mock.patch("applications.mailer.run", return_value={"sent": 0}) as sender:
            self.assertEqual(ops.mail_is_local(), "")
            lines = self.run_tick()
        self.assertEqual(sender.call_count, 1)
        self.assertEqual(lines[0], "hpc_tick mail(메일 대기열): sent=0")

    def test_send_mail_command_is_unchanged(self):
        """hpc_send_mail 명령은 M4 그대로다(건너뛰는 판단은 hpc_tick에만 있다)."""
        self.build("received")
        out = io.StringIO()
        call_command("hpc_send_mail", stdout=out)
        self.assertIn("sent=1", out.getvalue())

    def test_whole_tick_scans_then_archives(self):
        """한 번의 hpc_tick 안에서 검사가 보관보다 먼저 돈다: 검사 통과 → 같은 실행에서 내보내기."""
        import tempfile

        tools = tempfile.mkdtemp(prefix="hpc-test-scan-")
        self.addCleanup(__import__("shutil").rmtree, tools, True)
        app = self.build("withdrawn")
        self.assertEqual(Scan.objects.get(pk=app.files[0]["token"]).state, "queued")
        due = Archive.objects.get(pk=app.pk).due_at
        with override_settings(HPC_SCAN_BIN=script(tools, "fake", FAKE)), mock.patch("applications.archive.now_ts", return_value=due + 1), \
                mock.patch("applications.archive.documents.document", side_effect=self.fake_document):
            scanner.scanner_supports.cache_clear()
            lines = self.run_tick()
        self.assertIn("hpc_tick scan(첨부 검사): probe= scanned=1 results=['clean/scan_passed']", lines)
        self.assertIn("hpc_tick archive(신청서 보관): exported=1 verified=0 purged=0 failed=0 drafts=0", lines)

    def fake_document(self, app, fmt):
        path = os.path.join(self.private, f"doc-{app.pk}.{fmt}")
        with open(path, "wb") as fh:
            fh.write(b"FAKE")
        return path


class HourlyTests(AppTestCase):
    def test_hourly_does_the_cleanup_work(self):
        from accounts.models import PendingSignup, RateBucket

        now = timezone.now()
        PendingSignup.objects.create(email="old@example.org", email_key="k" * 64, token_hash="t" * 64, expires=now - timedelta(hours=1),
                                     created=now - timedelta(hours=2))
        RateBucket.objects.create(bucket="b" * 64, hits=1, expires=now - timedelta(minutes=1))
        gone = User.objects.create(username="gone", email="gone@example.org", withdrawn_at=now - timedelta(days=366), is_active=False)
        kept = User.objects.create(username="kept", email="kept@example.org", withdrawn_at=now - timedelta(days=364), is_active=False)
        from django.contrib.sessions.backends.db import SessionStore
        from django.contrib.sessions.models import Session

        old, live = SessionStore(), SessionStore()
        for store in (old, live):
            store["x"] = 1
            store.create()
        Session.objects.filter(pk=old.session_key).update(expire_date=now - timedelta(days=1))
        out = io.StringIO()
        call_command("hpc_hourly", stdout=out)
        self.assertIn("hpc_hourly sessions(세션 정리): expired=1", out.getvalue())  # P031: 만료된 세션 행만 지운다
        self.assertEqual(list(Session.objects.values_list("pk", flat=True)), [live.session_key])
        self.assertRegex(out.getvalue(), r"hpc_hourly members\(회원 정리\): pending=1 buckets=1 locks=0 members=\d+")
        self.assertFalse(User.objects.filter(pk=gone.pk).exists())
        self.assertTrue(User.objects.filter(pk=kept.pk).exists())
        self.assertFalse(PendingSignup.objects.exists())
        record = ops.last("hourly")
        self.assertTrue(record["ok"])
        self.assertEqual(record["steps"][0]["key"], "members")

    def test_cleanup_command_still_works(self):
        out = io.StringIO()
        call_command("hpc_cleanup", stdout=out)
        self.assertIn("탈퇴 1년 지난 회원 정보 0건", out.getvalue())


class MemberPurgeIntegrityTests(AppTestCase):
    """탈퇴 뒤 1년이 지나 회원 정보가 지워질 때 그 회원이 남긴 것이 깨지지 않는다."""

    def test_records_left_by_a_deleted_member_still_work(self):
        admin = role_member("left-admin@example.org", "사이트 관리자", name="떠난 관리자")
        reviewer = role_member("left-reviewer@example.org", "심사 담당", name="떠난 심사 담당")
        # 떠난 담당자가 남긴 것: 설정 변경 기록, 신청 이력의 처리자, 담당자 확정 값, IP 규칙, 일괄 메일 묶음
        config.save_app_settings({"upload_mb": "5", "demo_receipt": "1"}, admin)
        config.save_archive_switches({"export": "1", "site_purge": "1"}, admin)
        set_settings()
        app = self.build("submitted")
        self.act(reviewer, "transition", app, next="received")
        self.act(reviewer, "staff", app, alloc_nodes="2", alloc_disk="", fee_final="", issued_account="")
        rule = IpRule.objects.create(kind="block", network="203.0.113.7", reason="가상", created_by=admin)
        from applications.models import BulkCampaign

        now = timezone.now()
        campaign = BulkCampaign.objects.create(token="b" * 32, by=admin, created=now, subject="안내", body="본문", filter={}, apps=0,
                                               n=0, status="done", updated=now, cancelled_by=admin)
        queued = Mail.objects.get(application=app)
        # 신청인도, 담당자 둘도 탈퇴한 지 1년이 넘었다
        long_ago = now - timedelta(days=400)
        for user in (admin, reviewer):
            user.groups.clear()
        User.objects.filter(pk__in=[admin.pk, reviewer.pk, self.owner.pk]).update(withdrawn_at=long_ago, is_active=False)
        out = io.StringIO()
        call_command("hpc_hourly", stdout=out)
        self.assertFalse(User.objects.filter(pk__in=[admin.pk, reviewer.pk, self.owner.pk]).exists())
        # 신청은 남고 신청인은 「탈퇴자」로 보인다. 이력의 처리자 번호는 그대로 남아 있어도 화면이 깨지지 않는다
        app = self.fresh(app)
        self.assertIsNone(app.owner_id)
        self.assertEqual([e["by"] for e in app.history if e["type"] in ("received", "staff")], [reviewer.pk, reviewer.pk])
        self.assertEqual(app.data["_staff"]["by"], reviewer.pk)
        viewer = Client()
        viewer.force_login(self.staff)
        detail = viewer.get(f"/application-status/?view=detail&id={app.pk}")
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, app.receipt)
        listing = viewer.get("/application-status/")
        self.assertContains(listing, "탈퇴자")
        # 설정 변경 기록의 「바꾼 사람」은 빈 값이 되고 화면에는 「(삭제된 계정)」으로 보인다
        logs = SettingLog.objects.filter(key__in=["app_settings", "archive_settings"])
        self.assertTrue(logs.exists())
        self.assertEqual(set(logs.values_list("by_id", flat=True)), {None})
        for url in ("/manage/hpc/app-settings/", "/manage/hpc/archive/", "/manage/hpc/notice-log/", "/manage/hpc/bulk-mail/?tab=log"):
            page = viewer.get(url)
            self.assertEqual(page.status_code, 200, url)
        self.assertContains(viewer.get("/manage/hpc/app-settings/"), "(삭제된 계정)")
        self.assertContains(viewer.get("/manage/hpc/archive/"), "(삭제된 계정)")
        # 그 밖의 연결도 빈 값으로 남는다(행은 지워지지 않는다)
        rule.refresh_from_db()
        campaign.refresh_from_db()
        queued.refresh_from_db()
        self.assertEqual((rule.created_by_id, campaign.by_id, campaign.cancelled_by_id, queued.user_id), (None, None, None, None))
        self.assertEqual(viewer.get(f"/manage/accounts/iprule/{rule.pk}/change/").status_code, 200)
        # 받는 사람이 없어진 메일은 보내지 않고 실패로 끝난다(오류로 멈추지 않는다)
        for _ in range(3):
            mailer.send_due(timezone.now() + timedelta(hours=1))
            Mail.objects.filter(pk=queued.pk).update(next_try=timezone.now())
        queued.refresh_from_db()
        self.assertEqual(queued.status, Mail.FAILED)
        self.assertEqual(django_mail.outbox, [])
        # 보관도 그대로 돈다(신청인 번호는 0으로 적힌다)
        self.mark_clean(app)
        self.assertEqual(Group.objects.filter(name="사이트 관리자").count(), 1)


class CleanupTests(AppTestCase):
    def put(self, *parts, age=0, content=b"x"):
        path = os.path.join(self.private, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(content)
        if age:
            past = time.time() - age
            os.utime(path, (past, past))
        return path

    def test_preview_and_pending_and_partial_after_an_hour(self):
        old = [self.put("preview", "preview-old", age=3700), self.put("generated", "5-" + "a" * 16 + "-r11", "pending.pdf", age=3700)]
        new = [self.put("preview", "preview-new", age=3500), self.put("generated", "5-" + "a" * 16 + "-r11", "pending.hwp", age=10),
               self.put("preview", "other-file", age=9999)]
        partial_old = self.put("outbox", "HPC-DEMO-000001-g1.partial-abc", "data.json", age=10)
        os.utime(os.path.dirname(partial_old), (time.time() - 3700,) * 2)
        partial_new = self.put("outbox", "HPC-DEMO-000002-g1.partial-abc", "data.json")
        bundle = self.put("outbox", "HPC-DEMO-000003-g1", "data.json", age=99999)
        Application.objects.create(pk=5, state="draft", data={}, created=timezone.now(), updated=timezone.now())
        out = cleanup.run()
        self.assertEqual((out["preview"], out["pending"], out["partial"]), (1, 1, 1))
        for path in old + [partial_old]:
            self.assertFalse(os.path.exists(path), path)
        for path in new + [partial_new, bundle]:  # 전송 대기 묶음은 건드리지 않는다
            self.assertTrue(os.path.exists(path), path)

    def test_generated_documents_of_gone_or_purged_applications(self):
        alive = self.build("draft")
        purged = self.build("draft", project="지운 과제", project_no="PJ-000002")
        Application.objects.filter(pk=purged.pk).update(data={"_purged": True})
        keep = self.put("generated", f"{alive.pk}-{'a' * 16}-r11", "application.hwpx", age=99999)
        os.utime(os.path.dirname(keep), (time.time() - 99999,) * 2)
        doomed = []
        for app_id in (purged.pk, 987654):
            path = self.put("generated", f"{app_id}-{'b' * 16}-r11", "application.pdf")
            os.utime(os.path.dirname(path), (time.time() - 3700,) * 2)
            doomed.append(path)
        fresh = self.put("generated", f"987655-{'c' * 16}-r11", "application.pdf")  # 방금 만든 것은 둔다
        odd = self.put("generated", "not-a-document-folder", "x", age=99999)
        self.assertEqual(cleanup.run()["generated"], 2)
        for path in doomed:
            self.assertFalse(os.path.exists(os.path.dirname(path)))
        for path in (keep, fresh, odd):
            self.assertTrue(os.path.exists(path), path)

    def test_orphan_uploads_after_a_day(self):
        app = self.build("submitted")
        used = uploads.path_for(app.files[0])
        os.utime(used, (time.time() - 10 * 86400,) * 2)
        old_token, new_token, held_token = "a" * 40, "b" * 40, "c" * 40
        orphan = self.put("uploads", old_token + ".pdf", age=86400 + 60)
        recent = self.put("uploads", new_token + ".pdf", age=86400 - 60)
        held = self.put("uploads", held_token + ".pdf", age=10 * 86400)
        other = self.put("uploads", "readme.txt", age=10 * 86400)
        for token in (old_token, new_token, held_token):
            Scan.objects.create(token=token, ext="pdf", sha="0" * 64)
        Scan.objects.create(token="d" * 40, ext="pdf", sha="0" * 64)  # 파일도 신청도 없는 검사 기록
        # 제출한 신청에는 이미 보관 행이 있다(P008). 그 행을 「지우는 중」으로 둔다
        Archive.objects.update_or_create(app=app, defaults={"state": "purging", "cleanup_files": [{"token": held_token, "ext": "pdf"}],
                                                            "file_sha256": {}})
        out = cleanup.run()
        self.assertEqual((out["uploads"], out["scans"]), (1, 1))
        self.assertFalse(os.path.exists(orphan))
        self.assertFalse(Scan.objects.filter(pk=old_token).exists())
        self.assertFalse(Scan.objects.filter(pk="d" * 40).exists())
        for path in (used, recent, held, other):  # 신청에 딸린 것, 하루가 안 된 것, 보관 표가 지울 것으로 잡고 있는 것은 둔다
            self.assertTrue(os.path.exists(path), path)
        self.assertEqual(Scan.objects.filter(pk__in=[new_token, held_token, app.files[0]["token"]]).count(), 3)

    def test_nothing_to_do_on_an_empty_folder(self):
        self.assertEqual(set(cleanup.run().values()), {0})


class ScreenTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.admin = role_member("site-admin@example.org", "사이트 관리자")
        self.reviewer = role_member("reviewer@example.org", "심사 담당")
        self.a, self.r = Client(), Client()
        self.a.force_login(self.admin)
        self.r.force_login(self.reviewer)

    def test_access(self):
        for url in ("/manage/hpc/operations/", "/manage/hpc/archive/"):
            self.assertEqual(self.a.get(url).status_code, 200, url)
            self.assertEqual(self.r.get(url).status_code, 403, url)  # 심사 담당은 볼 수 없다(지금 사이트의 manage_options 자리)
            self.assertEqual(self.r.post(url, {"op": "probe", "action": "switches"}).status_code, 403)
            self.assertIn(Client().get(url).status_code, (302, 403))
        owner = Client()
        owner.force_login(self.owner)
        self.assertIn(owner.get("/manage/hpc/archive/").status_code, (302, 403))
        index = self.a.get("/manage/hpc/")
        self.assertContains(index, 'href="/manage/hpc/archive/"')
        self.assertContains(index, 'href="/manage/hpc/operations/"')
        self.assertNotContains(self.r.get("/manage/hpc/"), "/manage/hpc/archive/")

    def test_operations_screen(self):
        page = self.a.get("/manage/hpc/operations/")
        self.assertContains(page, "HPC 운영 점검")
        self.assertContains(page, "문서는 외부 서비스로 전송하지 않습니다.")
        self.assertContains(page, "최근 실행(UTC): 아직 없음")
        self.assertContains(page, "최근 기본 시험: 없음 / 미실행")
        self.assertContains(page, "건너뜀: 메일 발송 설정이 로컬 전용(locmem)")
        self.assertContains(page, "서명 DB: ")
        self.assertNotContains(page, scanner.NEW_STOPPED_LABEL)
        ops.tick()
        ops.hourly()
        page = self.a.get("/manage/hpc/operations/")
        self.assertNotContains(page, "아직 없음")
        for label in ("메일 대기열", "첨부 검사", "신청서 보관", "임시 파일 정리", "회원 정리"):
            self.assertContains(page, f"<td>{label}</td>", html=True)
        # 검사기 시험 요청
        asked = self.a.post("/manage/hpc/operations/", {"op": "probe"})
        self.assertContains(asked, "서버 정기 작업에 가상 파일 검사를 요청했습니다. 5분 후 새로고침해 결과를 확인하세요.")
        self.assertTrue(Setting.objects.filter(pk="scan_probe_requested").exists())
        Setting.objects.update_or_create(key="scan_probe", defaults={"value": {"at": "2026-11-24T00:00:00+00:00", "state": "clean",
                                                                              "result": "scan_passed"}})
        self.assertContains(self.a.get("/manage/hpc/operations/"), "최근 기본 시험: 2026-11-24T00:00:00+00:00 / clean")

    def test_stopped_scans_are_listed_with_a_rescan_button(self):
        app = self.build("submitted")
        token = app.files[0]["token"]
        Scan.objects.filter(pk=token).update(state="error", result="permanent_error", tries=5, checked=1_800_000_000)
        page = self.a.get("/manage/hpc/operations/")
        self.assertContains(page, "<h2>검사 실패(담당자 확인 필요)</h2>", html=True)
        self.assertContains(page, token[:8] + "….pdf")
        self.assertContains(page, app.receipt)
        self.assertContains(page, 'value="다시 검사"')
        self.assertContains(page, "<li>error : 1</li>", html=True)
        done = self.a.post("/manage/hpc/operations/", {"op": "rescan", "token": token})
        self.assertContains(done, scanner.NEW_RESCAN_DONE)
        self.assertNotContains(done, "<h2>검사 실패(담당자 확인 필요)</h2>", html=True)
        self.assertEqual(Scan.objects.get(pk=token).state, "queued")
        again = self.a.post("/manage/hpc/operations/", {"op": "rescan", "token": token})
        self.assertContains(again, scanner.NEW_RESCAN_REFUSED)

    def test_archive_screen_list_switches_and_retry(self):
        page = self.a.get("/manage/hpc/archive/")
        self.assertContains(page, "보관 기록이 없습니다.")
        self.assertContains(page, '<input type="checkbox" name="export" value="1" checked>', html=True)  # 기본: 내보내기 켜짐
        self.assertContains(page, '<input type="checkbox" name="site_purge" value="1">', html=True)  # 기본: 삭제 꺼짐
        a = self.build("selected")
        b = self.build("rejected", project="둘째 과제", project_no="PJ-000002")
        Archive.objects.filter(pk=b.pk).update(state="needs_admin", error_code="scan_failed", resume_state="waiting")
        page = self.a.get("/manage/hpc/archive/")
        day = timezone.datetime.fromtimestamp(Archive.objects.get(pk=a.pk).due_at, archive.KST).strftime("%Y-%m-%d")
        self.assertContains(page, f"<td>{a.receipt}</td><td>선정</td><td>보관 대기 (waiting)</td><td>{day}</td>", html=False)
        self.assertContains(page, "<th>내보내기 요청일</th>", html=True)  # 표 머리: 「보관 기한」은 없어졌다(P009)
        self.assertNotContains(page, "보관 기한")
        self.assertNotContains(page, "6개월")
        self.assertContains(page, "신청인이 서명본을 붙여 제출할 때마다(처음 제출·재제출), 그리고 결과(선정·미선정·철회)가 정해질 때")
        self.assertContains(page, "결과가 난 신청의 내용을 그 접수 회차가 끝날 때(이미 끝났으면 마지막 판의 수신 확인 직후) 지우고")
        self.assertContains(page, "담당자 확인 필요 (needs_admin → waiting)")
        self.assertContains(page, "<td>scan_failed</td>", html=True)
        # 다시 시도 단추는 상태가 맞는 행에만 있다
        self.assertContains(page, f'<button name="archive_retry" value="{b.pk}">다시 시도</button>', html=True)
        self.assertNotContains(page, f'name="archive_retry" value="{a.pk}"')
        self.assertNotContains(page, "HWPX만 보관 승인")
        done = self.a.post("/manage/hpc/archive/", {"archive_retry": str(b.pk)})
        self.assertContains(done, "재시도를 예약했습니다.")
        self.assertEqual(Archive.objects.get(pk=b.pk).state, "waiting")
        refused = self.a.post("/manage/hpc/archive/", {"archive_retry": str(a.pk)})
        self.assertContains(refused, "재시도할 수 없는 상태입니다.")
        Archive.objects.filter(pk=b.pk).update(state="needs_admin", error_code="export_error", attempts=5)
        self.assertContains(self.a.get("/manage/hpc/archive/"), "HWPX만 보관 승인")
        self.a.post("/manage/hpc/archive/", {"archive_retry": str(b.pk), "hwpx_only": "1"})
        self.assertTrue(Archive.objects.get(pk=b.pk).hwpx_only)
        # 스위치 저장과 변경 기록
        saved = self.a.post("/manage/hpc/archive/", {"action": "switches", "site_purge": "1"})
        self.assertRedirects(saved, "/manage/hpc/archive/?saved=1", fetch_redirect_response=False)
        self.assertEqual((archive.export_on(), archive.purge_on()), (False, True))
        page = self.a.get("/manage/hpc/archive/?saved=1")
        self.assertContains(page, "설정을 저장했습니다.")
        self.assertContains(page, '<input type="checkbox" name="site_purge" value="1" checked>', html=True)
        self.assertContains(page, "설정 변경 기록")
        # 신청 운영 설정의 같은 이름 설정과 같은 값이다
        self.assertContains(self.a.get("/manage/hpc/app-settings/"), 'name="site_purge" value="1" checked')
        self.assertNotContains(self.a.get("/manage/hpc/app-settings/"), "14일")
        self.assertNotContains(self.a.get("/manage/hpc/app-settings/"), "6개월")
        self.assertContains(self.a.get("/manage/hpc/app-settings/"),
                            "켜면 결과(선정·미선정·철회)가 난 신청의 내용을 그 접수 회차가 끝날 때 지우고(접수번호와 처리 상태 기록은 남김)")
        self.assertNotContains(self.a.get("/manage/hpc/app-settings/"), "탈퇴 처리를 위해")

    def test_undecided_applications_are_shown_after_their_round_ended(self):
        """옛 규칙의 「기한 지남」(마지막으로 바뀐 지 6개월) 목록 자리. 이제 기준은 회차 종료다(P009)."""
        app = self.build("review")
        Application.objects.filter(pk=app.pk).update(updated=timezone.now() - timedelta(days=200))
        page = self.a.get("/manage/hpc/archive/")
        self.assertNotContains(page, archive.NEW_ROUND_OVER)  # 시간이 지난 것만으로는 뜨지 않는다
        self.assertNotContains(page, "기한 지남")
        open_round(end="2020-01-31 18:00")  # 그 회차가 끝났다
        page = self.a.get("/manage/hpc/archive/")
        self.assertContains(page, "<h2>회차 종료 · 담당자 확인 필요</h2>", html=True)
        self.assertContains(page, f"<td>{app.receipt}</td><td>전문가 검토</td><td>base</td>", html=False)
        self.assertNotContains(page, archive.NEW_NO_ROUND)

    def test_applications_without_a_round_mark_are_shown(self):
        draft = self.build("draft")
        done = self.build("rejected", project="둘째 과제", project_no="PJ-000002")
        marked = self.build("draft", project="셋째 과제", project_no="PJ-000003")
        for app in (draft, done):
            Application.objects.filter(pk=app.pk).update(data={k: v for k, v in app.data.items() if k != "_round"})
        page = self.a.get("/manage/hpc/archive/")
        self.assertContains(page, "<h2>회차 표시 없음 · 자동 삭제 안 함</h2>", html=True)
        self.assertContains(page, f'<a href="/application-status/?view=detail&amp;id={draft.pk}">#{draft.pk}</a></td><td></td><td>작성 중</td>')
        self.assertContains(page, f"<td>{done.receipt}</td><td>미선정</td>", html=False)
        self.assertNotContains(page, f"view=detail&amp;id={marked.pk}\"")

    def test_receiver_delay_warning(self):
        app = self.build("selected")
        Archive.objects.filter(pk=app.pk).update(state="exported", exported_at=int(time.time()) - 73 * 3600)
        self.assertContains(self.a.get("/manage/hpc/archive/"), "신청서 보관 수신이 지연되거나 전송 대기 용량이 큽니다.")
        Archive.objects.filter(pk=app.pk).update(exported_at=int(time.time()) - 71 * 3600)
        self.assertNotContains(self.a.get("/manage/hpc/archive/"), "신청서 보관 수신이 지연되거나")
