"""챗봇의 근거 찾기. 플러그인 hpc-knowledge-chat 1.1.1의 search.php를 옮겼다.

근거가 되는 글(documents) — 공개 근거(등급 0). 누가 묻든(담당자여도) 같은 목록이고, 예전 길(한 번 부르기)은 이것만 쓴다:
  - 공개 FAQ(「공식 FAQ」), 공개 공지(「공지」), 공개 일정(「행사」), 안내 페이지 본문(「사이트 안내」)
    → 글 번호 오름차순으로 종류를 섞어 세운다(PHP get_posts의 orderby ID ASC). 같은 번호면 FAQ → 공지 → 행사 → 페이지.
  - 답변이 달린 공개 Q&A(「공개 Q&A」, 결정 Q7): 질문 본문은 쓰지 않고 **답변만** 근거로 쓴다. 번호 내림차순으로 그 뒤에.
넣지 않는 것: 초안, 「챗봇 검색에서 제외」 표시 글, 회원 전용 페이지(사용 교육과 그 하위, 사용 모의), 이용신청·신청현황·
  마이페이지·Q&A·포럼·AI 챗봇·FAQ 목록 페이지, 본문이 빈 글, 비밀 질문·숨긴 글·지운 글·답변 없는 Q&A.
새 처리(P020)는 묻는 사람의 등급에 따라 여기에 더한다: 등급 1 = 회원 전용 페이지(member_documents), 등급 2 = 이용자 포럼의 보이는 글·댓글
  (forum_documents). 등급은 level(), 근거를 쓰기 직전의 확인은 still_allowed(…, user=…)가 한다.
"""
import hashlib
import re

from content.models import PUBLISH, Event, Faq, Notice
from core import pages
from core.plaintext import plain
from qna import access as qna_access

KIND_FAQ, KIND_NOTICE, KIND_EVENT, KIND_PAGE, KIND_QNA = "공식 FAQ", "공지", "행사", "사이트 안내", "공개 Q&A"
# 결정 P020: 묻는 사람의 등급에 따라 근거를 넓힌다. 위의 다섯 종류(등급 0)는 누가 묻든 그대로다.
KIND_EDU, KIND_FORUM = "사용 교육", "이용자 포럼"
LEVEL_PUBLIC, LEVEL_MEMBER, LEVEL_FORUM = 0, 1, 2
FORUM_POSTS, FORUM_COMMENT_CHARS = 500, 6000   # 근거로 쓰는 포럼 글 수(최근 것부터)와 글 하나에 붙이는 댓글 글자 수
# hkc_post_allowed가 주소 이름으로 빼는 페이지(usage-training과 그 하위는 pages.restricted로 뺀다).
# faq: FAQ 목록 페이지는 화면 안내 글자뿐이라 뺀다(최종 점검 B4, 2026-11-27). FAQ 글 하나하나는 위의 「공식 FAQ」로 따로 들어간다.
EXCLUDED_PAGES = {"application", "application-status", "my-page", "qna", "forum", "ai-chatbot", "sample-page",
                  "application-simulation", "usage-simulation", "faq"}
SYNONYMS = [("첨부", ["업로드", "올리기"]), ("수정", ["변경", "고치"]), ("신청", ["접수", "지원"]), ("계정", ["가입", "로그인"]),
            ("오류", ["안 돼", "안돼", "실패"])]
_SUFFIX = re.compile(r"(?:인가요|하나요|할까요|해주세요|알려주세요|있나요|되나요|으로|에서|까지|부터|처럼|은|는|이|가|을|를|의|에|도)$")
_STOP = {"어떤", "무엇", "무슨", "어떻게", "주세요", "알려", "내용", "궁금", "관련", "싶어", "대해", "대한", "있", "하", "수"}
_WORD = re.compile(r"[^\W_]+")  # PHP의 [\p{L}\p{N}]+ 에 해당
_PHP_TRIM = " \n\r\t\v\x00"
MAX_TERMS, CHUNK, MIN_CHUNK, PER_DOC, MAX_CHARS, MAX_HITS = 12, 500, 8, 2, 2200, 5


def terms(question):
    """hkc_terms(): 소문자, 비슷한 말 보태기, 조사·어미 떼기, 2자 미만·흔한 말 버림, 최대 12개."""
    q = question.lower()
    for term, variants in SYNONYMS:
        for variant in variants:
            if variant in q:
                q += " " + term
    result = []
    for word in _WORD.findall(q):
        word = _SUFFIX.sub("", word, count=1)
        if len(word) < 2 or word in _STOP or word in result:
            continue
        result.append(word)
    return result[:MAX_TERMS]


def _stamp(*parts):
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()


