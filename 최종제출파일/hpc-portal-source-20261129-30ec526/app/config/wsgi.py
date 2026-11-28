import os
from urllib.parse import unquote_to_bytes

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")


def decoded_path(app):
    """운영 호스팅(LiteSpeed의 Python 앱)은 PATH_INFO를 %xx를 풀지 않은 채 넘긴다(2026-11-25 운영에서 확인:
    한글 주소 `/이용-안내/`와 한글 이름의 미디어 파일이 모두 404). WSGI 규약대로 풀어서 넘긴다.
    이미 풀어서 주는 서버(gunicorn 등)에서는 아무것도 바꾸지 않는다 — 원래 요청 주소(REQUEST_URI)와 글자까지 같을 때만 푼다.
    """
    def wrapped(environ, start_response):
        path = environ.get("PATH_INFO") or ""
        if "%" in path:
            raw = (environ.get("REQUEST_URI") or "").split("?", 1)[0]
            if raw and raw.endswith(path):
                environ["PATH_INFO"] = unquote_to_bytes(path).decode("iso-8859-1")
        return app(environ, start_response)
    return wrapped


application = decoded_path(get_wsgi_application())
