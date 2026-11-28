"""첨부 검사(M5) 시험. 기준: docs/m0/parts/C-메일-예약작업-보관.md 6절, operations.php.

대부분은 가짜 검사기(종료 코드만 흉내 내는 셸 스크립트)로 돈다. 실제 clamscan을 쓰는 시험은 느리고 서명 DB가 있어야 하므로
꼬리표 `clamscan`을 달고 환경 변수 HPC_TEST_CLAMSCAN=1일 때만 돈다:

    docker compose exec -T -e HPC_TEST_CLAMSCAN=1 web python manage.py test applications.tests.test_scanner --tag clamscan
"""
import fcntl
import os
import stat
import tempfile
import unittest

from django.test import override_settings, tag

from applications import scanner, uploads
from applications.management.commands import hpc_scan_check
from applications.models import Scan, Setting

from .base import AppTestCase

MARK = "HPC-FAKE-ALERT"
# 가짜 검사기: 마지막 인자가 검사할 파일이다. 없으면 2, 표식이 들어 있으면 1, 아니면 0. --help에는 아무것도 내지 않는다.
FAKE = """#!/bin/sh
for last; do :; done
[ "$last" = "--help" ] && exit 0
echo "$@" >> "$0.calls"
[ -f "$last" ] || exit 2
grep -q %s "$last" && exit 1
exit 0
""" % MARK


def script(folder, name, body):
    path = os.path.join(folder, name)
    with open(path, "w") as fh:
        fh.write(body)
    os.chmod(path, stat.S_IRWXU)
    return path


class ScanCase(AppTestCase):
    def setUp(self):
        super().setUp()
        self.tools = tempfile.mkdtemp(prefix="hpc-test-scan-")
        self.addCleanup(__import__("shutil").rmtree, self.tools, True)
        self.fake = script(self.tools, "fake-clamscan", FAKE)
        self.enterContext(override_settings(HPC_SCAN_BIN=self.fake, HPC_SCAN_DB=""))
        scanner.scanner_supports.cache_clear()

    def attachment(self, content=b"%PDF-1.4 harmless\n", ext="pdf", token=None):
        """검사 기록이 「대기」인 첨부 하나(파일 + Scan 행)."""
        import hashlib
        import secrets

        token = token or secrets.token_hex(20)
        os.makedirs(os.path.join(self.private, "uploads"), exist_ok=True)
        with open(os.path.join(self.private, "uploads", f"{token}.{ext}"), "wb") as fh:
            fh.write(content)
        entry = {"token": token, "ext": ext, "name": "a." + ext, "type": "signed", "sha256": hashlib.sha256(content).hexdigest()}
        uploads.record(entry)
        return entry

    def row(self, entry):
        return Scan.objects.get(pk=entry["token"])


