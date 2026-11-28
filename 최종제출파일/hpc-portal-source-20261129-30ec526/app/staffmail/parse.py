"""받은 메일 한 통(RFC 822 바이트)을 저장할 모양으로 푼다(결정 P022). Django 모델에 기대지 않는 순수 함수다.

- 본문은 글자만 꺼낸다: text/plain이 있으면 그것, 없으면 text/html을 글자로 바꾼 것(html_text — 태그·스크립트·스타일을 지운다. 길이에 비례하는 시간).
  HTML 그대로는 어디에도 남기지 않는다.
- 머리글에서 온 글자는 제어 문자를 빼고 정해진 길이로 자른다(DB가 엄격 모드라 길면 저장이 실패한다).
- 모르는 글자 집합·깨진 인코딩은 바꿔 읽는다(실패하지 않는다). 그래도 풀 수 없으면 부른 쪽이 parse_failed로 적는다.
- 첨부: 이름과 내용 바이트를 그대로 돌려준다. 저장할지·검사할지는 부른 쪽(sync.py)이 정한다.
"""
import email
import email.policy
import re
from email.header import decode_header, make_header
from email.utils import getaddresses, parseaddr

import html as html_lib

BODY_MAX, HEADER_BYTES = 200000, 64 * 1024
HTML_MAX = 1024 * 1024   # 글자로 바꿀 HTML 길이 상한(글자 수). 그 뒤는 버린다 — 저장하는 본문은 어차피 BODY_MAX까지다
_TAG_NAME = re.compile(r"/?([A-Za-z][A-Za-z0-9]*)")
_BREAK_CLOSE = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6"}
_BLOCK_CLOSE = {"script": re.compile(r"</script>", re.I), "style": re.compile(r"</style>", re.I)}
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f" + chr(0xD800) + "-" + chr(0xDFFF) + "]")
_SPACE = re.compile(r"[ \t\r\n]+")
_ID = re.compile(r"<[^<>\s]{1,240}>")
# DMARC 집계 리포트(RFC 7489 7.2.1.1의 제목 모양): 「Report Domain: … Submitter: … Report-ID: …」(P027 자동 분류)
_REPORT_SUBJECT = re.compile(r"^\s*report\s+domain:\s*\S+.*\bsubmitter:\s*\S+.*\breport-id:", re.I)
_REPORT_FILE = re.compile(r"\.(xml|xml\.gz|gz|zip)$", re.I)
_TRIM = " \t\n\r" + chr(0) + chr(11)   # core.plaintext와 같은 글자


def html_text(source):
    """HTML 메일을 글자로 바꾼다. core.plaintext.plain과 같은 규칙(script·style은 내용까지, 주석·태그는 지우고, 문단 끝과 <br>은 줄바꿈)이지만
    정규식 대신 앞으로만 나아가며 읽는다 — 닫히지 않은 `<`·`<!--`·`<style>`이 수십만 번 든 메일도 길이에 비례하는 시간에 끝난다(P031 F1).
    닫는 표시를 한 번 못 찾으면 그 뒤에는 다시 찾지 않는다(뒤에도 없으므로). 메일은 누구나 보낼 수 있어 plain()을 그대로 쓰지 않는다."""
    s = (source or "")[:HTML_MAX]
    out, i, n = [], 0, len(s)
    comment_ends, block_ends = True, {"script": True, "style": True}
    while i < n:
        lt = s.find("<", i)
        if lt < 0:
            out.append(s[i:])
            break
        out.append(s[i:lt])
        if comment_ends and s.startswith("<!--", lt):
            end = s.find("-->", lt + 4)
            if end >= 0:
                i = end + 3
                continue
            comment_ends = False
        gt = s.find(">", lt + 1)
        if gt < 0:   # 뒤에 `>`가 더 없다: 남은 것은 태그가 아니라 글자다
            out.append(s[lt:])
            break
        found = _TAG_NAME.match(s, lt + 1, gt)
        tag = found.group(1).lower() if found else ""
        closing = bool(found) and s[lt + 1] == "/"
        if not closing and block_ends.get(tag):
            close = _BLOCK_CLOSE[tag].search(s, gt + 1)
            if close:
                i = close.end()
                continue
            block_ends[tag] = False
        if (closing and tag in _BREAK_CLOSE) or tag == "br":
            out.append("\n")
        i = gt + 1
    return html_lib.unescape("".join(out).strip(_TRIM)).strip(_TRIM)


def clean(value, limit):
    """한 줄 글자: 제어 문자 제거, 공백 한 칸으로, 길이 제한."""
    text = _CONTROL.sub("", value if isinstance(value, str) else "")
    return _SPACE.sub(" ", text).strip()[:limit]


