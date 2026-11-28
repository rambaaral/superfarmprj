"""P031: 챗봇 API는 JSON 본문만 받는다(폼 본문을 보내면 500이 나던 것)."""
from django.test import Client, TestCase


class ChatContentTypeTests(TestCase):
    def test_form_bodies_are_refused_without_a_server_error(self):
        client = Client(enforce_csrf_checks=True)
        token = client.get("/ai-chatbot/").cookies["csrftoken"].value
        multipart = client.post("/ai-chatbot/api/", {"csrfmiddlewaretoken": token, "question": "x"}, HTTP_X_CSRFTOKEN=token)
        self.assertEqual((multipart.status_code, multipart.json()["message"]), (415, "content-type"))
        encoded = client.post("/ai-chatbot/api/", "question=x", content_type="application/x-www-form-urlencoded", HTTP_X_CSRFTOKEN=token)
        self.assertEqual(encoded.status_code, 415)
        with_charset = client.post("/ai-chatbot/api/", "{}", content_type="application/json; charset=utf-8", HTTP_X_CSRFTOKEN=token)
        self.assertEqual(with_charset.status_code, 400)   # JSON이면 전처럼 질문 검사까지 간다
