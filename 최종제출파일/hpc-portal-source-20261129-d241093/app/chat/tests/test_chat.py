"""AI 챗봇(M7) 시험: 근거 대상·제외 규칙, PHP 기준값 대조, 한도(5초·사람별·전체·토큰·서울 날짜), 키 없음·오류·답 검사,
프롬프트에 비밀 질문·관리자 전용 본문이 없음, 출처 표시, CSRF·IP 차단·입력 검사, 화면 마크업, 관리 화면.

PHP 기준값: docker compose --profile ref run --rm php-chat-ref  (docs/m7/chat/php-ref/chatref.php → testdata/php-chat-ref/chat-ref.json)
"""
import json
import os
import re
from datetime import date
from unittest import mock

from django.test import Client, SimpleTestCase, override_settings

from accounts import limits
from accounts.models import IpRule, RateBucket
from applications.tests.base import member, role_member
from chat import gemini, search, service
from chat.models import Usage
from content.models import DRAFT, Faq, Notice
from core import pages, texts
from core.plaintext import plain
from qna.models import HIDDEN, Question

from .base import CASES, FAKE_KEY, TESTDATA, ChatTestCase, ai_ok, epoch, load_cases

REF_FILE = TESTDATA / "php-chat-ref" / "chat-ref.json"
REF = json.loads(REF_FILE.read_text(encoding="utf-8"))
# 기준값 다시 쓰기(2026-11-25, P017): 안내 페이지 본문을 고치면 그 본문에서 나온 기준값(문서 글자·찾은 문단·요청 본문)이 달라진다.
# 워드프레스가 없어져 PHP로는 다시 만들 수 없으므로, 파이썬 구현(바뀌기 전 본문에서 PHP와 글자까지 같았던 것)으로 그 값만 다시 쓴다:
#   docker compose exec -T -e HPC_CHAT_REF_UPDATE=1 web python manage.py test chat.tests.test_chat.PhpReferenceTests --noinput
# 다시 쓸 수 있는 문서는 REBASED_PAGES뿐이고(다른 문서의 글자가 달라지면 그대로 실패한다), 낱말 뽑기(terms)·요청 주소·제한 시간은 다시 쓰지 않는다.
REF_UPDATE = os.environ.get("HPC_CHAT_REF_UPDATE") == "1"
REBASED_PAGES = {"page:57", "page:170", "page:8", "page:167", "page:9"}  # 이용 수칙, 이용 안내(P017), 센터 소개, 연구 및 활용(글 내용 점검 3·4번), 신청 안내(8번)
REMOVED_PAGES = {"page:147", "page:143",  # 주요 연구 성과·주요 장비: 글 내용 점검 5·6번(2026-11-25)에서 지운 페이지. 다시 쓸 때 기준값에서 뺀다
                 "page:56"}  # FAQ 목록 페이지: 최종 점검 B4(2026-11-27)에서 챗봇 근거에서 뺐다(search.EXCLUDED_PAGES)


