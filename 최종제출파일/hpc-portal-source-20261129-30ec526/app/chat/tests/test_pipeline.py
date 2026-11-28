"""챗봇의 새 처리(결정 P020): 등급별 근거 범위, 여러 번 부르는 처리와 물러서기, 사용량·한도.

가장 중요한 것은 **새지 않는 것**이다: 등급이 낮은 사람의 질문으로는 회원 전용·포럼 글자가 후보에도, 외부 AI로 나가는 어떤 요청에도,
답과 출처에도 들어가지 않는다. 가짜 AI가 받은 요청을 모두 모아(self.sent) 그 글자를 찾는다.
"""
import json
from unittest import mock

from django.test import Client, override_settings

from accounts.models import RateBucket
from applications.models import Application
from chat import index, pipeline, retrieve, search, service
from chat.models import ChatChunk, Usage
from content.models import Faq
from core import texts
from forum import service as forum_service
from forum.models import HIDDEN, ForumComment, ForumPost

from .base import CASES, ai_ok, load_cases
from .pipebase import CHAT, EDU_MARK, FORUM_COMMENT_MARK, FORUM_MARK, PipelineCase, forum_post

T = texts.text
FALLBACK, LIMIT, NETWORK, CHANGED, NO_KEY = (T("td7a4beba3d095a0b0680"), T("t98531ba14a9b15615f97"), T("t270eb6831c71418b0ac8"),
                                             T("t19cf36b4bf9a6f30ef7b"), T("t2184be744021d9a0fcb2"))
FORUM_QUESTION = "walltime을 넉넉히 잡으면 대기 시간이 어떻게 되나요 " + FORUM_MARK
PUBLIC_QUESTION = "첨부 파일 용량은 얼마까지 올릴 수 있나요"


class Case(PipelineCase):
    def setUp(self):
        super().setUp()
        self.build_index()
        self.sent.clear()
        self.steps.clear()
        # 사용 교육 본문에서 실제 문장 하나를 골라 「회원 전용 글자」로 삼는다(저장소의 글이 바뀌어도 시험이 따라간다)
        row = ChatChunk.objects.filter(access_level=1).exclude(heading="").order_by("pk")[3]
        body = row.content.split("\n", 1)[1]
        self.edu_text = body[:40]
        self.edu_question = body[:120]
        self.edu_key = row.doc_key
        self.n = 0

    def ask(self, question, user=None):
        """질문 한 건(사람마다 간격 제한에 걸리지 않게 시각을 민다)."""
        self.tick()
        identity = f"u{user.pk}" if user is not None else "ip203.0.113.9"
        return service.ask(question, identity, user is not None, user=user)

    def outgoing_without_question(self):
        """외부로 나간 요청의 글자에서, 질문 자체(묻는 사람이 적은 글자)는 뺀 것."""
        items = []
        for item in self.sent:
            if item["step"] == "embed":
                items.append([text for text in item["texts"] if text != self.last_question])
            else:
                items.append({k: v for k, v in item["payload"].items() if k != "question"})
        return json.dumps(items, ensure_ascii=False)

    def payloads(self, step):
        return [item["payload"] for item in self.sent if item["step"] == step]

    def passage_text(self, step):
        return json.dumps(self.payloads(step), ensure_ascii=False)


