"""탈퇴와 포럼의 연결(accounts.withdrawal.erasers에 등록한다). Q&A와 같은 방식이다(결정 P019).

탈퇴한 회원이 쓴 글·댓글마다 글쓴이를 끊고 표시 이름을 「탈퇴한 회원」으로, 제목·본문을 대체 문구로 바꾼다.
글 행, 상태(보임·숨김·삭제), 그 글에 남이 단 댓글은 그대로 둔다. 이용 정지 행은 지운다(이력은 회원 번호로 남는다).
"""
from django.utils import timezone

from accounts import withdrawal
from core import texts

from .models import ForumComment, ForumPost, ForumSuspension

COMMENT_GONE = "탈퇴한 회원의 댓글입니다."


def eraser(user):
    """계정을 닫는 트랜잭션 안에서 부른다."""
    now = timezone.now()
    name = texts.text("t0754c94f95182fe6f7f6")   # 탈퇴한 회원
    ForumPost.objects.filter(author=user).update(author=None, author_name=name, title=texts.text("t1a065b86bdda8f5abeae"),
                                                 body=texts.text("t1bee401829b760ec9d4e"), updated=now)
    ForumComment.objects.filter(author=user).update(author=None, author_name=name, body=COMMENT_GONE, updated=now)
    ForumSuspension.objects.filter(user=user).delete()


def register():
    if eraser not in withdrawal.erasers:
        withdrawal.erasers.append(eraser)
