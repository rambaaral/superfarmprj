"""2026-11-25 점검에서 보강한 것: 예약 작업 성공 시각과 경고, 기록 파일 정리, 메일 전체 시간당 상한과 연결 재사용,
첨부 토큰으로 신청 찾기(JSON 포함 검색), HWPX mimetype 크기 상한, 검사 통과 전 내려받기 거절."""
import io
import os
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest import mock

from django.core import mail
from django.core.management import call_command
from django.test import Client, override_settings
from django.utils import timezone

from applications import mailer, ops, uploads
from applications.models import Application, Counter, Mail, Scan, Setting

from .base import AppTestCase, hwpx_bytes, member


class HeartbeatTests(AppTestCase):
    def tick(self, steps=None):
        with mock.patch.object(ops, "TICK_STEPS", steps or [("mail", "메일 대기열", lambda: {"n": 1})]):
            call_command("hpc_tick", stdout=io.StringIO())

    def hourly(self):
        with mock.patch.object(ops, "HOURLY_STEPS", [("members", "회원 정리", lambda: {"n": 1})]):
            call_command("hpc_hourly", stdout=io.StringIO())

    def test_never_run_warns_for_both_jobs(self):
        warnings = ops.warnings()
        self.assertEqual(len(warnings), 2)
        self.assertIn("hpc_tick", warnings[0])
        self.assertIn("성공한 기록이 없습니다", warnings[0])
        self.assertIn("hpc_hourly", warnings[1])

    def test_success_clears_warning_and_staleness_brings_it_back(self):
        self.tick()
        self.hourly()
        self.assertEqual(ops.warnings(), [])
        now = datetime.now(dt_timezone.utc)
        self.assertEqual(ops.warnings(now + timedelta(minutes=14)), [])
        late = ops.warnings(now + timedelta(minutes=16))
        self.assertEqual(len(late), 1)
        self.assertIn("hpc_tick", late[0])
        self.assertIn("16분째", late[0])
        self.assertEqual(len(ops.warnings(now + timedelta(hours=2, minutes=1))), 2)

    def test_failed_run_does_not_move_the_success_time(self):
        self.tick()
        first = ops.last_ok("tick")
        Setting.objects.filter(pk="ops_tick_ok").update(value={"at": "2026-01-01T00:00:00+00:00"})

        def boom():
            raise OSError("가상")

        with self.assertLogs("applications.ops", level="ERROR"):
            self.tick([("mail", "메일 대기열", boom)])
        self.assertFalse(ops.last("tick")["ok"])
        self.assertEqual(ops.last_ok("tick"), datetime(2026, 1, 1, tzinfo=dt_timezone.utc))
        self.assertIsNotNone(first)
        self.assertEqual(len(ops.warnings()), 2 if ops.last_ok("hourly") is None else 1)

    def test_locked_run_does_not_move_the_success_time(self):
        from applications import scanner

        with scanner.file_lock("hpc_tick.lock") as held:
            self.assertIsNotNone(held)
            if scanner.fcntl:  # 잠금이 되는 환경에서만
                self.tick()
                self.assertIsNone(ops.last_ok("tick"))

    def test_admin_index_and_operations_page_show_warning_to_staff(self):
        client = Client()
        client.force_login(self.staff)
        body = client.get("/manage/").content.decode()
        self.assertIn("성공한 기록이 없습니다", body)
        self.assertIn('href="/manage/hpc/operations/"', body)
        self.assertIn("성공한 기록이 없습니다", client.get("/manage/hpc/operations/").content.decode())
        self.tick()
        self.hourly()
        self.assertNotIn("성공한 기록이 없습니다", client.get("/manage/").content.decode())
        self.assertNotIn("성공하지 못했습니다", client.get("/manage/hpc/operations/").content.decode())