class LevelTests(Case):
    def test_levels(self):
        self.assertEqual([search.level(u) for u in (None, self.unverified, self.plain, self.chosen, self.staff)], [0, 0, 1, 2, 2])
        with override_settings(HPC_FORUM_ENABLED=False):
            self.assertEqual([search.level(u) for u in (self.plain, self.chosen, self.staff)], [1, 1, 1])
        self.plain.is_active = False
        self.assertEqual(search.level(self.plain), 0)

    def test_still_allowed_needs_the_user(self):
        forum_key = f"forum:{self.post.pk}"
        self.assertFalse(search.still_allowed(forum_key))                      # 사람을 주지 않으면 공개 글만
        self.assertFalse(search.still_allowed(self.edu_key))
        self.assertFalse(search.still_allowed(forum_key, user=self.plain))
        self.assertTrue(search.still_allowed(forum_key, user=self.chosen))
        self.assertTrue(search.still_allowed(self.edu_key, "file", user=self.plain))
        self.assertFalse(search.still_allowed(self.edu_key, user=self.unverified))
        self.assertFalse(search.still_allowed(forum_key, "다른 값", user=self.chosen))
        self.assertFalse(search.still_allowed("forum:999999", user=self.chosen))
        self.assertFalse(search.still_allowed("forum:abc", user=self.chosen))


