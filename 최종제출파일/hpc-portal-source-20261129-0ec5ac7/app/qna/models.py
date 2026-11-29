"""Q&A(M6). KBoard를 쓰지 않고 자체 구현한다. 기준: docs/m0/parts/D-글-QnA-챗봇-공통.md 3절.

워드프레스 표 kboard_board_content(글)와 kboard_board_option(답변·비공개 잠금)의 자리다.
번호(pk)는 주소에 쓰인다(/qna/?mod=document&uid=N, 답변 메일의 링크). 자료 이전(M8) 때 옛 번호를 그대로 넣는다.
"""
from django.conf import settings
from django.db import models

VISIBLE, HIDDEN, TRASH = "", "hidden", "trash"


class Question(models.Model):
    STATUS = [(VISIBLE, "보임"), (HIDDEN, "숨김"), (TRASH, "삭제")]

    # 탈퇴하면 글쓴이를 끊고 표시 이름·제목·본문을 대체 문구로 바꾼다(withdrawal_hooks). 회원 정보가 지워져도 글 행은 남는다.
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="questions",
                               verbose_name="글쓴이")
    author_name = models.CharField("글쓴이 표시", max_length=60, blank=True)  # 쓸 때의 표시 이름(KBoard member_display)
    title = models.CharField("제목", max_length=127)
    body = models.TextField("내용")
    secret = models.BooleanField("비공개 (작성자와 관리자만 확인)", default=True, db_index=True)
    # 담당자가 비공개로 저장하면 잠긴다. 잠긴 글은 글쓴이가 고쳐도 늘 비공개다(hkb_private_lock).
    private_lock = models.BooleanField(default=False, editable=False)
    status = models.CharField("상태", max_length=10, choices=STATUS, default=VISIBLE, blank=True, db_index=True)
    answer = models.TextField("관리자 답변", blank=True)
    # 답변 내용이 바뀔 때마다 1씩 오른다. 답변 메일은 이 번호마다 한 통이다(F8).
    answer_version = models.PositiveIntegerField(default=0, editable=False)
    answered_at = models.DateTimeField("답변한 때", null=True, blank=True, editable=False)
    answered_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                    editable=False)
    # 답변 저장 잠금(초 단위 시각, 0이면 풀림). 2분이 넘은 잠금은 넘겨받는다(hpc_answer_lock_<글>).
    answer_lock_at = models.BigIntegerField(default=0, editable=False)
    views = models.PositiveIntegerField("조회", default=0, editable=False)
    created = models.DateTimeField("쓴 때", db_index=True)
    updated = models.DateTimeField("고친 때")

    class Meta:
        verbose_name = "문의"
        verbose_name_plural = "문의 Q&A"
        ordering = ["-pk"]

    def __str__(self):
        return self.title

    @property
    def url(self):
        return f"/qna/?mod=document&uid={self.pk}"

    @property
    def answered(self):
        return self.answer != ""
