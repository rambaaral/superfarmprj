"""챗봇 질문 한 건의 새 처리(결정 P020). service.ask()가 간격·사람별 한도를 본 뒤, 새 처리가 켜져 있고 색인이 있을 때 여기로 넘긴다.

순서: (키 없음: 낱말 검색으로 찾은 출처만 안내) → 사이트 전체 하루 한도 예약 → 사람별 횟수 +1
     → ① 질의 확장(경량 모델) → ② 질문 임베딩 → ③ 등급으로 거른 조각에서 낱말 검색 + 뜻 검색 → 순위 합치기(후보 18개)
     → ④ 리랭킹(경량 모델, 3~6개) → 근거 다시 확인(그 사이 숨겨지거나 바뀐 글은 뺀다) → ⑤ 답변(메인 모델) → 답 검사 → 출처 붙이기.

등급: rows는 **묻는 사람의 등급 이하인 조각만** 담은 목록이다(index.for_level). 이 파일의 어느 단계도 그 밖의 조각을 읽지 않는다.
       외부 AI로 나가는 글자는 질문과, 이 목록에서 고른 조각뿐이다.
물러서기: ①이 실패하면 질문의 낱말만으로, ②가 실패하면 낱말 검색만으로, ④가 실패하면 ③의 위에서 5개로 이어 간다.
          ⑤가 실패하면 예전과 같은 연결 실패 안내를 낸다.
시간: 한 건이 BUDGET초를 넘지 않게 단계마다 남은 시간을 보고 제한 시간을 준다. 답변에 쓸 시간을 남기지 못하면 앞 단계를 건너뛴다.
사용량: 모든 단계의 토큰을 그날 행에 더한다. 「시도」는 질문 한 건에 1이다.
"""
import json
import logging
import time

from django.conf import settings

from accounts import limits
from core import texts

from . import gemini, index, retrieve, search, service

log = logging.getLogger(__name__)
BUDGET = 35.0
T_REWRITE, T_EMBED, T_RERANK, T_ANSWER = 5.0, 4.0, 8.0, 15.0
ANSWER_RESERVE, MIN_STEP = 12.0, 2.0   # 답변 몫으로 남겨 두는 시간, 그보다 짧게 남으면 단계를 건너뛴다
PASSAGES_MAX, PASSAGES_FALLBACK, PASSAGE_CHARS, CONTEXT_CHARS = 6, 5, 900, 4200
REWRITE_TERMS, TERM_CHARS = 6, 40
MEMBER_HINT = "사용 교육 등 회원 전용 자료는 로그인(이메일 확인) 후 이용할 수 있습니다."
FORUM_NOTE = "※ 이용자 포럼에 올라온 회원 경험을 바탕으로 한 답변이며, 센터의 공식 정책이 아닙니다."


def fallback(level, key=service.T_FALLBACK):
    """근거를 찾지 못했을 때의 안내. 회원 전용 자료를 볼 수 없는 사람에게는 고정 문장 하나를 덧붙인다
    (질문이 무엇이든 같은 문장이다 — 질문에 따라 달라지면 회원 전용 글의 존재가 샌다)."""
    response = service._fallback(key)
    if level < search.LEVEL_MEMBER and key == service.T_FALLBACK:
        response["answer"] = (response["answer"] + " " + MEMBER_HINT).strip()
    return response


