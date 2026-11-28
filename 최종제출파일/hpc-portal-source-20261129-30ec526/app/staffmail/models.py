"""담당자 메일함(결정 P022): 센터 문의 메일함(Spacemail)의 메일을 사이트 관리자가 관리 화면에서 읽고 답한다.

- 받기: 5분 예약 작업이 IMAP으로 새 메일만 가져와 여기에 둔다(sync.py). 메일 서버는 읽기만 한다 — 사이트에서 읽음·보관·휴지통으로
  표시해도 서버 메일함은 그대로다.
- 보내기: 새 메일·답장을 SMTP로 바로 보내고 그 기록을 같은 표에 둔다(send.py). 서버의 보낸편지함에는 넣지 않는다.
- 원본(.eml)과 HTML 본문은 저장하지 않는다. 글자로 바꾼 본문만 둔다(화면에도 글자로만 낸다).
- 첨부는 웹 공개 폴더 밖 비공개 폴더에 임의 이름으로 두고, 이 서버의 검사기(clamscan)를 통과한 것만 내려받을 수 있다.
- 받은 지(보낸 지) 1년이 지난 메일은 본문과 첨부를 지운다(purged). 머리글(누가·언제·제목)은 남는다.
"""
from django.conf import settings
from django.db import models


class MailSyncState(models.Model):
    """폴더 하나의 동기화 상태. 지금은 INBOX 하나다."""

    folder = models.CharField(max_length=60, primary_key=True)
    uidvalidity = models.BigIntegerField(default=0)
    last_uid = models.BigIntegerField(default=0)      # 여기까지 가져왔다
    last_ok = models.DateTimeField(null=True, blank=True)   # 마지막으로 끝까지 성공한 때(경고의 기준)
    last_try = models.DateTimeField(null=True, blank=True)
    error_code = models.CharField(max_length=40, blank=True, default="")   # 코드만(본문·계정은 적지 않는다)
    failures = models.PositiveIntegerField(default=0)   # 잇달아 실패한 횟수

    class Meta:
        verbose_name = "메일함 동기화 상태"
        verbose_name_plural = "메일함 동기화 상태"


class MailMessage(models.Model):
    IN, OUT = "in", "out"
    INBOX, ARCHIVE, TRASH = "inbox", "archive", "trash"
    SENDING, SENT, FAILED = "sending", "sent", "failed"

    direction = models.CharField(max_length=3, default=IN, db_index=True)
    # 받은 메일의 서버 번호. 보낸 메일은 비어 있다.
    uidvalidity = models.BigIntegerField(null=True, blank=True)
    uid = models.BigIntegerField(null=True, blank=True)
    message_id = models.CharField(max_length=255, blank=True, default="", db_index=True)
    in_reply_to = models.CharField(max_length=255, blank=True, default="")
    references = models.TextField(blank=True, default="")
    from_name = models.CharField(max_length=200, blank=True, default="")
    from_addr = models.CharField(max_length=254, blank=True, default="", db_index=True)
    to_text = models.TextField(blank=True, default="")
    cc_text = models.TextField(blank=True, default="")
    subject = models.CharField(max_length=500, blank=True, default="")
    date = models.DateTimeField(db_index=True)          # 받은 메일: 서버가 받은 때. 보낸 메일: 보내기를 누른 때
    body = models.TextField(blank=True, default="")     # 글자 본문(HTML 메일은 글자로 바꾼 것)
    size = models.PositiveIntegerField(default=0)
    note = models.CharField(max_length=40, blank=True, default="")   # too_large(본문 생략), parse_failed, html_only
    seen = models.BooleanField(default=False, db_index=True)
    box = models.CharField(max_length=10, default=INBOX, db_index=True)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="replies")
    # 보낸 메일
    state = models.CharField(max_length=10, blank=True, default="")   # sending → sent / failed
    error_code = models.CharField(max_length=40, blank=True, default="")
    token = models.CharField(max_length=64, null=True, blank=True, unique=True)   # 작성 화면마다 하나 — 두 번 눌러도 한 번만 보낸다
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    purged = models.BooleanField(default=False)   # 보관 기간이 지나 본문·첨부를 지웠다
    created = models.DateTimeField()
    # 휴지통(P027): 옮기기 전의 함(복원하면 그리로 돌아간다)과 옮긴 때. 보낸 메일은 평소 box가 inbox(쓰지 않는 값)이고 휴지통만 trash다.
    prev_box = models.CharField(max_length=10, blank=True, default="")
    trashed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "메일"
        verbose_name_plural = "메일"
        ordering = ["-date", "-pk"]
        constraints = [models.UniqueConstraint(fields=["uidvalidity", "uid"], name="staffmail_uid")]
        indexes = [models.Index(fields=["direction", "box", "-date"], name="staffmail_list")]

    def __str__(self):
        return f"메일 {self.pk}"


class MailDeleted(models.Model):
    """완전 삭제한 받은 메일의 흔적(P027). 서버가 번호를 새로 매겨(UIDVALIDITY) 최근 메일을 다시 훑을 때 지운 메일이 되살아나지 않게 한다.

    key: Message-ID(없으면 보낸 주소·제목·받은 때·크기)의 sha256. 내용·주소는 남기지 않는다. 90일 뒤 5분 작업이 지운다.
    """

    key = models.CharField(max_length=64, primary_key=True)
    deleted = models.DateTimeField(db_index=True)

    class Meta:
        verbose_name = "지운 메일 흔적"
        verbose_name_plural = "지운 메일 흔적"


class MailAttachment(models.Model):
    QUEUED, CLEAN, BLOCKED, ERROR, SKIPPED = "queued", "clean", "blocked", "error", "skipped"

    message = models.ForeignKey(MailMessage, on_delete=models.CASCADE, related_name="attachments")
    name = models.CharField(max_length=255)
    size = models.PositiveIntegerField(default=0)
    sha = models.CharField(max_length=64, blank=True, default="")
    stored = models.CharField(max_length=80, blank=True, default="")   # 비공개 폴더 안의 파일 이름. 저장하지 않았으면 비어 있다
    state = models.CharField(max_length=10, default=QUEUED, db_index=True)   # skipped: 저장하지 않음(result에 이유)
    result = models.CharField(max_length=40, blank=True, default="")
    checked = models.BigIntegerField(default=0)
    tries = models.PositiveSmallIntegerField(default=0)

    class Meta:
        verbose_name = "메일 첨부"
        verbose_name_plural = "메일 첨부"
        ordering = ["pk"]

    def __str__(self):
        return f"첨부 {self.pk}"
