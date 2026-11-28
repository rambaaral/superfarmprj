"""탈퇴. 결정 D037–D040.

- 탈퇴하면 계정은 바로 닫힌다: 로그인할 수 없고, 비밀번호는 지우고, 남은 세션을 끊는다.
- 회원 정보(이메일, 이름, 가입·확인 시각)는 탈퇴 뒤 1년 동안 남기고 그 뒤 지운다(purge_expired).
- 신청 기록은 지우지 않는다. 신청인은 「탈퇴자」로 보인다(User.display_name). 신청 기록의 보관 기간은 신청 쪽 규칙이다.
- 같은 이메일로 다시 가입할 수 있다(닫힌 계정의 이메일 키는 비운다).

다른 앱(이용신청, Q&A)은 여기에 두 가지를 등록한다.
- blockers: 탈퇴를 막는 사유를 돌려주는 함수(user → 문구 또는 None). 예: 진행 중인 신청.
- erasers: 계정을 닫기 직전에 같은 트랜잭션에서 할 일(user → None). 예: Q&A 글쓴이 표시 바꾸기.
"""
from datetime import timedelta

from django.contrib.sessions.models import Session
from django.db import transaction
from django.utils import timezone

from . import limits
from .errors import Refused
from .models import PendingSignup, User

blockers = []
erasers = []

MEMBER_RETENTION = timedelta(days=365)
STAFF_MESSAGE = "일반 회원 계정만 직접 탈퇴할 수 있습니다. 운영 계정은 관리자에게 문의해 주세요."


def eligibility(user):
    """탈퇴할 수 없으면 그 이유(문구), 할 수 있으면 None."""
    if user.is_staff or user.is_superuser or user.groups.exists():
        return STAFF_MESSAGE
    for check in blockers:
        reason = check(user)
        if reason:
            return reason
    return None


def withdraw(user, *, password, confirmed):
    if not confirmed:
        raise Refused("삭제 범위와 복구 불가 안내에 동의해 주세요.")
    if not limits.hit("withdrawal-password", user.pk, 5, 900):
        raise Refused("확인 시도가 많습니다. 15분 뒤 다시 시도해 주세요.")
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=user.pk)
        if user.withdrawn_at:
            raise Refused("이미 탈퇴한 계정입니다.")
        reason = eligibility(user)
        if reason:
            raise Refused(reason)
        if not user.check_password(password or ""):
            raise Refused("현재 비밀번호가 일치하지 않습니다.")
        for erase in erasers:
            erase(user)
        PendingSignup.objects.filter(user=user).delete()
        PendingSignup.objects.filter(email_key=user.email_key).delete()
        user.withdrawn_at = timezone.now()
        user.is_active = False
        user.set_unusable_password()
        user.verified_email_key = ""
        user.save()
        uid = str(user.pk)
        # 남은 로그인 세션을 모두 끊는다. 만료된 행은 볼 필요가 없다(1시간 작업이 지운다).
        for session in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
            if session.get_decoded().get("_auth_user_id") == uid:
                session.delete()


def purge_expired(now=None):
    """탈퇴한 지 1년이 지난 회원 정보를 지운다(예약 작업). 지운 수를 돌려준다."""
    now = now or timezone.now()
    return User.objects.filter(withdrawn_at__lt=now - MEMBER_RETENTION).delete()[0]
