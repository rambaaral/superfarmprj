"""담당자 메일함의 정리 동작(결정 P027): 휴지통·복원·완전 삭제·지운 메일 흔적, 목록 거름과 이전·다음 메일.

- 메일 서버(Spacemail)는 지금처럼 읽기만 한다. 여기서 바꾸고 지우는 것은 사이트 DB와 비공개 폴더의 첨부 파일뿐이다.
- 완전 삭제는 휴지통에 있는 메일만 한다. 「보내는 중」에 멈춘 보낸 메일은 나갔는지 알 수 없어 지우지 않는다.
- 받은 메일을 완전히 지우면 흔적(MailDeleted)을 남긴다. 동기화는 last_uid 다음 번호부터만 가져오므로 평소에는 되살아나지 않지만,
  서버가 번호를 새로 매기면(UIDVALIDITY) 최근 30일을 다시 훑는다 — 그때 흔적과 겹치는 메일은 다시 넣지 않는다(sync._save).
- 기록에는 숫자와 처리자 번호만 남긴다(제목·주소·본문은 남기지 않는다).
"""
import hashlib
import logging
import os
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import sync
from .models import MailDeleted, MailMessage

log = logging.getLogger(__name__)
TOMB_DAYS = 90      # 다시 훑는 범위(sync.FIRST_DAYS 30일)보다 넉넉히
BULK_MAX = 100
NORMAL_BOXES = (MailMessage.INBOX, MailMessage.ARCHIVE)


def tomb_key(message_id, from_addr="", subject="", date=None, size=0):
    """흔적 열쇠. Message-ID가 있으면 그것, 없으면 보낸 주소·제목·받은 때·크기."""
    if message_id:
        base = "id:" + message_id.strip().lower()
    else:
        stamp = date.isoformat() if date else ""
        base = f"h:{(from_addr or '').lower()}|{subject or ''}|{stamp}|{size}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def is_tombstoned(key):
    return MailDeleted.objects.filter(key=key).exists()


def prune_tombs(now=None):
    now = now or timezone.now()
    return MailDeleted.objects.filter(deleted__lt=now - timedelta(days=TOMB_DAYS)).delete()[0]


# ── 목록 거름 ────────────────────────────────────────────────────────────

def filtered(direction, box, keyword="", only=""):
    """목록·이전/다음·일괄 처리가 같이 쓰는 거름. 휴지통은 받은 메일·보낸 메일을 함께 본다."""
    if box == MailMessage.TRASH:
        rows = MailMessage.objects.filter(box=MailMessage.TRASH)
    elif direction == MailMessage.OUT:
        rows = MailMessage.objects.filter(direction=MailMessage.OUT).exclude(box=MailMessage.TRASH)
    else:
        rows = MailMessage.objects.filter(direction=MailMessage.IN, box=box)
    if keyword:
        rows = rows.filter(Q(subject__icontains=keyword) | Q(from_addr__icontains=keyword) | Q(from_name__icontains=keyword)
                           | Q(to_text__icontains=keyword) | Q(cc_text__icontains=keyword) | Q(body__icontains=keyword))
    if only == "unread":
        rows = rows.filter(seen=False)
    elif only == "files":
        rows = rows.filter(attachments__isnull=False).distinct()
    elif only == "failed":
        rows = rows.filter(state=MailMessage.FAILED)
    return rows


def place(mail):
    """그 메일이 보이는 목록: (direction, box)."""
    if mail.box == MailMessage.TRASH:
        return mail.direction, MailMessage.TRASH
    if mail.direction == MailMessage.OUT:
        return MailMessage.OUT, ""
    return MailMessage.IN, mail.box


def neighbours(mail, keyword="", only=""):
    """같은 목록(같은 거름) 안에서 (위 메일, 아래 메일). 목록 순서는 -date, -pk — 위가 더 최근이다."""
    direction, box = place(mail)
    rows = filtered(direction, box, keyword, only)
    if not rows.filter(pk=mail.pk).exists():   # 거름 밖의 메일(예: 읽은 뒤 「안 읽은 메일」)은 거름 없이
        rows = filtered(direction, box)
    newer = rows.filter(Q(date__gt=mail.date) | Q(date=mail.date, pk__gt=mail.pk)).order_by("date", "pk").first()
    older = rows.filter(Q(date__lt=mail.date) | Q(date=mail.date, pk__lt=mail.pk)).order_by("-date", "-pk").first()
    return newer, older