def _faq_doc(faq):
    return {"key": f"faq:{faq.pk}", "title": faq.title, "text": plain(faq.body), "url": f"/faq/#faq-{faq.pk}",
            "kind": KIND_FAQ, "updated": faq.updated.isoformat()}


def _notice_doc(notice):
    return {"key": f"notice:{notice.pk}", "title": notice.title, "text": plain(notice.body), "url": notice.url,
            "kind": KIND_NOTICE, "updated": notice.updated.isoformat()}


def _event_doc(event):
    if event.end < event.start:  # 달력에 나오지 않는 일정은 주소를 만들 수 없다
        return None
    return {"key": f"event:{event.pk}", "title": event.title, "text": plain(event.body), "url": f"/?center_event={event.pk}",
            "kind": KIND_EVENT, "updated": event.updated.isoformat()}


def page_allowed(page):
    """hkc_post_allowed()의 페이지 갈래. 회원 전용 페이지(사용 교육·사용 모의)는 보는 사람과 관계없이 뺀다."""
    return pages.enabled(page) and not pages.restricted(page) and page["name"] not in EXCLUDED_PAGES


def _page_doc(page):
    if not page_allowed(page):
        return None
    return {"key": f"page:{page['id']}", "title": page["title"], "text": page.get("text", ""), "url": page["url"],
            "kind": KIND_PAGE, "updated": "file"}


def _qna_doc(question):
    """hkc_kboard_document(): 공개·숨기지 않은 글이고 답변이 있을 때만. 본문 대신 답변만."""
    if question is None or question.secret or question.status != "" or question.answer.strip(_PHP_TRIM) == "":
        return None
    body = plain(question.answer.strip(_PHP_TRIM))
    return {"key": f"qna:{question.pk}", "title": question.title, "text": body, "url": question.url, "kind": KIND_QNA,
            "updated": _stamp(question.title, body, question.created.isoformat())}


def documents():
    """hkc_documents()."""
    rows = []
    for faq in Faq.objects.filter(status=PUBLISH):
        rows.append((faq.pk, 0, _faq_doc(faq)))
    for notice in Notice.objects.filter(status=PUBLISH, chatbot_exclude=False):
        rows.append((notice.pk, 1, _notice_doc(notice)))
    for event in Event.objects.filter(status=PUBLISH, chatbot_exclude=False):
        rows.append((event.pk, 2, _event_doc(event)))
    for page in pages.all_pages():
        rows.append((page["id"], 3, _page_doc(page)))
    rows.sort(key=lambda row: row[:2])
    docs = [doc for _, _, doc in rows if doc and doc["url"] and doc["text"] != ""]
    # 비로그인 방문자에게 보이는 글(공개·숨기지 않음)만. 묻는 사람이 글쓴이나 담당자여도 넓히지 않는다.
    for question in qna_access.visible(None).exclude(answer="").order_by("-pk"):
        doc = _qna_doc(question)
        if doc:
            docs.append(doc)
    return docs


def level(user):
    """묻는 사람의 등급(결정 P020). 요청마다 서버가 다시 정한다.
    2: 이용자 포럼을 쓸 수 있는 사람(선정 회원·역할 있는 담당자 — forum.access.standing과 같은 판정, 포럼이 꺼져 있으면 해당 없음)
    1: 이메일 확인 회원(사용 교육·사용 모의를 보는 사람, pages.can_view_restricted)
    0: 그 밖(비로그인, 이메일 미확인, 닫힌 계정)."""
    from forum import access as forum_access

    if user is None or not getattr(user, "is_authenticated", False):
        return LEVEL_PUBLIC
    if forum_access.standing(user) == forum_access.OK:
        return LEVEL_FORUM
    return LEVEL_MEMBER if pages.can_view_restricted(user) else LEVEL_PUBLIC


def member_page_allowed(page):
    """등급 1의 근거: 회원 전용 페이지(사용 교육 홈·1~4장, 사용 모의 안내)."""
    return pages.enabled(page) and pages.restricted(page)


def _member_page_doc(page):
    if not member_page_allowed(page):
        return None
    return {"key": f"page:{page['id']}", "title": page["title"], "text": page.get("text", ""), "url": page["url"], "kind": KIND_EDU,
            "updated": "file"}


def member_documents():
    docs = [_member_page_doc(page) for page in pages.all_pages()]
    return [doc for doc in docs if doc and doc["url"] and doc["text"] != ""]