def save_ref():
    REF_FILE.write_text(json.dumps(REF, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
HOME = REF["home"]
KEYED = override_settings(HPC_GEMINI_API_KEY=FAKE_KEY)
T = texts.text
FALLBACK, GAP, LIMIT = T("td7a4beba3d095a0b0680"), T("t45c8b43d6c224200374f"), T("t98531ba14a9b15615f97")
NO_KEY, NETWORK, CHANGED = T("t2184be744021d9a0fcb2"), T("t270eb6831c71418b0ac8"), T("t19cf36b4bf9a6f30ef7b")
MODE_DEFAULT, MODE_SOURCES, MODE_AI = T("teb81d7d96ba4e901770e"), T("tbe24a976c63dcd1d6bbc"), T("t10530e6543b67442e14a")
SECRETS = ["zz-secret-title", "zz-secret-body", "zz-secret-answer", "zz-hidden-answer", "zz-trash-answer", "zz-body-marker"]


class PhpReferenceTests(ChatTestCase):
    """운영 PHP(search.php·api.php)를 그대로 돌린 기준값과 같은 입력으로 견준다.
    이용 안내·이용 수칙 본문에 걸린 값은 2026-11-25 리뉴얼 뒤 파이썬 구현으로 다시 쓴 것이다(위 REF_UPDATE)."""

    def setUp(self):
        super().setUp()
        load_cases()

    def test_plain_matches_php(self):
        for source, expected in zip(CASES["plain"], REF["plain"]):
            self.assertEqual(plain(source), expected, source)

    def test_documents_match_php(self):
        mine = [{"key": d["key"], "title": d["title"], "kind": d["kind"], "url": HOME + d["url"], "text": d["text"]} for d in search.documents()]
        if REF_UPDATE:
            REF["documents"] = [d for d in REF["documents"] if d["key"] not in REMOVED_PAGES]
        self.assertEqual([d["key"] for d in mine], [d["key"] for d in REF["documents"]])  # 순서까지
        for i, (a, b) in enumerate(zip(mine, REF["documents"])):
            # FAQ 출처 주소는 2026-11-26 사이트 보완 6번에서 옛 단독 주소(/?hkc_faq=…) 대신 /faq/#faq-N으로 바꿨다(글자는 그대로)
            if REF_UPDATE and (a["key"] in REBASED_PAGES or (a["key"].startswith("faq:") and {**a, "url": ""} == {**b, "url": ""})):
                REF["documents"][i] = a
                continue
            self.assertEqual(a, b, a["key"])
        if REF_UPDATE:
            save_ref()

    def test_terms_and_hits_match_php(self):
        self.assertEqual(len(REF["searches"]), len(CASES["searches"]))
        for ref in REF["searches"]:
            with self.subTest(question=ref["question"]):
                self.assertEqual(search.terms(ref["question"]), ref["terms"])
                hits = [{"key": h["key"], "chunk": h["chunk"], "score": h["score"], "id": h["id"], "title": h["title"], "kind": h["kind"],
                         "url": HOME + h["url"], "text": h["text"]} for h in search.search(ref["question"])]
                if REF_UPDATE:
                    ref["hits"] = hits
                self.assertEqual(hits, ref["hits"])
        if REF_UPDATE:
            save_ref()

    @KEYED
    @override_settings(HPC_CHAT={"model": "gemini-3.1-flash-lite", "email": "help@example.org", "phone": "", "temporary": True, "daily_limit": 100})
    def test_request_body_and_response_match_php(self):
        for case, ref in zip(CASES["chats"], REF["chats"]):
            with self.subTest(question=case["question"], ai=str(case["ai"])[:40]):
                RateBucket.objects.all().delete()
                self.requests.clear()
                ai = case["ai"]
                self.ai = ("network", None) if ai == "network" else (ai, None) if isinstance(ai, int) else ai_ok(ai)
                result = service.ask(case["question"], "ip203.0.113.9", False)
                result["links"]["qna"] = HOME + result["links"]["qna"]
                for source in result["sources"]:
                    source["url"] = HOME + source["url"]
                if REF_UPDATE:
                    ref["response"] = json.loads(json.dumps(result))
                self.assertEqual(result, ref["response"])
                if ref["request"] is None:
                    self.assertEqual(self.requests, [])
                    continue
                body = self.requests[0]["body"]
                if REF_UPDATE:
                    ref["request"]["body"] = json.loads(json.dumps(body))
                self.assertEqual(json.loads(json.dumps(body)), ref["request"]["body"])
                # 문단을 싣는 글자(JSON 글자열)가 PHP의 wp_json_encode(…, JSON_UNESCAPED_UNICODE)와 글자까지 같다
                self.assertEqual(body["contents"][0]["parts"][0]["text"], ref["request"]["body"]["contents"][0]["parts"][0]["text"])
                self.assertEqual(gemini.ENDPOINT.format(model="gemini-3.1-flash-lite"), ref["request"]["url"])
                self.assertEqual((gemini.TIMEOUT, ref["request"]["redirection"]), (ref["request"]["timeout"], 0))
        if REF_UPDATE:
            save_ref()


class SelectionTests(SimpleTestCase):
    """hkc_search의 고르기 규칙(코드를 읽어 만든 기대값): 합계 2,200자, 글당 2문단, 최대 5문단, 동점 순서."""

    @staticmethod
    def doc(key, title, text, kind=search.KIND_NOTICE):
        return {"key": key, "title": title, "text": text, "url": "/x/", "kind": kind, "updated": "u"}

    def test_total_chars_cap_skips_and_continues(self):
        long_ = "점검 " + "가" * 497
        docs = [self.doc(f"notice:{i}", "제목", long_) for i in range(1, 6)] + [self.doc("notice:9", "제목", "점검 짧은 문단입니다")]
        hits = search.select("점검", docs)
        # 500자 네 개(2,000자) 뒤 다섯째 500자는 넘쳐서 건너뛰고, 그 뒤의 짧은 문단이 들어간다
        self.assertEqual([h["key"] for h in hits], ["notice:1", "notice:2", "notice:3", "notice:4", "notice:9"])
        self.assertEqual([h["id"] for h in hits], [1, 2, 3, 4, 5])
        self.assertLessEqual(sum(len(h["text"]) for h in hits), 2200)

    def test_two_chunks_per_document_and_five_total(self):
        docs = [self.doc("notice:1", "제목", "\n".join(f"점검 안내 문단 {i}번입니다" for i in range(6))),
                self.doc("notice:2", "제목", "\n".join(f"점검 다른 문단 {i}번입니다" for i in range(6))),
                self.doc("notice:3", "제목", "\n".join(f"점검 셋째 문단 {i}번입니다" for i in range(6)))]
        hits = search.select("점검", docs)
        self.assertEqual([(h["key"], h["chunk"]) for h in hits], [("notice:1", 0), ("notice:1", 1), ("notice:2", 0), ("notice:2", 1), ("notice:3", 0)])

    def test_chunking_scores_and_rules(self):
        text = "가" * 1100 + "\n짧다\n점검 안내 문단입니다"
        hits = search.select("점검", [self.doc("notice:1", "제목", text)])
        self.assertEqual([(h["chunk"], h["score"]) for h in hits], [(4, 2)])  # 500·500·100자 조각과 8자 미만 줄도 번호는 센다
        faq = self.doc("faq:1", "점검 질문", "다른 이야기만 있는 문단입니다", search.KIND_FAQ)
        self.assertEqual(search.select("점검", [faq])[0]["score"], 6)  # 제목 +4, 공식 FAQ +2
        three = search.select("점검 일정 장소", [self.doc("notice:1", "제목", "점검만 나오는 문단입니다")])
        self.assertEqual(three, [])  # 낱말이 셋 이상이면 둘 이상 맞아야 한다
        self.assertEqual(search.select("어떻게 하나요?", [faq]), [])  # 낱말이 없으면 찾지 않는다

    def test_terms(self):
        self.assertEqual(search.terms("파일 업로드가 안 돼요"), ["파일", "업로드", "돼요", "첨부", "오류"])
        self.assertEqual(search.terms("VPN에서 접속까지 알려주세요"), ["vpn", "접속"])
        self.assertEqual(len(search.terms(" ".join(f"낱말{i}번" for i in range(20)))), 12)

    def test_json_like_php(self):
        self.assertEqual(gemini.php_json({"a": "가/나 \"x\"\n ", "b": [1, True]}), '{"a":"가\\/나 \\"x\\"\\n\\u2028","b":[1,true]}')


class DocumentRuleTests(ChatTestCase):
    def setUp(self):
        super().setUp()
        load_cases()
        self.keys = [d["key"] for d in search.documents()]

    def test_included(self):
        for key in ("faq:174", "notice:72", "event:114", "qna:5", "qna:23", "page:7", "page:8", "page:9", "page:57", "page:167", "page:170"):
            self.assertIn(key, self.keys)

    def test_excluded_rows(self):
        for key, why in (("faq:176", "초안 FAQ"), ("notice:81", "챗봇 제외 공지"), ("notice:82", "초안 공지"), ("event:116", "챗봇 제외 일정"),
                         ("event:119", "설명 없는 일정"), ("qna:6", "비밀 질문"), ("qna:7", "답변 없는 질문"), ("qna:8", "숨긴 질문"),
                         ("qna:9", "지운 질문"), ("qna:24", "빈칸뿐인 답변")):
            self.assertNotIn(key, self.keys, why)
            if key != "event:119":  # 본문이 빈 글은 목록에서만 빠진다(허용 판정은 PHP hkc_post_allowed처럼 참)
                self.assertFalse(search.still_allowed(key), why)

    def test_excluded_pages(self):
        page_keys = {k for k in self.keys if k.startswith("page:")}
        self.assertEqual(page_keys, {f"page:{n}" for n in (7, 8, 9, 57, 167, 170)})
        # FAQ 목록 페이지(56)는 빠지고(B4) FAQ 글은 그대로 근거다
        self.assertFalse(search.still_allowed("page:56"))  # 운영 색인에 남은 옛 조각도 근거로 쓰기 직전(pipeline)에 걸러진다
        self.assertTrue(any(k.startswith("faq:") for k in self.keys))
        from chat import index
        self.assertNotIn("page:56", {row["doc_key"] for row in index.desired()})  # 새 길(색인)에서도 빠진다
        for page in pages.all_pages():
            if pages.restricted(page):
                self.assertFalse(search.still_allowed(f"page:{page['id']}"), page["name"])
        self.assertEqual({p["name"] for p in pages.all_pages() if pages.restricted(p)}, {"usage-training", "edu-ch1", "edu-ch2", "edu-ch3", "edu-ch4", "usage-simulation"})

    def test_qna_uses_answer_only_and_order(self):
        docs = {d["key"]: d for d in search.documents()}
        self.assertEqual(docs["qna:5"]["title"], "작업 제출이 안 돼요")
        self.assertIn("큐 이름을 먼저 확인", docs["qna:5"]["text"])
        self.assertNotIn("zz-body-marker", docs["qna:5"]["text"])
        self.assertEqual(docs["qna:5"]["url"], "/qna/?mod=document&uid=5")
        self.assertEqual(self.keys[-2:], ["qna:23", "qna:5"])  # Q&A는 맨 뒤, 번호 내림차순
        ids = [int(k.split(":")[1]) for k in self.keys[:-2]]
        self.assertEqual(ids, sorted(ids))  # 그 앞은 글 번호 오름차순으로 종류가 섞인다

    def test_same_number_order(self):
        Faq.objects.create(pk=72, title="같은 번호 FAQ", body="<p>같은 번호의 글입니다.</p>", slug="same")
        keys = [d["key"] for d in search.documents()]
        self.assertLess(keys.index("faq:72"), keys.index("notice:72"))

    def test_staff_asker_gets_same_documents(self):
        """근거 목록은 묻는 사람과 무관하다(담당자여도 관리자 전용 페이지·비밀 질문은 없다)."""
        self.assertFalse(hasattr(search.documents, "user"))
        dump = json.dumps(search.documents(), ensure_ascii=False)
        for word in SECRETS:
            self.assertNotIn(word, dump)

    def test_still_allowed_detects_change(self):
        doc = next(d for d in search.documents() if d["key"] == "notice:80")
        self.assertTrue(search.still_allowed("notice:80", doc["updated"]))
        notice = Notice.objects.get(pk=80)
        notice.body = "<p>고친 본문</p>"
        notice.save()
        self.assertFalse(search.still_allowed("notice:80", doc["updated"]))
        notice.status = DRAFT
        notice.save()
        self.assertFalse(search.still_allowed("notice:80"))
        qna = next(d for d in search.documents() if d["key"] == "qna:5")
        Question.objects.filter(pk=5).update(answer="바뀐 답변입니다")
        self.assertFalse(search.still_allowed("qna:5", qna["updated"]))
        Question.objects.filter(pk=5).update(secret=True)
        self.assertFalse(search.still_allowed("qna:5"))
        self.assertTrue(search.still_allowed("page:8", "file"))
        self.assertFalse(search.still_allowed("forum:1"))
        self.assertFalse(search.still_allowed("page:x"))


class FlowTests(ChatTestCase):
    def setUp(self):
        super().setUp()
        load_cases()
        self.visitor = self.browser()

    # ── 키 없음 ──
    def test_no_key_lists_sources_and_uses_no_quota(self):
        data = self.ask(self.visitor, "정기 점검")
        self.assertEqual((data["answer"], data["mode"]), (NO_KEY, MODE_SOURCES))
        self.assertEqual([(s["title"], s["kind"]) for s in data["sources"]],
                         [("정기 점검 안내", "공지"), ("정기 점검 변경 안내", "공지"), ("정기 점검 안내", "공지"), ("이용 수칙", "사이트 안내"), ("이용 안내", "사이트 안내")])  # 주요 연구 성과는 글 내용 점검 5번에서 지웠다
        self.assertEqual(data["sources"][0]["url"], "http://testserver/notices/?notice_id=80")
        self.assertEqual(data["links"], {"qna": "http://testserver/qna/", "email": "superfarm@su-pa-fa-mu.com", "phone": "", "temporary": True})
        self.assertEqual(self.requests, [])
        self.assertEqual(Usage.objects.count(), 0)
        self.assertEqual(limits.count("chat-day", "ip127.0.0.1", 86400, now=self.START + 9 * 3600), 0)

    def test_no_hits_is_fallback(self):
        data = self.ask(self.visitor, "MPI OpenMP 병렬")
        self.assertEqual((data["answer"], data["sources"], data["mode"]), (FALLBACK, [], MODE_DEFAULT))

    # ── 정상 답 ──
    @KEYED
    def test_answer_with_sources(self):
        self.ai = ai_ok({"answer": "<b>접수 확인 전까지</b> 수정할 수 있습니다.<script>alert(1)</script>", "source_ids": [2, 1, 3, 1]})
        data = self.ask(self.visitor, "신청서를 수정할 수 있나요?")
        self.assertEqual(data["answer"], "접수 확인 전까지 수정할 수 있습니다.")
        self.assertEqual(data["mode"], MODE_AI)
        # 1·2번은 같은 FAQ(180)의 두 문단, 3번은 다른 FAQ → 글 단위로 한 번씩
        self.assertEqual([(s["title"], s["url"], s["kind"]) for s in data["sources"]],
                         [("신청서를 수정할 수 있나요?", "http://testserver/faq/#faq-180", "공식 FAQ"),  # 사이트 보완 6번: FAQ 화면의 그 질문
                          ("신청은 어떤 순서로 진행하나요?", "http://testserver/faq/#faq-174", "공식 FAQ")])
        self.assertEqual(self.requests[0]["key"], FAKE_KEY)
        usage = Usage.objects.get()
        self.assertEqual((usage.day, usage.calls, usage.input_tokens, usage.output_tokens, usage.failures), (date(2026, 11, 24), 1, 10, 6, 0))

    @KEYED
    def test_answer_is_cut_at_1800(self):
        self.ai = ai_ok({"answer": "가" * 2000, "source_ids": [1]})
        self.assertEqual(len(self.ask(self.visitor, "정기 점검")["answer"]), 1800)

    @KEYED
    def test_request_body_shape(self):
        self.ai = ai_ok({"answer": "답", "source_ids": [1]})
        self.ask(self.visitor, "  <i>정기</i> 점검  ")
        body = self.requests[0]["body"]
        self.assertEqual(set(body), {"systemInstruction", "contents", "generationConfig"})
        self.assertIn("제공된 문단만 근거로", body["systemInstruction"]["parts"][0]["text"])
        self.assertEqual(body["generationConfig"]["maxOutputTokens"], 768)
        self.assertEqual(body["generationConfig"]["thinkingConfig"], {"thinkingLevel": "minimal"})
        sent = json.loads(body["contents"][0]["parts"][0]["text"])
        self.assertEqual(sent["question"], "정기 점검")
        self.assertEqual([set(d) for d in sent["documents"]], [{"id", "title", "kind", "text"}] * len(sent["documents"]))
        self.assertLessEqual(len(sent["documents"]), 5)
        self.assertLessEqual(sum(len(d["text"]) for d in sent["documents"]), 2200)

    # ── 답 검사 ──
    @KEYED
    def test_bad_answers_fall_back(self):
        bad = ["JSON이 아닌 글", "", {"answer": "답", "source_ids": []}, {"answer": "답", "source_ids": [9]}, {"answer": "답", "source_ids": [1, 2, 3, 4, 5, 1]},
               '{"answer":"답","source_ids":[1.0]}', '{"answer":"답","source_ids":[true]}', '{"answer":"답","source_ids":["1"]}',
               '{"answer":7,"source_ids":[1]}', '{"answer":"답"}', '{"answer":"답","source_ids":1}', "[1]", "null"]
        for index, answer in enumerate(bad):
            with self.subTest(answer=str(answer)):
                self.ai = ai_ok(answer)
                data = self.ask(self.browser(ip=f"198.51.100.{index + 1}"), "정기 점검")
                self.assertEqual((data["answer"], data["sources"], data["mode"]), (FALLBACK, [], MODE_DEFAULT))
        usage = Usage.objects.get()
        self.assertEqual((usage.calls, usage.failures), (len(bad), 0))  # 답 틀이 깨져도 호출은 센다(연결 실패는 아니다)

    @KEYED
    def test_empty_candidates_and_thought_parts(self):
        self.ai = (200, {})
        self.assertEqual(self.ask(self.visitor, "정기 점검")["answer"], FALLBACK)
        self.ai = (200, {"candidates": [{"content": {"parts": [{"thought": True, "text": "생각"}, {"text": '{"answer":"답",'}, {"text": '"source_ids":[1]}'}]}}]})
        self.assertEqual(self.ask(self.visitor, "정기 점검")["answer"], "답")

    @KEYED
    def test_api_errors(self):
        for index, status in enumerate([500, 429, 403, 302, "network"]):
            with self.subTest(status=status):
                self.ai = (status, None)
                data = self.ask(self.browser(ip=f"198.51.100.{index + 1}"), "정기 점검")
                self.assertEqual((data["answer"], data["sources"], data["mode"]), (NETWORK, [], MODE_DEFAULT))
        usage = Usage.objects.get()
        self.assertEqual((usage.calls, usage.failures, usage.input_tokens), (5, 5, 0))

    @KEYED
    def test_source_changed_during_call(self):
        def edit_then_answer(body):
            notice = Notice.objects.get(pk=80)
            notice.body = "<p>정기 점검 일정이 바뀌었습니다.</p>"
            notice.save()
            return ai_ok({"answer": "답", "source_ids": [1]})

        self.ai = edit_then_answer
        data = self.ask(self.visitor, "정기 점검")
        self.assertEqual((data["answer"], data["sources"]), (CHANGED, []))

    # ── 비밀 질문·관리자 전용 본문이 밖으로 나가지 않는다 ──
    @KEYED
    def test_prompt_never_contains_private_text(self):
        staff = member("staff@example.org", is_staff=True)
        author = member("author@example.org")
        Question.objects.filter(pk=6).update(author=author)  # 비밀 질문의 글쓴이 본인이 물어도
        restricted_lines = set()
        for page in pages.all_pages():
            if pages.restricted(page):
                restricted_lines.update(line.strip() for line in page["text"].split("\n") if len(line.strip()) >= 14)
        self.assertGreater(len(restricted_lines), 300)
        questions = ["zz-secret-answer 작업 제출", "비밀 질문 작업 제출 숨긴 지운 답변", "작업 제출이 안 돼요 zz-body-marker", "PBS qsub aprun 스크립트 작업 제출",
                     "슈퍼컴퓨터 노드 코어 메모리 병렬 MPI", "리눅스 명령 module load 환경", "사용 교육 사용 모의 연습"]
        sent = 0
        for user in (None, author, staff):
            client = self.browser(user)
            for question in questions:
                self.ai = lambda body: ai_ok({"answer": "답", "source_ids": [1]})
                before = len(self.requests)
                data = self.ask(client, question)
                answer_dump = json.dumps(data, ensure_ascii=False)
                for word in SECRETS:
                    self.assertNotIn(word, answer_dump.replace(question, ""))
                for request in self.requests[before:]:
                    sent += 1
                    dump = json.dumps(request["body"], ensure_ascii=False)
                    documents = json.loads(request["body"]["contents"][0]["parts"][0]["text"])["documents"]
                    doc_dump = json.dumps(documents, ensure_ascii=False)
                    for word in SECRETS:
                        self.assertNotIn(word, doc_dump, (question, word))
                    for line in restricted_lines:
                        self.assertNotIn(line, dump, (question, line[:30]))
                    for doc in documents:
                        self.assertNotIn(doc["title"], ["사용 교육", "사용 모의", "비밀 질문 제목 zz-secret-title", "숨긴 질문 작업 제출", "지운 질문 작업 제출"])
        self.assertGreater(sent, 6)

    def test_hidden_after_search_is_not_listed(self):
        Question.objects.filter(pk=5).update(status=HIDDEN)
        data = self.ask(self.visitor, "PBS qsub")
        self.assertEqual(data["sources"], [])

    # ── 한도 ──
    def test_five_second_gap(self):
        self.assertEqual(self.post(self.visitor, "정기 점검").json()["answer"], NO_KEY)
        second = self.post(self.visitor, "정기 점검").json()
        self.assertEqual((second["answer"], second["sources"], second["mode"]), (GAP, [], MODE_DEFAULT))
        other = self.browser(ip="198.51.100.7")
        self.assertEqual(self.post(other, "정기 점검").json()["answer"], NO_KEY)  # 사람마다 따로
        self.clock = (self.START // 5 + 1) * 5  # 다음 5초 창
        self.assertEqual(self.post(self.visitor, "정기 점검").json()["answer"], NO_KEY)

    def test_gap_is_per_member_not_per_ip(self):
        a, b = self.browser(member("a@example.org")), self.browser(member("b@example.org"))
        self.assertEqual(self.post(a, "정기 점검").json()["answer"], NO_KEY)
        self.assertEqual(self.post(b, "정기 점검").json()["answer"], NO_KEY)
        self.assertEqual(self.post(a, "정기 점검").json()["answer"], GAP)

    @KEYED
    def test_visitor_daily_limit_10_and_member_30(self):
        self.ai = ai_ok({"answer": "답", "source_ids": [1]})
        for _ in range(10):
            self.assertEqual(self.ask(self.visitor, "정기 점검")["answer"], "답")
        self.assertEqual(self.ask(self.visitor, "정기 점검")["answer"], LIMIT)
        self.assertEqual(len(self.requests), 10)
        user = self.browser(member("m@example.org"))
        for _ in range(30):
            self.assertEqual(self.ask(user, "정기 점검")["answer"], "답")
        self.assertEqual(self.ask(user, "정기 점검")["answer"], LIMIT)
        self.assertEqual(Usage.objects.get().calls, 40)

    @KEYED
    def test_personal_count_only_rises_on_reserved_calls(self):
        self.ai = ai_ok({"answer": "답", "source_ids": [1]})
        for _ in range(12):  # 근거 없음은 세지 않는다
            self.assertEqual(self.ask(self.visitor, "MPI OpenMP 병렬")["answer"], FALLBACK)
        self.assertEqual(self.ask(self.visitor, "정기 점검")["answer"], "답")
        self.assertEqual(limits.count("chat-day", "ip127.0.0.1", 86400, now=self.clock + 9 * 3600), 1)

    @KEYED
    @override_settings(HPC_CHAT={"model": "m", "email": "", "phone": "", "temporary": False, "daily_limit": 2})
    def test_site_daily_limit(self):
        self.ai = ai_ok({"answer": "답", "source_ids": [1]})
        for index in range(2):
            self.assertEqual(self.ask(self.browser(ip=f"198.51.100.{index + 1}"), "정기 점검")["answer"], "답")
        third = self.browser(ip="198.51.100.9")
        self.assertEqual(self.ask(third, "정기 점검")["answer"], LIMIT)
        self.assertEqual((Usage.objects.get().calls, len(self.requests)), (2, 2))
        # 전체 한도에 걸린 질문은 사람별 횟수에 들어가지 않는다
        self.assertEqual(limits.count("chat-day", "ip198.51.100.9", 86400, now=self.clock + 9 * 3600), 0)

    def test_daily_limit_setting_is_clamped(self):
        with override_settings(HPC_CHAT={"daily_limit": 0}):
            self.assertEqual(service.daily_limit(), 1)
        with override_settings(HPC_CHAT={"daily_limit": 5000}):
            self.assertEqual(service.daily_limit(), 1000)

    @KEYED
    def test_token_cap(self):
        cap = service.TOKEN_CAP  # 2,000,000(P020에서 60만 → 200만)
        Usage.objects.create(day=date(2026, 11, 24), calls=3, input_tokens=cap - 10, output_tokens=9)
        self.ai = ai_ok({"answer": "답", "source_ids": [1]}, in_tokens=1, out_tokens=0, thoughts=0)
        self.assertEqual(self.ask(self.visitor, "정기 점검")["answer"], "답")  # 상한 - 1
        self.assertEqual(self.ask(self.visitor, "정기 점검")["answer"], LIMIT)  # 상한
        self.assertEqual(Usage.objects.get().calls, 4)

    @KEYED
    def test_seoul_midnight_resets_personal_and_site_day(self):
        """하루는 서울 날짜다(F14): 00:00 KST에 바뀐다."""
        self.clock = epoch("2026-11-24 23:58:00")
        self.ai = ai_ok({"answer": "답", "source_ids": [1]})
        for _ in range(10):
            self.assertEqual(self.ask(self.visitor, "정기 점검")["answer"], "답")
        self.clock = epoch("2026-11-24 23:59:50")
        self.assertEqual(self.ask(self.visitor, "정기 점검")["answer"], LIMIT)
        self.clock = epoch("2026-11-25 00:00:05")
        self.assertEqual(self.ask(self.visitor, "정기 점검")["answer"], "답")
        self.assertEqual({u.day: u.calls for u in Usage.objects.all()}, {date(2026, 11, 24): 10, date(2026, 11, 25): 1})

    @KEYED
    def test_utc_midnight_does_not_reset(self):
        """09:00 KST(= UTC 자정)에는 바뀌지 않는다(PHP는 여기서 바뀌었다)."""
        self.clock = epoch("2026-11-25 08:58:00")
        self.ai = ai_ok({"answer": "답", "source_ids": [1]})
        for _ in range(10):
            self.assertEqual(self.ask(self.visitor, "정기 점검")["answer"], "답")
        self.clock = epoch("2026-11-25 09:00:05")
        self.assertEqual(self.ask(self.visitor, "정기 점검")["answer"], LIMIT)
        self.assertEqual(self.ask(self.browser(ip="198.51.100.3"), "정기 점검")["answer"], "답")
        self.assertEqual({u.day: u.calls for u in Usage.objects.all()}, {date(2026, 11, 25): 11})
        self.assertEqual(service.seoul_day(epoch("2026-11-25 00:00:00")), date(2026, 11, 25))
        self.assertEqual(service.seoul_day(epoch("2026-11-24 23:59:59")), date(2026, 11, 24))

    def test_limits_count_reads_without_adding(self):
        self.assertEqual(limits.count("chat-x", "a", 60, now=1000), 0)
        limits.hit("chat-x", "a", 5, 60, now=1000)
        limits.hit("chat-x", "a", 5, 60, now=1001)
        self.assertEqual(limits.count("chat-x", "a", 60, now=1002), 2)
        self.assertEqual(limits.count("chat-x", "a", 60, now=1002), 2)
        self.assertEqual(limits.count("chat-x", "a", 60, now=1100), 0)
        self.assertEqual(limits.count("chat-x", "b", 60, now=1002), 0)


class RequestTests(ChatTestCase):
    def setUp(self):
        super().setUp()
        load_cases()

    def test_csrf_token_required_for_everyone(self):
        client = self.browser()
        self.assertEqual(self.post(client, "정기 점검", no_token=True).status_code, 403)
        bad = client.post("/ai-chatbot/api/", data='{"question":"정기 점검"}', content_type="application/json", HTTP_X_CSRFTOKEN="x" * 64)
        self.assertEqual(bad.status_code, 403)
        self.assertEqual(bad["Content-Type"], "application/json")
        fresh = Client(enforce_csrf_checks=True)  # 화면을 연 적 없는 요청(쿠키 없음)
        self.assertEqual(fresh.post("/ai-chatbot/api/", data='{"question":"x"}', content_type="application/json").status_code, 403)
        ok = self.post(client, "정기 점검")
        self.assertEqual(ok.status_code, 200)
        member_client = self.browser(member("m@example.org"))
        self.assertEqual(self.post(member_client, "정기 점검", no_token=True).status_code, 403)
        self.assertEqual(self.post(member_client, "정기 점검").status_code, 200)
        self.assertEqual(self.requests, [])

    def test_response_headers(self):
        response = self.post(self.browser(), "정기 점검")
        self.assertEqual(response["Cache-Control"], "private, no-store, max-age=0")
        self.assertIn("Cookie", response["Vary"])
        self.assertEqual(set(response.json()), {"answer", "sources", "links", "mode"})

    def test_blocked_ip_gets_403(self):
        IpRule.objects.create(kind=IpRule.BLOCK, network="203.0.113.0/24", reason="가상 차단")
        client = self.browser(ip="203.0.113.5")  # 읽기(화면)는 된다
        self.assertEqual(self.post(client, "정기 점검").status_code, 403)
        self.assertEqual(self.post(self.browser(ip="198.51.100.5"), "정기 점검").status_code, 200)

    def test_invalid_input_is_400_and_uses_no_gap(self):
        client = self.browser()
        for payload in ["{", "[]", '"글자"', "{}", '{"question": 5}', '{"question": null}', '{"question": ["a"]}', '{"question": ""}',
                        '{"question": "   \\n "}', json.dumps({"question": "가" * 501})]:
            response = client.post("/ai-chatbot/api/", data=payload, content_type="application/json", HTTP_X_CSRFTOKEN=client.nonce)
            self.assertEqual(response.status_code, 400, payload[:30])
        self.assertEqual(self.post(client, "정기 점검 " + "가" * 494).status_code, 200)  # 500자는 된다. 400은 간격을 쓰지 않았다
        self.assertContains(client.get("/ai-chatbot/api/"), "error404", status_code=404)  # POST 전용: 주소창으로 열면 공통 404(사이트 보완 6번)

    def test_identity_from_request_body_is_ignored(self):
        client = self.browser()
        body = json.dumps({"question": "정기 점검", "user_id": 1, "role": "administrator", "is_staff": True})
        first = client.post("/ai-chatbot/api/", data=body, content_type="application/json", HTTP_X_CSRFTOKEN=client.nonce)
        self.assertEqual(first.json()["answer"], NO_KEY)
        self.assertEqual(self.post(client, "정기 점검").json()["answer"], GAP)  # 같은 IP의 비회원으로 셌다

    def test_clean_question(self):
        self.assertEqual(service.clean_question("  <b>저장</b> 공간 %41%zz  "), "저장 공간 %zz")
        self.assertEqual(service.clean_question("줄 하나\n줄 둘"), "줄 하나\n줄 둘")
        self.assertEqual(service.strip_all_tags("<p>가</p><script>x</script><!-- 주석 -->나 "), "가나")


class PageTests(ChatTestCase):
    def markup(self, client):
        html = client.get("/ai-chatbot/").content.decode()
        return html, re.search(r'<div class="conBody page-body">(.*)</div></div></main>', html, re.S).group(1)

    @staticmethod
    def normalize(text):
        text = re.sub(r'data-nonce="[^"]*"', 'data-nonce=""', text)
        return text.replace("https://su-pa-fa-mu.com/wp-json/hpc-chat/v1/chat", "/ai-chatbot/api/").replace("https://su-pa-fa-mu.com/", "/")

    def test_markup_matches_live_copy(self):
        live = (TESTDATA / "live-conbody.html").read_text(encoding="utf-8")
        # 글 내용 점검 25번(2026-11-26): 운영 사본에서 꼬리표·소개 문장·셋째 예시 질문·칸 이름 글자·연락처 줄을 지웠다
        for old, new in (('<p class="hkc-eyebrow">센터 이용 안내</p>', ""),
                         ("<p>FAQ, 사이트 안내, 공개 Q&amp;A에서 관련 내용을 찾아 출처와 함께 답변합니다.</p>\n ", ""),
                         ('<button type="button">파일 첨부가 안 돼요</button>', ""),
                         ('<label>질문<input name="question" maxlength="500" required autocomplete="off" ',
                          '<label><input name="question" maxlength="500" required autocomplete="off" aria-label="질문" '),
                         ('\n <a href="mailto:superfarm@su-pa-fa-mu.com">superfarm@su-pa-fa-mu.com</a>  <small>이메일과 전화번호는 임시 연락처입니다. '
                          '실제 문의는 Q&amp;A를 이용해 주세요.</small></div>', "</div>")):
            self.assertEqual(live.count(old), 1, old)
            live = live.replace(old, new)
        for user in (None, member("m@example.org"), member("s@example.org", is_staff=True)):
            client = Client()
            if user:
                client.force_login(user)
            html, body = self.markup(client)
            self.assertEqual(self.normalize(body), self.normalize(live))  # 누구에게나 같은 화면(범위 안내는 늘 「공개 자료」)
            self.assertRegex(body, r'data-nonce="[A-Za-z0-9]{64}"')
        self.assertIn("<title>AI 챗봇 - 슈퍼컴퓨팅센터</title>", html)
        self.assertIn('<meta name="description" content="공개 안내와 Q&amp;A 내용을 바탕으로', html)
        self.assertIn("page-id-55 ", html)
        self.assertIn('<h1 id="title">AI 챗봇</h1>', html)
        self.assertRegex(html, r'id="hkc-css" href="/static/chat/chat\.css\?v=[0-9a-f]{10}"')
        self.assertRegex(html, r'<script id="hkc-js" src="/static/chat/chat\.js\?v=[0-9a-f]{10}"></script>')
        self.assertLess(html.index('id="hkc-css"'), html.index("</head>"))

    def test_page_is_not_cached_and_sets_csrf_cookie(self):
        response = Client().get("/ai-chatbot/")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn("csrftoken", response.cookies)

    @override_settings(HPC_CHAT={"model": "m", "email": "help@example.org", "phone": "063-000-0000", "temporary": False, "daily_limit": 100})
    def test_contact_settings(self):
        """연락처 줄은 글 내용 점검 25번에서 화면에서 지웠다: 설정에 이메일·전화가 있어도 나오지 않는다(API의 links에는 남음)."""
        _, body = self.markup(Client())
        self.assertIn('<a href="/qna/">Q&amp;A 문의 작성</a></div></section>', body)
        for gone in ("mailto:", "tel:", "<small>", "help@example.org"):
            self.assertNotIn(gone, body)

    def test_static_files_are_plugin_copies(self):
        from pathlib import Path

        static = Path(__file__).resolve().parents[1] / "static" / "chat"
        # 플러그인 1.1.1의 파일 그대로. chat.js만 글 내용 점검 25번에서 「도움받기」 꼬리표를 뺐고, P025에서 머리글 이름을 X-CSRFToken으로 바꿨다(P025 전 2006바이트 → 2007바이트)
        self.assertEqual((static / "chat.js").stat().st_size, 2007)
        self.assertNotIn("te58442c8b6eccc904b0e", (static / "chat.js").read_text(encoding="utf-8"))
        self.assertEqual((static / "chat.css").stat().st_size, 1940)
        script = (static / "chat.js").read_text(encoding="utf-8")
        self.assertIn("X-CSRFToken", script)
        for key in re.findall(r'hpctText\("([^"]+)"\)', script):
            self.assertNotEqual(texts.text(key), "", key)
            self.assertIn(key, texts.js_copy())

    def test_no_forbidden_names(self):
        html = Client().get("/ai-chatbot/").content.decode().lower()
        for word in ("mobaxterm", "moba", "mobatek"):
            self.assertNotIn(word, html)


class GeminiCallTests(SimpleTestCase):
    """호출 함수 자체. 여기서도 밖으로 나가지 않는다(여는 쪽을 가짜로 바꾼다)."""

    class FakeResponse:
        status = 200

        def __init__(self, raw):
            self.raw = raw

        def read(self):
            return self.raw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def call(self, result):
        seen = {}

        class Opener:
            def open(inner, request, timeout=None):
                seen.update(url=request.full_url, headers=dict(request.header_items()), data=request.data, timeout=timeout, method=request.get_method())
                if isinstance(result, Exception):
                    raise result
                return result

        with mock.patch("urllib.request.build_opener", return_value=Opener()) as build:
            out = gemini.generate({"contents": []}, "k-not-real")
        self.assertIs(build.call_args[0][0], gemini._NoRedirect)
        return out, seen

    def test_success_and_request_shape(self):
        (status, data), seen = self.call(self.FakeResponse(b'{"candidates": []}'))
        self.assertEqual((status, data), (200, {"candidates": []}))
        self.assertEqual(seen["url"], "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent")
        self.assertEqual((seen["timeout"], seen["method"]), (20, "POST"))
        headers = {k.lower(): v for k, v in seen["headers"].items()}
        self.assertEqual((headers["x-goog-api-key"], headers["content-type"]), ("k-not-real", "application/json"))
        self.assertNotIn("k-not-real", seen["url"])

    def test_failures(self):
        import urllib.error

        self.assertEqual(self.call(urllib.error.HTTPError("u", 503, "x", {}, None))[0], (503, None))
        self.assertEqual(self.call(TimeoutError())[0], ("network", None))
        self.assertEqual(self.call(urllib.error.URLError("x"))[0], ("network", None))
        self.assertEqual(self.call(self.FakeResponse(b"not json"))[0], (200, {}))
        self.assertIsNone(gemini._NoRedirect().redirect_request())

    @override_settings(HPC_CHAT={"model": "other-model"})
    def test_model_from_settings(self):
        _, seen = self.call(self.FakeResponse(b"{}"))
        self.assertIn("/models/other-model:generateContent", seen["url"])


class AdminTests(ChatTestCase):
    def test_usage_list_is_read_only_for_site_admin(self):
        Usage.objects.create(day=date(2026, 11, 24), calls=3)
        admin = Client()
        admin.force_login(role_member("admin@example.org", "사이트 관리자"))
        self.assertEqual(admin.get("/manage/chat/usage/").status_code, 200)
        self.assertEqual(admin.get("/manage/chat/usage/add/").status_code, 403)
        self.assertEqual(admin.post("/manage/chat/usage/2026-11-24/delete/", {"post": "yes"}).status_code, 403)
        for role in ("내용 담당", "심사 담당"):
            other = Client()
            other.force_login(role_member(f"{role[:2]}@example.org", role))
            self.assertEqual(other.get("/manage/chat/usage/").status_code, 403)
        self.assertEqual(Usage.objects.get().calls, 3)

    def test_usage_has_no_text_columns(self):
        self.assertEqual({f.name for f in Usage._meta.get_fields()}, {"day", "calls", "input_tokens", "output_tokens", "failures"})