class LeakTests(Case):
    """등급 밖의 글은 후보에도, 나가는 요청에도, 답에도 없다."""

    def assert_nothing_restricted_left_the_site(self, *marks):
        text = self.outgoing_without_question()
        for mark in marks:
            self.assertNotIn(mark, text)

    def ask_as(self, question, user):
        self.sent.clear()
        self.last_question = question
        return self.ask(question, user)

    def test_low_levels_never_reach_training_or_forum_text(self):
        for who, user in (("비로그인", None), ("이메일 미확인", self.unverified)):
            for question in (self.edu_question, FORUM_QUESTION, "사용 교육 3장 qsub 작업 제출 select ncpus walltime"):
                with self.subTest(who=who, question=question[:20]):
                    RateBucket.objects.all().delete()
                    result = self.ask_as(question, user)
                    self.assert_nothing_restricted_left_the_site(self.edu_text, FORUM_MARK, FORUM_COMMENT_MARK, "사용 교육 >", "이용자 포럼 >")
                    for passages in self.payloads("rerank") + self.payloads("answer"):
                        for passage in passages.get("passages", passages.get("documents", [])):
                            self.assertNotIn(passage["kind"], (search.KIND_EDU, search.KIND_FORUM))
                    for source in result["sources"]:
                        self.assertNotIn("/usage-training/", source["url"])
                        self.assertNotIn("/forum/", source["url"])
                    self.assertNotIn(FORUM_MARK, result["answer"])

    def test_verified_member_gets_training_but_not_forum(self):
        result = self.ask_as(self.edu_question, self.plain)
        self.assertIn(self.edu_text, self.passage_text("answer"))
        self.assertTrue(any("/usage-training/" in s["url"] or "/usage-simulation/" in s["url"] for s in result["sources"]), result)
        self.assertEqual(result["sources"][0]["kind"], "사용 교육")
        result = self.ask_as(FORUM_QUESTION, self.plain)
        self.assert_nothing_restricted_left_the_site(FORUM_MARK, FORUM_COMMENT_MARK, "이용자 포럼 >")
        self.assertFalse(any("/forum/" in s["url"] for s in result["sources"]))

    def test_selected_member_and_staff_get_forum(self):
        for user in (self.chosen, self.staff):
            RateBucket.objects.all().delete()
            result = self.ask_as(FORUM_QUESTION, user)
            self.assertIn(FORUM_COMMENT_MARK, self.passage_text("answer"))
            self.assertEqual([(s["kind"], s["url"]) for s in result["sources"]], [("이용자 포럼", f"/forum/{self.post.pk}/")])
            self.assertNotIn("가상 선정 회원", self.outgoing_text())   # 글쓴이 이름은 나가지 않는다

    def test_forum_only_answer_carries_the_not_official_note(self):
        result = self.ask_as(FORUM_QUESTION, self.chosen)
        self.assertTrue(result["answer"].endswith(pipeline.FORUM_NOTE), result["answer"])
        self.answer = lambda payload: {"answer": "회원 경험이며 공식 정책이 아닙니다.", "source_ids": [payload["documents"][0]["id"]]}
        result = self.ask_as(FORUM_QUESTION, self.chosen)
        self.assertEqual(result["answer"].count("공식 정책이 아"), 1)   # 모델이 이미 밝혔으면 덧붙이지 않는다
        result = self.ask_as(PUBLIC_QUESTION, self.chosen)
        self.assertNotIn(pipeline.FORUM_NOTE, result["answer"])

    def test_selection_cancelled_or_suspended_after_indexing(self):
        Application.objects.filter(owner=self.chosen).update(state="rejected")
        self.ask_as(FORUM_QUESTION, self.chosen)
        self.assert_nothing_restricted_left_the_site(FORUM_MARK, FORUM_COMMENT_MARK)
        Application.objects.filter(owner=self.chosen).update(state="selected")
        forum_service.suspend(self.chosen, self.staff, "가상 정지")
        RateBucket.objects.all().delete()
        self.ask_as(FORUM_QUESTION, self.chosen)
        self.assert_nothing_restricted_left_the_site(FORUM_MARK, FORUM_COMMENT_MARK)

    def test_post_hidden_after_indexing_is_dropped_before_anything_is_sent(self):
        """색인은 몇 분 늦을 수 있다. 그 사이 숨겨진 글은 후보에서 빠지고(외부로 나가지 않는다) 남은 근거로 이어 간다."""
        other = forum_post(self.chosen, "walltime 다른 글", "walltime과 대기 시간에 관한 두 번째 글입니다.")
        self.build_index()
        ForumPost.objects.filter(pk=self.post.pk).update(status=HIDDEN)
        result = self.ask_as("walltime 대기 시간", self.chosen)
        self.assert_nothing_restricted_left_the_site(FORUM_MARK, FORUM_COMMENT_MARK)
        self.assertIn("두 번째 글", self.passage_text("answer"))
        self.assertEqual([s["url"] for s in result["sources"]], [f"/forum/{other.pk}/"])

    def test_comment_hidden_or_document_changed_after_indexing(self):
        ForumComment.objects.filter(pk=self.comment.pk).update(status=HIDDEN)
        self.ask_as(FORUM_QUESTION, self.chosen)
        self.assert_nothing_restricted_left_the_site(FORUM_COMMENT_MARK)   # 댓글이 바뀐 글은 다시 색인될 때까지 쓰지 않는다
        faq = Faq.objects.get(slug="upload")
        faq.body = "<p>이제는 20MB까지입니다.</p>"
        faq.save()
        self.ask_as(PUBLIC_QUESTION, None)
        self.assertNotIn("10MB까지", self.passage_text("answer"))

    def test_source_that_closes_during_the_answer_is_not_cited(self):
        def close_then_answer(payload):
            ForumPost.objects.filter(pk=self.post.pk).update(status=HIDDEN)
            return {"answer": "가상 답변", "source_ids": [payload["documents"][0]["id"]]}

        self.answer = close_then_answer
        result = self.ask_as(FORUM_QUESTION, self.chosen)
        self.assertEqual((result["answer"], result["sources"]), (CHANGED, []))

    def test_fallback_text_for_people_without_member_access(self):
        self.rerank = {"ids": []}
        for user, hint in ((None, True), (self.unverified, True), (self.plain, False), (self.chosen, False)):
            RateBucket.objects.all().delete()
            result = self.ask_as("전혀 관계없는 우주 정거장 질문", user)
            self.assertEqual(result["answer"], FALLBACK + (" " + pipeline.MEMBER_HINT if hint else ""))
            self.assertEqual(result["sources"], [])
        # 회원 전용 글이 있든 없든 같은 문장이다(질문에 따라 달라지지 않는다)
        a = self.ask_as(self.edu_question, None)["answer"]
        b = self.ask_as("전혀 관계없는 우주 정거장 질문", None)["answer"]
        self.assertEqual(a, b)

    def test_cached_index_is_filtered_per_request(self):
        self.ask_as(FORUM_QUESTION, self.chosen)    # 등급 2가 먼저 색인을 올려 둔 뒤에
        result = self.ask_as(FORUM_QUESTION, None)  # 등급 0이 물어도
        self.assert_nothing_restricted_left_the_site(FORUM_MARK, FORUM_COMMENT_MARK)
        self.assertFalse(any("/forum/" in s["url"] for s in result["sources"]))


