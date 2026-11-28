"""오류 화면(403·500)과 요청 오류 기록(2026-11-27 최종 점검 B1·B2).

시험 전용 주소(/hpc-test-boom/, /hpc-test-forbidden/)는 이 모듈을 ROOT_URLCONF로 줄 때만 있다. 나머지 주소는 사이트 것을 그대로 쓴다.
"""
import io
import logging

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.test import Client, TestCase, override_settings
from django.urls import include, path

from accounts.models import User

SECRET = "hpc-internal-detail-7f3a"


def boom(request):
    raise RuntimeError(SECRET)


def forbidden(request):
    raise PermissionDenied(SECRET)


urlpatterns = [
    path("hpc-test-boom/", boom),
    path("hpc-test-forbidden/", forbidden),
    path("", include("config.urls")),
]


def stderr_handler():
    handlers = [h for h in logging.getLogger("django.request").handlers if h.name == "hpc_stderr"]
    assert len(handlers) == 1, handlers
    return handlers[0]


@override_settings(ROOT_URLCONF="core.tests_errors", DEBUG=False)
class ErrorPageTests(TestCase):
    def setUp(self):
        self.client = Client(raise_request_exception=False)
        handler = stderr_handler()
        self.out = io.StringIO()
        old = handler.setStream(self.out)
        self.addCleanup(handler.setStream, old)

    def assert_no_internals(self, html):
        for word in (SECRET, "Traceback", "RuntimeError", "PermissionDenied", "settings.py", "DEBUG"):
            self.assertNotIn(word, html)

    def test_500_is_static_korean_page(self):
        response = self.client.get("/hpc-test-boom/")
        self.assertEqual(response.status_code, 500)
        html = response.content.decode()
        self.assertIn('<html lang="ko">', html)
        self.assertIn("<h1>일시적인 오류가 발생했습니다</h1>", html)
        self.assertIn('href="/static/theme/portal.css"', html)
        self.assertNotIn("<script", html)
        self.assert_no_internals(html)

    def test_403_uses_site_frame(self):
        response = self.client.get("/hpc-test-forbidden/")
        self.assertEqual(response.status_code, 403)
        html = response.content.decode()
        self.assertIn("<h1>접근 권한이 없습니다</h1>", html)
        self.assertIn('id="hpc-portal-css"', html)  # 404 화면과 같은 공통 틀
        self.assertIn("메인페이지로 이동", html)
        self.assert_no_internals(html)

    def test_manage_permission_denied_uses_same_page(self):
        staff = User(username="hpc_err_staff", email="err-staff@example.org", name="가상 담당자", is_staff=True)
        staff.set_password("correct horse battery staple")
        staff.save()  # 담당자지만 모델 권한이 없다 → 관리 화면이 PermissionDenied
        self.client.force_login(staff)
        response = self.client.get("/manage/accounts/user/")
        self.assertEqual(response.status_code, 403)
        html = response.content.decode()
        self.assertIn("<h1>접근 권한이 없습니다</h1>", html)
        self.assert_no_internals(html)

    def test_500_traceback_goes_to_stderr_without_debug(self):
        self.client.get("/hpc-test-boom/?q=1", HTTP_COOKIE="sessionid=cookie-value-9d1e")
        text = self.out.getvalue()
        self.assertIn("ERROR django.request Internal Server Error: /hpc-test-boom/", text)
        self.assertIn("Traceback (most recent call last)", text)
        self.assertIn("RuntimeError: " + SECRET, text)
        self.assertNotIn("cookie-value-9d1e", text)  # 기본 형식: 쿠키·요청 본문을 싣지 않는다
        self.assertEqual(text.count("Internal Server Error"), 1)

    def test_404_warning_is_not_written(self):
        self.client.get("/hpc-test-missing-page/")
        self.assertEqual(self.out.getvalue(), "")  # ERROR 미만(404 등)은 내지 않는다


class LoggingSettingTests(TestCase):
    def test_debug_console_is_not_doubled(self):
        """DEBUG가 켜져 있으면 Django 기본 console 처리기가 내므로 이 처리기는 아무것도 쓰지 않는다."""
        handler = stderr_handler()
        out = io.StringIO()
        old = handler.setStream(out)
        try:
            record = logging.LogRecord("django.request", logging.ERROR, __file__, 1, "Internal Server Error: /x/", None, None)
            with override_settings(DEBUG=True):
                handler.handle(record)
            self.assertEqual(out.getvalue(), "")
            with override_settings(DEBUG=False):
                handler.handle(record)
            self.assertIn("Internal Server Error: /x/", out.getvalue())
        finally:
            handler.setStream(old)

    def test_existing_loggers_are_kept(self):
        self.assertFalse(settings.LOGGING["disable_existing_loggers"])
        self.assertNotIn("", settings.LOGGING["loggers"])  # 루트(앱 로거가 기대는 기본 출력)는 건드리지 않는다
        self.assertEqual([h.name for h in logging.getLogger("django.security").handlers], ["hpc_security_stderr"])
