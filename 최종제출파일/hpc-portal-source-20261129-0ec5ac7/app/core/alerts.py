"""보안 경보(P031 침입 탐지 2단계). 감사 기록(core/audit.py)이 생길 때마다 규칙을 보고, 걸리면 메일을 대기열에 넣는다.

받는 곳: 환경 변수 HPC_ALERT_TO(쉼표로 여러 개)뿐이다. 관리 화면에서는 바꿀 수 없다 — 관리자 계정을 빼앗은 사람이 경보를
다른 곳으로 돌리지 못하게. 비어 있으면 기록만 남고 메일은 가지 않는다.

보내는 길:
- 보통의 경보: 메일 대기열(applications.Mail, kind="security") → 5분 예약 작업이 보낸다. 같은 경보는 시간 창마다 한 통(dedupe),
  경보 전체는 시간당 ALERT_HOUR_MAX통까지. 넘친 것은 세어 두었다가 아침 요약에 적는다.
- 예약 작업이 멈췄다는 경보: 대기열을 쓰면 영영 나가지 않으므로 바로 보낸다(direct). 5분 작업과 1시간 작업이 서로를 본다.
- 아침 요약: 하루 한 통 「이상 없음/확인 필요」. 이 메일이 오지 않으면 앱·예약 작업·메일 가운데 무언가 멈춘 것이다.

메일에 싣는 것: 규칙 이름, 때, 개수, 회원 번호, 가린 IP 범위, 주소(쿼리 없이). 이름·이메일·내용은 싣지 않는다.
"""
import hashlib
import logging
import time
from datetime import datetime, timedelta, timezone as dt_timezone
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

log = logging.getLogger(__name__)
KST = ZoneInfo("Asia/Seoul")
ALERT_HOUR_MAX = 10
DIRECT_EVERY = 6 * 3600
SUMMARY_HOUR = 8   # 아침 요약을 보내는 시각(KST). 1시간 작업이 이 시각을 지난 첫 실행에서 보낸다
SUMMARY_KEY = "sec_daily"
# 규칙의 문턱(운영 자료를 보며 고친다). (세는 창 초, 넘으면 경보인 수)
STAFF_FAIL = (900, 5)        # 담당자 계정을 노린 로그인 실패
ALL_FAIL = (900, 50)         # 전체 로그인 실패
DENIED = (3600, 5)           # 한 회원의 내려받기 거절(남의 신청 열어 보기)
MEMBER_DOWNLOADS = (3600, 30)
STAFF_DOWNLOADS = (3600, 100)
NEW_PLACE_DAYS = 90
RULES = {
    "staff-login-fail": "담당자 계정 로그인 실패가 몰림", "login-fail": "로그인 실패가 몰림", "staff-new-place": "담당자가 새 위치에서 로그인",
    "priv": "권한이 바뀜", "priv-db": "권한이 기록 없이 바뀜(DB 직접 변경 의심)", "staff-password": "담당자 비밀번호가 바뀜",
    "staff-email": "담당자 이메일이 바뀜", "ip-allow": "IP 허용 규칙이 추가됨", "download-denied": "남의 신청 내려받기 시도가 몰림",
    "download-many": "내려받기가 몰림", "fim": "파일 무결성 점검이 기준과 다른 것을 찾음", "cron": "예약 작업이 멈춤",
}


def recipients():
    return [a for a in getattr(settings, "HPC_ALERT_TO", []) if a]


def site_name():
    return urlsplit(settings.HPC_SITE_URL).netloc or "hpc-portal"


def _kst(moment=None):
    return (moment or timezone.now()).astimezone(KST).strftime("%Y-%m-%d %H:%M")


def _body(title, lines):
    return "\n".join([title, "", *lines, "", f"때: {_kst()} (KST)",
                      "확인: 관리 화면의 「보안 감사 기록」과 「HPC 운영 점검」.", "본인이 한 일이면 무시해도 됩니다.",
                      "", "이 메일은 사이트가 자동으로 보냈습니다."])


def raise_alert(rule, lines, *, window=900, key=""):
    """경보 한 건을 받는 곳마다 대기열에 넣는다. 같은 규칙·같은 창에는 한 통. 넣은 수를 돌려준다."""
    from accounts import limits
    from applications import mailer
    from applications.models import Mail

    targets, queued = recipients(), 0
    if not targets:
        return 0
    slot = int(time.time()) // window
    title = RULES.get(rule, rule)
    for address in targets:
        dedupe = f"sec:{rule}:{key}:{slot}:{hashlib.sha256(address.encode()).hexdigest()[:8]}"[:80]
        if Mail.objects.filter(dedupe=dedupe).exists():
            continue
        if not limits.hit("alert-mail", "all", ALERT_HOUR_MAX, 3600):
            limits.hit("alert-suppressed", "all", 10 ** 9, 86400)   # 넘친 수만 센다
            continue
        if mailer.enqueue(Mail.SECURITY, subject=f"[{site_name()} 보안] {title}", body=_body(title, lines), to=address, dedupe=dedupe):
            queued += 1
    return queued


