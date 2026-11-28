"""챗봇의 하이브리드 검색(결정 P020): 낱말 검색(BM25)과 뜻 검색(임베딩 코사인)을 따로 매기고 순위를 합친다(RRF).

여기 함수들은 **이미 등급으로 거른 조각 목록**(index.for_level)만 받는다 — 이 파일 안에서는 등급을 다시 넓히지 않는다.
외부 요청은 하지 않는다(질문 임베딩은 부르는 쪽이 받아서 넘긴다). 순수 Python으로 계산한다: 조각이 수백~수천 개인 규모를 생각한 것이다.
"""
import math
from collections import Counter

from . import search

K1, B, RRF_K = 1.5, 0.75, 60
POOL, TOP = 40, 18   # 두 검색에서 각각 보는 순위 수, 합친 뒤 넘기는 후보 수


def tokens(text):
    """낱말 목록. search.terms()와 같은 규칙(소문자, 조사·어미 떼기, 흔한 말 버림)에 더해, 세 글자 이상 낱말은 두 글자씩 쪼갠 것도 넣는다
    — 한국어는 띄어쓰기와 조사가 제각각이라 낱말 그대로만 맞추면 놓친다(「작업제출」「대기열에서」)."""
    found = []
    for word in search._WORD.findall(text.lower()):
        base = search._SUFFIX.sub("", word, count=1)
        if len(base) < 2 or base in search._STOP:
            continue
        found.append(base)
        if not base.isascii():   # 두 글자 낱말도 넣는다(「작업」이 「작업제출」의 조각과 맞게)
            found.extend("#" + base[i:i + 2] for i in range(len(base) - 1))
    return found


def _bag(row):
    """조각의 낱말 수(조각 dict에 한 번 계산해 둔다)."""
    bag = row.get("bag")
    if bag is None:
        bag = row["bag"] = Counter(tokens(row["content"]))
        row["length"] = sum(bag.values()) or 1
    return bag


def query_tokens(question, extra_terms=()):
    """질문의 낱말 + 질의 확장이 준 낱말. 순서를 지키고 겹치는 것은 한 번만."""
    seen, result = set(), []
    # search.terms(): 예전 검색의 낱말 뽑기(비슷한 말 보태기 포함 — 「업로드」를 물으면 「첨부」도 찾는다)
    for token in search.terms(question) + tokens(question + " " + " ".join(extra_terms)):
        if token not in seen:
            seen.add(token)
            result.append(token)
    return result


def bm25(query, rows):
    """[(조각, 점수), …] 점수 높은 순. 맞는 낱말이 없는 조각은 빠진다."""
    if not query or not rows:
        return []
    bags = [_bag(row) for row in rows]
    total = len(rows)
    average = sum(row["length"] for row in rows) / total
    frequency = {token: sum(1 for bag in bags if token in bag) for token in query}
    scored = []
    for row, bag in zip(rows, bags):
        score = 0.0
        for token in query:
            count = bag.get(token, 0)
            if not count:
                continue
            idf = math.log(1 + (total - frequency[token] + 0.5) / (frequency[token] + 0.5))
            weight = 0.5 if token.startswith("#") else 1.0   # 쪼갠 조각은 온전한 낱말의 절반만
            score += weight * idf * count * (K1 + 1) / (count + K1 * (1 - B + B * row["length"] / average))
        if score > 0:
            scored.append((row, score))
    scored.sort(key=lambda item: -item[1])
    return scored


def unit(values):
    norm = math.sqrt(sum(v * v for v in values))
    return [v / norm for v in values] if norm else None


def cosine(vector, rows):
    """[(조각, 유사도), …] 높은 순. vector는 길이 1인 질문 임베딩. 임베딩이 없는 조각과 차원이 다른 조각은 빠진다."""
    if not vector:
        return []
    size, scored = len(vector), []
    for row in rows:
        other = row.get("vector")
        if other is None or len(other) != size:
            continue
        scored.append((row, sum(a * b for a, b in zip(vector, other))))
    scored.sort(key=lambda item: -item[1])
    return scored


def hybrid(query, vector, rows, top=TOP):
    """두 순위를 RRF로 합친 후보. [조각, …](조각 dict 그대로)."""
    points = {}
    order = {}
    for ranking in (bm25(query, rows)[:POOL], cosine(vector, rows)[:POOL]):
        for rank, (row, _score) in enumerate(ranking):
            points[row["id"]] = points.get(row["id"], 0.0) + 1.0 / (RRF_K + rank + 1)
            order.setdefault(row["id"], row)
    ranked = sorted(order.values(), key=lambda row: -points[row["id"]])
    return ranked[:top]
