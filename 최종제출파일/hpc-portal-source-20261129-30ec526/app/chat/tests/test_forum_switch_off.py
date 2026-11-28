"""챗봇 새 처리(결정 P020)의 회귀 시험: 포럼 글이 색인된 뒤 포럼 스위치(HPC_FORUM_ENABLED)를 끄면,
선정 회원이 물어도 등급이 1로 내려가 포럼 조각이 후보·외부 AI 요청·답·출처 어디에도 나오지 않는다(다시 색인하지 않아도).

외부 AI는 부르지 않는다(pipebase의 가짜). 자료는 모두 가상 자료다.
"""
import json

from django.test import override_settings

from accounts.models import RateBucket
from chat import search, service
from chat.models import ChatChunk

from .pipebase import FORUM_COMMENT_MARK, FORUM_MARK, PipelineCase

QUESTION = "walltime을 넉넉히 잡으면 대기 시간이 어떻게 되나요 " + FORUM_MARK


class ForumSwitchOffAfterIndexingTests(PipelineCase):
    def setUp(self):
        super().setUp()
        self.build_index()   # 포럼이 켜진 상태에서 색인한다
        self.sent.clear()
        self.steps.clear()

    def ask_as(self, user):
        RateBucket.objects.all().delete()
        self.sent.clear()
        self.tick()
        return service.ask(QUESTION, f"u{user.pk}", True, user=user)

    def passages(self):
        found = []
        for item in self.sent:
            if item["step"] in ("rerank", "answer"):
                found += item["payload"].get("passages", item["payload"].get("documents", []))
        return found

    def outgoing_without_question(self):
        """외부로 나간 요청의 글자에서 질문 자체(묻는 사람이 적은 글자)는 뺀 것."""
        items = []
        for item in self.sent:
            if item["step"] == "embed":
                items.append([text for text in item["texts"] if text != QUESTION])
            else:
                items.append({k: v for k, v in item["payload"].items() if k != "question"})
        return json.dumps(items, ensure_ascii=False)

    def test_forum_chunks_are_not_used_once_the_switch_is_off(self):
        forum_rows = ChatChunk.objects.filter(access_level=search.LEVEL_FORUM, doc_key=f"forum:{self.post.pk}")
        self.assertTrue(forum_rows.exists())   # 색인에 포럼 조각이 실제로 있다(없으면 아래가 헛통과다)
        # 대조: 켜져 있으면 선정 회원은 포럼 글을 근거로 받는다
        self.assertEqual(search.level(self.chosen), search.LEVEL_FORUM)
        result = self.ask_as(self.chosen)
        self.assertIn(f"/forum/{self.post.pk}/", [s["url"] for s in result["sources"]])
        self.assertIn(FORUM_COMMENT_MARK, self.outgoing_without_question())

        with override_settings(HPC_FORUM_ENABLED=False):
            self.assertEqual(search.level(self.chosen), search.LEVEL_MEMBER)
            self.assertTrue(forum_rows.exists())   # 다시 색인하지 않았다 — 조각은 그대로 남아 있다
            result = self.ask_as(self.chosen)
            self.assertTrue(self.passages())   # 근거 고르기·답변 단계까지 실제로 갔다
            self.assertFalse(search.still_allowed(f"forum:{self.post.pk}", user=self.chosen))
        for passage in self.passages():
            self.assertNotEqual(passage["kind"], search.KIND_FORUM)
        outgoing = self.outgoing_without_question()
        for mark in (FORUM_MARK, FORUM_COMMENT_MARK, "이용자 포럼 >"):
            self.assertNotIn(mark, outgoing)
        for source in result["sources"]:
            self.assertNotIn("/forum/", source["url"])
            self.assertNotEqual(source.get("kind"), search.KIND_FORUM)
        self.assertNotIn(FORUM_MARK, result["answer"])
        self.assertNotIn(FORUM_COMMENT_MARK, result["answer"])
