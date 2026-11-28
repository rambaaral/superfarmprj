"""탈퇴와 Q&A의 연결(accounts.withdrawal.erasers에 등록한다).

지금 사이트 withdrawal.php의 hpcw_kboard_erase()를 옮겼다. 탈퇴한 회원이 쓴 글마다:
- 글쓴이를 끊고(member_uid=0) 표시 이름을 「탈퇴한 회원」으로, 제목을 「탈퇴한 회원의 글」, 본문을 「탈퇴한 회원의 글입니다.」로 바꾼다.
- 글에 딸린 값(답변, 비공개 잠금)도 지운다(PHP는 글 옵션 행을 지운다).
- 아직 보내지 않은 그 회원의 답변 메일은 취소한다.
글 행 자체와 공개·비밀·숨김 상태는 그대로 둔다.
"""
from django.utils import timezone

from accounts import withdrawal
from core import texts

from .models import Question


def eraser(user):
    """계정을 닫는 트랜잭션 안에서 부른다."""
    from applications.models import Mail

    Question.objects.filter(author=user).update(
        author=None, author_name=texts.text("t0754c94f95182fe6f7f6"), title=texts.text("t1a065b86bdda8f5abeae"),
        body=texts.text("t1bee401829b760ec9d4e"), answer="", private_lock=False, answered_at=None, answered_by=None,
        updated=timezone.now())
    now = timezone.now()
    for row in Mail.objects.select_for_update().filter(kind=Mail.QNA, user=user, status=Mail.QUEUED):
        row.status = Mail.CANCELLED
        row.log = list(row.log or []) + [{"at": timezone.localtime(now).strftime("%Y-%m-%d %H:%M:%S"), "ok": False, "note": "보내지 않음(탈퇴)"}]
        row.updated = now
        row.save()


def register():
    if eraser not in withdrawal.erasers:
        withdrawal.erasers.append(eraser)