class LogRotationTests(AppTestCase):
    def test_rotates_only_big_log_files(self):
        with tempfile.TemporaryDirectory() as folder, self.settings(HPC_LOG_DIR=folder), mock.patch.object(ops, "LOG_MAX_BYTES", 100):
            for name, size in (("tick.log", 500), ("hourly.log", 50), ("notes.txt", 500)):
                with open(os.path.join(folder, name), "wb") as fh:
                    fh.write(b"x" * size)
            with open(os.path.join(folder, "tick.log.1"), "wb") as fh:
                fh.write(b"old")
            self.assertEqual(ops._logs(), {"rotated": 1})
            self.assertEqual(sorted(os.listdir(folder)), ["hourly.log", "notes.txt", "tick.log.1"])
            self.assertEqual(os.path.getsize(os.path.join(folder, "tick.log.1")), 500)
            self.assertEqual(ops._logs(), {"rotated": 0})

    def test_missing_folder_is_fine_and_step_is_registered(self):
        with self.settings(HPC_LOG_DIR="/no/such/folder"):
            self.assertEqual(ops._logs(), {"rotated": 0})
        self.assertEqual([key for key, _label, _fn in ops.HOURLY_STEPS], ["members", "sessions", "logs", "integrity", "security"])


class MailTotalCapTests(AppTestCase):
    def queue(self, n):
        now = timezone.now()
        for i in range(n):
            mailer.enqueue(Mail.STATUS, subject=f"제목 {i}", body="본문", user=self.owner, dedupe=f"cap:{i}")
        # 기준 시각은 다음 시각의 10분으로 고정한다(상한은 정각마다 새로 세므로, 정각 근처에 돌려도 「5분 뒤」가 같은 시각 안에 있게).
        return (now + timedelta(hours=1)).replace(minute=10, second=0, microsecond=0)

    @override_settings(HPC_MAIL_HOUR_MAX=3)
    def test_total_cap_stops_and_resumes_next_hour(self):
        t0 = self.queue(5)
        out = mailer.send_due(t0)
        self.assertEqual((out["sent"], out.get("cap")), (3, "total"))
        self.assertEqual(mailer.total_used(t0), 3)
        left = Mail.objects.filter(status=Mail.QUEUED)
        self.assertEqual(left.count(), 2)
        self.assertEqual(set(left.values_list("tries", flat=True)), {0}, "상한에 걸린 행은 시도 횟수를 쓰지 않는다")
        self.assertEqual(mailer.send_due(t0 + timedelta(minutes=5))["sent"], 0)
        out = mailer.send_due(t0 + timedelta(hours=1))
        self.assertEqual(out["sent"], 2)
        self.assertNotIn("cap", out)
        self.assertEqual(len(mail.outbox), 5)

    @override_settings(HPC_MAIL_HOUR_MAX=2)
    def test_failed_attempts_also_use_the_total(self):
        t0 = self.queue(3)
        with mock.patch.object(mailer, "_deliver", side_effect=OSError("가상")):
            out = mailer.send_due(t0)
        self.assertEqual((out["failed"], out.get("cap")), (2, "total"))
        self.assertEqual(mailer.total_used(t0), 2)

    def test_default_cap_is_below_the_mail_service_limit(self):
        from django.conf import settings

        self.assertLess(settings.HPC_MAIL_HOUR_MAX, 500)

    @override_settings(HPC_MAIL_HOUR_MAX=120)
    def test_bulk_screens_show_the_effective_cap(self):
        Setting.objects.update_or_create(key="bulk_settings", defaults={"value": {"enabled": True, "per_hour": 500}})
        self.assertEqual(mailer.bulk_hour_cap(), 120)
        self.assertEqual(mailer.bulk_hour_cap(50), 50)
        client = Client()
        client.force_login(self.staff)
        self.assertIn("시간당 최대 120통", client.get("/manage/hpc/bulk-mail/").content.decode())
        self.assertIn("전체 상한은 시간당 120통", client.get("/manage/hpc/bulk-mail/?tab=settings").content.decode())

    def test_old_total_counters_are_cleaned(self):
        Counter.objects.create(name="mail_hour_2020010100", value=5)
        mailer.housekeeping()
        self.assertFalse(Counter.objects.filter(name="mail_hour_2020010100").exists())

    def test_one_connection_is_shared_and_closed(self):
        t0 = self.queue(3)
        opened = []

        class Fake:
            def __init__(self):
                self.closed = 0
                opened.append(self)

            def open(self):
                return True

            def close(self):
                self.closed += 1

            def send_messages(self, messages):
                return len(messages)

        with mock.patch.object(mailer, "get_connection", side_effect=Fake):
            self.assertEqual(mailer.send_due(t0)["sent"], 3)
        self.assertEqual(len(opened), 1, "한 번 실행에 연결 하나")
        self.assertEqual(opened[0].closed, 1)
        self.assertIsNone(mailer._shared["connection"])

    def test_broken_shared_connection_is_dropped(self):
        t0 = self.queue(2)

        class Broken:
            def open(self):
                return True

            def close(self):
                pass

            def send_messages(self, messages):
                raise OSError("끊김")

        with mock.patch.object(mailer, "get_connection", return_value=Broken()):
            out = mailer.send_due(t0)
        # 첫 통은 끊긴 연결로 실패, 둘째 통은 새 연결(locmem)로 나간다
        self.assertEqual((out["failed"], out["sent"]), (1, 1))


