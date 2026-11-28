"""챗봇 색인용 문단 나누기(결정 P020). Django에 기대지 않는 순수 함수다.

예전 방식(500자마다 자르기) 대신 본문 HTML의 소제목(h2·h3·h4)과 문단 경계로 나눈다.
- 한 조각은 TARGET자 안팎(문단이 MAX자를 넘으면 문장 끝에서 자른다).
- 같은 소제목 안에서 이어지는 조각은 앞 조각의 마지막 문장(OVERLAP자까지)을 앞에 한 번 겹친다 — 조각 경계에서 문맥이 끊기지 않게.
- 조각마다 맨 앞에 「[문서 종류 > 문서 제목 > 소제목]」 한 줄을 붙인다(조각만 봐도 어디 글인지 알 수 있게).
"""
import re

from core.plaintext import plain

TARGET, MAX, OVERLAP, MIN = 450, 700, 120, 20
_HEADING = re.compile(r"<h([2-4])\b[^>]*>(.*?)</h\1\s*>", re.I | re.S)
_SENTENCE_END = re.compile(r"(?<=[.!?。])\s+|(?<=다\.)\s*|\n+")
_SPACE = re.compile(r"[ \t ]+")


def _clean(text):
    return _SPACE.sub(" ", text).strip()


def sections(html):
    """[(소제목 경로, [문단, …]), …]. 소제목이 없는 앞부분은 경로가 빈 글자열이다."""
    found, position, path = [], 0, {}

    def heading_text():
        return " > ".join(path[level] for level in sorted(path))

    def push(fragment, heading):
        paragraphs = [_clean(line) for line in plain(fragment).split("\n")]
        paragraphs = [line for line in paragraphs if line]
        if paragraphs:
            found.append((heading, paragraphs))

    for match in _HEADING.finditer(html or ""):
        push(html[position:match.start()], heading_text())
        level, title = int(match.group(1)), _clean(plain(match.group(2)))
        for deeper in [key for key in path if key >= level]:
            del path[deeper]
        if title:
            path[level] = title[:80]
        position = match.end()
    push((html or "")[position:], heading_text())
    return found


def _split_long(paragraph):
    """MAX자를 넘는 문단을 문장 끝에서 자른다. 문장 하나가 MAX자를 넘으면 글자 수로 자른다."""
    if len(paragraph) <= MAX:
        return [paragraph]
    pieces, current = [], ""
    for sentence in (part for part in _SENTENCE_END.split(paragraph) if part and part.strip()):
        sentence = sentence.strip()
        while len(sentence) > MAX:
            if current:
                pieces.append(current)
                current = ""
            pieces.append(sentence[:MAX])
            sentence = sentence[MAX:]
        if current and len(current) + 1 + len(sentence) > TARGET:
            pieces.append(current)
            current = sentence
        else:
            current = (current + " " + sentence).strip()
    if current:
        pieces.append(current)
    return pieces


def _tail(text):
    """겹쳐 넣을 마지막 문장(OVERLAP자까지). 너무 길면 겹치지 않는다."""
    parts = [part.strip() for part in _SENTENCE_END.split(text) if part and part.strip()]
    last = parts[-1] if parts else ""
    return last if MIN <= len(last) <= OVERLAP and last != text else ""


def _pack(paragraphs):
    """문단들을 TARGET자 안팎의 조각으로 묶는다."""
    pieces = [piece for paragraph in paragraphs for piece in _split_long(paragraph)]
    chunks, current = [], ""
    for piece in pieces:
        if current and len(current) + 1 + len(piece) > TARGET:
            chunks.append(current)
            current = piece
        else:
            current = (current + "\n" + piece).strip()
    if current:
        if chunks and len(current) < MIN:   # 끝에 남은 자투리는 앞 조각에 붙인다
            chunks[-1] += "\n" + current
        else:
            chunks.append(current)
    return chunks


def header(kind, title, heading=""):
    return "[" + " > ".join(part for part in (kind, title[:80], heading) if part) + "]"


def chunks(kind, title, html):
    """[{"heading", "text", "content"}, …]. text는 본문 글자, content는 머리 한 줄을 붙인 것(색인·AI에 쓰는 글자)."""
    result = []
    for heading, paragraphs in sections(html):
        previous = ""
        for body in _pack(paragraphs):
            lead = _tail(previous)
            text = (lead + "\n" + body) if lead and not body.startswith(lead) else body
            result.append({"heading": heading, "text": text, "content": header(kind, title, heading) + "\n" + text})
            previous = body
    return result
