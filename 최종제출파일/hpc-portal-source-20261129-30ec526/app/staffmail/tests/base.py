"""담당자 메일함 시험의 기반. 실제 메일 서버에는 절대 연결하지 않는다.

- 가짜 IMAP(FakeImap)이 메일함 노릇을 한다. 받은 명령을 모두 적어 둔다 — 서버를 바꾸는 명령(STORE·EXPUNGE·COPY·APPEND)이 없었는지 본다.
- 보내는 연결은 Django의 메모리 메일함으로 바꾼다. imaplib·smtplib이 실제로 연결하려 하면 시험이 실패한다.
- 비공개 폴더는 시험마다 임시 폴더다. 자료는 모두 가상 자료(example.org)다.
"""
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from unittest import mock

from django.core.mail import get_connection
from django.test import TestCase, override_settings

from applications.tests.base import member, role_member
from staffmail import sync

MAILBOX = {"host": "mail.example.org", "imap_port": 993, "smtp_port": 587, "user": "center@example.org", "password": "not-a-real-password-zz",
           "address": "center@example.org", "name": "가상 센터"}
PASSWORD_MARK = "not-a-real-password-zz"
NOW = datetime(2026, 11, 26, 3, 0, tzinfo=timezone.utc)


def make(subject="가상 제목", body="가상 본문입니다.", sender="홍길동 <hong@example.org>", to="center@example.org", message_id=None, html=None,
         attachments=(), headers=None):
    """가상 메일 한 통의 바이트."""
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = sender, to, subject
    message["Message-ID"] = message_id or f"<{abs(hash((subject, body, sender))) % 10 ** 12}@example.org>"
    for name, value in (headers or {}).items():
        message[name] = value
    if body is not None:
        message.set_content(body)
    if html is not None:
        if body is None:
            message.set_content(html, subtype="html")
        else:
            message.add_alternative(html, subtype="html")
    for name, data in attachments:
        message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    return message.as_bytes()


class FakeImap:
    """메일함 하나. messages: {uid: (바이트, 받은 때)}"""

    def __init__(self, messages=None, uidvalidity=777):
        self.messages, self.uidvalidity = dict(messages or {}), uidvalidity
        self.commands, self.readonly, self.logged_out = [], None, False
        self.fail_fetch = set()

    def add(self, uid, raw, received=None):
        self.messages[uid] = (raw, received or NOW - timedelta(hours=1))

    def select(self, folder, readonly=False):
        self.commands.append(("SELECT", folder, readonly))
        self.readonly = readonly
        return "OK", [str(len(self.messages)).encode()]

    def response(self, name):
        # 실제 imaplib과 같은 모양: (물어본 이름, [값]). 값이 없으면 [None]
        return name, [str(self.uidvalidity).encode() if self.uidvalidity else None]

    def uid(self, command, *args):
        self.commands.append((command, *args))
        if command == "SEARCH":
            criteria = args[1]
            if criteria.startswith("UID "):
                start = int(criteria[4:].split(":")[0])
                found = [u for u in self.messages if u >= start] or ([max(self.messages)] if self.messages else [])
            else:
                day = datetime.strptime(criteria.split(" ", 1)[1], "%d-%b-%Y").replace(tzinfo=timezone.utc)
                found = [u for u, (_raw, received) in self.messages.items() if received >= day]
            return "OK", [" ".join(str(u) for u in sorted(found)).encode()]
        if command == "FETCH":
            uid, what = int(args[0]), args[1]
            if uid in self.fail_fetch:
                return "NO", [b"fetch failed"]
            raw, received = self.messages[uid]
            stamp = received.astimezone(timezone.utc).strftime('%d-%b-%Y %H:%M:%S +0000')
            if "RFC822.SIZE" in what:
                return "OK", [f'{uid} (UID {uid} RFC822.SIZE {len(raw)} INTERNALDATE "{stamp}")'.encode()]
            if "HEADER" in what:
                head = raw.split(b"\n\n", 1)[0] + b"\n\n"
                return "OK", [(f"{uid} (UID {uid} BODY[HEADER] {{{len(head)}}}".encode(), head), b")"]
            return "OK", [(f"{uid} (UID {uid} BODY[] {{{len(raw)}}}".encode(), raw), b")"]
        raise AssertionError(f"시험에 없는 IMAP 명령: {command}")

    def logout(self):
        self.logged_out = True
        return "BYE", [b""]


@override_settings(HPC_MAILBOX=MAILBOX, DEBUG=False)
class MailCase(TestCase):
    def setUp(self):
        super().setUp()
        self.private = tempfile.mkdtemp(prefix="hpc-test-mail-")
        self.enterContext(self.settings(HPC_PRIVATE_DIR=self.private))
        self.addCleanup(shutil.rmtree, self.private, True)
        self.imap = FakeImap()
        self.scan_result = {"state": "clean", "result": "scan_passed"}
        self.scanned = []
        for target, replacement in (
            ("staffmail.conf.open_imap", lambda: self.imap),
            ("staffmail.conf.smtp_connection", lambda: get_connection("django.core.mail.backends.locmem.EmailBackend")),
            ("imaplib.IMAP4_SSL", self._no_network),   # imaplib.IMAP4는 바꾸지 않는다(그 안의 오류 종류를 코드가 쓴다)
            ("smtplib.SMTP", self._no_network), ("smtplib.SMTP_SSL", self._no_network),
            ("applications.scanner.scanner", lambda: "/fake/clamscan"),
            ("applications.scanner.scan_args", lambda binary, path, database=None: [binary, path]),
            ("applications.scanner.run_scan", self._scan),
        ):
            patcher = mock.patch(target, side_effect=replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.admin = role_member("mail-admin@example.org", "사이트 관리자")
        self.reviewer = role_member("mail-reviewer@example.org", "심사 담당")
        self.editor = role_member("mail-editor@example.org", "내용 담당")
        self.plain = member("mail-member@example.org", name="가상 회원")

    def _no_network(self, *args, **kwargs):
        raise AssertionError("시험 중에 메일 서버로 연결하려 했다")

    def _scan(self, args, seconds=45):
        self.scanned.append(args[-1])
        return dict(self.scan_result)

    def sync(self):
        return sync.run(now=NOW)
