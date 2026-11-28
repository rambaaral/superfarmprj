"""챗봇 질문 한 건의 처리. 플러그인 hpc-knowledge-chat 1.1.1의 api.php(hkc_chat)를 순서 그대로 옮겼다.

순서: 5초 간격 → 사람별 하루 한도 확인 → 근거 찾기 → 근거 다시 확인 → (키 없음: 준비 중 안내) → 사이트 전체 하루 한도 예약
     → 사람별 횟수 +1 → 외부 AI 호출 → 사용량 기록 → 답 검사 → 출처 붙이기.
하루의 기준은 서울 날짜다(기능 목록 F14. PHP는 UTC 날짜였다).
"""
import hashlib
import json
import logging
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import DatabaseError, connection

from accounts import limits
from core import texts

from . import gemini, index, search
from .models import Usage

log = logging.getLogger(__name__)
SEOUL = ZoneInfo("Asia/Seoul")
GAP_SECONDS, DAY_SECONDS, SEOUL_OFFSET = 5, 86400, 9 * 3600
MEMBER_DAILY, VISITOR_DAILY = 30, 10
TOKEN_CAP = 2000000   # 하루 토큰 상한. 새 처리(P020)는 질문 한 건에 여러 번 부르므로 60만에서 올렸다(건수 상한은 그대로)
ANSWER_MAX = 1800
T_MODE, T_FALLBACK = "teb81d7d96ba4e901770e", "td7a4beba3d095a0b0680"
T_GAP, T_LIMIT = "t45c8b43d6c224200374f", "t98531ba14a9b15615f97"
T_NO_KEY, T_NO_KEY_MODE = "t2184be744021d9a0fcb2", "tbe24a976c63dcd1d6bbc"
T_NETWORK, T_CHANGED, T_AI_MODE = "t270eb6831c71418b0ac8", "t19cf36b4bf9a6f30ef7b", "t10530e6543b67442e14a"


def now():
    return time.time()


def seoul_day(moment=None):
    return datetime.fromtimestamp(now() if moment is None else moment, SEOUL).date()


def label(kind):
    """hpct_label(): 종류 이름을 화면 문구로(문구 키 = 't' + sha256(이름) 앞 20자)."""
    return texts.text("t" + hashlib.sha256(kind.encode()).hexdigest()[:20]) or kind   # 문구 자료에 없는 종류(사용 교육·이용자 포럼)는 이름 그대로


def links():
    """hkc_links()."""
    cfg = settings.HPC_CHAT
    return {"qna": "/qna/", "email": cfg["email"], "phone": re.sub(r"[^0-9+\- ]", "", cfg["phone"]), "temporary": bool(cfg["temporary"])}


def strip_all_tags(text):
    """wp_strip_all_tags(): <script>·<style>은 내용까지, 그 밖의 태그는 태그만 지우고 앞뒤 공백을 뗀다."""
    text = re.sub(r"<(script|style)[^>]*?>.*?</\1>", "", text, flags=re.I | re.S)
    return re.sub(r"<!--.*?-->|<[^>]*>", "", text, flags=re.S).strip(" \n\r\t\v\x00")


def clean_question(value):
    """sanitize_textarea_field(): 태그를 지우고, %xx 묶음을 지우고, 앞뒤 공백을 뗀다(줄바꿈은 둔다)."""
    if "<" in value:
        value = strip_all_tags(value)
    while True:
        cleaned = re.sub(r"%[a-fA-F0-9]{2}", "", value)
        if cleaned == value:
            break
        value = cleaned
    return value.strip(" \n\r\t\v\x00")


def daily_limit():
    return max(1, min(1000, int(settings.HPC_CHAT["daily_limit"])))


def reserve():
    """hkc_reserve(): 사이트 전체 하루 한도에서 한 건을 잡는다. 조건부 UPDATE 한 문장이라 동시에 와도 한도를 넘지 않는다."""
    day = seoul_day()
    table = connection.ops.quote_name(Usage._meta.db_table)
    with connection.cursor() as cursor:
        cursor.execute(f"INSERT IGNORE INTO {table} (day, calls, input_tokens, output_tokens, failures) VALUES (%s, 0, 0, 0, 0)", [day])
        cursor.execute(
            f"UPDATE {table} SET calls = calls + 1 WHERE day = %s AND calls < %s AND (input_tokens + output_tokens) < %s",
            [day, daily_limit(), TOKEN_CAP],
        )
        return (day if cursor.rowcount == 1 else None)