def clean_text(value, limit=BODY_MAX):
    """여러 줄 글자: 줄바꿈은 두고 제어 문자만 뺀다."""
    text = _CONTROL.sub("", (value if isinstance(value, str) else "").replace("\r\n", "\n").replace("\r", "\n"))
    return text.strip()[:limit]


def header(message, name, limit):
    """머리글 한 줄을 풀어서(=?utf-8?…?=) 돌려준다. 깨져 있으면 있는 그대로의 글자."""
    raw = message.get(name)
    if raw is None:
        return ""
    try:
        return clean(str(make_header(decode_header(str(raw)))), limit)
    except (LookupError, ValueError, UnicodeError):
        return clean(str(raw), limit)


def addresses(message, name):
    """[(이름, 주소), …]. 주소 모양이 아닌 것은 버린다."""
    # 먼저 주소로 나누고, 그다음에 이름을 푼다(=?utf-8?…?=). 순서를 바꾸면 이름 속의 괄호·쉼표가 주소 문법으로 읽힌다
    # (「센터(안내)」의 괄호가 주석으로 빠지는 것을 2026-11-26 운영 발송 시험에서 봤다).
    raw = message.get_all(name) or []
    found = []
    for display, address in getaddresses([str(value) for value in raw]):
        address = clean(address, 254).lower()
        if "@" not in address or " " in address:
            continue
        try:
            display = str(make_header(decode_header(display)))
        except (LookupError, ValueError, UnicodeError):
            pass
        found.append((clean(display, 200), address))
    return found[:50]


def address_text(pairs):
    return ", ".join(f"{name} <{address}>" if name else address for name, address in pairs)


def message_ids(value, limit=20):
    return _ID.findall(value or "")[:limit]


def _decode(part):
    """본문 조각의 글자. 글자 집합이 틀렸거나 모르는 것이어도 읽는다."""
    payload = part.get_payload(decode=True)
    if payload is None:
        return ""
    charset = part.get_content_charset() or "utf-8"
    for name in (charset, "utf-8", "cp949"):
        try:
            return payload.decode(name)
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", "replace")


def _file_name(part, index):
    try:
        name = part.get_filename()
    except (LookupError, ValueError, UnicodeError):
        name = None
    if name:
        try:
            name = str(make_header(decode_header(name)))
        except (LookupError, ValueError, UnicodeError):
            pass
    name = clean(name or "", 255).replace("\\", "/").split("/")[-1].strip(". ")
    return name[:200] or f"attachment-{index}"


def parse(raw):
    """{"message_id", "in_reply_to", "references", "from_name", "from_addr", "to_text", "cc_text", "subject", "body", "note",
        "attachments": [{"name", "data"}], "report": DMARC 집계 리포트로 보이는가}"""
    message = email.message_from_bytes(raw, policy=email.policy.compat32)
    plain_parts, html_parts, files = [], [], []
    for index, part in enumerate(message.walk(), 1):
        if part.is_multipart():
            continue
        kind = (part.get_content_type() or "").lower()
        disposition = (part.get("Content-Disposition") or "").lower()
        has_name = False
        try:
            has_name = bool(part.get_filename())
        except (LookupError, ValueError, UnicodeError):
            has_name = True
        if "attachment" in disposition or has_name or not kind.startswith("text/"):
            data = part.get_payload(decode=True)
            if data:
                files.append({"name": _file_name(part, index), "data": data})
            continue
        if kind == "text/plain":
            plain_parts.append(_decode(part))
        elif kind == "text/html":
            html_parts.append(_decode(part))
    note = ""
    if any(text.strip() for text in plain_parts):
        body = "\n\n".join(text for text in plain_parts if text.strip())
    elif html_parts:
        body, note = html_text("\n".join(html_parts)), "html_only"
    else:
        body = ""
    sender = (addresses(message, "From") or [("", "")])[0]
    if not sender[1]:
        display, address = parseaddr(header(message, "From", 500))
        sender = (clean(display, 200), clean(address, 254).lower())
    subject = header(message, "Subject", 500)
    # 보수적으로: 제목 모양과 (리포트 첨부 또는 multipart/report)가 함께 있을 때만
    report = bool(_REPORT_SUBJECT.match(subject)) and (
        (message.get_content_type() or "").lower() == "multipart/report" or any(_REPORT_FILE.search(f["name"]) for f in files))
    ids = message_ids(header(message, "Message-ID", 400))
    replied = message_ids(header(message, "In-Reply-To", 400))
    return {
        "message_id": ids[0] if ids else "", "in_reply_to": replied[0] if replied else "",
        "references": " ".join(message_ids(header(message, "References", 8000))),
        "from_name": sender[0], "from_addr": sender[1], "to_text": address_text(addresses(message, "To"))[:4000],
        "cc_text": address_text(addresses(message, "Cc"))[:4000], "subject": subject,
        "body": clean_text(body), "note": note, "attachments": files, "report": report,
    }
