from django.contrib.auth.models import AbstractUser
from django.db import models

from . import keys


class User(AbstractUser):
    """회원. 로그인은 이메일로 한다(사용자명은 가입 때 임의로 만든 값).

    「이메일 확인 회원」: 담당자(is_staff)이거나, 확인한 이메일의 키가 지금 이메일의 키와 같은 회원.
    이메일이 바뀌면 다시 미확인이 된다(지금 사이트와 같은 규칙).
    """

    email = models.EmailField("이메일", max_length=254)
    email_key = models.CharField(max_length=64, unique=True, editable=False)
    name = models.CharField("이름", max_length=60, blank=True)
    verified_email_key = models.CharField(max_length=64, blank=True, editable=False)
    verified_at = models.DateTimeField("이메일 확인 시각", null=True, blank=True)
    notice_version = models.CharField("동의한 개인정보 안내 판", max_length=20, blank=True)
    withdrawn_at = models.DateTimeField("탈퇴 시각", null=True, blank=True, db_index=True)

    class Meta:
        verbose_name = "회원"
        verbose_name_plural = "회원"

    def save(self, *args, **kwargs):
        # 탈퇴한 계정은 이메일 키를 비워 같은 주소로 다시 가입할 수 있게 한다(회원 정보는 1년 뒤 지운다, D040).
        self.email_key = (keys.scoped_key("withdrawn", self.username) if self.withdrawn_at
                          else keys.email_key(self.email))
        super().save(*args, **kwargs)

    @property
    def is_email_verified(self):
        return bool(not self.withdrawn_at and (self.is_staff or (self.verified_email_key and self.verified_email_key == keys.email_key(self.email))))

    @property
    def display_name(self):
        return "탈퇴자" if self.withdrawn_at else (self.name or self.username)


class PendingSignup(models.Model):
    """가입·이메일 확인 대기. 같은 이메일은 한 행뿐이고 다시 요청하면 덮어쓴다. 토큰 원문은 저장하지 않는다."""

    email = models.CharField(max_length=254)
    email_key = models.CharField(max_length=64, unique=True)
    token_hash = models.CharField(max_length=64)
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.CASCADE)
    expires = models.DateTimeField(db_index=True)
    created = models.DateTimeField()


class RateBucket(models.Model):
    """횟수 제한 통. 고정 창마다 통 하나(지금 사이트 hpcm_limit와 같은 방식)."""

    bucket = models.CharField(max_length=64, primary_key=True)
    hits = models.PositiveIntegerField(default=0)
    expires = models.DateTimeField(db_index=True)


class LoginLock(models.Model):
    """로그인 실패 기록과 잠금. kind=pair는 계정+IP, kind=ip는 IP 단독."""

    key = models.CharField(max_length=64, primary_key=True)
    kind = models.CharField(max_length=4)
    fails = models.PositiveIntegerField(default=0)
    last_fail = models.DateTimeField(null=True)
    window_start = models.DateTimeField(null=True)
    locked_until = models.DateTimeField(null=True, db_index=True)
    blocks = models.PositiveIntegerField(default=0)
    blocks_start = models.DateTimeField(null=True)


class IpRule(models.Model):
    """관리자가 넣는 IP 차단·허용 목록. 차단된 IP는 쓰기 요청이 거절되고 읽기는 된다."""

    BLOCK, ALLOW = "block", "allow"
    kind = models.CharField("종류", max_length=5, choices=[(BLOCK, "차단"), (ALLOW, "허용")])
    network = models.CharField("IP 또는 범위", max_length=43, help_text="예: 203.0.113.7 또는 203.0.113.0/24")
    reason = models.CharField("사유", max_length=500)
    expires = models.DateTimeField("만료", null=True, blank=True, help_text="비우면 기한 없음")
    created = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, editable=False)

    class Meta:
        verbose_name = "IP 차단·허용"
        verbose_name_plural = "IP 차단·허용"

    def __str__(self):
        return f"{self.get_kind_display()} {self.network}"
