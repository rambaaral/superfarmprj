from django.conf import settings
from django.db import models


class SecurityEvent(models.Model):
    """보안 감사 기록(P031 침입 탐지 2단계). 누가 언제 무엇을 했는지의 뼈대만 남긴다.

    남기지 않는 것: 입력한 아이디·비밀번호, 이메일, 이름, 신청 내용, 파일 이름, IP 원문.
    IP는 「같은 곳인가」만 가릴 수 있는 표지(ip_key, HMAC)와 가린 범위(ip_net, IPv4 /24 · IPv6 /48)로만 남긴다.
    보관 기간은 settings.HPC_AUDIT_DAYS(기본 180일)이고 1시간 예약 작업이 지운다.
    """

    at = models.DateTimeField("때", db_index=True)
    kind = models.CharField("종류", max_length=32, db_index=True)
    severity = models.CharField("등급", max_length=8, default="info")   # info / medium / high
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                             verbose_name="회원")
    staff = models.BooleanField("담당자 계정", default=False)
    ip_key = models.CharField(max_length=64, blank=True, db_index=True)
    ip_net = models.CharField("IP 범위", max_length=43, blank=True)
    path = models.CharField("주소", max_length=200, blank=True)   # 쿼리 문자열 없이
    detail = models.JSONField("내용", default=dict)   # 번호·참거짓·개수 같은 작은 값만

    class Meta:
        verbose_name = "보안 감사 기록"
        verbose_name_plural = "보안 감사 기록"
        indexes = [models.Index(fields=["kind", "at"])]

    def __str__(self):
        return f"{self.kind} {self.at:%Y-%m-%d %H:%M}"
