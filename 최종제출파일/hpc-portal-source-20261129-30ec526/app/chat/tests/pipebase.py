"""새 처리(결정 P020) 시험의 기반. 외부 AI는 절대 부르지 않는다.

- chat.gemini.call(질의 확장·리랭킹·답변)과 chat.gemini.embed(임베딩)를 가짜로 바꾸고, 나간 요청을 모두 self.sent에 모은다
  — 등급이 낮은 사람의 질문으로 나간 요청 어디에도 회원 전용·포럼 글자가 없다는 것을 이 목록으로 확인한다.
- 가짜를 거치지 않은 요청이 나가려 하면(urllib) 실패한다.
자료는 모두 가상 자료다.
"""
import hashlib
import json
import math
import re
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from accounts.models import RateBucket
from applications.models import Application
from applications.tests.base import member, role_member
from chat import gemini, index
from content.models import PUBLISH, Faq, Notice
from forum.models import ForumComment, ForumPost
from qna.models import Question

from .base import FAKE_KEY, ChatTestCase, ai_ok

CHAT = {"model": "legacy-model", "answer_model": "answer-model", "fast_model": "fast-model", "embed_model": "embed-model", "pipeline": True,
        "email": "help@example.org", "phone": "", "temporary": True, "daily_limit": 100}
PIPELINE = override_settings(HPC_CHAT=CHAT, HPC_GEMINI_API_KEY=FAKE_KEY, HPC_FORUM_ENABLED=True)
EDU_MARK, FORUM_MARK, FORUM_COMMENT_MARK = "교육전용표식QQ", "포럼전용표식WW", "포럼댓글표식EE"
_WORD = re.compile(r"[^\W_]+")


def fake_vector(text, size=24):
    """글자에서 정해지는 가짜 임베딩: 낱말을 칸에 뿌린다(같은 낱말이 많을수록 가깝다)."""
    values = [0.0] * size
    for word in _WORD.findall(text.lower()):
        for gram in {word} | {word[i:i + 2] for i in range(len(word) - 1)}:
            values[int(hashlib.md5(gram.encode()).hexdigest(), 16) % size] += 1.0
    return values if any(values) else [1.0] + [0.0] * (size - 1)


def selected_member(email, name="가상 선정 회원"):
    user = member(email, name=name)
    now = timezone.now()
    Application.objects.create(owner=user, state="selected", data={"project": "가상 과제"}, created=now, updated=now)
    return user


def forum_post(author, title, body, status=""):
    now = timezone.now()
    return ForumPost.objects.create(author=author, author_name=author.name, title=title, body=body, status=status, created=now, updated=now)


def forum_comment(author, post, body, status=""):
    now = timezone.now()
    return ForumComment.objects.create(post=post, author=author, author_name=author.name, body=body, status=status, created=now, updated=now)


@PIPELINE
class PipelineCase(ChatTestCase):
    """공개 FAQ·공지 몇 건, 회원 전용 페이지(저장소의 사용 교육), 포럼 글 한 건이 있는 사이트.
    visitor(None), plain(이메일 확인 회원), chosen(선정 회원), staff(사이트 관리자)."""

    def setUp(self):
        super().setUp()
        self.sent, self.steps = [], {}
        self.rewrite = {"intent": "가상 의도", "terms": []}
        self.rerank = None        # None이면 후보 앞에서 셋을 고른다
        self.answer = None        # None이면 첫 문단으로 답한다
        self.embed_status = 200
        for target, replacement in (("chat.gemini.call", self._call), ("chat.gemini.embed", self._embed)):
            patcher = mock.patch(target, side_effect=replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        index.forget()
        self.addCleanup(index.forget)
        RateBucket.objects.all().delete()
        Faq.objects.create(title="비밀번호를 잊었습니다", body="<p>마이페이지의 비밀번호 재설정에서 가입 이메일로 재설정 링크를 받습니다.</p>", slug="pw", status=PUBLISH)
        Faq.objects.create(title="첨부 파일 용량", body="<p>신청서 첨부 파일은 한 개에 10MB까지 올릴 수 있습니다.</p>", slug="upload", status=PUBLISH)
        Notice.objects.create(title="정기 점검 안내", body="<h2>점검 시간</h2><p>매월 첫째 주 화요일 09시부터 12시까지 시스템을 점검합니다.</p>", status=PUBLISH)
        now = timezone.now()
        Question.objects.create(author=None, author_name="가상 회원", title="공개 문의", body="질문 본문", secret=False, status="",
                                answer="작업 대기열은 qstat 명령으로 확인합니다.", answer_version=1, created=now, updated=now)
        self.plain = member("plain@example.org", name="가상 일반 회원")
        self.unverified = member("unverified@example.org", verified=False, name="가상 미확인 회원")
        self.chosen = selected_member("chosen@example.org")
        self.staff = role_member("staff-admin@example.org", "사이트 관리자")
        self.post = forum_post(self.chosen, "작업 스크립트 요령 " + FORUM_MARK, "walltime을 넉넉히 잡으면 대기 시간이 길어집니다. " + FORUM_MARK)
        self.comment = forum_comment(self.chosen, self.post, "저는 select와 ncpus를 줄여서 해결했습니다. " + FORUM_COMMENT_MARK)

    # ── 가짜 AI ──
    def _embed(self, texts, key, model, task, timeout):
        self.sent.append({"step": "embed", "model": model, "task": task, "texts": list(texts), "timeout": timeout})
        self.steps["embed"] = self.steps.get("embed", 0) + 1
        if self.embed_status != 200:
            return self.embed_status, None
        return 200, [fake_vector(text) for text in texts]

    def _call(self, body, key, model, timeout):
        system = body["systemInstruction"]["parts"][0]["text"]
        payload = json.loads(body["contents"][0]["parts"][0]["text"])
        step = "rewrite" if system == gemini.SYSTEM_REWRITE else "rerank" if system == gemini.SYSTEM_RERANK else "answer"
        self.sent.append({"step": step, "model": model, "payload": payload, "timeout": timeout, "body": body})
        self.steps[step] = self.steps.get(step, 0) + 1
        reply = getattr(self, step)
        if callable(reply):
            reply = reply(payload)
        if isinstance(reply, tuple):     # (상태, 자료)를 그대로
            return reply
        if reply is None:
            if step == "rerank":
                reply = {"ids": [p["id"] for p in payload["passages"][:3]]}
            else:
                first = payload["documents"][0]
                reply = {"answer": "가상 답변: " + first["title"], "source_ids": [first["id"]]}
        return ai_ok(reply)

    # ── 도우미 ──
    def build_index(self):
        result = index.reindex(limit=100000)   # 시험에서는 한 번에 다 채운다(운영은 한 번에 EMBED_PER_RUN개씩)
        index.forget()
        return result

    def outgoing_text(self):
        """지금까지 외부로 나간 모든 요청의 글자."""
        return json.dumps([{k: v for k, v in item.items() if k != "body"} for item in self.sent], ensure_ascii=False)

    def norm(self, values):
        return math.sqrt(sum(v * v for v in values))
