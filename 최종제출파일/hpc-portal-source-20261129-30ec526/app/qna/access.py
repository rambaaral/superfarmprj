"""Q&A 글을 누가 보는가 — 이 파일 한 곳에서만 판정한다.

목록, 「전체 N」, 게시판 안 검색, 이전·다음 글, 상세, 탭 제목, 답변 양식, 마이페이지가 모두 visible()·can_read()를 쓴다.

- 담당자(「내용 담당」「사이트 관리자」, accounts.roles.is_content_editor): 삭제된 글만 빼고 전부(숨김 글 포함).
- 그 밖의 사람(비로그인, 다른 회원, 「심사 담당」): 숨기지 않은 공개 글.
- 글쓴이: 거기에 더해 숨기지 않은 자기 비밀 글. 숨김 글은 글쓴이도 못 본다(hkb_read: status가 빈 값이어야 한다).
- 남의 비밀 글은 목록에서 아예 빠진다(기능 목록 Q4).
"""
from django.db.models import Q

from accounts import roles

from .models import TRASH, VISIBLE, Question


def is_editor(user):
    return roles.is_content_editor(user)


def _member_id(user):
    if user is None or not user.is_authenticated or not user.is_active or getattr(user, "withdrawn_at", None):
        return None
    return user.pk


def visible(user):
    """그 사람에게 보이는 글의 QuerySet."""
    if is_editor(user):
        return Question.objects.exclude(status=TRASH)
    rows = Question.objects.filter(status=VISIBLE)
    member_id = _member_id(user)
    if member_id:
        return rows.filter(Q(secret=False) | Q(author_id=member_id))
    return rows.filter(secret=False)


def can_read(user, question):
    if question is None or question.status == TRASH:
        return False
    if is_editor(user):
        return True
    if question.status != VISIBLE:
        return False
    if not question.secret:
        return True
    member_id = _member_id(user)
    return bool(member_id and question.author_id == member_id)


def readable(user, uid):
    """그 번호의 글을 볼 수 있으면 글, 아니면 None(없는 글·남의 비밀 글·숨김 글·삭제된 글을 구분하지 않는다)."""
    return visible(user).filter(pk=uid).first() if uid else None


def is_owner(user, question):
    member_id = _member_id(user)
    return bool(member_id and question.author_id == member_id)


def mine(user):
    """마이페이지의 「내가 쓴 Q&A 질문」: 숨기지 않은 자기 글(공개·비밀 모두)."""
    member_id = _member_id(user)
    return Question.objects.filter(status=VISIBLE, author_id=member_id) if member_id else Question.objects.none()
