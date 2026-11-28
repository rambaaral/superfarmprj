"""챗봇 색인(결정 P020): 소제목·문단 단위로 나누기, 등급 매기기, 바뀐 조각만 다시 임베딩하기."""
import re

from django.test import SimpleTestCase, override_settings

from chat import chunking, index, search
from chat.models import ChatChunk
from content.models import Faq
from core import pages
from forum.models import HIDDEN, ForumComment, ForumPost

from .pipebase import CHAT, EDU_MARK, FORUM_COMMENT_MARK, FORUM_MARK, PipelineCase

HTML = ("<p>머리말 문단입니다. 소제목이 나오기 전의 글입니다.</p>"
        "<h2>작업 제출</h2><p>qsub 명령으로 작업 스크립트를 제출합니다.</p><ul><li>대기열을 고릅니다.</li><li>자원을 적습니다.</li></ul>"
        "<h3>자원 지정</h3><p>select와 ncpus로 자원을 적습니다.</p>"
        "<h2>작업 확인</h2><p>qstat 명령으로 상태를 봅니다.</p><script>alert('x')</script><style>p{color:red}</style>")


class ChunkingTests(SimpleTestCase):
    def test_sections_follow_headings(self):
        self.assertEqual(chunking.sections(HTML), [
            ("", ["머리말 문단입니다. 소제목이 나오기 전의 글입니다."]),
            ("작업 제출", ["qsub 명령으로 작업 스크립트를 제출합니다.", "대기열을 고릅니다.", "자원을 적습니다."]),
            ("작업 제출 > 자원 지정", ["select와 ncpus로 자원을 적습니다."]),
            ("작업 확인", ["qstat 명령으로 상태를 봅니다."]),
        ])

    def test_chunks_carry_a_path_header(self):
        pieces = chunking.chunks("사용 교육", "3장. PBS", HTML)
        self.assertEqual([p["heading"] for p in pieces], ["", "작업 제출", "작업 제출 > 자원 지정", "작업 확인"])
        self.assertEqual(pieces[0]["content"].split("\n")[0], "[사용 교육 > 3장. PBS]")
        self.assertEqual(pieces[2]["content"], "[사용 교육 > 3장. PBS > 작업 제출 > 자원 지정]\nselect와 ncpus로 자원을 적습니다.")
        for piece in pieces:
            self.assertNotIn("alert", piece["content"])
            self.assertNotIn("color:red", piece["content"])

    def test_long_text_is_cut_at_sentence_ends_with_a_small_overlap(self):
        sentences = [f"{n}번째 문장은 작업 제출 방법을 차례대로 설명합니다." for n in range(1, 61)]
        pieces = chunking.chunks("사이트 안내", "긴 글", "<h2>긴 절</h2><p>" + " ".join(sentences) + "</p>")
        self.assertGreater(len(pieces), 3)
        for piece in pieces:
            self.assertLessEqual(len(piece["text"]), chunking.MAX + chunking.OVERLAP + 1)
            self.assertTrue(piece["text"].rstrip().endswith("설명합니다."), piece["text"][-30:])   # 문장 가운데에서 끊지 않는다
        for before, after in zip(pieces, pieces[1:]):
            last = re.findall(r"\d+번째 문장은[^.]*\.", before["text"])[-1]
            self.assertTrue(after["text"].startswith(last), (last, after["text"][:60]))   # 앞 조각의 마지막 문장을 한 번 겹친다
        joined = " ".join(p["text"] for p in pieces)
        for sentence in sentences:
            self.assertIn(sentence, joined)   # 빠진 문장이 없다

    def test_paragraphs_are_packed_and_a_sentence_without_end_is_cut_by_length(self):
        html = "".join(f"<p>짧은 문단 {n}입니다.</p>" for n in range(40))
        pieces = chunking.chunks("공지", "묶기", html)
        self.assertLess(len(pieces), 10)
        self.assertTrue(all(len(p["text"]) <= chunking.TARGET + chunking.OVERLAP + 20 for p in pieces))
        solid = chunking.chunks("공지", "통글", "<p>" + "가" * 2000 + "</p>")
        self.assertTrue(all(len(p["text"]) <= chunking.MAX for p in solid))
        self.assertEqual(sum(p["text"].count("가") for p in solid), 2000)

    def test_empty_and_plain_text(self):
        self.assertEqual(chunking.chunks("공지", "빈 글", ""), [])
        self.assertEqual(chunking.chunks("공지", "빈 글", "<p> </p><h2>제목만</h2>"), [])
        self.assertEqual([p["text"] for p in chunking.chunks("공개 Q&A", "글자", "첫 줄<br>둘째 줄")], ["첫 줄\n둘째 줄"])


