"""로그인 실패 잠금과 IP 차단. 결정 D037·D038, 조사 docs/m2/로그인-제한과-IP-차단.md.

- 계정+IP: 5번 연달아 틀리면 5분 잠근다. 마지막 실패 뒤 15분이 지나면 횟수를 처음부터 센다.
- IP 단독(설정 HPC_IP_LOCK_ENABLED, 기본 꺼짐): 15분에 20번 틀리면 1시간, 24시간 안에 세 번 막히면 24시간.
  호스팅에서 앱이 방문자 IP를 제대로 받는 것을 확인하기 전에는 켜지 않는다.
- 차단 목록의 IP는 쓰기 요청이 거절된다. 허용 목록의 IP는 IP 단독 잠금과 차단 목록에서 빠진다(계정+IP 잠금은 그대로).
"""
import ipaddress
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import keys
from .models import IpRule, LoginLock

PAIR_MAX, PAIR_LOCK, PAIR_FORGET = 5, timedelta(minutes=5), timedelta(minutes=15)
IP_MAX, IP_WINDOW, IP_LOCK = 20, timedelta(minutes=15), timedelta(hours=1)
IP_REPEAT, IP_REPEAT_WINDOW, IP_LONG_LOCK = 3, timedelta(hours=24), timedelta(hours=24)


def client_ip(request):
    """방문자 IP. 전달 헤더는 믿지 않는다(호스팅 시험에서 확인한 뒤 설정으로 바꾼다)."""
    return request.META.get("REMOTE_ADDR") or "unknown"


def rate_key(ip):
    """횟수 제한에 쓰는 IP 묶음(P031): IPv4는 그대로, IPv6는 /64(회선 하나가 보통 /64를 받는다). 주소 모양이 아니면 그대로."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped:
        return str(mapped)
    if address.version == 6:
        return str(ipaddress.ip_network(f"{address}/64", strict=False).network_address) + "/64"
    return str(address)


def _matches(ip, kind, now):
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for rule in IpRule.objects.filter(kind=kind):
        if rule.expires and rule.expires <= now:
            continue
        try:
            if address in ipaddress.ip_network(rule.network, strict=False):
                return True
        except ValueError:
            continue
    return False


def is_allowed(ip, now=None):
    return _matches(ip, IpRule.ALLOW, now or timezone.now())


def is_blocked(ip, now=None):
    now = now or timezone.now()
    return not is_allowed(ip, now) and _matches(ip, IpRule.BLOCK, now)


def _pair_key(email, ip):
    return keys.scoped_key("login-pair", keys.email_key(email), ip)


def _ip_key(ip):
    return keys.scoped_key("login-ip", ip)


def _ip_lock_on(ip, now):
    return getattr(settings, "HPC_IP_LOCK_ENABLED", False) and not is_allowed(ip, now)


def is_locked(email, ip, now=None):
    now = now or timezone.now()
    wanted = [_pair_key(email, ip)]
    if _ip_lock_on(ip, now):
        wanted.append(_ip_key(ip))
    return LoginLock.objects.filter(key__in=wanted, locked_until__gt=now).exists()


def _count_pair(email, ip, now):
    """계정+IP 행을 잠그고 시도 하나를 센다. 이미 잠겨 있으면 세지 않고 False."""
    lock, _ = LoginLock.objects.select_for_update().get_or_create(key=_pair_key(email, ip), defaults={"kind": "pair"})
    if lock.locked_until and lock.locked_until > now:
        return False
    if lock.last_fail and now - lock.last_fail > PAIR_FORGET:
        lock.fails = 0
    lock.fails += 1
    lock.last_fail = now
    if lock.fails >= PAIR_MAX:
        lock.locked_until = now + PAIR_LOCK
        lock.fails = 0
    lock.save()
    return True


def _count_ip(ip, now):
    if not _ip_lock_on(ip, now):
        return
    ip_lock, _ = LoginLock.objects.select_for_update().get_or_create(key=_ip_key(ip), defaults={"kind": "ip"})
    if not ip_lock.window_start or now - ip_lock.window_start > IP_WINDOW:
        ip_lock.window_start, ip_lock.fails = now, 0
    ip_lock.fails += 1
    ip_lock.last_fail = now
    if ip_lock.fails >= IP_MAX:
        if not ip_lock.blocks_start or now - ip_lock.blocks_start > IP_REPEAT_WINDOW:
            ip_lock.blocks_start, ip_lock.blocks = now, 0
        ip_lock.blocks += 1
        ip_lock.locked_until = now + (IP_LONG_LOCK if ip_lock.blocks >= IP_REPEAT else IP_LOCK)
        ip_lock.window_start, ip_lock.fails = now, 0
    ip_lock.save()


def reserve_attempt(email, ip, now=None):
    """비밀번호를 검사하기 전에 시도 하나를 먼저 센다(P031). 이미 잠겼으면 False.

    예전에는 「잠금 확인 → 비밀번호 검사 → 실패 기록」 순서라, 동시에 보낸 시도는 실패가 적히기 전에 모두 검사를 받았다.
    맞게 로그인하면 record_success가 이 횟수를 지운다. 틀리면 record_ip_failure로 IP 단독 기록만 더한다.
    """
    now = now or timezone.now()
    with transaction.atomic():
        return _count_pair(email, ip, now)


def record_ip_failure(ip, now=None):
    """IP 단독 실패 기록(설정이 켜져 있을 때만). 계정+IP 쪽은 reserve_attempt가 이미 셌다."""
    now = now or timezone.now()
    with transaction.atomic():
        _count_ip(ip, now)


def record_failure(email, ip, now=None):
    """실패 하나를 계정+IP와 IP 단독에 함께 적는다(로그인 화면은 reserve_attempt + record_ip_failure를 쓴다)."""
    now = now or timezone.now()
    with transaction.atomic():
        _count_pair(email, ip, now)
        _count_ip(ip, now)


def record_success(email, ip):
    """맞게 로그인하면 그 계정+IP의 실패 횟수를 지운다. IP 단독 기록은 그대로 둔다."""
    LoginLock.objects.filter(key=_pair_key(email, ip)).update(fails=0, locked_until=None)
