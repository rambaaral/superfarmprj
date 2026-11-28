"""포럼의 쓰기 규칙(결정 P019). 화면(views.py)과 관리 화면(admin.py)이 모두 이 함수들을 쓴다. 자격은 access.standing()이 먼저 본다."""
from django.db import transaction
from django.utils import timezone

import re

from accounts import limits

from . import access
from .models import HIDDEN, TRASH, VISIBLE, ForumComment, ForumPost, ForumSuspension, ForumSuspensionLog

TITLE_MAX, BODY_MAX, COMMENT_MAX, REASON_MAX = 127, 20000, 2000, 500
POST_MAX, POST_WINDOW = 10, 3600        # 글: 한 시간에 10건(Q&A와 같다)
COMMENT_LIMIT, COMMENT_WINDOW = 20, 600  # 댓글: 10분에 20건
STAFF_AUTHOR = "센터 담당자"
NAMELESS = "이용자"

MSG_POSTED, MSG_UPDATED, MSG_DELETED = "글을 등록했습니다.", "글을 수정했습니다.", "글을 삭제했습니다."
MSG_HIDDEN, MSG_SHOWN = "숨김 처리했습니다.", "다시 보이게 했습니다."
MSG_COMMENTED, MSG_COMMENT_UPDATED, MSG_COMMENT_DELETED = "댓글을 등록했습니다.", "댓글을 수정했습니다.", "댓글을 삭제했습니다."
MSG_FORBIDDEN = "본인이 쓴 글과 댓글만 고치거나 지울 수 있습니다."
MSG_MODERATOR_ONLY = "담당자만 할 수 있는 동작입니다."
MSG_MISSING = "글을 찾을 수 없습니다."
MSG_COMMENT_MISSING = "댓글을 찾을 수 없습니다."
MSG_RATE = "짧은 시간에 너무 많이 작성했습니다. 잠시 뒤 다시 시도해 주세요."


class Refused(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status


def author_label(row):
    """화면에 내는 글쓴이. 이메일·아이디는 내지 않는다. 담당자가 쓴 글은 이름 대신 「센터 담당자」(Q&A와 같은 규칙)."""
    author = row.author if row.author_id else None
    if author is not None and author.is_staff:
        return STAFF_AUTHOR
    return row.author_name


def _name(user):
    """글쓴이 표시 이름. 이름이 비어 있는 회원은 「이용자」로 적는다(아이디가 드러나지 않게)."""
    return (user.name or "").strip()[:60] or NAMELESS


# 입력은 글자 그대로 받는다. 태그를 걷어내지 않는다 — 포럼에는 `#include <mpi.h>`, `qsub < job.sh > out.log` 같은 글이 올라온다.
# 화면에 낼 때 템플릿이 이스케이프한다. 여기서는 줄바꿈을 맞추고, 제어 문자와 짝 없는 대리 문자만 뺀다.
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f" + chr(0xD800) + "-" + chr(0xDFFF) + "]")


def plain_text(value, multiline):
    text = value if isinstance(value, str) else ""
    text = _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    if not multiline:
        text = " ".join(text.split())
    return text.strip()


def _clean_post(title, body):
    title, body = plain_text(title, False), plain_text(body, True)
    if title == "":
        raise Refused("제목을 입력해 주세요.")
    if body == "":
        raise Refused("내용을 입력해 주세요.")
    if len(title) > TITLE_MAX or len(body) > BODY_MAX:
        raise Refused(f"제목은 {TITLE_MAX}자, 내용은 {BODY_MAX:,}자까지 쓸 수 있습니다.")
    return title, body


def _clean_comment(body):
    body = plain_text(body, True)
    if body == "":
        raise Refused("댓글 내용을 입력해 주세요.")
    if len(body) > COMMENT_MAX:
        raise Refused(f"댓글은 {COMMENT_MAX:,}자까지 쓸 수 있습니다.")
    return body


# ── 글 ──────────────────────────────────────────────────────────────────

def create_post(user, title, body):
    title, body = _clean_post(title, body)
    if not limits.hit("forum-post", user.pk, POST_MAX, POST_WINDOW):
        raise Refused(MSG_RATE, 429)
    now = timezone.now()
    return ForumPost.objects.create(author=user, author_name=_name(user), title=title, body=body, created=now, updated=now)


def _locked_post(user, pk):
    post = ForumPost.objects.select_for_update().filter(pk=pk).first()
    if post is None or access.readable_post(user, pk) is None:
        raise Refused(MSG_MISSING, 404)
    return post


