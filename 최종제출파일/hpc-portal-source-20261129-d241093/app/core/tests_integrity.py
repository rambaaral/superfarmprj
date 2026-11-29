"""파일 무결성 점검(P031, core/integrity.py): 임시 폴더에 가짜 서버 모양을 만들어 본다."""
import hashlib
import io
import json
import os
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from applications import ops
from core import integrity


def digest(data):
    return hashlib.sha256(data).hexdigest()


class IntegrityTests(TestCase):
    FILES = {"manage.py": b"print('manage')\n", "accounts/views.py": b"def view():\n    return 1\n",
             "accounts/static/accounts/a.js": b"const a=1;\n", "requirements.txt": b"Django==6.1.3\n"}

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="hpc-fim-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.app, self.web, self.private = self.root / "app", self.root / "web", self.root / "data" / "private"
        for rel, data in self.FILES.items():
            self.put(self.app / rel, data)
        self.put(self.app / "passenger_wsgi.py", b"server only")       # 서버에만 있는 것들: 보지 않는다
        self.put(self.app / "stderr.log", b"log")
        self.put(self.app / "tmp" / "restart.txt", b"")
        self.put(self.app / "accounts" / "__pycache__" / "views.cpython-313.pyc", b"\x00")
        self.put(self.web / ".htaccess", b"PassengerAppRoot x\n")
        self.put(self.web / "static" / "accounts" / "a.js", self.FILES["accounts/static/accounts/a.js"])
        self.put(self.web / "static" / ".htaccess", b"Header set X 1\n")
        self.put(self.web / "hpc-runtime" / "v1" / "tool.sh.wasm", b"\x00asm")
        self.put(self.private / "uploads" / ("a" * 40 + ".pdf"), b"%PDF")
        self.put(self.private / "runtime" / "bin" / "rhwp.sh", b"#!/bin/sh\n")   # 변환 도구 폴더는 보지 않는다
        self.enterContext(self.settings(BASE_DIR=self.app, STATIC_ROOT=self.web / "static", HPC_WEBROOT=str(self.web),
                                        HPC_PRIVATE_DIR=str(self.private)))
        self.account = {"crontab": "c1", ".ssh/authorized_keys": "k1", ".bashrc": "", ".bash_profile": "", ".profile": ""}
        self.enterContext(mock.patch.object(integrity, "account_snapshot", side_effect=lambda: dict(self.account)))
        self.packages = []
        self.enterContext(mock.patch.object(integrity, "check_packages", side_effect=lambda *a: list(self.packages)))
        self.manifest = self.root / "hpc-portal-manifest.json"
        self.manifest.write_text(json.dumps({"bundle_sha256": "b" * 64, "commit": "c" * 40,
                                             "files": {rel: digest(data) for rel, data in self.FILES.items()}}), encoding="utf-8")

    def put(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def install(self, **options):
        out = io.StringIO()
        call_command("hpc_fim", install=str(self.manifest), stdout=out, **options)
        return out.getvalue()

    def found(self, full=True):
        return set(integrity.run(full=full)["items"])

    def test_nothing_is_checked_without_a_baseline(self):
        self.assertEqual(integrity.run(), {"state": "기준 없음"})
        self.assertEqual(integrity.warnings(), [])
        self.assertEqual(ops._integrity(), "기준 없음")

    def test_clean_tree_installs_and_stays_clean(self):
        self.assertIn("기준을 새로 삼았습니다: 목록 bbbbbbbbbbbb", self.install(expect="b" * 64))
        result = integrity.run(full=True)
        self.assertEqual((result["count"], result["items"], result["manifest"], result["full"]), (0, [], "b" * 12, True))
        self.assertEqual(integrity.run(full=False)["count"], 0)
        self.assertEqual(integrity.warnings(), [])
        self.assertEqual(ops._integrity(), {"found": 0, "full": 0})
        self.assertEqual(oct((self.private / "integrity").stat().st_mode & 0o777), "0o700")
        saved = (self.private / "integrity" / "state.json").read_text(encoding="utf-8")
        self.assertNotIn("PassengerAppRoot", saved)   # 내용은 남기지 않는다(해시뿐)

    def test_each_kind_of_change_is_found(self):
        self.install()
        self.put(self.app / "accounts/views.py", b"def view():\n    return 2\n")           # 코드가 바뀜
        (self.app / "manage.py").unlink()                                                # 없어짐
        self.put(self.app / "core" / "shell.py", b"import os\n")                          # 목록에 없는 파일
        self.put(self.web / "static" / "accounts" / "a.js", b"const a=2;\n")              # 공개 정적 파일이 바뀜
        self.put(self.web / "wp-x.php", b"<?php echo 1;")                                 # 공개 폴더의 PHP
        self.put(self.web / "static" / "img.png", b"  <?php system($_GET[1]);")           # 그림인 척하는 PHP
        self.put(self.web / "hpc-runtime" / "v1" / "x.phtml", b"x")                       # 런타임 묶음 안의 실행 파일 이름
        self.put(self.web / ".htaccess", b"PassengerAppRoot x\nAddHandler x .png\n")      # .htaccess가 바뀜
        self.put(self.web / "static" / "accounts" / ".htaccess", b"x")                    # 새 .htaccess
        self.put(self.private / "uploads" / "run.sh", b"#!/bin/sh\n")                     # 비공개 폴더의 실행 파일 이름
        self.put(self.private / "dropbox" / "x.bin", b"x")                                # 비공개 폴더 맨 위의 새 항목
        self.put(self.private / "tick.lock", b"")                                         # 잠금 파일은 평소에도 생긴다
        self.account["crontab"] = "c2"                                                    # crontab이 바뀜
        self.packages = [("pkg-changed", "packages/django/__init__.py")]
        self.assertEqual(self.found(), {
            "changed:app/accounts/views.py", "missing:app/manage.py", "added:app/core/shell.py", "changed:static/accounts/a.js",
            "new-top:webroot/wp-x.php", "exec-file:webroot/wp-x.php", "exec-file:webroot/static/img.png",
            "exec-file:webroot/hpc-runtime/v1/x.phtml", "htaccess-changed:webroot/.htaccess",
            "htaccess-new:webroot/static/accounts/.htaccess", "exec-file:private/uploads/run.sh", "new-top:private/dropbox",
            "account-changed:crontab", "pkg-changed:packages/django/__init__.py"})
        warning = integrity.warnings()
        self.assertEqual(len(warning), 1)
        self.assertIn("기준과 다른 것이 14건", warning[0])
        self.assertIn(warning[0], ops.warnings())
        out = io.StringIO()
        call_command("hpc_fim", report=True, stdout=out)
        self.assertIn("내용이 바뀜 · app/accounts/views.py", out.getvalue())
        self.assertIn("실행될 수 있는 파일 · webroot/wp-x.php", out.getvalue())
        self.assertNotIn("return 2", out.getvalue())

    def test_quick_check_rereads_only_what_changed_and_full_rereads_all(self):
        self.install()
        integrity.run(full=True)
        with mock.patch.object(integrity, "sha256", wraps=integrity.sha256) as read:
            self.assertEqual(integrity.run(full=False)["count"], 0)
            self.assertEqual(read.call_count, 2)   # .htaccess 두 개만(기준값이라 늘 다시 읽는다). 앱·정적 파일은 캐시
            target = self.app / "accounts/views.py"
            target.write_bytes(b"def view():\n    return 3\n")
            self.assertEqual(self.found(full=False), {"changed:app/accounts/views.py"})
        # 크기와 고친 때를 되돌려 놓아도(상태가 바뀐 때는 못 속인다) 전체 점검은 다시 읽는다
        info = (self.app / "manage.py").stat()
        (self.app / "manage.py").write_bytes(b"print('MANAGE')\n")
        os.utime(self.app / "manage.py", ns=(info.st_atime_ns, info.st_mtime_ns))
        self.assertIn("changed:app/manage.py", self.found(full=True))

    def test_install_refuses_a_tree_that_differs_from_the_manifest(self):
        self.put(self.app / "accounts/views.py", b"tampered\n")
        with self.assertRaises(CommandError) as caught:
            self.install()
        self.assertIn("기준으로 삼지 않았습니다", str(caught.exception))
        self.assertIsNone(integrity.manifest())
        with self.assertRaises(CommandError):
            call_command("hpc_fim", install=str(self.manifest), expect="0" * 64, stdout=io.StringIO())

    def test_leftover_files_are_reported_until_accepted(self):
        self.put(self.app / "old" / "gone.py", b"x = 1\n")   # 덮어 풀기는 저장소에서 지운 파일을 서버에서 지우지 않는다
        self.assertIn("목록에 없는 파일 1개는 계속 보고됩니다", self.install())
        self.assertEqual(self.found(), {"added:app/old/gone.py"})
        self.assertIn("알고 있는 것으로 적었습니다", self.install(accept=True))
        self.assertEqual(self.found(), set())
        self.put(self.app / "old" / "new.py", b"x = 2\n")
        self.assertEqual(self.found(), {"added:app/old/new.py"})

    def test_hourly_job_runs_the_check_and_stays_ok_when_something_is_found(self):
        self.install()
        self.put(self.web / "x.php", b"<?php")
        out = io.StringIO()
        call_command("hpc_hourly", stdout=out)
        self.assertRegex(out.getvalue(), r"hpc_hourly integrity\(파일 무결성\): found=2 full=1")
        self.assertTrue(ops.last("hourly")["ok"])   # 찾아도 단계는 성공(예약 작업 멈춤 경고와 섞이지 않게)
        self.assertEqual(integrity.last()["count"], 2)


class PackageRecordTests(TestCase):
    def test_record_mismatch_and_unlisted_startup_files(self):
        import base64

        base = Path(tempfile.mkdtemp(prefix="hpc-fim-pkg-"))
        self.addCleanup(shutil.rmtree, base, True)

        def mark(data):
            return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()

        (base / "pkg").mkdir()
        (base / "pkg" / "__init__.py").write_bytes(b"x = 1\n")
        (base / "pkg" / "mod.py").write_bytes(b"y = 2\n")
        (base / "listed.pth").write_bytes(b"pkg\n")
        (base / "evil.pth").write_bytes(b"import os\n")
        (base / "sitecustomize.py").write_bytes(b"import os\n")
        (base / "pkg-1.0.dist-info").mkdir()
        (base / "pkg-1.0.dist-info" / "RECORD").write_text(
            f"pkg/__init__.py,{mark(b'x = 1' + chr(10).encode())},6\npkg/mod.py,{mark(b'original')},8\npkg/gone.py,{mark(b'z')},1\n"
            f"pkg/__pycache__/gone.cpython-313.pyc,,\nlisted.pth,{mark(b'pkg' + chr(10).encode())},4\npkg-1.0.dist-info/RECORD,,\n", encoding="utf-8")
        self.assertEqual(integrity.check_packages(base), [
            ("pkg-changed", "packages/pkg/mod.py"), ("pkg-missing", "packages/pkg/gone.py"),
            ("pkg-unlisted", "packages/evil.pth"), ("pkg-unlisted", "packages/sitecustomize.py")])

    def test_installed_packages_of_this_environment_can_be_read(self):
        found = integrity.check_packages()
        self.assertIsInstance(found, list)   # 이 환경의 실제 설치 기록을 끝까지 읽는다(무엇이 나오는지는 환경마다 다르다)
