"""화면 문구. 원본은 data/texts.json(운영 옵션 hpct_texts 사본: 키 → {section, text}).

PHP의 hpct_text()와 같이 없는 키는 빈 글자다. 앞뒤 공백도 문구의 일부라 다듬지 않는다.

data/texts_override.json: 운영 사본(texts.json)은 고치지 않고, 새 사이트에서 바꾼 문구만 여기에 같은 모양으로 둔다.
같은 키가 있으면 이 값을 먼저 쓴다. 덮어쓴 키는 docs/m2/기록.md에 적는다.
"""
import json
from functools import lru_cache
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"


@lru_cache(maxsize=None)
def _texts():
    return json.loads((DATA_DIR / "texts.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def _js_keys():
    return tuple(json.loads((DATA_DIR / "js_keys.json").read_text(encoding="utf-8")))


@lru_cache(maxsize=None)
def _override():
    path = DATA_DIR / "texts_override.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


@lru_cache(maxsize=None)
def _merged():
    return {**_texts(), **_override()}


def text(key):
    item = _merged().get(key)
    return str(item["text"]) if item else ""


def js_copy():
    """브라우저 스크립트에 넘기는 묶음(window.hpctCopy). 운영 옵션 hpct_js_keys의 키와 순서."""
    texts = _merged()
    return {key: str(texts[key]["text"]) for key in _js_keys() if key in texts}


def js_json(value):
    """<script> 안에 넣어도 되는 JSON(PHP의 JSON_HEX_TAG|AMP|APOS|QUOT에 해당)."""
    out = json.dumps(value, ensure_ascii=True, separators=(",", ":"))
    return out.replace("<", "\\u003C").replace(">", "\\u003E").replace("&", "\\u0026").replace("'", "\\u0027")