def update_post(user, pk, title, body):
    with transaction.atomic():
        post = _locked_post(user, pk)
        if not access.can_edit(user, post):
            raise Refused(MSG_FORBIDDEN, 403)
        post.title, post.body = _clean_post(title, body)
        post.updated = timezone.now()
        post.save(update_fields=["title", "body", "updated"])
        return post


def delete_post(user, pk):
    with transaction.atomic():
        post = _locked_post(user, pk)
        if not access.can_delete(user, post):
            raise Refused(MSG_FORBIDDEN, 403)
        post.status, post.updated = TRASH, timezone.now()
        post.save(update_fields=["status", "updated"])
        return post


def toggle_post(user, pk):
    """담당자: 숨김 ↔ 보임. 바꾼 뒤의 글을 돌려준다."""
    with transaction.atomic():
        post = _locked_post(user, pk)
        if not access.can_hide(user, post):
            raise Refused(MSG_MODERATOR_ONLY, 403)
        post.status, post.updated = (VISIBLE if post.status == HIDDEN else HIDDEN), timezone.now()
        post.save(update_fields=["status", "updated"])
        return post


# ── 댓글 ────────────────────────────────────────────────────────────────

def create_comment(user, post_pk, body):
    post = access.readable_post(user, post_pk)
    if post is None:
        raise Refused(MSG_MISSING, 404)
    body = _clean_comment(body)
    if not limits.hit("forum-comment", user.pk, COMMENT_LIMIT, COMMENT_WINDOW):
        raise Refused(MSG_RATE, 429)
    now = timezone.now()
    return ForumComment.objects.create(post=post, author=user, author_name=_name(user), body=body, created=now, updated=now)


def _locked_comment(user, pk):
    comment = ForumComment.objects.select_for_update().filter(pk=pk).first()
    if comment is None or access.readable_comment(user, pk) is None:
        raise Refused(MSG_COMMENT_MISSING, 404)
    return comment


def update_comment(user, pk, body):
    with transaction.atomic():
        comment = _locked_comment(user, pk)
        if not access.can_edit(user, comment):
            raise Refused(MSG_FORBIDDEN, 403)
        comment.body, comment.updated = _clean_comment(body), timezone.now()
        comment.save(update_fields=["body", "updated"])
        return comment


def delete_comment(user, pk):
    with transaction.atomic():
        comment = _locked_comment(user, pk)
        if not access.can_delete(user, comment):
            raise Refused(MSG_FORBIDDEN, 403)
        comment.status, comment.updated = TRASH, timezone.now()
        comment.save(update_fields=["status", "updated"])
        return comment


def toggle_comment(user, pk):
    with transaction.atomic():
        comment = _locked_comment(user, pk)
        if not access.can_hide(user, comment):
            raise Refused(MSG_MODERATOR_ONLY, 403)
        comment.status, comment.updated = (VISIBLE if comment.status == HIDDEN else HIDDEN), timezone.now()
        comment.save(update_fields=["status", "updated"])
        return comment


# ── 이용 정지 ────────────────────────────────────────────────────────────
# 정지·해제는 여기로만 한다(이력을 함께 남긴다). 관리 화면(admin.py)도 이 함수를 부른다.
# 누가 할 수 있는지는 관리 화면의 권한이 정한다(사이트 관리자).

def _reason(text):
    return plain_text(text, False)[:REASON_MAX]


def suspend(user, by, reason):
    reason = _reason(reason)
    if reason == "":
        raise Refused("정지 사유를 입력해 주세요.")
    if user.is_staff or user.is_superuser:
        raise Refused("담당자 계정은 포럼 이용 정지 대상이 아닙니다.")
    now = timezone.now()
    with transaction.atomic():
        row, made = ForumSuspension.objects.get_or_create(user=user, defaults={"reason": reason, "created_by": by, "created_at": now})
        if not made:
            raise Refused("이미 이용 정지된 회원입니다.")
        ForumSuspensionLog.objects.create(user=user, user_ref=user.pk, action=ForumSuspensionLog.SUSPEND, reason=reason, by=by, at=now)
    return row


def lift(user, by, reason=""):
    with transaction.atomic():
        deleted = ForumSuspension.objects.filter(user=user).delete()[0]
        if not deleted:
            raise Refused("이용 정지된 회원이 아닙니다.")
        ForumSuspensionLog.objects.create(user=user, user_ref=user.pk, action=ForumSuspensionLog.LIFT, reason=_reason(reason), by=by,
                                          at=timezone.now())
