"""이용 안내·이용 수칙(2026-11-25 리뉴얼, P017): 「국립농업과학원 초고성능컴퓨터 운영 지침」(훈령 제290호, 2026. 10. 14. 시행) 기준.

- 지침의 수치가 본문에 그대로 있다(바꾸려면 지침 원문을 먼저 본다).
- 두 페이지는 역할이 나뉜다: 이용 안내 = 누가·어떻게 신청하고 어떤 지원을 받는가, 이용 수칙 = 무엇을 지키고 무엇을 하면 안 되는가.
  한쪽의 내용이 다른 쪽에 다시 서술되지 않는다(서로 링크만 한다).
- 비로그인으로 열리고, AI 챗봇 근거가 새 본문에서 찾는다(사이트 검색은 글 내용 점검 23번에서 지웠다).
"""
import json
import re

from django.test import TestCase

from chat import search as chat_search

from . import pages
from .plaintext import plain
from .texts import DATA_DIR

GUIDE_URL = "/guide/"


def text_of(name):
    return plain(pages.body(pages.by_name(name)))


def toc_of(name):
    """페이지 목차의 (이름, 닻). 이용 안내는 글 내용 점검 7번(2026-11-25)에서 본문 상자를 왼쪽 메뉴(menus.json anchors)로 옮겼다."""
    body = pages.body(pages.by_name(name))
    nav = re.search(r'<nav aria-label="페이지 목차".*?</nav>', body, re.S)
    if nav:
        return [(label, anchor) for anchor, label in re.findall(r'<a href="#([^"]+)"[^>]*>([^<]+)</a>', nav.group(0))]
    url = pages.by_name(name)["url"]
    menu = json.loads((DATA_DIR / "menus.json").read_text(encoding="utf-8"))
    item = next(c for group in menu["primary"] for c in group.get("children", []) if c["url"] == url)
    return [(a["title"], a["url"].lstrip("#")) for a in item["anchors"]]


class ContentTests(TestCase):
    def test_public_for_visitors(self):
        for name in ("guide", "usage-rules"):
            page = pages.by_name(name)
            self.assertFalse(pages.restricted(page), name)
            response = self.client.get(page["url"])
            self.assertEqual(response.status_code, 200, name)
            self.assertNotIn("no-store", response.get("Cache-Control", ""))

    def test_guide_has_the_guideline_facts(self):
        text = text_of("guide")
        for needed in ("국립농업과학원훈령 제290호, 2026. 10. 14. 시행", "전용시스템", "공동활용시스템", "도, 특별자치도 도농업기술원",
                       "별지 제5호 서식", "계정명과 시스템 자원의 할당내역", "사용자와 해당 부서장에게 통보",
                       "① 장애대비 백업운영 → ② 개발·연구 업무 → ③ 공동활용 업무 → ④ 기타 업무",
                       "컴파일 오류 수정", "라이브러리 설치", "별지 제6호 양식", "7일 이내", "별지 제4호 서식",
                       "사용자 교육과정", "활용 교육과정", "사용자 워크숍", "15일 전", "이메일, 문자메시지", "시스템 재개 공지"):
            self.assertIn(needed, text, needed)
        self.assertNotIn("시험 운영", text)  # 본문 시험운영 안내 상자는 2026-11-26 UI 다듬기 1번(P026)에서 지웠다(맨 위·맨 아래 고지만)
        # 누적 교육 실적은 글 내용 점검 7번에서 연구 및 활용 맨 아래로 옮기고 값을 바꿨다
        self.assertNotIn("누적 교육 인원", text)
        self.assertIn("누적교육인원918명2019년이후", "".join(text_of("research-use").split()))

    def test_rules_have_the_guideline_facts(self):
        text = text_of("usage-rules")
        for needed in ("국립농업과학원훈령 제290호(2026. 10. 14. 시행)", "3개 문자조합 10자리 이상", "60일에 1회 이상", "60일간 접속이 없는 경우",
                       "타인에게 양도할 수 없으며", "수정 권고가 있으면 반드시 따릅니다", "시스템 사용법 교육을 이수",
                       "운영자의 허가 없이 자료를 외부로 반출할 수 없습니다", "사용기간 만료 30일 경과 후 자료를 삭제", "삭제를 요청한 후 7일이 경과하면",
                       "허용되지 않은 외부망과의 접속은 원칙적으로 불허", "분임보안담당관", "목록 등의 기본 정보를 제출",
                       "즉시 관리자 또는 운영자에게 통보", "국립농업과학원 초고성능컴퓨터를 사용하여 얻은 결과임을 명시", "별지 제3호 서식",
                       "운영위원회에서 해지를 결정한 때", "제3자에게 양도한 때", "수정 중 상태가 됩니다", "이 홈페이지 회원 비밀번호(15자 이상)는 별도의 기준"):
            self.assertIn(needed, text, needed)
        # 해지·제한 사유는 지침 제21조의 8개 호 전부
        body = pages.body(pages.by_name("usage-rules"))
        card = re.search(r'<article id="rule-termination".*?</article>', body, re.S).group(0)
        self.assertEqual(card.count("<li>"), 8)
        # 최종 점검 B3: 07절은 실제 규칙(applications.rules.APPLICANT_EDITABLE·RECEIVED_EDIT)과 같다 — 제출 완료까지 직접 수정, 접수 확인 뒤는 메일 문의
        from applications import rules
        self.assertIn("submitted", rules.APPLICANT_EDITABLE)
        self.assertNotIn("received", rules.APPLICANT_EDITABLE)
        for needed in ("제출 완료 단계까지는 신청을 직접 수정할 수 있습니다", "접수 확인 이후의 변경은 superfarm@su-pa-fa-mu.com으로 문의해 주세요",
                       "담당자가 보완 요청을 하면 다시 수정할 수 있습니다"):
            self.assertIn(needed, text, needed)
        self.assertNotIn("접수 확인 단계에서 수정을 시작하면", text)
        self.assertNotIn("심사 이후 변경은 Q&A로 문의", text)

    def test_roles_do_not_overlap(self):
        guide, rules = text_of("guide"), text_of("usage-rules")
        # 이용 안내에만 있는 것(제도·대상·절차·지원)
        for only_guide in ("전용시스템", "공동활용시스템", "별지 제5호", "자료처리 우선순위", "별지 제6호", "7일 이내", "15일 전", "사용자 워크숍"):
            self.assertIn(only_guide, guide)
            self.assertNotIn(only_guide, rules, only_guide)
        # 이용 수칙에만 있는 것(의무·보안·자료관리·금지·해지)
        for only_rules in ("10자리", "60일", "30일 경과", "7일이 경과", "외부로 반출", "외부망", "별지 제3호", "해지", "수정 중 상태"):
            self.assertIn(only_rules, rules)
            self.assertNotIn(only_rules, guide, only_rules)
        # 문단을 통째로 옮겨 쓴 곳이 없다(40자 넘는 같은 줄이 양쪽에 없다)
        long_lines = {line.strip() for line in guide.split("\n") if len(line.strip()) > 40}
        self.assertEqual(long_lines & {line.strip() for line in rules.split("\n")}, set())

    def test_cross_links_and_structure(self):
        guide, rules = pages.body(pages.by_name("guide")), pages.body(pages.by_name("usage-rules"))
        self.assertIn('<a href="/usage-rules/">이용 수칙 확인하기 →</a>', guide)
        self.assertIn(f'<a href="{GUIDE_URL}">이용 안내 확인하기 →</a>', rules)
        for body in (guide, rules):
            self.assertNotIn("<script", body)
            self.assertNotIn(" style=", body)
            self.assertIsNone(re.search(r"\son[a-z]+=", body))
            # 본문 안의 모든 닻이 본문에 있다
            for anchor in re.findall(r'href="#([^"]+)"', body):
                self.assertIn(f'id="{anchor}"', body, anchor)
        # 목차(본문 상자 또는 왼쪽 메뉴)의 모든 닻이 본문에 있다
        self.assertNotIn('<nav aria-label="페이지 목차"', guide)  # 글 내용 점검 7번: 왼쪽 메뉴로 옮김
        for name, body in (("guide", guide), ("usage-rules", rules)):
            self.assertTrue(toc_of(name), name)
            for label, anchor in toc_of(name):
                self.assertIn(f'id="{anchor}"', body, label)
        # 바깥 링크는 없다(「출처 및 자료 기준」 칸은 글 내용 점검 7번에서 지웠다)
        self.assertEqual(set(re.findall(r'href="https://([^/]+)/', guide)), set())
        self.assertLessEqual(set(re.findall(r'href="https://([^/]+)/', rules)), {"www.korea.kr", "www.rda.go.kr", "www.naas.go.kr"})
        # 소제목에 근거 조항이 들어 있다
        self.assertEqual(len(re.findall(r"<h2[^>]*>[^<]*\(제\d+조", guide)), 5)
        self.assertEqual(len(re.findall(r"<h3[^>]*>[^<]*\(제\d+조", rules)), 6)