class StepTests(Case):
    def usage(self):
        row = Usage.objects.get()
        return row.calls, row.input_tokens, row.output_tokens, row.failures

    def test_normal_run_calls_each_step_once_with_its_model(self):
        self.rewrite = {"intent": "첨부 용량 한도", "terms": ["업로드", "용량", "10MB"]}
        result = self.ask(PUBLIC_QUESTION)
        self.assertEqual(self.steps, {"rewrite": 1, "embed": 1, "rerank": 1, "answer": 1})
        self.assertEqual([(i["step"], i["model"]) for i in self.sent],
                         [("rewrite", "fast-model"), ("embed", "embed-model"), ("rerank", "fast-model"), ("answer", "answer-model")])
        self.assertEqual(self.sent[1]["task"], "RETRIEVAL_QUERY")
        # 사고 수준: 경량 모델은 minimal, 답변 모델은 low(3.8-flash가 minimal을 받지 않는다)
        self.assertEqual([i["body"]["generationConfig"]["thinkingConfig"]["thinkingLevel"] for i in self.sent if i["step"] != "embed"],
                         ["minimal", "minimal", "low"])
        self.assertEqual(self.sent[1]["texts"], [PUBLIC_QUESTION])
        self.assertEqual(self.payloads("rerank")[0]["intent"], "첨부 용량 한도")
        self.assertLessEqual(len(self.payloads("rerank")[0]["passages"]), retrieve.TOP)
        self.assertEqual(self.payloads("rerank")[0]["passages"][0]["title"], "첨부 파일 용량")
        self.assertEqual(set(self.payloads("answer")[0]["documents"][0]), {"id", "title", "kind", "text"})   # 주소·글 번호는 보내지 않는다
        self.assertEqual(result["sources"][0]["title"], "첨부 파일 용량")
        self.assertEqual(result["mode"], T("t10530e6543b67442e14a"))
        self.assertEqual(self.usage(), (1, 30, 18, 0))   # 시도는 1, 토큰은 세 번의 호출을 더한 것
        for item in self.sent:
            self.assertLessEqual(item["timeout"], 15)

    def test_rewrite_failure_goes_on_with_the_question_words(self):
        for bad in (("network", None), (500, None), ai_ok("JSON이 아님"), ai_ok({"terms": "글자"})):
            RateBucket.objects.all().delete()
            Usage.objects.all().delete()
            self.rewrite = bad
            result = self.ask(PUBLIC_QUESTION)
            self.assertEqual(result["sources"][0]["title"], "첨부 파일 용량")
        self.rewrite = ("network", None)
        Usage.objects.all().delete()
        self.ask(PUBLIC_QUESTION)
        self.assertEqual(self.usage(), (1, 20, 12, 1))

    def test_rewrite_terms_widen_the_search(self):
        question = "파일이 안 올라가요"
        self.embed_status = 500   # 낱말 검색만으로 본다
        self.rewrite = {"intent": "첨부 실패", "terms": ["용량", "10MB"]}
        self.ask(question)
        self.assertIn("첨부 파일 용량", [p["title"] for p in self.payloads("rerank")[-1]["passages"]])

    def test_embedding_failure_falls_back_to_keyword_search(self):
        self.embed_status = "network"
        result = self.ask(PUBLIC_QUESTION)
        self.assertEqual(result["sources"][0]["title"], "첨부 파일 용량")
        self.assertEqual(self.steps, {"rewrite": 1, "embed": 1, "rerank": 1, "answer": 1})
        self.assertEqual(self.usage()[3], 1)

    def test_no_query_embedding_when_the_index_has_no_vectors(self):
        ChatChunk.objects.update(embedding=None)
        index.forget()
        result = self.ask(PUBLIC_QUESTION)
        self.assertNotIn("embed", self.steps)
        self.assertEqual(result["sources"][0]["title"], "첨부 파일 용량")

    def test_rerank_failure_passes_the_top_five(self):
        for bad in (("network", None), (429, None), ai_ok("글자"), ai_ok({"ids": ["a"]}), ai_ok({"ids": [99, -1]})):
            RateBucket.objects.all().delete()
            self.sent.clear()
            self.rerank = bad
            result = self.ask(PUBLIC_QUESTION)
            documents = self.payloads("answer")[0]["documents"]
            self.assertLessEqual(len(documents), pipeline.PASSAGES_FALLBACK)
            self.assertEqual(documents[0]["title"], "첨부 파일 용량")
            self.assertEqual(result["sources"][0]["title"], "첨부 파일 용량")

    def test_rerank_picks_at_most_six_in_its_order(self):
        self.rerank = lambda payload: {"ids": [p["id"] for p in reversed(payload["passages"])] + [1, 1]}
        self.ask("신청 첨부 점검 비밀번호 대기열 qstat 용량")
        sent = self.payloads("rerank")[0]["passages"]
        documents = self.payloads("answer")[0]["documents"]
        self.assertLessEqual(len(documents), pipeline.PASSAGES_MAX)
        self.assertEqual([d["text"] for d in documents], [p["text"] for p in list(reversed(sent))[:len(documents)]])
        self.assertEqual([d["id"] for d in documents], list(range(1, len(documents) + 1)))

    def test_rerank_says_nothing_fits(self):
        self.rerank = {"ids": []}
        result = self.ask(PUBLIC_QUESTION, self.plain)
        self.assertEqual((result["answer"], result["sources"]), (FALLBACK, []))
        self.assertNotIn("answer", self.steps)

    def test_answer_failures(self):
        self.answer = ("network", None)
        self.assertEqual(self.ask(PUBLIC_QUESTION, self.plain)["answer"], NETWORK)
        self.assertEqual(self.usage()[3], 1)
        for bad in (ai_ok("글자"), ai_ok({"answer": "답", "source_ids": []}), ai_ok({"answer": "답", "source_ids": [99]}),
                    ai_ok({"answer": "답", "source_ids": [True]}), ai_ok({"answer": "답", "source_ids": [1, 2, 3, 4, 5, 6, 7]})):
            RateBucket.objects.all().delete()
            self.answer = bad
            result = self.ask(PUBLIC_QUESTION, self.plain)
            self.assertEqual((result["answer"], result["sources"]), (FALLBACK, []))

    def test_answer_is_plain_text_and_capped(self):
        self.answer = lambda payload: {"answer": "<b>굵게</b><script>x()</script>" + "가" * 3000, "source_ids": [1, 1]}
        result = self.ask(PUBLIC_QUESTION)
        self.assertTrue(result["answer"].startswith("굵게가"))
        self.assertEqual(len(result["answer"]), service.ANSWER_MAX)
        self.assertEqual(len(result["sources"]), 1)

    @override_settings(HPC_GEMINI_API_KEY="")
    def test_without_a_key_only_sources_and_no_request(self):
        result = self.ask(PUBLIC_QUESTION)
        self.assertEqual(result["answer"], NO_KEY)
        self.assertEqual(result["sources"][0]["title"], "첨부 파일 용량")
        self.assertEqual(self.sent, [])
        self.assertFalse(Usage.objects.exists())
        self.assertFalse(any("/forum/" in s["url"] for s in self.ask(FORUM_QUESTION, self.plain)["sources"]))

    def test_daily_cap_and_token_cap(self):
        with override_settings(HPC_CHAT={**CHAT, "daily_limit": 1}):
            self.assertNotEqual(self.ask(PUBLIC_QUESTION)["answer"], LIMIT)
            self.sent.clear()
            self.assertEqual(self.ask(PUBLIC_QUESTION)["answer"], LIMIT)
            self.assertEqual(self.sent, [])
        self.assertEqual(service.TOKEN_CAP, 2000000)
        Usage.objects.update(calls=0, input_tokens=service.TOKEN_CAP)
        self.assertEqual(self.ask(PUBLIC_QUESTION)["answer"], LIMIT)

    def test_per_person_daily_limit_counts_one_per_question(self):
        for _ in range(service.VISITOR_DAILY):
            self.assertNotEqual(self.ask(PUBLIC_QUESTION)["answer"], LIMIT)
        self.sent.clear()
        self.assertEqual(self.ask(PUBLIC_QUESTION)["answer"], LIMIT)
        self.assertEqual(self.sent, [])

    def test_time_budget_skips_optional_steps_and_caps_the_answer(self):
        clock = {"now": 1000.0}
        delays = {"rewrite": 24.0}

        def slow(step):
            original = getattr(self, "_call")

            def wrapped(body, key, model, timeout):
                result = original(body, key, model, timeout)
                clock["now"] += delays.get(self.sent[-1]["step"], 0.0)
                return result
            return wrapped

        with mock.patch("chat.pipeline.time.monotonic", side_effect=lambda: clock["now"]), \
                mock.patch("chat.gemini.call", side_effect=slow("call")):
            result = self.ask(PUBLIC_QUESTION)
        self.assertEqual([i["step"] for i in self.sent], ["rewrite", "answer"])   # 임베딩·리랭킹은 건너뛴다
        self.assertEqual(self.sent[0]["timeout"], pipeline.T_REWRITE)
        self.assertAlmostEqual(self.sent[1]["timeout"], pipeline.BUDGET - 24.0)
        self.assertEqual(result["sources"][0]["title"], "첨부 파일 용량")
        clock["now"], delays["rewrite"] = 1000.0, 34.5
        self.sent.clear()
        RateBucket.objects.all().delete()
        with mock.patch("chat.pipeline.time.monotonic", side_effect=lambda: clock["now"]), \
                mock.patch("chat.gemini.call", side_effect=slow("call")):
            self.assertEqual(self.ask(PUBLIC_QUESTION)["answer"], NETWORK)   # 답변에 쓸 시간이 남지 않으면 보내지 않는다
        self.assertEqual([i["step"] for i in self.sent], ["rewrite"])