# ── 휴지통·복원 ──────────────────────────────────────────────────────────

def to_trash(rows):
    """휴지통으로(이미 휴지통인 것은 그대로). 옮긴 수."""
    now, done = timezone.now(), 0
    for mail in rows.exclude(box=MailMessage.TRASH).only("pk", "box"):
        done += MailMessage.objects.filter(pk=mail.pk).exclude(box=MailMessage.TRASH).update(prev_box=mail.box, box=MailMessage.TRASH, trashed_at=now)
    return done


def restore(rows):
    """휴지통에서 옮기기 전의 함으로. 받은 메일은 받은편지함·보관 가운데, 모르면 받은편지함. 옮긴 수."""
    done = 0
    for mail in rows.filter(box=MailMessage.TRASH).only("pk", "direction", "prev_box"):
        target = mail.prev_box if mail.direction == MailMessage.IN and mail.prev_box in NORMAL_BOXES else MailMessage.INBOX
        done += MailMessage.objects.filter(pk=mail.pk, box=MailMessage.TRASH).update(box=target, prev_box="", trashed_at=None)
    return done


def deletable(rows):
    """완전 삭제할 수 있는 것: 휴지통에 있고, 「보내는 중」에 멈춘 보낸 메일이 아닌 것."""
    return rows.filter(box=MailMessage.TRASH).exclude(direction=MailMessage.OUT, state=MailMessage.SENDING)


def hard_delete(rows, user=None):
    """완전 삭제: (받은 메일이면) 흔적 → 메일 행(첨부 행은 함께 지워진다, 한 트랜잭션) → 첨부 파일(비공개 폴더). 지운 수.

    파일은 행을 지운 뒤에 치운다 — 행 삭제가 안 되면(이미 휴지통 밖으로 옮겨짐 등) 파일도 그대로 둔다.

    이 메일을 parent로 가리키던 답장은 parent가 비워진다(SET_NULL). 답장 화면은 in_reply_to로 「원본을 지웠다」를 안다.
    """
    now, done, files = timezone.now(), 0, 0
    for mail in deletable(rows).prefetch_related("attachments"):
        paths = [sync.file_path(a) for a in mail.attachments.all()]
        with transaction.atomic():
            if mail.direction == MailMessage.IN:
                key = tomb_key(mail.message_id, mail.from_addr, mail.subject, mail.date, mail.size)
                MailDeleted.objects.update_or_create(key=key, defaults={"deleted": now})
            deleted = MailMessage.objects.filter(pk=mail.pk, box=MailMessage.TRASH).delete()[0]
        if deleted:
            done += 1
            for path in paths:
                if path:
                    try:
                        os.remove(path)
                        files += 1
                    except OSError:
                        pass
    if done:
        log.info("담당자 메일 완전 삭제: %d통, 첨부 파일 %d개, 처리자 %s", done, files, getattr(user, "pk", "-"))   # 숫자만
    return done


def empty_trash(user=None):
    return hard_delete(MailMessage.objects.filter(box=MailMessage.TRASH), user)


# ── 답장 표시(중복 답장 방지) ───────────────────────────────────────────

def reply_marks(parent_ids):
    """{받은 메일 번호: {"state", "who", "when"}}: 그 메일에 단 보낸 답장 가운데 마지막으로 「보냄」인 것(없으면 마지막 시도).

    휴지통에 넣은 답장도 센다(실제로 나갔으므로). who는 보낸 담당자의 이름, 계정이 지워졌으면 「담당자」.
    """
    marks = {}
    rows = (MailMessage.objects.filter(direction=MailMessage.OUT, parent_id__in=list(parent_ids)).select_related("sender")
            .order_by("date", "pk"))
    for reply in rows:
        mark = {"state": reply.state, "who": reply.sender.display_name if reply.sender else "담당자", "when": reply.date, "pk": reply.pk}
        current = marks.get(reply.parent_id)
        if current is None or reply.state == MailMessage.SENT or current["state"] != MailMessage.SENT:
            marks[reply.parent_id] = mark
    return marks
