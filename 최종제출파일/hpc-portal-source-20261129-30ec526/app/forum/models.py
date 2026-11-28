"""이용자 포럼(결정 P019). 이용신청이 최종 선정된 회원만 읽고 쓴다 — 판정은 access.py 한 곳에서 한다.

- 비밀글은 없다(선정 회원끼리 나누는 자리다).
- 글·댓글의 상태: 보임 / 숨김(담당자가 가린 것 — 글쓴이도 못 본다) / 삭제(화면에서 사라진다. 완전 삭제는 관리 화면에서만).
- 이용 정지: 선정된 회원이라도 정지 행이 있으면 포럼을 쓸 수 없다(이용 기간이 끝났거나 퇴출할 때 담당자가 넣는다, P003 Q1).
  정지·해제는 service.suspend()/lift()로만 하고 그때마다 이력을 남긴다.
"""
from django.conf import settings
from django.db import models

VISIBLE, HIDDEN, TRASH = "", "hidden", "trash"
STATUS = [(VISIBLE, "보임"), (HIDDEN, "숨김"), (TRASH, "삭제")]


class ForumPost(models.Model):
    # 탈퇴하면 글쓴이를 끊고 표시 이름·제목·본문을 대체 문구로 바꾼다(withdrawal_hooks). 글 행과 남이 단 댓글은 남는다.
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="forum_posts",
                               verbose_name="글쓴이")
    author_name = models.CharField("글쓴이 표시", max_length=60, blank=True)
    title = models.CharField("제목", max_length=127)
    body = models.TextField("내용")
    status = models.CharField("상태", max_length=10, choices=STATUS, default=VISIBLE, blank=True)
    created = models.DateTimeField("쓴 때")
    updated = models.DateTimeField("고친 때")

    class Meta:
        verbose_name = "포럼 글"
        verbose_name_plural = "포럼 글"
        ordering = ["-pk"]
        indexes = [models.Index(fields=["status", "-id"], name="forum_post_status_id")]

    def __str__(self):
        return self.title

    @property
    def url(self):
        return f"/forum/{self.pk}/"


class ForumComment(models.Model):
    post = models.ForeignKey(ForumPost, on_delete=models.CASCADE, related_name="comments", verbose_name="글")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="forum_comments",
                               verbose_name="글쓴이")
    author_name = models.CharField("글쓴이 표시", max_length=60, blank=True)
    body = models.TextField("내용")
    status = models.CharField("상태", max_length=10, choices=STATUS, default=VISIBLE, blank=True)
    created = models.DateTimeField("쓴 때")
    updated = models.DateTimeField("고친 때")

    class Meta:
        verbose_name = "포럼 댓글"
        verbose_name_plural = "포럼 댓글"
        ordering = ["pk"]
        indexes = [models.Index(fields=["post", "status", "id"], name="forum_comment_post_status")]

    def __str__(self):
        return f"댓글 {self.pk}"


class ForumSuspension(models.Model):
    """포럼 이용 정지. 행이 있으면 정지다."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="forum_suspension", verbose_name="회원")
    reason = models.CharField("사유", max_length=500)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                   verbose_name="정지한 사람", editable=False)
    created_at = models.DateTimeField("정지한 때", editable=False)

    class Meta:
        verbose_name = "포럼 이용 정지"
        verbose_name_plural = "포럼 이용 정지"
        ordering = ["-pk"]

    def __str__(self):
        return f"정지 {self.user_id}"


class ForumSuspensionLog(models.Model):
    """정지·해제 이력. 회원 정보가 지워져도(탈퇴 1년 뒤) 이력 행은 남는다(회원 번호만)."""

    SUSPEND, LIFT = "suspend", "lift"
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="회원")
    user_ref = models.BigIntegerField("회원 번호")
    action = models.CharField("동작", max_length=10, choices=[(SUSPEND, "정지"), (LIFT, "해제")])
    reason = models.CharField("사유", max_length=500, blank=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", verbose_name="한 사람")
    at = models.DateTimeField("때")

    class Meta:
        verbose_name = "포럼 이용 정지 이력"
        verbose_name_plural = "포럼 이용 정지 이력"
        ordering = ["-pk"]

    def __str__(self):
        return f"{self.get_action_display()} {self.user_ref}"