class SwitchTests(Case):
    def test_pipeline_off_is_the_old_path(self):
        with override_settings(HPC_CHAT={**CHAT, "pipeline": False}):
            self.ai = lambda body: ai_ok({"answer": "예전 길", "source_ids": [1]})
            result = self.ask(PUBLIC_QUESTION, self.chosen)
        self.assertEqual(result["answer"], "예전 길")
        self.assertEqual(self.sent, [])                 # 새 길의 요청은 없다
        self.assertEqual(len(self.requests), 1)         # 예전 길의 한 번
        self.assertNotIn(FORUM_MARK, json.dumps(self.requests[0]["body"], ensure_ascii=False))

    def test_empty_index_is_the_old_path_with_public_documents_only(self):
        ChatChunk.objects.all().delete()
        index.forget()
        self.ai = lambda body: ai_ok({"answer": "예전 길", "source_ids": [1]})
        self.assertEqual(self.ask(PUBLIC_QUESTION, self.chosen)["answer"], "예전 길")
        self.assertEqual(self.ask(FORUM_QUESTION, self.chosen)["answer"], FALLBACK)
        self.assertEqual(self.sent, [])

    def test_tick_step_does_nothing_when_off(self):
        from applications import ops

        with override_settings(HPC_CHAT={**CHAT, "pipeline": False}):
            ChatChunk.objects.all().delete()
            self.assertEqual(ops._chat_index(), "꺼짐")
            self.assertFalse(ChatChunk.objects.exists())
        self.assertEqual(self.sent, [])
        result = ops._chat_index()
        self.assertGreater(result["chunks"], 0)


