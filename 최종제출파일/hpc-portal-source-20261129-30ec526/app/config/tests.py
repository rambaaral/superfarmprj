"""환경 파일 읽기(config/envfile.py)와 호스팅 시작 파일(config/wsgi.py)."""
import os
import tempfile
import unittest

from django.conf import settings
from django.test import SimpleTestCase, TestCase

from config import envfile


class ParseTests(SimpleTestCase):
    def test_lines(self):
        text = "# 주석\n\nHPC_A=1\n HPC_B = two words \nHPC_C=\"q=1#x $y\"\nHPC_D='s'\nHPC_E=\nHPC_F=a=b\n"
        self.assertEqual(envfile.parse(text), [("HPC_A", "1"), ("HPC_B", "two words"), ("HPC_C", "q=1#x $y"),
                                               ("HPC_D", "s"), ("HPC_E", ""), ("HPC_F", "a=b")])

    def test_bad_line_names_only_the_line_number(self):
        for bad in ("HPC_A=1\nsecret-value-without-name\n", "HPC_A=1\nlower=secret\n", "HPC_A=1\nexport HPC_B=secret\n"):
            with self.subTest(bad=bad), self.assertRaises(envfile.EnvFileError) as caught:
                envfile.parse(bad)
            self.assertIn("2번째 줄", str(caught.exception))
            self.assertNotIn("secret", str(caught.exception))


class LoadTests(SimpleTestCase):
    def write(self, text, mode=0o600):
        handle = tempfile.NamedTemporaryFile("w", suffix=".env", delete=False, encoding="utf-8")
        handle.write(text)
        handle.close()
        os.chmod(handle.name, mode)
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_no_variable_and_no_default_file_means_nothing_happens(self):
        for environ in ({}, {"HPC_ENV_FILE": ""}):
            self.assertEqual(envfile.load(environ, default="/no/such/hpc-portal.env"), [])
        self.assertFalse(envfile.DEFAULT_FILE.exists(), "로컬·시험에는 정해진 자리의 환경 파일이 없어야 한다")
        self.assertEqual((envfile.DEFAULT_FILE.name, envfile.DEFAULT_FILE.parent), ("hpc-portal.env", settings.BASE_DIR.parent))

    def test_default_file_is_read_when_variable_is_missing(self):
        path = self.write("HPC_NEW=from-default\n")
        environ = {}
        self.assertEqual(envfile.load(environ, default=path), ["HPC_NEW"])
        other = self.write("HPC_NEW=from-variable\n")
        environ = {"HPC_ENV_FILE": other}
        envfile.load(environ, default=path)
        self.assertEqual(environ["HPC_NEW"], "from-variable")  # 변수가 가리키는 파일이 먼저다

    def test_fills_only_missing_names(self):
        path = self.write("HPC_NEW=from-file\nHPC_SET=from-file\n")
        environ = {"HPC_ENV_FILE": path, "HPC_SET": "from-shell"}
        self.assertEqual(envfile.load(environ), ["HPC_NEW"])
        self.assertEqual((environ["HPC_NEW"], environ["HPC_SET"]), ("from-file", "from-shell"))

    def test_byte_order_mark_is_ignored(self):
        path = self.write("﻿HPC_NEW=1\n")
        self.assertEqual(envfile.load({"HPC_ENV_FILE": path}), ["HPC_NEW"])

    def test_missing_file_stops(self):
        with self.assertRaises(envfile.EnvFileError) as caught:
            envfile.load({"HPC_ENV_FILE": "/no/such/hpc.env"})
        self.assertIn("환경 파일이 없습니다", str(caught.exception))

    @unittest.skipUnless(os.name == "posix", "권한 비트는 POSIX에서만 본다")
    def test_file_readable_by_others_stops(self):
        for mode in (0o640, 0o604, 0o644):
            path = self.write("HPC_NEW=1\n", mode)
            environ = {"HPC_ENV_FILE": path}
            with self.subTest(mode=oct(mode)), self.assertRaises(envfile.EnvFileError) as caught:
                envfile.load(environ)
            self.assertIn("chmod 600", str(caught.exception))
            self.assertNotIn("HPC_NEW", environ)


