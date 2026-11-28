"""app/locale/ko/LC_MESSAGES/django.po → django.mo (msgfmt가 없는 환경용. 한 줄짜리 msgid/msgstr만 다룬다).

    python tools/compile_mo.py
"""
import ast
import pathlib
import struct

HERE = pathlib.Path(__file__).resolve().parent.parent / "app" / "locale" / "ko" / "LC_MESSAGES"


def entries(text):
    out, key = {}, None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("msgid "):
            key = ast.literal_eval(line[6:])
        elif line.startswith("msgstr ") and key is not None:
            out[key] = ast.literal_eval(line[7:])
            key = None
        elif line.startswith('"') and key is None and out:      # 머리말(msgid "")의 이어지는 줄
            last = next(reversed(out))
            out[last] += ast.literal_eval(line)
    return out


def build(pairs):
    keys = sorted(pairs)
    ids = [k.encode() for k in keys]
    strs = [pairs[k].encode() for k in keys]
    n = len(keys)
    table = 28 + n * 16
    offsets, blob = [], b""
    for chunk in ids + strs:
        offsets.append((len(chunk), table + len(blob)))
        blob += chunk + b"\0"
    head = struct.pack("<Iiiiiii", 0x950412DE, 0, n, 28, 28 + n * 8, 0, 0)
    return head + b"".join(struct.pack("<ii", *o) for o in offsets) + blob


if __name__ == "__main__":
    pairs = entries((HERE / "django.po").read_text(encoding="utf-8"))
    (HERE / "django.mo").write_bytes(build(pairs))
    print(len(pairs) - 1, "messages")