class ApiTests(Case):
    def send(self, client, question):
        self.tick()
        token = client.get("/ai-chatbot/").context["nonce"]
        return client.post("/ai-chatbot/api/", json.dumps({"question": question}), content_type="application/json", HTTP_X_CSRFTOKEN=token)

    def test_api_uses_the_requesting_user_and_never_caches(self):
        member_client, visitor = Client(), Client()
        member_client.force_login(self.plain)
        response = self.send(member_client, self.edu_question)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store, max-age=0")
        self.assertEqual(response["Vary"], "Cookie")
        self.assertTrue(any("/usage-training/" in s["url"] or "/usage-simulation/" in s["url"] for s in response.json()["sources"]))
        self.sent.clear()
        response = self.send(visitor, self.edu_question)
        self.last_question = self.edu_question
        self.assertNotIn(self.edu_text, self.outgoing_without_question())
        self.assertFalse(any("/usage-training/" in s["url"] for s in response.json()["sources"]))
        self.assertIn("no-store", response["Cache-Control"])

    def test_forum_notice_line_follows_the_switch(self):
        client = Client()
        client.force_login(self.chosen)
        self.assertIn("외부 AI 서비스(Google)로 전송됩니다", client.get("/forum/").content.decode())
        with override_settings(HPC_CHAT={**CHAT, "pipeline": False}):
            self.assertNotIn("외부 AI 서비스", client.get("/forum/").content.decode())


