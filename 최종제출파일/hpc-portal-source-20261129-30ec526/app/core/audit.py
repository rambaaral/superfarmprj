"""보안 감사 기록 남기기(P031 침입 탐지 2단계). 표는 core.models.SecurityEvent, 경보 규칙은 core/alerts.py.

기록하는 것(모든 요청을 적지 않는다 — 아래 사건만):
- login.ok · login.fail · login.locked · logout
- password.change · email.change · priv.change(담당자·최고 관리자·활성 여부, 그룹·개별 권한, 담당자 계정이 새로 생김)
- priv.snapshot: 신호를 거치지 않고(DB를 직접 고쳐) 권한이 바뀐 것 — 1시간 예약 작업이 지난 모습과 견줘 찾는다
- iprule.change: IP 차단·허용 규칙을 넣거나 지움
- download.ok · download.denied: 신청 문서·첨부 내려받기와 거절(남의 신청)
- fim: 파일 무결성 점검이 기준과 다른 것을 찾음

기록이 실패해도 로그인·회원 저장·내려받기는 그대로 간다(삼키고 앱 기록에만 남긴다).
"""
import ipaddress
import logging
from datetime import datetime

from django.utils import timezone

log = logging.getLogger(__name__)
PRIV_FIELDS = ("is_staff", "is_superuser", "is_active")
WATCHED = set(PRIV_FIELDS) | {"password", "email"}


def ip_fields(request):
    if request is None:
        return {"ip_key": "", "ip_net": ""}
    from accounts import guard, keys

    ip = guard.client_ip(request)
    try:
        address = ipaddress.ip_address(ip)
        net = ipaddress.ip_network(f"{address}/{24 if address.version == 4 else 48}", strict=False).with_prefixlen
    except ValueError:
        net = ""
    return {"ip_key": keys.scoped_key("sec-ip", ip), "ip_net": net}


def record(kind, *, request=None, user=None, severity="info", **detail):
    from django.db import transaction

    from . import alerts
    from .models import SecurityEvent

    try:
        with transaction.atomic():   # 저장점: 기록이 실패해도 바깥 트랜잭션(회원 저장 등)은 깨지지 않는다
            row = SecurityEvent.objects.create(
                at=timezone.now(), kind=kind, severity=severity, user=user if user is not None and user.pk else None,
                staff=bool(user is not None and (user.is_staff or user.is_superuser)), path=(request.path[:200] if request is not None else ""),
                detail=detail, **ip_fields(request))
            alerts.evaluate(row)
        return row
    except Exception:  # noqa: BLE001
        log.exception("보안 기록 실패: %s", kind)
        return None


def login_target(identifier):
    """실패한 로그인이 노린 계정: (있는 계정인가, 담당자 계정인가). 입력한 글자는 어디에도 남기지 않는다."""
    from accounts import keys
    from accounts.models import User

    user = User.objects.filter(email_key=keys.email_key(identifier)).only("is_staff", "is_superuser").first()
    if user is None:
        found = User.objects.filter(username=identifier).only("username", "is_staff", "is_superuser").first()
        user = found if found is not None and found.username == identifier else None
    return (user is not None, bool(user is not None and (user.is_staff or user.is_superuser)))


# ── 신호 ────────────────────────────────────────────────────────────────

def _on_login(sender, request, user, **kwargs):
    record("login.ok", request=request, user=user)


def _on_logout(sender, request, user, **kwargs):
    if user is not None and getattr(user, "pk", None):
        record("logout", request=request, user=user)


def _before_user_save(sender, instance, update_fields=None, **kwargs):
    instance._audit_old = None
    if not instance.pk or (update_fields is not None and not (set(update_fields) & WATCHED)):
        return   # 새 계정이거나, 마지막 로그인 시각처럼 볼 것이 없는 저장
    instance._audit_old = sender.objects.filter(pk=instance.pk).values(*PRIV_FIELDS, "password", "email").first()


def _after_user_save(sender, instance, created, **kwargs):
    old = getattr(instance, "_audit_old", None)
    if created:
        if instance.is_staff or instance.is_superuser:
            record("priv.change", user=instance, severity="high", created=True, is_staff=instance.is_staff, is_superuser=instance.is_superuser)
        return
    if not old:
        return
    changed = {name: [old[name], getattr(instance, name)] for name in PRIV_FIELDS if old[name] != getattr(instance, name)}
    staff = instance.is_staff or instance.is_superuser or old["is_staff"] or old["is_superuser"]
    if changed:
        record("priv.change", user=instance, severity="high" if staff else "info", changed=changed)
    if old["password"] != instance.password:
        record("password.change", user=instance, severity="high" if staff else "info")
    if old["email"] != instance.email:
        record("email.change", user=instance, severity="high" if staff else "info")