class PathTests(ScanCase):
    """검사 5경로(가짜 검사기). 실제 clamscan으로는 RealScannerTests와 `python manage.py hpc_scan_check`."""

    def test_clean_file_passes(self):
        e = self.attachment()
        self.assertEqual(scanner.scan_one(self.row(e), 1000), {"state": "clean", "result": "scan_passed"})
        row = self.row(e)
        self.assertEqual((row.state, row.result, row.checked, row.tries), ("clean", "scan_passed", 1000, 0))

    def test_alert_blocks(self):
        e = self.attachment(b"%PDF-1.4 " + MARK.encode())
        self.assertEqual(scanner.scan_one(self.row(e)), {"state": "blocked", "result": "scanner_alert"})
        self.assertEqual(self.row(e).state, "blocked")

    def test_missing_file_is_error(self):
        e = self.attachment()
        os.unlink(uploads.path_for(e))
        self.assertEqual(scanner.scan_one(self.row(e)), {"state": "error", "result": "file_unavailable"})
        # 검사기에 없는 파일을 넘기면 검사기 오류(종료 코드 2)
        self.assertEqual(scanner.run_scan(scanner.scan_args(self.fake, os.path.join(self.tools, "missing.pdf"))),
                         {"state": "error", "result": "scanner_error"})

    def test_stuck_scanner_times_out(self):
        slow = script(self.tools, "slow", "#!/bin/sh\nsleep 30\n")
        self.assertEqual(scanner.run_scan([slow], 1), {"state": "error", "result": "timeout"})

    def test_scanner_that_cannot_run(self):
        self.assertEqual(scanner.run_scan([os.path.join(self.tools, "no-such-bin")], 3), {"state": "error", "result": "start_failed"})
        with override_settings(HPC_SCAN_BIN=os.path.join(self.tools, "no-such-bin")):
            e = self.attachment()
            self.assertEqual(scanner.scan_one(self.row(e)), {"state": "error", "result": "scanner_unavailable"})

    def test_other_exit_codes_are_errors(self):
        broken = script(self.tools, "broken", "#!/bin/sh\nexit 40\n")
        self.assertEqual(scanner.run_scan([broken, "x"]), {"state": "error", "result": "scanner_error"})

    def test_arguments_are_the_same_as_php(self):
        e = self.attachment()
        scanner.scan_one(self.row(e))
        with open(self.fake + ".calls") as fh:
            call = fh.read().strip()
        self.assertEqual(call, "--no-summary --infected --alert-encrypted=yes --alert-exceeds-max=yes --max-filesize=12M "
                               "--max-scansize=40M --max-files=500 --max-recursion=16 -- " + uploads.path_for(e))

    def test_cvdcertsdir_only_when_supported(self):
        helpful = script(self.tools, "helpful", "#!/bin/sh\necho '    --cvdcertsdir=DIRECTORY'\n")
        self.assertEqual(scanner.scan_args(helpful, "/x")[1], "--cvdcertsdir=" + scanner.CERTS_DIR)
        self.assertTrue(os.path.isfile(os.path.join(scanner.CERTS_DIR, "clamav.crt")))
        self.assertNotIn("--cvdcertsdir", " ".join(scanner.scan_args(self.fake, "/x")))

    def test_hash_mismatch_blocks_before_and_after(self):
        e = self.attachment()
        with open(uploads.path_for(e), "ab") as fh:
            fh.write(b"tampered")
        self.assertEqual(scanner.scan_one(self.row(e)), {"state": "blocked", "result": "hash_mismatch"})
        # 검사하는 사이에 파일이 바뀐 경우: 통과했어도 차단
        e2 = self.attachment(b"%PDF-1.4 second\n")
        changer = script(self.tools, "changer", '#!/bin/sh\nfor last; do :; done\n[ "$last" = "--help" ] && exit 0\necho x >> "$last"\nexit 0\n')
        with override_settings(HPC_SCAN_BIN=changer):
            self.assertEqual(scanner.scan_one(self.row(e2)), {"state": "blocked", "result": "hash_mismatch"})

    def test_oversize_file_is_unavailable(self):
        e = self.attachment()
        with open(uploads.path_for(e), "ab") as fh:
            fh.truncate(uploads.SCAN_LIMIT + 1)
        self.assertEqual(scanner.scan_one(self.row(e))["result"], "file_unavailable")


