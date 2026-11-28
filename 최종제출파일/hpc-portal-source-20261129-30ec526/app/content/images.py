"""올린 그림 검사(M6). 그림 파일의 실제 형식(첫 바이트)으로 JPEG·PNG·GIF·WebP만 받는다. SVG는 받지 않는다.

Pillow를 쓰지 않는다(패키지를 늘리지 않으려고). 크기(가로·세로)는 파일 머리에서 직접 읽는다.
크기별 사본(300·768·1024·1536)은 만들지 않는다 — 관리 화면에서 올린 알림판 그림은 원본 하나만 낸다(docs/m6/기록.md).
"""
import struct

from django.core.exceptions import ValidationError

MAX_BYTES = 5 * 1024 * 1024
EXTENSIONS = {"jpeg": (".jpg", ".jpeg"), "png": (".png",), "gif": (".gif",), "webp": (".webp",)}
# 새로 쓴 문구(docs/m6/기록.md)
BAD_TYPE = "JPEG·PNG·GIF·WebP 그림 파일만 올릴 수 있습니다."
BAD_SIZE = "그림 파일은 5MB 이하만 올릴 수 있습니다."


def sniff(head):
    if head[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return ""


def size(data):
    """(가로, 세로). 읽지 못하면 (0, 0)."""
    kind = sniff(data[:16])
    try:
        if kind == "png":
            return tuple(struct.unpack(">II", data[16:24]))
        if kind == "gif":
            return tuple(struct.unpack("<HH", data[6:10]))
        if kind == "webp":
            chunk = data[12:16]
            if chunk == b"VP8X":
                return (int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1)
            if chunk == b"VP8 ":
                width, height = struct.unpack("<HH", data[26:30])
                return (width & 0x3FFF, height & 0x3FFF)
            if chunk == b"VP8L":
                bits = int.from_bytes(data[21:25], "little")
                return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
        if kind == "jpeg":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    height, width = struct.unpack(">HH", data[i + 5:i + 9])
                    return (width, height)
                if marker in (0xD8, 0x01, 0xFF) or 0xD0 <= marker <= 0xD7:
                    i += 2 if marker != 0xFF else 1
                    continue
                i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
    except (struct.error, IndexError):
        pass
    return (0, 0)


def validate_upload(upload):
    """관리 화면에서 올린 파일을 검사하고 (종류, 가로, 세로)를 돌려준다."""
    if upload.size > MAX_BYTES:
        raise ValidationError(BAD_SIZE)
    upload.seek(0)
    data = upload.read()
    upload.seek(0)
    kind = sniff(data[:16])
    name = (upload.name or "").lower()
    if not kind or not name.endswith(EXTENSIONS[kind]):
        raise ValidationError(BAD_TYPE)
    width, height = size(data)
    return kind, width, height
