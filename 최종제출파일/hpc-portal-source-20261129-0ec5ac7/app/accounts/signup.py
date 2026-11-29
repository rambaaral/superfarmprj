"""가입(이메일 먼저)과 이메일 확인. 규칙의 기준은 docs/m0/parts/A-회원.md 2-1·2-2·3절이다."""
import hmac
import logging
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from core import texts

from . import guard, keys, limits
from .errors import refuse
from .models import LoginLock, PendingSignup, RateBucket, User

log = logging.getLogger(__name__)

LINK_SECONDS = 1800
NOTICE_VERSION = "2026-11-24.2"


def _send(to, subject, body):
    try:
        return send_mail(subject, body, None, [to], fail_silently=False) == 1
    except Exception as exc:  # 메일 서버 오류는 화면 문구로 바꾼다. 기록에는 예외 종류만 남긴다(SMTP 예외 글에 받는 주소가 들 수 있다).
        log.error("회원 메일 발송 실패: %s", type(exc).__name__)
        return False


def request_verification(email, *, current_user, ip, join_url, login_url, reset_url):
    """인증 메일 또는 「기존 계정 안내」 메일을 보낸다. 화면 결과는 두 경우가 같아야 한다."""
    email = (email or "").strip()
    try:
        if len(email.encode()) > 254:
            raise ValidationError("too long")
        validate_email(email)
    except ValidationError:
        raise refuse("tad44e6dcb53b34408098")
    if not limits.hit("ip", guard.rate_key(ip), 20, 3600) or not limits.hit("site", "all", 200, 3600):
        raise refuse("t342642f837c870b31e6a")
    key = keys.email_key(email)
    if not limits.hit("email-minute", key, 1, 60):
        raise refuse("ta0cbce64aaf26cc68f95")
    if not limits.hit("email-hour", key, 5, 3600):
        raise refuse("t56b887acc0fa4ec6fee3")
    user = User.objects.filter(email_key=key).first()
    if current_user.is_authenticated and (not user or user.pk != current_user.pk):
        raise refuse("tc63b0bee7efe6cb181e6")
    if user and user.is_email_verified:
        # 기존 계정은 메일로만 알린다. 비밀번호를 바꾸거나 로그인시키지 않는다.
        body = (texts.text("t6f75673d5925f2e4d6d7") + login_url + texts.text("t87aaeb793362b382122b")
                + reset_url + texts.text("tb8eb639d526824b11a76"))
        if not _send(email, texts.text("t388bfcf50e627606e917"), body):
            # 기능 목록 F10: 새 계정 쪽과 같은 문구를 써서 계정이 있는지 드러나지 않게 한다.
            raise refuse("t59318ad6e46daa7d7ed1")
        return
    token = keys.new_token()
    now = timezone.now()
    PendingSignup.objects.update_or_create(
        email_key=key,
        defaults={"email": email, "token_hash": keys.token_hash(token), "user": user,
                  "expires": now + timedelta(seconds=LINK_SECONDS), "created": now},
    )
    sep = "&" if "?" in join_url else "?"
    link = f"{join_url}{sep}verify={token}&key={key}"
    body = texts.text("tdcd76b837c987ac94773") + link + texts.text("t12e661b3d64c10541ac2")
    if not _send(email, texts.text("t49709cbe71c46d917f62"), body):
        PendingSignup.objects.filter(email_key=key, token_hash=keys.token_hash(token)).delete()
        raise refuse("t59318ad6e46daa7d7ed1")


def pending_for(key, token, *, lock=False):
    """링크의 키·토큰에 맞는, 만료되지 않은 대기 행. 없으면 None."""
    if not keys.is_hex64(key) or not keys.is_hex64(token):
        return None
    rows = PendingSignup.objects.select_for_update() if lock else PendingSignup.objects
    row = rows.filter(email_key=key).first()
    if not row or row.expires <= timezone.now():
        return None
    return row if hmac.compare_digest(row.token_hash, keys.token_hash(token)) else None


def complete(key, token, *, name, password, confirm, current_user):
    """새 계정을 만들거나 기존 계정에 확인 표시를 한다. 자동 로그인은 하지 않는다."""
    with transaction.atomic():
        row = pending_for(key, token, lock=True)
        if not row:
            raise refuse("tb05a74236c5b1f758fa8")
        if row.user_id:
            user = row.user
            if (not current_user.is_authenticated or current_user.pk != user.pk
                    or keys.email_key(user.email) != key):
                raise refuse("t5929908c9b919da3507f")
        else:
            if current_user.is_authenticated or User.objects.filter(email_key=key).exists():
                raise refuse("t94daa11ce68d4b6f4303")
            name = " ".join((name or "").split())
            if not 1 <= len(name) <= 60:
                raise refuse("t71e6e48976def9588137")
            if not 15 <= len(password or "") <= 128 or password != confirm:
                raise refuse("t61852a68eb1cd640a2a4")
            user = User(username="hpc_" + keys.new_token()[:24], email=row.email, name=name)
            user.set_password(password)
        user.verified_email_key = key
        user.verified_at = timezone.now()
        user.notice_version = NOTICE_VERSION
        user.save()
        row.delete()
    return user


def cleanup(now=None):
    """만료된 대기 행, 횟수 제한 통, 오래된 로그인 실패 기록을 지운다(1시간 예약 작업)."""
    now = now or timezone.now()
    return {
        "pending": PendingSignup.objects.filter(expires__lt=now).delete()[0],
        "buckets": RateBucket.objects.filter(expires__lt=now).delete()[0],
        "locks": LoginLock.objects.filter(last_fail__lt=now - timedelta(days=2)).delete()[0],
    }