class StartFileTests(SimpleTestCase):
    def test_startup_file_is_config_wsgi_and_no_passenger_file_in_the_repository(self):
        """호스팅은 passenger_wsgi.py를 스스로 쓰고 그 이름의 시작 파일을 거절한다. 시작 파일은 config/wsgi.py, 진입점은 application이다."""
        from config.wsgi import application

        self.assertTrue(callable(application))
        self.assertEqual(settings.WSGI_APPLICATION, "config.wsgi.application")
        self.assertEqual(list(settings.BASE_DIR.rglob("passenger_wsgi.py")), [])

    def test_percent_encoded_path_from_the_hosting_server_is_decoded_once(self):
        """운영 호스팅은 PATH_INFO를 풀지 않고 넘긴다 → 한글 주소가 404였다. 원래 요청 주소와 같을 때만 푼다."""
        from config.wsgi import decoded_path

        seen = {}

        def app(environ, start_response):
            seen["path"] = environ["PATH_INFO"]

        raw = "/%EC%9D%B4%EC%9A%A9-%EC%95%88%EB%82%B4/"
        decoded = "/이용-안내/".encode().decode("iso-8859-1")  # WSGI 규약의 모양
        cases = [
            ({"PATH_INFO": raw, "REQUEST_URI": raw + "?a=%20"}, decoded),            # 운영 호스팅: 풀지 않은 채로 온다
            ({"PATH_INFO": raw.lower(), "REQUEST_URI": raw.lower()}, decoded),
            ({"PATH_INFO": decoded, "REQUEST_URI": raw}, decoded),                     # gunicorn: 이미 풀려 있다
            ({"PATH_INFO": "/a%20b/", "REQUEST_URI": "/a%2520b/"}, "/a%20b/"),         # 이미 풀린 글자 그대로의 %
            ({"PATH_INFO": "/a%20b/"}, "/a%20b/"),                                     # 원래 주소를 모르면 건드리지 않는다
            ({"PATH_INFO": "/center/", "REQUEST_URI": "/center/"}, "/center/"),
        ]
        for environ, expected in cases:
            decoded_path(app)(dict(environ), None)
            self.assertEqual(seen["path"], expected, environ)
        response = self.client.get(raw)  # 시험 클라이언트(규약대로)에서도 한글 주소가 풀린다. 이 주소는 2026-11-28부터 영어 주소로 넘어간다
        self.assertEqual((response.status_code, response["Location"]), (301, "/guide/"))

    def test_database_session_outlives_the_server_idle_limit(self):
        """운영 DB 서버는 쉬는 연결을 60초 뒤에 끊는다. 문서 변환(90초)·첨부 검사 뒤에도 같은 연결로 쓸 수 있어야 한다."""
        command = settings.DATABASES["default"]["OPTIONS"]["init_command"]
        self.assertIn("wait_timeout=3600", command)
        self.assertIn("STRICT_TRANS_TABLES", command)  # 운영 DB 서버는 엄격 모드가 꺼져 있다


class DatabaseCharsetCheckTests(TestCase):
    """운영 DB 서버의 기본 글자 집합은 latin1이다. utf8mb4가 아닌 DB에는 표를 만들지 않게 점검이 멈춘다(core/checks.py)."""

    def test_passes_on_utf8mb4_and_fails_on_latin1(self):
        from unittest import mock

        from core import checks

        self.assertEqual(checks.database_charset(None, databases=["default"]), [])
        self.assertEqual(checks.database_charset(None, databases=None), [])  # DB 점검을 고르지 않으면 묻지 않는다

        class Cursor:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def execute(self, sql): pass
            def fetchone(self): return ("latin1", "latin1_swedish_ci")

        with mock.patch.object(checks.connections["default"], "cursor", lambda: Cursor()):
            errors = checks.database_charset(None, databases=["default"])
        self.assertEqual([e.id for e in errors], ["hpc.E001"])
        self.assertIn("ALTER DATABASE", errors[0].hint)