class PickTests(ScanCase):
    def test_two_per_run_oldest_first_and_only_queued_or_stale_errors(self):
        now = 1_000_000
        a, b, c, d, e, f = (self.attachment() for _ in range(6))
        Scan.objects.filter(pk=a["token"]).update(state="clean", result="scan_passed", checked=5)
        Scan.objects.filter(pk=b["token"]).update(state="blocked", result="scanner_alert", checked=5)
        Scan.objects.filter(pk=c["token"]).update(state="error", result="scanner_error", checked=now - 3599)  # 아직 1시간 전
        Scan.objects.filter(pk=d["token"]).update(state="error", result="scanner_error", checked=now - 3601)
        Scan.objects.filter(pk=e["token"]).update(state="queued", checked=0)
        Scan.objects.filter(pk=f["token"]).update(state="error", result="permanent_error", checked=1)  # 멈춘 것
        self.assertEqual([r.token for r in scanner.due_rows(now)], [e["token"], d["token"]])
        out = scanner.tick(now)
        self.assertEqual(out["scanned"], 2)
        self.assertEqual(self.row(e).state, "clean")
        self.assertEqual(self.row(d).state, "clean")
        self.assertEqual([self.row(x).state for x in (a, b, c, f)], ["clean", "blocked", "error", "error"])
        self.assertEqual(scanner.tick(now)["scanned"], 0)  # 남은 것이 없다(c는 아직 1시간 전, f는 멈춤)
        self.assertEqual(scanner.tick(now + 2)["scanned"], 1)  # c가 1시간을 넘김

    def test_batch_is_two_even_when_more_wait(self):
        for _ in range(5):
            self.attachment()
        self.assertEqual(scanner.tick(100)["scanned"], 2)
        self.assertEqual(Scan.objects.filter(state="queued").count(), 3)

    def test_error_retries_hourly_then_stops_after_five(self):
        e = self.attachment()
        os.unlink(uploads.path_for(e))
        now = 1_000_000
        for n in range(1, 5):
            self.assertEqual(scanner.tick(now)["results"], ["error/file_unavailable"])
            row = self.row(e)
            self.assertEqual((row.state, row.result, row.tries), ("error", "file_unavailable", n))
            self.assertEqual(scanner.tick(now + 3600)["scanned"], 0)  # 꼭 1시간 뒤에는 아직
            now += 3601
        self.assertEqual(scanner.tick(now)["results"], ["error/permanent_error"])  # 5회째
        row = self.row(e)
        self.assertEqual((row.state, row.result, row.tries), ("error", "permanent_error", 5))
        self.assertEqual(scanner.tick(now + 10 * 3600)["scanned"], 0)  # 더 검사하지 않는다
        self.assertEqual([r.token for r in scanner.stopped_rows()], [e["token"]])
        self.assertEqual(uploads.scan_label(e), "검사 오류 · 다운로드 차단")

    def test_success_resets_the_count(self):
        e = self.attachment()
        path = uploads.path_for(e)
        os.rename(path, path + ".away")
        scanner.tick(1000)
        self.assertEqual(self.row(e).tries, 1)
        os.rename(path + ".away", path)
        scanner.tick(1000 + 3601)
        row = self.row(e)
        self.assertEqual((row.state, row.tries), ("clean", 0))

    def test_environment_failures_do_not_count(self):
        """검사기가 없거나, 해가 없는 글 파일도 통과시키지 못하는 상태(서명 DB 없음 등)면 횟수를 올리지 않는다."""
        e = self.attachment()
        now = 1_000_000
        broken = script(self.tools, "broken", '#!/bin/sh\nfor last; do :; done\n[ "$last" = "--help" ] && exit 0\nexit 2\n')
        with override_settings(HPC_SCAN_BIN=broken):
            for _ in range(7):
                self.assertEqual(scanner.tick(now)["results"], ["error/scanner_error"])
                now += 3601
        with override_settings(HPC_SCAN_BIN=os.path.join(self.tools, "gone")):
            for _ in range(7):
                self.assertEqual(scanner.tick(now)["results"], ["error/scanner_unavailable"])
                now += 3601
        self.assertEqual(self.row(e).tries, 0)
        self.assertEqual(scanner.tick(now)["results"], ["clean/scan_passed"])  # 검사기가 돌아오면 통과

    def test_file_specific_scanner_errors_count(self):
        """다른 파일은 통과하는데 이 파일만 검사기 오류가 나면 센다."""
        e = self.attachment(b"%PDF-1.4 CHOKE\n")
        picky = script(self.tools, "picky", '#!/bin/sh\nfor last; do :; done\n[ "$last" = "--help" ] && exit 0\n'
                                            'grep -q CHOKE "$last" && exit 2\nexit 0\n')
        now = 1_000_000
        with override_settings(HPC_SCAN_BIN=picky):
            for _ in range(5):
                scanner.tick(now)
                now += 3601
        self.assertEqual((self.row(e).result, self.row(e).tries), ("permanent_error", 5))

    def test_rescan_puts_stopped_row_back(self):
        e = self.attachment()
        Scan.objects.filter(pk=e["token"]).update(state="error", result="permanent_error", tries=5, checked=9)
        scanner.rescan(e["token"])
        row = self.row(e)
        self.assertEqual((row.state, row.result, row.tries, row.checked), ("queued", "", 0, 0))
        Scan.objects.filter(pk=e["token"]).update(state="blocked", result="scanner_alert")
        from accounts.errors import Refused

        with self.assertRaises(Refused):
            scanner.rescan(e["token"])  # 차단된 것은 다시 검사하지 않는다
        with self.assertRaises(Refused):
            scanner.rescan("0" * 40)