def _json_reply(data):
    """AI 응답의 글자를 JSON으로. 틀이 다르면 None."""
    try:
        parts = data["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, TypeError):
        return None
    text = "".join(part["text"] for part in parts if isinstance(part, dict) and not part.get("thought") and isinstance(part.get("text"), str))
    try:
        reply = json.loads(text)
    except ValueError:
        return None
    return reply if isinstance(reply, dict) else None


def _rewrite_terms(reply):
    """질의 확장 응답에서 (뜻, 낱말들). 낱말은 글자열만, 짧은 것만, 몇 개까지만 받는다."""
    if not reply:
        return "", []
    intent = reply.get("intent") if isinstance(reply.get("intent"), str) else ""
    terms = [t.strip()[:TERM_CHARS] for t in reply.get("terms") or [] if isinstance(t, str) and t.strip()] if isinstance(reply.get("terms"), list) else []
    return intent[:200], terms[:REWRITE_TERMS]


def _allowed(rows, user):
    """근거로 쓰기 직전의 확인: 원본이 아직 그 사람에게 열려 있고 색인 뒤에 바뀌지 않은 조각만. 글마다 한 번만 묻는다."""
    verdict, kept = {}, []
    for row in rows:
        mark = (row["key"], row["updated"])
        if mark not in verdict:
            verdict[mark] = search.still_allowed(row["key"], row["updated"], user=user)
        if verdict[mark]:
            kept.append(row)
    return kept


def _passages(rows):
    """AI에 보내는 문단. 번호·제목·종류·글자만(주소·글 번호는 보내지 않는다). 전체 글자 수가 넘치면 뒤에서 자른다."""
    kept, used = [], 0
    for row in rows:
        text = row["content"][:PASSAGE_CHARS]
        if kept and used + len(text) > CONTEXT_CHARS:
            break
        kept.append(row)
        used += len(text)
    return kept, [{"id": n, "title": row["title"][:80], "kind": row["kind"], "text": row["content"][:PASSAGE_CHARS]} for n, row in enumerate(kept, 1)]


def _sources(rows):
    seen, result = set(), []
    for row in rows:
        if row["key"] in seen:
            continue
        seen.add(row["key"])
        result.append({"title": row["title"], "url": row["url"], "kind": row["kind"]})
    return result


def run(question, identity, per, current, user, level, rows):
    """rows: 그 사람의 등급으로 거른 조각 목록(비어 있지 않다)."""
    cfg = settings.HPC_CHAT
    key = settings.HPC_GEMINI_API_KEY
    if not key:   # 키가 없으면 외부로 아무것도 보내지 않고, 낱말 검색으로 찾은 출처만 알려 준다
        found = _allowed(retrieve.hybrid(retrieve.query_tokens(question), None, rows, top=PASSAGES_FALLBACK), user)
        if not found:
            return fallback(level)
        return service._response(texts.text(service.T_NO_KEY), _sources(found), texts.text(service.T_NO_KEY_MODE))
    day = service.reserve()
    if day is None:
        return fallback(level, service.T_LIMIT)
    limits.hit("chat-day", identity, per, service.DAY_SECONDS, now=current + service.SEOUL_OFFSET)
    started = time.monotonic()

    def left():
        return BUDGET - (time.monotonic() - started)

    def spare(step):
        """앞 단계에 줄 수 있는 시간(답변 몫을 남기고). 모자라면 0."""
        room = min(step, left() - ANSWER_RESERVE)
        return room if room >= MIN_STEP else 0

    def note(step, status):
        service.record(day, None, failure=True)
        log.warning("챗봇 %s 실패: %s", step, status)   # 단계와 상태만 적는다(질문은 적지 않는다)

    # ① 질의 확장
    intent, extra = "", []
    room = spare(T_REWRITE)
    if room:
        status, data = gemini.call(gemini.rewrite_body(question), key, cfg.get("fast_model", cfg["model"]), room)
        if status == 200:
            service.record(day, data)
            intent, extra = _rewrite_terms(_json_reply(data))
        else:
            note("질의 확장", status)
    # ② 질문 임베딩
    vector = None
    room = spare(T_EMBED)
    if room and any(row.get("vector") is not None for row in rows):
        status, vectors = gemini.embed([question], key, index.embed_model(), gemini.TASK_QUERY, room)
        if status == 200:
            vector = retrieve.unit(vectors[0])
        else:
            note("질문 임베딩", status)
    # ③ 하이브리드 검색(등급으로 거른 조각만)
    candidates = retrieve.hybrid(retrieve.query_tokens(question, extra), vector, rows)
    # 색인은 몇 분 늦을 수 있다. 후보를 외부 AI에 보내기 전에 원본을 다시 확인해, 그 사이 숨겨지거나 바뀐 글·닫힌 글을 뺀다
    candidates = _allowed(candidates, user)
    if not candidates:
        return fallback(level)
    # ④ 리랭킹
    chosen = None
    room = spare(T_RERANK)
    if room:
        pool = candidates
        numbered = [{"id": n, "title": row["title"][:80], "kind": row["kind"], "text": row["content"][:PASSAGE_CHARS]} for n, row in enumerate(pool, 1)]
        status, data = gemini.call(gemini.rerank_body(question, intent, numbered), key, cfg.get("fast_model", cfg["model"]), room)
        if status == 200:
            service.record(day, data)
            reply = _json_reply(data)
            ids = reply.get("ids") if reply else None
            if isinstance(ids, list) and all(isinstance(n, int) and not isinstance(n, bool) for n in ids):
                picked, seen = [], set()
                for number in ids:
                    if 1 <= number <= len(pool) and number not in seen:
                        seen.add(number)
                        picked.append(pool[number - 1])
                if not ids:
                    return fallback(level)   # 답이 되는 문단이 없다고 했다
                chosen = picked[:PASSAGES_MAX] or None
        else:
            note("리랭킹", status)
    if chosen is None:
        chosen = candidates[:PASSAGES_FALLBACK]
    # 근거 다시 확인: 그 사이 숨겨지거나 바뀐 글, 그 사람에게 닫힌 글은 뺀다. 남은 것이 없으면 답하지 않는다
    chosen = _allowed(chosen, user)
    if not chosen:
        return fallback(level)
    # ⑤ 답변
    chosen, numbered = _passages(chosen)
    room = min(T_ANSWER, left())
    if room < MIN_STEP:
        note("답변", "시간 부족")
        return service._fallback(service.T_NETWORK)
    status, data = gemini.call(gemini.answer_body(question, numbered), key, cfg.get("answer_model", cfg["model"]), room)
    if status != 200:
        note("답변", status)
        return service._fallback(service.T_NETWORK)
    data = data if isinstance(data, dict) else {}
    service.record(day, data)
    answer = service._parse_answer(data, max_ids=PASSAGES_MAX)
    if answer is None:
        return fallback(level)
    used = []
    for number in answer["source_ids"]:
        if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= len(chosen):
            return fallback(level)
        used.append(chosen[number - 1])
    if len(_allowed(used, user)) != len(used):
        return service._fallback(service.T_CHANGED)
    sources = _sources(used)
    text = service.strip_all_tags(answer["answer"])[:service.ANSWER_MAX]
    if sources and all(source["kind"] == search.KIND_FORUM for source in sources) and "공식 정책이 아" not in text:
        text = (text + "\n\n" + FORUM_NOTE).strip()
    return service._response(text, sources, texts.text(service.T_AI_MODE))