def _forum_doc(post):
    """보이는 글과 보이는 댓글만. 글쓴이 이름은 넣지 않는다(외부 AI로 나가는 글자다)."""
    from forum.models import VISIBLE, ForumComment

    if post is None or post.status != VISIBLE:
        return None
    comments = list(ForumComment.objects.filter(post=post, status=VISIBLE).order_by("pk").values_list("pk", "body", "updated"))
    lines, used = [post.body], 0
    for _pk, body, _updated in comments:
        if used + len(body) > FORUM_COMMENT_CHARS:
            break
        lines.append("댓글: " + body)
        used += len(body)
    return {"key": f"forum:{post.pk}", "title": post.title, "text": "\n".join(lines), "url": post.url, "kind": KIND_FORUM,
            "updated": _stamp(post.title, post.body, post.updated.isoformat(), *[f"{pk}:{updated.isoformat()}" for pk, _b, updated in comments])}


def forum_documents():
    from forum import access as forum_access
    from forum.models import VISIBLE, ForumPost

    if not forum_access.enabled():
        return []
    docs = [_forum_doc(post) for post in ForumPost.objects.filter(status=VISIBLE).order_by("-pk")[:FORUM_POSTS]]
    return [doc for doc in docs if doc and doc["text"] != ""]


def still_allowed(key, updated=None, *, user=None):
    """hkc_still_allowed(): 그 글이 아직 근거로 쓸 수 있고(공개·제외 아님) 고쳐지지 않았는가.
    user를 주면 그 사람의 등급으로 본다(결정 P020): 회원 전용 페이지는 등급 1부터, 포럼 글은 등급 2만. user가 없으면 공개 글만 통과한다."""
    kind, _, raw = key.partition(":")
    if not raw.isdigit():
        return False
    number, doc = int(raw), None
    if kind == "forum":
        from forum.models import ForumPost

        if level(user) < LEVEL_FORUM:
            return False
        doc = _forum_doc(ForumPost.objects.filter(pk=number).first())
        return bool(doc) and (updated is None or doc["updated"] == updated)
    if kind == "page":
        page = pages.by_id(number)
        if page and pages.restricted(page):
            doc = _member_page_doc(page) if level(user) >= LEVEL_MEMBER else None
            return bool(doc) and (updated is None or doc["updated"] == updated)
    if kind == "faq":
        row = Faq.objects.filter(pk=number, status=PUBLISH).first()
        doc = _faq_doc(row) if row else None
    elif kind == "notice":
        row = Notice.objects.filter(pk=number, status=PUBLISH, chatbot_exclude=False).first()
        doc = _notice_doc(row) if row else None
    elif kind == "event":
        row = Event.objects.filter(pk=number, status=PUBLISH, chatbot_exclude=False).first()
        doc = _event_doc(row) if row else None
    elif kind == "page":
        page = pages.by_id(number)
        doc = _page_doc(page) if page else None
    elif kind == "qna":
        doc = _qna_doc(qna_access.visible(None).filter(pk=number).first())
    return bool(doc) and (updated is None or doc["updated"] == updated)


def select(question, docs):
    """hkc_search()의 점수·선택 부분. docs는 documents()와 같은 모양의 목록."""
    words = terms(question)
    if not words:
        return []
    hits = []
    for doc in docs:
        chunks = []
        for paragraph in re.split(r"\n+", doc["text"]):
            if paragraph == "":
                continue
            chunks.extend(paragraph[i:i + CHUNK] for i in range(0, len(paragraph), CHUNK))
        title = doc["title"].lower()
        for n, text in enumerate(chunks):
            if len(text.strip(_PHP_TRIM)) < MIN_CHUNK:
                continue
            score = matched = 0
            lowered = text.lower()
            for term in words:
                in_title, in_text = term in title, term in lowered
                if in_title or in_text:
                    matched += 1
                    score += (4 if in_title else 0) + (2 if in_text else 0)
            if not matched or score < 2:
                continue
            if len(words) >= 3 and matched < 2:  # 여러 주제를 묻는 질문은 낱말 하나만 맞아서는 모자라다
                continue
            if doc["kind"] == KIND_FAQ:
                score += 2
            hits.append({**doc, "text": text.strip(_PHP_TRIM), "score": score, "chunk": n})
    hits.sort(key=lambda hit: -hit["score"])  # 안정 정렬(PHP 8의 usort와 같다): 동점은 문서 순서
    selected, counts, chars = [], {}, 0
    for hit in hits:
        if counts.get(hit["key"], 0) >= PER_DOC:
            continue
        if chars + len(hit["text"]) > MAX_CHARS:
            continue
        hit["id"] = len(selected) + 1
        selected.append(hit)
        chars += len(hit["text"])
        counts[hit["key"]] = counts.get(hit["key"], 0) + 1
        if len(selected) >= MAX_HITS:
            break
    return selected


def search(question):
    return select(question, documents())
