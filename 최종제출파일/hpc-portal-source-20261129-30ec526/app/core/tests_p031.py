"""P031: 요청 본문 크기 상한(본문을 읽기 전에 Content-Length로 끊는다)."""
from unittest import mock

from django.test import TestCase

from core import middleware


class BodySizeLimitTests(TestCase):
    def post(self, path, length):
        return self.client.generic("POST", path, b"x", content_type="multipart/form-data; boundary=a", CONTENT_LENGTH=str(length))

    def test_large_post_is_refused_before_the_body_is_parsed(self):
        with mock.patch("django.http.request.HttpRequest._load_post_and_files") as parse:
            response = self.post("/login/", middleware.BODY_MAX_OTHER + 1)
        self.assertEqual((response.status_code, response["Cache-Control"]), (413, "no-store"))
        parse.assert_not_called()
        self.assertEqual(self.post("/ai-chatbot/api/", 6 * 1024 * 1024).status_code, 413)
        self.assertEqual(self.post("/login/", "많이").status_code, 413)   # 숫자가 아닌 길이

    def test_upload_addresses_take_attachment_sizes(self):
        for path in ("/application/", "/application-status/", "/manage/hpc/mail/compose/"):
            self.assertNotEqual(self.post(path, 25 * 1024 * 1024).status_code, 413, path)
            self.assertEqual(self.post(path, middleware.BODY_MAX_UPLOAD + 1).status_code, 413, path)

    def test_ordinary_requests_pass(self):
        self.assertEqual(self.client.post("/login/", {"log": "nobody@example.org", "pwd": "x" * 20}).status_code, 302)
        self.assertEqual(self.client.get("/").status_code, 200)