def _on_user_m2m(sender, instance, action, reverse, pk_set, **kwargs):
    if action not in ("post_add", "post_remove", "post_clear") or reverse:
        return
    what = "groups" if sender._meta.model_name.endswith("groups") else "permissions"
    record("priv.change", user=instance, severity="high", what=what, action=action[5:], count=len(pk_set or ()))


def _on_iprule(sender, instance, **kwargs):
    deleted = "created" not in kwargs
    record("iprule.change", severity="high" if instance.kind == "allow" and not deleted else "info",
           rule_kind=instance.kind, deleted=deleted, created=bool(kwargs.get("created")))


def connect():
    from django.contrib.auth.signals import user_logged_in, user_logged_out
    from django.db.models.signals import m2m_changed, post_delete, post_save, pre_save

    from accounts.models import IpRule, User

    user_logged_in.connect(_on_login, dispatch_uid="hpc-audit-login")
    user_logged_out.connect(_on_logout, dispatch_uid="hpc-audit-logout")
    pre_save.connect(_before_user_save, sender=User, dispatch_uid="hpc-audit-user-pre")
    post_save.connect(_after_user_save, sender=User, dispatch_uid="hpc-audit-user-post")
    m2m_changed.connect(_on_user_m2m, sender=User.groups.through, dispatch_uid="hpc-audit-groups")
    m2m_changed.connect(_on_user_m2m, sender=User.user_permissions.through, dispatch_uid="hpc-audit-perms")
    post_save.connect(_on_iprule, sender=IpRule, dispatch_uid="hpc-audit-iprule-save")
    post_delete.connect(_on_iprule, sender=IpRule, dispatch_uid="hpc-audit-iprule-delete")


# ── 1시간 예약 작업 ──────────────────────────────────────────────────────

SNAPSHOT_KEY = "sec_priv_snapshot"


def privileged():
    """권한을 가진 계정의 지금 모습: {회원 번호: [담당자, 최고 관리자, 활성, [그룹 이름…]]}."""
    from django.db.models import Q

    from accounts.models import User

    out = {}
    for user in User.objects.filter(Q(is_staff=True) | Q(is_superuser=True) | Q(groups__isnull=False)).distinct().prefetch_related("groups"):
        out[str(user.pk)] = [user.is_staff, user.is_superuser, user.is_active, sorted(g.name for g in user.groups.all())]
    return out


def snapshot_check():
    """권한 계정의 모습이 지난번과 다른데 그 사이에 권한 변경 기록(priv.change)이 없으면 DB를 직접 고친 것이다. 찾은 수를 돌려준다."""
    from datetime import timedelta

    from applications.models import Setting

    from .models import SecurityEvent

    now_shape = privileged()
    row = Setting.objects.filter(pk=SNAPSHOT_KEY).first()
    found = 0
    if row and isinstance(row.value, dict) and isinstance(row.value.get("users"), dict):
        old_shape = row.value["users"]
        try:
            since = datetime.fromisoformat(row.value.get("at", ""))
        except (TypeError, ValueError):
            since = timezone.now() - timedelta(hours=2)
        explained = set(str(pk) for pk in SecurityEvent.objects.filter(kind="priv.change", at__gte=since - timedelta(minutes=5))
                        .values_list("user_id", flat=True))
        for pk in sorted(set(now_shape) | set(old_shape)):
            if now_shape.get(pk) != old_shape.get(pk) and pk not in explained:
                from accounts.models import User

                record("priv.snapshot", user=User.objects.filter(pk=pk).first(), severity="high", member=int(pk),
                       before=old_shape.get(pk), after=now_shape.get(pk))
                found += 1
    Setting.objects.update_or_create(key=SNAPSHOT_KEY, defaults={"value": {"at": timezone.now().isoformat(), "users": now_shape}})
    return found


def purge(now=None):
    from datetime import timedelta

    from django.conf import settings

    from .models import SecurityEvent

    limit = (now or timezone.now()) - timedelta(days=settings.HPC_AUDIT_DAYS)
    return SecurityEvent.objects.filter(at__lt=limit).delete()[0]