def record(day, data=None, failure=False):
    """hkc_record(): 토큰 수와 연결 실패 수만 적는다."""
    usage = (data or {}).get("usageMetadata") or {}

    def number(name):
        try:
            return max(0, int(usage.get(name) or 0))
        except (TypeError, ValueError):
            return 0

    table = connection.ops.quote_name(Usage._meta.db_table)
    with connection.cursor() as cursor:
        cursor.execute(
            f"UPDATE {table} SET input_tokens = input_tokens + %s, output_tokens = output_tokens + %s, failures = failures + %s WHERE day = %s",
            [number("promptTokenCount"), number("candidatesTokenCount") + number("thoughtsTokenCount"), 1 if failure else 0, day],
        )


def _response(answer, sources=(), mode=None):
    return {"answer": answer, "sources": [{"title": s["title"], "url": s["url"], "kind": label(s["kind"])} for s in sources],
            "links": links(), "mode": texts.text(T_MODE) if mode is None else mode}


def _fallback(key=T_FALLBACK):
    return _response(texts.text(key))


def _parse_answer(data, max_ids=5):
    """AI 응답에서 {answer, source_ids}를 꺼낸다. 틀이 다르면 None."""
    try:
        parts = data["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError, TypeError):
        parts = []
    text = ""
    for part in parts if isinstance(parts, list) else []:
        if isinstance(part, dict) and not part.get("thought") and isinstance(part.get("text"), str):
            text += part["text"]
    try:
        answer = json.loads(text)
    except ValueError:
        return None
    if not isinstance(answer, dict) or not isinstance(answer.get("answer"), str):
        return None
    ids = answer.get("source_ids")
    if not isinstance(ids, list) or not ids or len(ids) > max_ids:
        return None
    return answer


def ask(question, identity, is_member, user=None):
    """질문 한 건. question은 검사를 통과한 글자열, identity는 사람을 가르는 값(회원 번호 또는 IP).
    user는 요청한 사람(비로그인이면 None이거나 익명 사용자) — 새 처리(P020)가 이 사람의 등급으로 근거의 범위를 정한다."""
    question = clean_question(question)
    current = now()
    if not limits.hit("chat-gap", identity, 1, GAP_SECONDS, now=current):
        return _fallback(T_GAP)
    # 사람별 하루 한도(서울 날짜). 창을 9시간 당겨 서울 자정에 바뀌게 한다. AI 호출을 실제로 잡았을 때만 센다(아래).
    per = MEMBER_DAILY if is_member else VISITOR_DAILY
    if limits.count("chat-day", identity, DAY_SECONDS, now=current + SEOUL_OFFSET) >= per:
        return _fallback(T_LIMIT)
    if index.pipeline_on():
        # 새 처리(P020): 등급으로 거른 색인이 있을 때만. 색인이 비었거나 읽지 못하면 아래의 예전 길(공개 글만)로 답한다.
        from . import pipeline

        level = search.level(user)
        try:
            rows = index.for_level(level)
        except DatabaseError:
            log.exception("챗봇 색인을 읽지 못했다")
            rows = []
        if rows:
            return pipeline.run(question, identity, per, current, user, level, rows)
    hits = search.search(question)
    if not hits:
        return _fallback()
    if not all(search.still_allowed(h["key"], h["updated"]) for h in hits):
        return _fallback()
    key = settings.HPC_GEMINI_API_KEY
    if not key:
        return _response(texts.text(T_NO_KEY), hits, texts.text(T_NO_KEY_MODE))
    day = reserve()
    if day is None:
        return _fallback(T_LIMIT)
    limits.hit("chat-day", identity, per, DAY_SECONDS, now=current + SEOUL_OFFSET)
    status, data = gemini.generate(gemini.build_body(question, hits), key)
    if status != 200:
        record(day, None, failure=True)
        log.warning("챗봇 AI 연결 실패: %s", status)  # PHP의 옵션 hkc_last_error 자리(시각·상태만, 질문은 적지 않는다)
        return _fallback(T_NETWORK)
    data = data if isinstance(data, dict) else {}
    record(day, data)
    answer = _parse_answer(data)
    if answer is None:
        return _fallback()
    by_id = {h["id"]: h for h in hits}
    sources, seen = [], set()
    for number in answer["source_ids"]:
        if isinstance(number, bool) or not isinstance(number, int) or number not in by_id:
            return _fallback()
        hit = by_id[number]
        if not search.still_allowed(hit["key"], hit["updated"]):
            return _fallback(T_CHANGED)
        if hit["key"] in seen:
            continue
        seen.add(hit["key"])
        sources.append(hit)
    return _response(strip_all_tags(answer["answer"])[:ANSWER_MAX], sources, texts.text(T_AI_MODE))