def _over(scope, value, rule):
    """창 안의 횟수가 문턱에 닿았는가(닿은 뒤로는 계속 참 — 같은 창의 경보는 dedupe가 한 통으로 줄인다)."""
    from accounts import limits

    seconds, maximum = rule
    return not limits.hit(scope, value, maximum - 1, seconds)


def _who(row):
    return f"회원 번호 {row.user_id}" if row.user_id else "회원 번호 없음"


def evaluate(row):
    """새 감사 기록 한 줄에 규칙을 댄다."""
    kind, detail = row.kind, row.detail or {}
    place = f"IP 범위 {row.ip_net}" if row.ip_net else "IP 없음"
    if kind == "login.fail":
        if detail.get("staff_target") and _over("sec-staff-fail", "all", STAFF_FAIL):
            raise_alert("staff-login-fail", [f"{STAFF_FAIL[0] // 60}분 안에 {STAFF_FAIL[1]}번 이상.", f"마지막 시도: {place}"])
        if _over("sec-all-fail", "all", ALL_FAIL):
            raise_alert("login-fail", [f"{ALL_FAIL[0] // 60}분 안에 {ALL_FAIL[1]}번 이상.", f"마지막 시도: {place}"], window=3600)
    elif kind == "login.ok" and row.staff:
        from .models import SecurityEvent

        since = row.at - timedelta(days=NEW_PLACE_DAYS)
        seen = SecurityEvent.objects.filter(kind="login.ok", user_id=row.user_id, ip_key=row.ip_key, at__gte=since).exclude(pk=row.pk).exists()
        if not seen:
            raise_alert("staff-new-place", [_who(row), place, f"지난 {NEW_PLACE_DAYS}일 동안 이 위치에서 로그인한 적이 없습니다."],
                        key=f"{row.user_id}:{row.ip_key[:8]}", window=86400)
    elif kind == "priv.change" and row.severity == "high":
        raise_alert("priv", [_who(row), "바뀐 것: " + ", ".join(sorted(str(k) for k in detail))], key=str(row.pk))
    elif kind == "priv.snapshot":
        raise_alert("priv-db", [f"회원 번호 {detail.get('member')}", "권한 변경 기록(관리 화면·코드 경로)이 없는데 권한이 달라졌습니다."], key=str(row.pk))
    elif kind == "password.change" and row.severity == "high":
        raise_alert("staff-password", [_who(row)], key=str(row.user_id), window=3600)
    elif kind == "email.change" and row.severity == "high":
        raise_alert("staff-email", [_who(row)], key=str(row.user_id), window=3600)
    elif kind == "iprule.change" and row.severity == "high":
        raise_alert("ip-allow", ["허용 규칙의 IP는 IP 차단과 IP 단독 잠금에서 빠집니다."], key=str(row.pk))
    elif kind == "download.denied":
        if _over("sec-denied", row.user_id or row.ip_key, DENIED):
            raise_alert("download-denied", [_who(row), place, f"{DENIED[0] // 60}분 안에 {DENIED[1]}번 이상."], key=str(row.user_id), window=3600)
    elif kind == "download.ok":
        rule = STAFF_DOWNLOADS if row.staff else MEMBER_DOWNLOADS
        if _over("sec-downloads", row.user_id or row.ip_key, rule):
            raise_alert("download-many", [_who(row), place, f"{rule[0] // 60}분 안에 {rule[1]}번 이상."], key=str(row.user_id), window=3600)
    elif kind == "fim":
        raise_alert("fim", [f"기준과 다른 것 {detail.get('count')}건.", *[f"- {item}" for item in (detail.get("items") or [])[:10]],
                            "서버에서 「python manage.py hpc_fim --report」로 모두 볼 수 있습니다."],
                    key=str(detail.get("mark", "")), window=6 * 3600)


# ── 예약 작업이 멈췄을 때 ────────────────────────────────────────────────

