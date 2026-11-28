"""담당자 메일함의 보내기(결정 P022): 새 메일과 답장을 SMTP로 바로 보내고 그 기록을 DB에 남긴다.

- 글자 메일만 보낸다(HTML 없음). 보내는 사람은 메일함 주소 하나로 고정이다.
- 첨부(P027): 5개·파일당 10MB·합계 15MB까지, 정한 확장자만. 담당자 자신의 파일이라 검사기는 돌리지 않고(요청 안에서 오래 걸린다)
  종류·크기만 본다. 보낸 첨부는 비공개 폴더에 두고(다시 보내기·내려받기용) 받은 첨부와 같이 1년 뒤·완전 삭제 때 지운다.
- 서명(P027): 관리 화면에서 정한 글을 작성 화면 본문에 미리 넣어 준다(보낼 때 다시 덧붙이지 않는다).
- **보낸 메일은 되돌릴 수 없다.** 그래서:
  - 작성 화면마다 한 번만 쓰는 값(token)을 싣는다. 같은 값으로 다시 오면(두 번 누름·새로고침) 다시 보내지 않고 처음 기록을 돌려준다.
  - 보내기 전에 「보내는 중」으로 먼저 적는다. 보내다 프로세스가 죽으면 그 기록은 「보내는 중」에 멈춘다 — 나갔는지 알 수 없으므로
    스스로 다시 보내지 않는다(화면에 「확인 필요」로 보인다). 다시 보내기는 「실패」로 끝난 것만 된다.
- 답장은 원본의 Message-ID를 In-Reply-To와 References에 잇고 제목에 「Re: 」를 한 번만 붙인다.
- 실패하면 코드만 남긴다. smtplib의 오류 글자에는 받는 사람 주소·서버 응답이 들어 있어 기록·화면에 싣지 않는다.
- 담당자 한 사람이 한 시간에 보낼 수 있는 수에 상한이 있다.
- 서버의 보낸편지함에는 넣지 않는다(사이트의 「보낸 메일」에만 남는다).
"""
import logging
import mimetypes
import os
import secrets
import smtplib

from django.core.mail import EmailMessage
from django.core.mail.message import BadHeaderError
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts import limits
from applications import sanitize

from . import conf, parse, sync
from .models import MailAttachment, MailMessage

log = logging.getLogger(__name__)
SUBJECT_MAX, BODY_MAX, TO_MAX = 200, 20000, 10
HOUR_MAX = 30
STATE_LABELS = {MailMessage.SENDING: "보내는 중(확인 필요)", MailMessage.SENT: "보냄", MailMessage.FAILED: "실패"}
ERROR_LABELS = {"auth": "메일 서버 로그인 실패", "recipients": "받는 사람 주소를 메일 서버가 거절함", "connect": "메일 서버 연결 실패",
                "smtp": "메일 서버 오류", "header": "머리글에 쓸 수 없는 글자", "file": "보관한 첨부 파일을 찾지 못함",
                "store": "첨부 파일을 저장하지 못함"}
# 「실패」지만 다시 보내기를 하지 않는 경우: 첨부를 저장하지 못한 메일(다시 보내면 첨부 없이 나간다)
NO_RETRY = {"store": "첨부 파일을 저장하지 못해 이 메일은 다시 보낼 수 없습니다. 새 메일로 첨부를 다시 붙여 보내 주세요."}
PURGED_REFUSED = "보관 기간이 지나 본문과 첨부를 지운 메일은 다시 보낼 수 없습니다."
QUOTE_MAX = 4000
FILE_COUNT, FILE_MAX, FILES_TOTAL = 5, 10 * 1024 * 1024, 15 * 1024 * 1024
FILE_EXT = sorted(sync.ALLOWED_EXT - {"zip"})
SIGNATURE_KEY, SIGNATURE_MAX = "staffmail_signature", 1000


