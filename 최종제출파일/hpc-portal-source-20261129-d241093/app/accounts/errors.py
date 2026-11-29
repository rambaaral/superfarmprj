from core import texts


class Refused(Exception):
    """규칙에 걸려 거절된 요청. 화면에 그대로 보여 줄 문구를 담는다."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status


def refuse(key, fallback="", status=400):
    """화면 문구 키로 거절한다. 키가 없으면 fallback을 쓴다(새로 만든 문구)."""
    return Refused(texts.text(key) or fallback, status)