class LockAndProbeTests(ScanCase):
    def test_second_run_skips_while_first_holds_the_lock(self):
        e = self.attachment()
        path = os.path.join(self.private, "scan-worker.lock")
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.assertEqual(scanner.tick(100), {"skipped": "locked"})
            self.assertEqual(self.row(e).state, "queued")
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        self.assertEqual(scanner.tick(100)["scanned"], 1)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_probe_request_and_result(self):
        self.assertEqual(scanner.tick(100)["probe"], "")  # 요청이 없으면 시험하지 않는다
        self.assertEqual(scanner.probe_result(), {})
        scanner.request_probe()
        self.assertEqual(scanner.tick(100)["probe"], "clean")
        result = scanner.probe_result()
        self.assertEqual((result["state"], result["result"]), ("clean", "scan_passed"))
        self.assertRegex(result["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00$")
        self.assertFalse(Setting.objects.filter(pk="scan_probe_requested").exists())
        self.assertEqual(os.listdir(os.path.join(self.private, "preview")), [])  # 임시 파일은 남지 않는다
        with override_settings(HPC_SCAN_BIN=os.path.join(self.tools, "gone")):
            scanner.request_probe()
            scanner.tick(100)
            self.assertEqual(scanner.probe_result()["result"], "scanner_unavailable")


class DownloadGateTests(ScanCase):
    """통과 전 내려받기 거절(M3)과 검사 실행(M5)의 연결."""

    def test_refused_until_the_scan_passes_then_allowed(self):
        from django.test import Client

        app = self.build("submitted")
        entry = app.files[0]
        client = Client()
        client.force_login(self.owner)
        url = f"/application-status/?view=download&id={app.pk}&file={entry['token']}"
        refused = client.get(url)
        self.assertEqual(refused.status_code, 400)
        self.assertContains(refused, "첨부파일 안전성 검사 완료 전에는 다운로드할 수 없습니다.", status_code=400)
        self.assertEqual(scanner.tick()["results"], ["clean/scan_passed"])
        allowed = client.get(url)
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(b"".join(allowed.streaming_content) if allowed.streaming else allowed.content,
                         open(uploads.path_for(entry), "rb").read())

    def test_blocked_and_stopped_files_stay_refused_even_for_staff(self):
        from django.test import Client

        app = self.build("submitted")
        entry = app.files[0]
        staff = Client()
        staff.force_login(self.staff)
        url = f"/application-status/?view=download&id={app.pk}&file={entry['token']}"
        for state, result in (("blocked", "scanner_alert"), ("error", "permanent_error"), ("error", "timeout")):
            Scan.objects.filter(pk=entry["token"]).update(state=state, result=result)
            self.assertEqual(staff.get(url).status_code, 400, state)


@tag("clamscan")
@unittest.skipUnless(os.environ.get("HPC_TEST_CLAMSCAN") == "1", "실제 clamscan 시험은 HPC_TEST_CLAMSCAN=1일 때만 돈다(느림, 서명 DB 필요)")
class RealScannerTests(AppTestCase):
    """실제 clamscan으로 다섯 경로. 시험 문자열(EICAR) 파일은 컨테이너의 임시 폴더에만 만들고 지운다."""

    def test_five_paths(self):
        with override_settings(HPC_SCAN_BIN="", HPC_SCAN_DB=""):
            scanner.scanner_supports.cache_clear()
            self.assertTrue(scanner.scanner(), "clamscan이 없다")
            self.assertTrue(scanner.database_info()["files"], "공식 서명 DB가 없다")
            lines = []
            results = hpc_scan_check.run_cases(lines.append)
        self.assertEqual(len(results), 5)
        self.assertEqual([ok for _label, ok, _got, _took in results], [True] * 5, "\n".join(lines))

    def test_real_scanner_through_the_tick(self):
        import hashlib
        import secrets

        with override_settings(HPC_SCAN_BIN="", HPC_SCAN_DB=""):
            scanner.scanner_supports.cache_clear()
            os.makedirs(os.path.join(self.private, "uploads"), exist_ok=True)
            entries = []
            for content in (b"%PDF-1.4 harmless\n", hpc_scan_check.EICAR.encode()):
                token = secrets.token_hex(20)
                with open(os.path.join(self.private, "uploads", token + ".pdf"), "wb") as fh:
                    fh.write(content)
                entry = {"token": token, "ext": "pdf", "sha256": hashlib.sha256(content).hexdigest()}
                uploads.record(entry)
                entries.append(entry)
            scanner.tick()
            self.assertEqual(Scan.objects.get(pk=entries[0]["token"]).state, "clean")
            self.assertEqual(Scan.objects.get(pk=entries[1]["token"]).state, "blocked")