class Refused(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status


def new_token():
    return secrets.token_hex(24)


def from_header():
    name, address = conf.display_name(), conf.address()
    return f"{name} <{address}>" if name else address


def _addresses(text, label, required):
    """쉼표·세미콜론·줄바꿈으로 나눈 주소들. 모양이 틀리면 거절한다."""
    raw = [part.strip() for part in (text or "").replace(";", ",").replace("\n", ",").split(",")]
    found = []
    for part in (p for p in raw if p):
        if "<" in part and part.endswith(">"):
            part = part[part.rfind("<") + 1:-1].strip()
        if len(part) > 254 or not sanitize.is_email(part) or any(ch in part for ch in "\r\n"):
            raise Refused(f"{label} 주소를 확인해 주세요: 주소 모양이 아닙니다.")
        if part.lower() not in found:
            found.append(part.lower())
    if required and not found:
        raise Refused(f"{label}을 입력해 주세요.")
    return found


def _clean(values):
    to = _addresses(values.get("to"), "받는 사람", True)
    cc = _addresses(values.get("cc"), "참조", False)
    if len(to) + len(cc) > TO_MAX:
        raise Refused(f"받는 사람과 참조는 합쳐 {TO_MAX}명까지입니다.")
    subject_raw = values.get("subject") or ""
    if "\n" in subject_raw.strip() or "\r" in subject_raw.strip():
        raise Refused("제목에는 줄바꿈을 쓸 수 없습니다.")
    subject = parse.clean(subject_raw, 1000)
    body = parse.clean_text(values.get("body") or "", BODY_MAX + 1)
    if subject == "":
        raise Refused("제목을 입력해 주세요.")
    if body == "":
        raise Refused("내용을 입력해 주세요.")
    if len(subject) > SUBJECT_MAX or len(body) > BODY_MAX:
        raise Refused(f"제목은 {SUBJECT_MAX}자, 내용은 {BODY_MAX:,}자까지 쓸 수 있습니다.")
    token = values.get("token") or ""
    if not (len(token) == 48 and all(ch in "0123456789abcdef" for ch in token)):
        raise Refused("작성 화면을 다시 열어 주세요.")
    return to, cc, subject, body, token


def signature():
    """관리 화면에서 정한 서명(없으면 빈 글자)."""
    from applications import config

    row = config._row(SIGNATURE_KEY) or {}
    return parse.clean_text(row.get("text") or "", SIGNATURE_MAX)


def save_signature(text, user):
    from applications import config

    text = parse.clean_text(text or "", SIGNATURE_MAX + 1)
    if len(text) > SIGNATURE_MAX:
        raise Refused(f"서명은 {SIGNATURE_MAX}자까지 쓸 수 있습니다.")
    config._store(SIGNATURE_KEY, {"text": text} if text else None, user, {"chars": len(text)})
    return text


def compose_defaults():
    """새 메일 화면의 처음 값: 본문 아래에 서명."""
    sig = signature()
    return {"to": "", "cc": "", "subject": "", "body": f"\n\n{sig}" if sig else ""}


def reply_defaults(parent):
    """답장 화면의 처음 값: 받는 사람 = 보낸 사람, 제목에 Re:, 본문 아래에 서명과 원문 인용."""
    subject = parent.subject or ""
    if not subject.lower().startswith("re:"):
        subject = "Re: " + subject
    quoted = "\n".join("> " + line for line in (parent.body or "")[:QUOTE_MAX].split("\n"))
    when = timezone.localtime(parent.date).strftime("%Y-%m-%d %H:%M")
    who = parent.from_name or parent.from_addr
    sig = signature()
    head = f"\n\n{sig}" if sig else ""
    return {"to": parent.from_addr, "cc": "", "subject": subject[:SUBJECT_MAX], "body": f"{head}\n\n{when}, {who} 님이 쓴 글:\n{quoted}"}


def _file_name(name):
    name = parse.clean(name or "", 255).replace("\\", "/").split("/")[-1].strip(". ")
    return name[:200]


def check_files(files):
    """올린 첨부를 검사한다: [(이름, 바이트)]. 틀리면 Refused."""
    files = [f for f in (files or []) if f is not None and getattr(f, "name", "")]
    if len(files) > FILE_COUNT:
        raise Refused(f"첨부는 {FILE_COUNT}개까지입니다.")
    out, total = [], 0
    for upload in files:
        name = _file_name(upload.name)
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if not name or ext not in FILE_EXT:
            raise Refused(f"첨부할 수 없는 파일 종류입니다: {name or '이름 없음'} (가능: {', '.join(FILE_EXT)})")
        if upload.size > FILE_MAX:
            raise Refused(f"첨부 파일은 하나에 {FILE_MAX // (1024 * 1024)}MB까지입니다: {name}")
        total += upload.size
        if total > FILES_TOTAL:
            raise Refused(f"첨부 파일은 합쳐 {FILES_TOTAL // (1024 * 1024)}MB까지입니다.")
        data = upload.read()
        if len(data) != upload.size or not data:
            raise Refused(f"첨부 파일을 읽지 못했습니다: {name}")
        out.append((name, data))
    return out


def _message_id():
    domain = conf.address().rsplit("@", 1)[-1] or "localhost"
    return f"<{secrets.token_hex(16)}@{domain}>"


def _deliver(mail):
    """그 기록을 SMTP로 보낸다. 끝난 상태(SENT/FAILED)와 오류 코드를 적는다."""
    headers = {"Message-ID": mail.message_id}
    if mail.in_reply_to:
        headers["In-Reply-To"] = mail.in_reply_to
        headers["References"] = mail.references or mail.in_reply_to
    to = [a.strip() for a in mail.to_text.split(",") if a.strip()]
    cc = [a.strip() for a in mail.cc_text.split(",") if a.strip()]
    code = ""
    try:
        message = EmailMessage(subject=mail.subject, body=mail.body, from_email=from_header(), to=to, cc=cc, headers=headers,
                               connection=conf.smtp_connection())
        for row in mail.attachments.all():
            path = sync.file_path(row)
            if not path or not os.path.isfile(path):
                raise FileNotFoundError("attachment")
            with open(path, "rb") as handle:
                message.attach(row.name, handle.read(), mimetypes.guess_type(row.name)[0] or "application/octet-stream")
        sent = message.send(fail_silently=False)
        if not sent:
            code = "smtp"
    except smtplib.SMTPAuthenticationError:
        code = "auth"
    except smtplib.SMTPRecipientsRefused:
        code = "recipients"
    except BadHeaderError:
        code = "header"
    except smtplib.SMTPException:
        code = "smtp"
    except FileNotFoundError:
        code = "file"
    except OSError:
        code = "connect"
    state = MailMessage.FAILED if code else MailMessage.SENT
    MailMessage.objects.filter(pk=mail.pk).update(state=state, error_code=code)
    if code:
        log.warning("담당자 메일 발송 실패: %s", code)   # 코드만 적는다(주소·본문·서버 응답은 적지 않는다)
    mail.state, mail.error_code = state, code
    return mail


def send(user, values, parent=None, files=None):
    """새 메일(또는 parent에 대한 답장)을 보낸다. 돌려주는 값: 그 기록(MailMessage). 입력이 틀리면 Refused."""
    if not conf.configured():
        raise Refused("메일함 설정이 없어 메일을 보낼 수 없습니다.")
    to, cc, subject, body, token = _clean(values)
    existing = MailMessage.objects.filter(token=token).first()
    if existing is not None:
        return existing   # 같은 작성 화면에서 다시 온 요청: 다시 보내지 않는다(첨부도 다시 받지 않는다)
    attached = check_files(files)
    if not limits.hit("staffmail-send", user.pk, HOUR_MAX, 3600):
        raise Refused(f"한 시간에 보낼 수 있는 메일 수({HOUR_MAX}통)를 넘었습니다. 잠시 뒤 다시 시도해 주세요.", 429)
    now = timezone.now()
    in_reply_to = parent.message_id if parent is not None else ""
    references = " ".join(x for x in ((parent.references if parent is not None else ""), in_reply_to) if x)[:4000]
    try:
        with transaction.atomic():
            mail = MailMessage.objects.create(
                direction=MailMessage.OUT, message_id=_message_id(), in_reply_to=in_reply_to, references=references,
                from_name=conf.display_name()[:200], from_addr=conf.address()[:254], to_text=", ".join(to), cc_text=", ".join(cc), subject=subject,
                date=now, body=body, size=len(body.encode("utf-8")), seen=True, parent=parent, state=MailMessage.SENDING, token=token,
                sender=user, created=now)
    except IntegrityError:
        return MailMessage.objects.get(token=token)   # 동시에 두 번 온 요청
    written = []
    try:
        for name, data in attached:
            stored, digest = sync._store_file(data)
            written.append(stored)
            MailAttachment.objects.create(message=mail, name=name, size=len(data), sha=digest, stored=stored, state=MailAttachment.CLEAN,
                                          result="outgoing")
    except OSError:
        # 첨부를 비공개 폴더에 쓰지 못했다(디스크·권한): 보내지 않고 「실패」로 남긴다. 이미 쓴 파일과 그 행은 치운다.
        # 다시 보내면 첨부 없이 나가므로 이 메일은 다시 보내기를 막는다(can_retry, NO_RETRY).
        MailAttachment.objects.filter(message=mail).delete()
        for stored in written:
            sync._remove(os.path.join(sync.uploads.private_dir(sync.STORE), stored))
        MailMessage.objects.filter(pk=mail.pk).update(state=MailMessage.FAILED, error_code="store")
        log.warning("담당자 메일 발송 실패: %s", "store")   # 코드만 적는다
        mail.state, mail.error_code = MailMessage.FAILED, "store"
        return mail
    if attached:
        MailMessage.objects.filter(pk=mail.pk).update(size=mail.size + sum(len(d) for _n, d in attached))
    return _deliver(mail)


def can_retry(mail):
    """다시 보내기를 낼 수 있는 보낸 메일: 「실패」이고, 1년 정리로 본문·첨부가 지워지지 않았고, 첨부 저장 실패가 아닌 것."""
    return (mail.direction == MailMessage.OUT and mail.state == MailMessage.FAILED and not mail.purged
            and mail.error_code not in NO_RETRY)


def retry(user, mail):
    """「실패」로 끝난 보낸 메일을 다시 보낸다. 「보내는 중」에 멈춘 것은 나갔는지 알 수 없어 다시 보내지 않는다."""
    if not conf.configured():
        raise Refused("메일함 설정이 없어 메일을 보낼 수 없습니다.")
    if mail.direction != MailMessage.OUT or mail.state != MailMessage.FAILED:
        raise Refused("실패한 메일만 다시 보낼 수 있습니다. 「보내는 중」에 멈춘 메일은 받는 사람에게 갔는지 먼저 확인해 주세요.")
    if mail.purged:
        raise Refused(PURGED_REFUSED)   # 본문이 비어 있다 — 빈 메일이 나가지 않게
    if mail.error_code in NO_RETRY:
        raise Refused(NO_RETRY[mail.error_code])
    if not limits.hit("staffmail-send", user.pk, HOUR_MAX, 3600):
        raise Refused(f"한 시간에 보낼 수 있는 메일 수({HOUR_MAX}통)를 넘었습니다.", 429)
    # 실패 → 보내는 중: 조건부로 한 번만 바꾼다(두 사람이 동시에 눌러도 한 번만 나간다)
    if MailMessage.objects.filter(pk=mail.pk, state=MailMessage.FAILED, purged=False).exclude(error_code__in=list(NO_RETRY)).update(
            state=MailMessage.SENDING, error_code="", date=timezone.now()) != 1:
        raise Refused("이미 다시 보내는 중입니다.")
    mail.refresh_from_db()
    return _deliver(mail)