class TokenLookupTests(AppTestCase):
    def test_finds_applications_by_attachment_token(self):
        token_a, token_b = "a" * 40, "b" * 40
        now = timezone.now()
        one = Application.objects.create(owner=self.owner, created=now, updated=now,
                                         files=[{"token": token_a, "ext": "pdf", "name": "x.pdf"}, {"token": token_b, "ext": "pdf"}])
        two = Application.objects.create(owner=self.owner, created=now, updated=now, files=[{"token": token_b, "ext": "pdf"}])
        Application.objects.create(owner=self.owner, created=now, updated=now, files=[], data={"note": token_a})
        self.assertEqual(list(uploads.apps_with_token(token_a)), [one])
        self.assertEqual(set(uploads.apps_with_token(token_b)), {one, two})
        self.assertFalse(uploads.apps_with_token("c" * 40).exists())

    def test_refuses_odd_tokens(self):
        for bad in ("", "%", "a" * 39, "A" * 40, "a" * 40 + "'", None, {"$ne": 1}):
            self.assertFalse(uploads.apps_with_token(bad).exists(), repr(bad))


class UploadCheckTests(AppTestCase):
    def test_hwpx_with_big_mimetype_entry_is_refused(self):
        self.assertTrue(uploads._is_hwpx(hwpx_bytes()))
        self.assertFalse(uploads._is_hwpx(hwpx_bytes(mimetype=b"application/hwp+zip" + b" " * 100)))
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("mimetype", b"application/hwp+zip" + b"\x00" * (5 * 1024 * 1024))
            z.writestr("Contents/section0.xml", "<x/>")
        self.assertLess(len(buffer.getvalue()), 100 * 1024, "작게 눌린 큰 항목")
        self.assertFalse(uploads._is_hwpx(buffer.getvalue()))

    def test_download_is_refused_until_scan_is_clean(self):
        app = self.build("submitted")
        entry = app.files[0]
        client = Client()
        client.force_login(self.owner)
        url = f"/application-status/?view=download&id={app.pk}&file={entry['token']}"
        for state in ("queued", "error", "blocked"):
            Scan.objects.update_or_create(pk=entry["token"], defaults={"ext": entry["ext"], "sha": entry["sha256"], "state": state})
            response = client.get(url)
            self.assertEqual(response.status_code, 400, state)
            self.assertNotIn("Content-Disposition", response)
        Scan.objects.filter(pk=entry["token"]).update(state="clean")
        response = client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        other = Client()
        other.force_login(member("third@example.org", name="셋째"))
        self.assertEqual(other.get(url).status_code, 403, "남의 신청 첨부는 받지 못한다")
