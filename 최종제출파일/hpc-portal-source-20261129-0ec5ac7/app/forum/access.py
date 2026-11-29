"""포럼을 누가 쓰는가 — 이 파일 한 곳에서만 판정한다(결정 P019). 목록·상세·쓰기·수정·삭제·댓글의 모든 화면이 standing()을 거친다.

standing(user)의 답:
- OFF: 포럼이 꺼져 있다(없는 주소).
- ANONYMOUS: 비로그인(로그인 화면으로).
- UNVERIFIED: 이메일을 확인하지 않은 회원(가입 화면으로 — 다른 회원 화면과 같은 규칙).
- DENIED: 자격 없음(403). 선정된 신청이 없거나, 이용 정지됐거나, 닫힌·탈퇴한 계정.
- OK: 쓸 수 있다.

쓸 수 있는 사람:
- 담당자(사이트 관리자·심사 담당·내용 담당): 언제나. 이용 정지는 일반 회원에게만 뜻이 있다.
- 일반 회원: 계정이 살아 있고, 이메일을 확인했고, 이용 정지가 아니고, 자기 신청 가운데 「선정」 상태이면서 보관 완료(내용 삭제)되지 않은
  것이 한 건 이상 있을 때. 요청마다 다시 읽으므로 결과 정정으로 선정이 취소되거나 정지되면 다음 요청부터 막힌다.

남의 글 숨김·삭제(중재)는 사이트 관리자와 내용 담당만 한다(심사 담당은 일반 참여자처럼 읽고 쓴다).
"""
from django.conf import settings

from accounts import roles

from .models import HIDDEN, TRASH, VISIBLE, ForumComment, ForumPost, ForumSuspension

OFF, ANONYMOUS, UNVERIFIED, DENIED, OK = "off", "anonymous", "unverified", "denied", "ok"
DENIED_MESSAGE = "최종 선정된 이용자만 이용할 수 있습니다."


def enabled():
    return bool(getattr(settings, "HPC_FORUM_ENABLED", False))


def is_staff_member(user):
    return roles.is_reviewer(user) or roles.is_content_editor(user)


def is_moderator(user):
    return roles.is_content_editor(user)


def is_suspended(user):
    return ForumSuspension.objects.filter(user_id=user.pk).exists()


def has_selected_application(user):
    """선정 상태이고 보관 완료되지 않은 자기 신청이 있는가."""
    from applications import rules
    from applications.models import Application

    return any(not rules.is_purged(app) for app in Application.objects.filter(owner_id=user.pk, state="selected").only("data"))


def standing(user):
    if not enabled():
        return OFF
    if user is None or not user.is_authenticated:
        return ANONYMOUS
    if not user.is_active or getattr(user, "withdrawn_at", None):
        return DENIED
    if is_staff_member(user):
        return OK
    if not user.is_email_verified:
        return UNVERIFIED
    if is_suspended(user) or not has_selected_application(user):
        return DENIED
    return OK


# ── 글·댓글 ──────────────────────────────────────────────────────────────
# 아래 함수들은 standing()이 OK인 사람에게만 부른다.

def visible_posts(user):
    if is_moderator(user):
        return ForumPost.objects.exclude(status=TRASH)
    return ForumPost.objects.filter(status=VISIBLE)


def readable_post(user, pk):
    """볼 수 있는 글이면 글, 아니면 None(없는 글·숨김 글·삭제된 글을 구분하지 않는다)."""
    return visible_posts(user).filter(pk=pk).first() if pk else None


def visible_comments(user, post):
    rows = ForumComment.objects.filter(post=post)
    return rows.exclude(status=TRASH) if is_moderator(user) else rows.filter(status=VISIBLE)


def readable_comment(user, pk):
    """볼 수 있는 댓글(그 글도 볼 수 있어야 한다)."""
    comment = ForumComment.objects.select_related("post").filter(pk=pk).first() if pk else None
    if comment is None or readable_post(user, comment.post_id) is None:
        return None
    if comment.status == TRASH or (comment.status == HIDDEN and not is_moderator(user)):
        return None
    return comment


def is_owner(user, row):
    return bool(row.author_id and row.author_id == user.pk)


def can_edit(user, row):
    """본인이 쓴, 숨겨지거나 지워지지 않은 글·댓글."""
    return row.status == VISIBLE and is_owner(user, row)


def can_delete(user, row):
    return row.status != TRASH and (is_moderator(user) or can_edit(user, row))


def can_hide(user, row):
    return row.status != TRASH and is_moderator(user)