def direct(rule, lines):
    """대기열을 거치지 않고 바로 보낸다(예약 작업이 멈춘 경우). 같은 규칙은 6시간에 한 번. 보낸 수를 돌려준다."""
    from accounts import limits
    from django.core.mail import send_mail

    targets = recipients()
    if not targets or not limits.hit("alert-direct", rule, 1, DIRECT_EVERY):
        return 0
    title = RULES.get(rule, rule)
    try:
        return send_mail(f"[{site_name()} 보안] {title}", _body(title, lines), settings.DEFAULT_FROM_EMAIL, targets, fail_silently=False)
    except Exception:  # noqa: BLE001 - 경보를 못 보냈다고 예약 작업 단계를 실패로 만들지 않는다
        log.exception("경보 메일을 바로 보내지 못했다: %s", rule)
        return 0


def watch(name):
    """다른 쪽 예약 작업(name: tick 또는 hourly)이 기한을 넘겨 성공하지 못했으면 바로 알린다. 보낸 수를 돌려준다."""
    from applications import ops

    at = ops.last_ok(name)
    if at is None:
        return 0
    age = (datetime.now(dt_timezone.utc) - at).total_seconds()
    if age <= ops.STALE_SECONDS[name]:
        return 0
    return direct("cron", [f"{ops.JOB_LABELS[name]}이 {_kst(at)} 이후 성공하지 못했습니다.",
                           "예약 작업(crontab)이 지워졌거나 계속 실패하고 있습니다. 메일 대기열·첨부 검사·보관이 멈춥니다."])


# ── 아침 요약 ────────────────────────────────────────────────────────────

def summary_due(now=None):
    from applications.models import Setting

    local = (now or timezone.now()).astimezone(KST)
    if local.hour < SUMMARY_HOUR:
        return ""
    day = local.strftime("%Y-%m-%d")
    row = Setting.objects.filter(pk=SUMMARY_KEY).first()
    return "" if row and isinstance(row.value, dict) and row.value.get("day") == day else day


def daily_summary(now=None):
    """하루 한 통의 요약. 보낼 때가 아니거나 받는 곳이 없으면 0."""
    from django.db.models import Count

    from accounts import limits
    from accounts.models import User
    from applications import mailer, ops
    from applications.models import Mail, Setting

    from . import integrity
    from .models import SecurityEvent

    now = now or timezone.now()
    day = summary_due(now)
    targets = recipients()
    if not day or not targets:
        return 0
    since = now - timedelta(hours=24)
    counts = dict(SecurityEvent.objects.filter(at__gte=since).values_list("kind").annotate(n=Count("pk")))
    high = SecurityEvent.objects.filter(at__gte=since, severity="high").count()
    fim = integrity.last()
    stale = [ops.JOB_LABELS[name] for name in ops.STALE_SECONDS
             if (ops.last_ok(name) is None or (datetime.now(dt_timezone.utc) - ops.last_ok(name)).total_seconds() > ops.STALE_SECONDS[name])]
    suppressed = limits.count("alert-suppressed", "all", 86400)
    attention = high + int(fim.get("count") or 0) + len(stale)
    state = "이상 없음" if not attention else f"확인 필요 {attention}건"
    lines = [
        f"지난 24시간: 높음 등급 기록 {high}건",
        "기록 수: " + (", ".join(f"{kind} {n}" for kind, n in sorted(counts.items())) or "없음"),
        f"파일 무결성: {('점검 기록 없음' if not fim else str(fim.get('count', 0)) + '건 · 목록 ' + str(fim.get('manifest', '')) + ' · ' + str(fim.get('at', ''))[:16])}",
        "예약 작업: " + ("기한 안에 성공" if not stale else "멈춤 — " + ", ".join(stale)),
        f"담당자 계정 {User.objects.filter(is_staff=True, is_active=True).count()}개 · 최고 관리자 {User.objects.filter(is_superuser=True, is_active=True).count()}개",
        f"보내지 못하고 줄인 경보: {suppressed}건",
        "", "이 요약이 하루라도 오지 않으면 사이트·예약 작업·메일 가운데 무언가 멈춘 것입니다.",
    ]
    queued = 0
    for address in targets:
        dedupe = f"sec:daily:{day}:{hashlib.sha256(address.encode()).hexdigest()[:8]}"
        if mailer.enqueue(Mail.SECURITY, subject=f"[{site_name()} 보안] {day} {state} · 목록 {fim.get('manifest', '-') or '-'}",
                          body=_body(f"{day} 보안 요약: {state}", lines), to=address, dedupe=dedupe, now=now):
            queued += 1
    Setting.objects.update_or_create(key=SUMMARY_KEY, defaults={"value": {"day": day, "at": now.isoformat()}})
    return queued
