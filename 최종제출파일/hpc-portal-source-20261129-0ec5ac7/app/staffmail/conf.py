"""담당자 메일함의 설정과 메일 서버 연결(결정 P022). **메일 서버로 나가는 연결은 이 파일의 두 함수에서만 연다.**

- 설정은 환경 변수로만 받는다(settings.HPC_MAILBOX). 계정(HPC_MAILBOX_USER)과 비밀번호가 둘 다 있어야 켜진다 —
  없으면 동기화도 발송도 하지 않는다(코드를 올리는 것만으로는 아무 일도 일어나지 않는다).
- 개발 모드(DEBUG)에서는 설정이 있어도 메일 서버에 연결하지 않는다: 받기는 꺼지고, 보내기는 Django의 메모리 메일함으로 간다.
- 비밀번호는 연결할 때 말고는 어디에도 넘기지 않는다(화면·기록·오류 문구에 싣지 않는다).
"""
import imaplib
import ssl

from django.conf import settings
from django.core.mail import get_connection

IMAP_TIMEOUT, SMTP_TIMEOUT = 30, 20


def cfg():
    return getattr(settings, "HPC_MAILBOX", {}) or {}


def configured():
    """메일함 계정이 들어 있는가(메일 화면을 열 수 있는가)."""
    c = cfg()
    return bool(c.get("user") and c.get("password") and c.get("host"))


def live():
    """실제 메일 서버에 연결해도 되는가: 설정이 있고 개발 모드가 아닐 때만."""
    return configured() and not settings.DEBUG


def address():
    c = cfg()
    return (c.get("address") or c.get("user") or "").strip().lower()


def display_name():
    return (cfg().get("name") or "").strip()


def open_imap():
    """IMAP 연결(로그인까지). live()가 아니면 부르지 않는다."""
    if not live():
        raise RuntimeError("mailbox is not live")
    c = cfg()
    connection = imaplib.IMAP4_SSL(c["host"], int(c.get("imap_port") or 993), ssl_context=ssl.create_default_context(), timeout=IMAP_TIMEOUT)
    connection.login(c["user"], c["password"])
    return connection


def smtp_connection():
    """보내는 연결. 개발 모드이거나 설정이 없으면 메모리 메일함(아무 데도 나가지 않는다)."""
    if not live():
        return get_connection("django.core.mail.backends.locmem.EmailBackend")
    c = cfg()
    port = int(c.get("smtp_port") or 587)
    return get_connection("django.core.mail.backends.smtp.EmailBackend", host=c["host"], port=port, username=c["user"], password=c["password"],
                          use_ssl=port == 465, use_tls=port != 465, timeout=SMTP_TIMEOUT)
