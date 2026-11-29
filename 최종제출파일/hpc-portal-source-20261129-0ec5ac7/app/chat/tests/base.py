"""챗봇 시험의 기반. 외부 AI는 절대 부르지 않는다.

- 모든 시험에서 chat.gemini.generate를 가짜로 바꾼다. 시험이 응답(self.ai)을 정하지 않았는데 불리면 실패한다.
- 그 가짜를 거치지 않은 요청이 나가려 해도(urllib) 실패하게 막는다.
자료는 모두 가상 자료다(testdata/cases.json, example.org).
"""
import json
import re
from datetime import date, datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from django.test import Client, TestCase
from django.utils import timezone

from content.models import DRAFT, PUBLISH, Event, Faq, Notice
from qna.models import Question

TESTDATA = Path(__file__).resolve().parent / "testdata"
CASES = json.loads((TESTDATA / "cases.json").read_text(encoding="utf-8"))
SEOUL = ZoneInfo("Asia/Seoul")
FAKE_KEY = "test-key-not-real"


def epoch(text):
    """「2026-11-24 23:58:00」(서울 시각) → 초."""
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=SEOUL).timestamp()


def ai_ok(answer, in_tokens=10, out_tokens=5, thoughts=1):
    """외부 AI의 정상 응답 모양. answer는 {answer, source_ids} 또는 글자(그대로 넣는다)."""
    text = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
    return 200, {"candidates": [{"content": {"parts": [{"text": text}]}}],
                 "usageMetadata": {"promptTokenCount": in_tokens, "candidatesTokenCount": out_tokens, "thoughtsTokenCount": thoughts}}


def load_cases():
    """사례 파일의 글을 그 번호 그대로 넣는다(PHP 기준값과 같은 입력)."""
    now = timezone.now()
    for f in CASES["faqs"]:
        row = Faq.objects.create(pk=f["id"], title=f["title"], body=f["body"], slug=f["slug"], status=DRAFT if f.get("status") == "draft" else PUBLISH)
        type(row).objects.filter(pk=row.pk).update(body=f["body"])  # 거르기(html.clean)를 거치지 않은 사례 본문 그대로(PHP와 같은 입력)
    for n in CASES["notices"]:
        row = Notice.objects.create(pk=n["id"], title=n["title"], body=n["body"], status=DRAFT if n.get("status") == "draft" else PUBLISH,
                                    chatbot_exclude=bool(n.get("exclude")))
        type(row).objects.filter(pk=row.pk).update(body=n["body"])  # 거르기(html.clean)를 거치지 않은 사례 본문 그대로(PHP와 같은 입력)
    for e in CASES["events"]:
        row = Event.objects.create(pk=e["id"], title=e["title"], body=e["body"], start=date.fromisoformat(e["start"]), end=date.fromisoformat(e["end"]),
                                   status=PUBLISH, chatbot_exclude=bool(e.get("exclude")))
        type(row).objects.filter(pk=row.pk).update(body=e["body"])  # 거르기(html.clean)를 거치지 않은 사례 본문 그대로(PHP와 같은 입력)
    for q in CASES["questions"]:
        Question.objects.create(pk=q["id"], author=None, author_name="가상 회원", title=q["title"], body=q["body"], secret=bool(q.get("secret")),
                                status=q.get("status", ""), answer=q.get("answer", ""), answer_version=1 if q.get("answer") else 0, created=now, updated=now)


class ChatTestCase(TestCase):
    """self.ai: 가짜 AI의 응답. (상태, 자료) 묶음이거나 요청 본문을 받아 그것을 돌려주는 함수. None이면 불렸을 때 실패한다."""

    START = epoch("2026-11-24 12:00:00")

    def setUp(self):
        super().setUp()
        self.ai, self.requests, self.clock = None, [], self.START
        for target, replacement in (
            ("chat.gemini.generate", self._generate),
            ("chat.service.now", lambda: self.clock),
            ("urllib.request.OpenerDirector.open", self._no_network),
            ("urllib.request.urlopen", self._no_network),
        ):
            patcher = mock.patch(target, side_effect=replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _no_network(self, *args, **kwargs):
        raise AssertionError("시험 중에 외부로 요청이 나가려 했다")

    def _generate(self, body, key):
        self.requests.append({"body": body, "key": key})
        if self.ai is None:
            raise AssertionError("외부 AI 호출이 가짜 응답 없이 불렸다")
        return self.ai(body) if callable(self.ai) else self.ai

    def tick(self, seconds=6):
        """질문 간격(5초)을 넘긴다."""
        self.clock += seconds

    def browser(self, user=None, ip=None):
        """CSRF 검사를 켠 방문자. 화면을 한 번 열어 쿠키와 토큰(data-nonce)을 받는다."""
        client = Client(enforce_csrf_checks=True, **({"REMOTE_ADDR": ip} if ip else {}))
        if user is not None:
            client.force_login(user)
        page = client.get("/ai-chatbot/")
        client.nonce = re.search(r'data-nonce="([^"]+)"', page.content.decode()).group(1)
        return client

    def post(self, client, question, **extra):
        payload = question if isinstance(question, (bytes, str)) and extra.pop("raw", False) else json.dumps({"question": question})
        headers = {"HTTP_X_CSRFTOKEN": client.nonce} if getattr(client, "nonce", None) and not extra.pop("no_token", False) else {}
        return client.post("/ai-chatbot/api/", data=payload, content_type="application/json", **headers, **extra)

    def ask(self, client, question, **extra):
        response = self.post(client, question, **extra)
        self.assertEqual(response.status_code, 200, response.content[:200])
        self.tick()
        return response.json()