class RetrievalTests(Case):
    def test_tokens_cope_with_particles_and_spacing(self):
        self.assertIn("대기열", retrieve.tokens("대기열에서 기다립니다"))
        self.assertTrue(set(retrieve.tokens("작업제출")) & set(retrieve.tokens("작업 제출 방법")))
        self.assertEqual(retrieve.tokens("은 는 이 가"), [])
        self.assertIn("qsub", retrieve.tokens("QSUB 명령"))

    def test_hybrid_merges_keyword_and_vector_rankings(self):
        rows = [{"id": n, "content": text, "vector": vector} for n, (text, vector) in enumerate([
            ("[공지 > 가]\n작업 제출 방법 안내", [1.0, 0.0]), ("[공지 > 나]\n전혀 다른 글", [0.0, 1.0]), ("[공지 > 다]\n작업 확인 방법", None)], 1)]
        self.assertEqual([r["id"] for r in retrieve.hybrid(retrieve.query_tokens("작업 제출"), None, rows)], [1, 3])
        self.assertEqual([r["id"] for r in retrieve.hybrid([], [0.0, 1.0], rows)], [2, 1])
        self.assertEqual(retrieve.hybrid(retrieve.query_tokens("작업 제출"), [0.0, 1.0], rows)[0]["id"], 1)
        self.assertEqual(retrieve.hybrid([], None, rows), [])
        self.assertEqual(retrieve.cosine([1.0, 0.0, 0.0], rows), [])   # 차원이 다른 임베딩은 쓰지 않는다

    def test_old_top_document_is_still_among_the_candidates(self):
        """예전 낱말 검색이 첫째로 꼽던 글이, 임베딩 없이도 새 검색의 후보 안에 있다(기준값 질문들)."""
        ChatChunk.objects.all().delete()
        Faq.objects.all().delete()
        from content.models import Notice
        from qna.models import Question
        Notice.objects.all().delete()
        Question.objects.all().delete()
        load_cases()
        self.build_index()
        rows = index.for_level(0)
        checked = 0
        for case in CASES["searches"]:
            question = case["question"] if isinstance(case, dict) else case
            old = search.search(question)
            if not old:
                continue
            keys = [row["key"] for row in retrieve.hybrid(retrieve.query_tokens(question), None, rows)]
            self.assertIn(old[0]["key"], keys, question)
            checked += 1
        self.assertGreater(checked, 3)
        self.assertIs(EDU_MARK is None, False)