class ReindexTests(PipelineCase):
    def test_levels_and_content(self):
        result = self.build_index()
        self.assertEqual(result["pending"], 0)
        self.assertEqual(result["chunks"], ChatChunk.objects.count())
        by_level = {level: set(ChatChunk.objects.filter(access_level=level).values_list("kind", flat=True)) for level in (0, 1, 2)}
        self.assertEqual(by_level[0] - {"사이트 안내"}, {"공식 FAQ", "공지", "공개 Q&A"})
        self.assertEqual(by_level[1], {"사용 교육"})
        self.assertEqual(by_level[2], {"이용자 포럼"})
        # 등급 1은 저장소의 회원 전용 페이지 전부(사용 교육 홈·1~4장, 사용 모의)
        member_keys = set(ChatChunk.objects.filter(access_level=1).values_list("doc_key", flat=True))
        self.assertEqual(member_keys, {f"page:{p['id']}" for p in pages.all_pages() if pages.restricted(p)})
        self.assertTrue(ChatChunk.objects.filter(access_level=1).exclude(heading="").exists())   # 소제목이 살아 있다
        # 등급 0의 글은 지금까지의 공개 근거와 같은 글이다
        self.assertEqual(set(ChatChunk.objects.filter(access_level=0).values_list("doc_key", flat=True)), {d["key"] for d in search.documents()})
        forum = ChatChunk.objects.get(doc_key=f"forum:{self.post.pk}")
        self.assertIn(FORUM_MARK, forum.content)
        self.assertIn("댓글: ", forum.content)
        self.assertIn(FORUM_COMMENT_MARK, forum.content)
        self.assertNotIn("가상 선정 회원", forum.content)   # 글쓴이 이름은 넣지 않는다
        notice = ChatChunk.objects.get(kind="공지")
        self.assertEqual((notice.heading, notice.content.split("\n")[0]), ("점검 시간", "[공지 > 정기 점검 안내 > 점검 시간]"))
        self.assertTrue(notice.url)

    def test_embeddings_are_unit_length_and_use_the_document_task(self):
        self.build_index()
        calls = [item for item in self.sent if item["step"] == "embed"]
        self.assertTrue(calls)
        self.assertTrue(all(item["model"] == "embed-model" and item["task"] == "RETRIEVAL_DOCUMENT" for item in calls))
        self.assertTrue(all(len(item["texts"]) <= index.EMBED_BATCH for item in calls))
        row = ChatChunk.objects.filter(embedding__isnull=False).first()
        self.assertAlmostEqual(self.norm(index.unpack(row.embedding)), 1.0, places=4)
        self.assertEqual(row.embed_model, "embed-model")

    def test_only_changed_chunks_are_embedded_again(self):
        self.build_index()
        self.sent.clear()
        again = self.build_index()
        self.assertEqual((again["written"], again["deleted"], again["embedded"]), (0, 0, 0))
        self.assertEqual(self.sent, [])
        faq = Faq.objects.get(slug="upload")
        Faq.objects.filter(pk=faq.pk).update(body="<p>신청서 첨부 파일은 한 개에 20MB까지 올릴 수 있습니다.</p>")
        changed = self.build_index()
        self.assertEqual((changed["written"], changed["deleted"], changed["embedded"]), (1, 0, 1))
        self.assertEqual(sum(len(item["texts"]) for item in self.sent), 1)
        self.assertIn("20MB", ChatChunk.objects.get(doc_key=f"faq:{faq.pk}").content)

    def test_removed_hidden_and_new_documents(self):
        self.build_index()
        faq = Faq.objects.get(slug="pw")
        faq.delete()
        ForumPost.objects.filter(pk=self.post.pk).update(status=HIDDEN)
        result = self.build_index()
        self.assertGreaterEqual(result["deleted"], 2)
        self.assertFalse(ChatChunk.objects.filter(doc_key__in=[f"faq:{faq.pk}", f"forum:{self.post.pk}"]).exists())
        ForumPost.objects.filter(pk=self.post.pk).update(status="")
        ForumComment.objects.filter(pk=self.comment.pk).update(status=HIDDEN)
        self.build_index()
        self.assertNotIn(FORUM_COMMENT_MARK, ChatChunk.objects.get(doc_key=f"forum:{self.post.pk}").content)   # 숨긴 댓글은 빠진다

    def test_embedding_failure_leaves_chunks_for_the_next_run(self):
        self.embed_status = 429
        result = self.build_index()
        self.assertEqual((result["embedded"], result["embed_failed"]), (0, 1))
        self.assertEqual(result["pending"], result["chunks"])
        self.assertEqual(self.steps["embed"], 1)   # 한 번 실패하면 그 실행에서는 더 보내지 않는다
        self.embed_status = 200
        self.assertEqual(self.build_index()["pending"], 0)

    def test_limit_per_run_and_model_change(self):
        result = index.reindex(limit=3)
        self.assertEqual(result["embedded"], 3)
        self.assertEqual(result["pending"], result["chunks"] - 3)
        self.build_index()
        self.sent.clear()
        with override_settings(HPC_CHAT={**CHAT, "embed_model": "embed-model-2"}):
            changed = index.reindex()
        self.assertEqual(changed["written"], 0)
        self.assertEqual(changed["embedded"], min(changed["chunks"], index.EMBED_PER_RUN))   # 모델이 바뀌면 다시 임베딩한다
        self.assertTrue(all(item["model"] == "embed-model-2" for item in self.sent))

    def test_no_request_goes_out_when_the_pipeline_is_off_or_there_is_no_key(self):
        for settings in ({"HPC_CHAT": {**CHAT, "pipeline": False}}, {"HPC_GEMINI_API_KEY": ""}):
            with override_settings(**settings):
                result = index.reindex()
            self.assertEqual((result["embedded"], result["pending"]), (0, result["chunks"]))
        self.assertEqual(self.sent, [])
        self.assertGreater(ChatChunk.objects.count(), 0)   # 조각은 맞춰 둔다

    def test_forum_off_removes_forum_chunks(self):
        self.build_index()
        with override_settings(HPC_FORUM_ENABLED=False):
            index.reindex()
        self.assertFalse(ChatChunk.objects.filter(access_level=2).exists())

    def test_for_level_filters_per_request(self):
        self.build_index()
        self.assertEqual({row["level"] for row in index.for_level(0)}, {0})
        self.assertEqual({row["level"] for row in index.for_level(1)}, {0, 1})
        self.assertEqual({row["level"] for row in index.for_level(2)}, {0, 1, 2})
        self.assertFalse(any(FORUM_MARK in row["content"] for row in index.for_level(1)))
        self.assertTrue(all(row["vector"] is not None for row in index.for_level(2)))
        self.assertIsNot(EDU_MARK, None)
