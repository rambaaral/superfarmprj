"""워드프레스 입력 다듬기 함수를 옮긴 것(sanitize_text_field, sanitize_textarea_field, is_email, sanitize_file_name).

저장되는 글자가 지금 사이트와 같아야 문서·중복 판정·글자 수 검사가 같아진다. 차이는 docs/m3/기록.md 4절.
"""
import re

PHP_TRIM = " \t\n\r\0\x0b"
_LESS_THAN = re.compile(r"<[^>]*?((?=<)|>|$)", re.S)
_SCRIPT_STYLE = re.compile(r"<(script|style)[^>]*?>.*?</\1>", re.S | re.I)
_TAG = re.compile(r"<(?!\s)[^>]*>", re.S)  # PHP strip_tags: 「<」 바로 뒤가 공백이면 태그가 아니다
_PERCENT = re.compile(r"%[a-fA-F0-9]{2}")


def trim(value):
    return value.strip(PHP_TRIM)


def scalar(value):
    """hpc_input(): 글자 한 개(배열이 아닌 값)만 받고 앞뒤 공백을 뗀다."""
    return trim(value) if isinstance(value, str) else ""


def _esc_html(value):
    value = re.sub(r"&(?!(?:[a-zA-Z][a-zA-Z0-9]*|#[0-9]+|#[xX][0-9a-fA-F]+);)", "&amp;", value)
    return value.replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").replace("'", "&#039;")


def _text_fields(value, keep_newlines):
    value = value.encode("utf-8", "ignore").decode("utf-8", "ignore") if isinstance(value, str) else ""
    value = value.replace("\0", "")
    if "<" in value:
        # 닫히지 않은 「<」는 글자로 바꾸고, 태그는 뗀다(wp_pre_kses_less_than + wp_strip_all_tags).
        value = _LESS_THAN.sub(lambda m: m.group(0) if ">" in m.group(0) else _esc_html(m.group(0)), value)
        value = trim(_TAG.sub("", _SCRIPT_STYLE.sub("", value)))
        value = value.replace("<\n", "&lt;\n")
    if not keep_newlines:
        value = re.sub(r"[\r\n\t ]+", " ", value)
    value = trim(value)
    found = False
    while True:
        match = _PERCENT.search(value)
        if not match:
            break
        value = value.replace(match.group(0), "")
        found = True
    if found:
        value = trim(re.sub(r" +", " ", value))
    return value


def text_field(value):
    return _text_fields(value, False)


def textarea_field(value):
    return _text_fields(value, True)


_LOCAL = re.compile(r"\A[a-zA-Z0-9!#$%&'*+/=?^_`{|}~.\-]+\Z")
_SUB = re.compile(r"\A[a-zA-Z0-9-]+\Z")


def is_email(value):
    if len(value.encode("utf-8")) < 6 or "@" not in value[1:]:
        return False
    local, domain = value.split("@", 1)
    if not _LOCAL.match(local) or re.search(r"\.{2,}", domain) or domain.strip(PHP_TRIM + ".") != domain:
        return False
    subs = domain.split(".")
    if len(subs) < 2:
        return False
    return all(sub.strip(PHP_TRIM + "-") == sub and _SUB.match(sub) for sub in subs)


def file_name(name):
    """sanitize_file_name()의 줄인 판: 경로·특수문자·제어문자를 빼고 공백은 「-」로. 화면에 보이는 원래 파일 이름에만 쓴다."""
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name)
    name = re.sub(r"[?\[\]/\\=<>:;,'\"&$#*()|~`!{}%+’«»”“]", "", name)
    name = re.sub(r"(%20|\+|\s)+", "-", name)
    name = re.sub(r"-+", "-", name).strip(".-_")
    return name[:200] or "file"


def absint(value):
    match = re.match(r"\s*-?(\d+)", value if isinstance(value, str) else str(value or ""))
    return int(match.group(1)) if match else 0


def is_digits(value):
    """ctype_digit()"""
    return bool(value) and value.isascii() and value.isdigit()