class SearchTests(TestCase):
    """AI 챗봇 근거가 새 본문에서 찾는다(pages.json의 본문 글자는 build_pages.py가 다시 만든다)."""

    def titles(self, question):
        return [hit["title"] for hit in chat_search.search(question)]

    def test_chatbot_finds_the_right_page(self):
        for question, title, phrase in (
                ("기술지원 며칠", "이용 안내", "7일 이내"),
                ("전용시스템 대상", "이용 안내", "도농업기술원"),
                ("비밀번호 몇 자리", "이용 수칙", "3개 문자조합 10자리 이상"),
                ("만료 후 자료 삭제", "이용 수칙", "사용기간 만료 30일 경과 후"),
                ("성과 사사", "이용 수칙", "명시(사사)"),
                ("60일 미접속", "이용 수칙", "계정 이용이 제한"),
                ("계정 해지 사유", "이용 수칙", "여덟 가지 사유")):
            with self.subTest(question=question):
                hits = [hit for hit in chat_search.search(question) if hit["title"] == title]
                self.assertTrue(hits, self.titles(question))
                self.assertTrue(any(phrase in hit["text"] for hit in hits), [hit["text"][:60] for hit in hits])
        # 한쪽 주제를 물으면 그 페이지가 첫 근거다(다른 쪽은 서로 가리키는 링크 문장 정도만 뒤에 섞일 수 있다)
        self.assertEqual(self.titles("기술지원 며칠")[0], "이용 안내")
        self.assertEqual(self.titles("전용시스템 대상")[0], "이용 안내")
        self.assertEqual(self.titles("비밀번호 몇 자리")[0], "이용 수칙")
        self.assertEqual(self.titles("만료 후 자료 삭제")[0], "이용 수칙")

    def test_toc_is_not_a_chatbot_paragraph(self):
        """목차는 항목마다 한 줄이고 8자 미만이라 챗봇 문단이 되지 않는다(한 문단으로 이어 쓰면 온갖 질문에 근거로 잡힌다)."""
        for name in ("guide", "usage-rules"):
            for label, _ in toc_of(name):
                self.assertLess(len(label), chat_search.MIN_CHUNK, label)
