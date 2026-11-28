"""신청 운영 설정, 접수 회차, 사유·알림 설정, 일괄 메일 설정.

지금 사이트 app-settings.php·intake-round.php·notify.php·bulk-mail.php의 설정 읽기와 저장 검사를 옮긴 것이다.
운영에는 네 옵션이 모두 없어 코드 기본값으로 돈다(docs/m0/live/운영조회-20261123.md). 여기서도 Setting 행이 없으면 기본값이다:
접수 확인 메일 꺼짐, 묶음 알림 꺼짐·받는 주소 없음, 일괄 메일 꺼짐, 회차 없음, 사유 목록은 코드 기본값.
화면은 /manage/hpc/…(manage_views.py). 저장할 때마다 변경 기록(SettingLog)을 남기고 설정마다 최근 30건만 둔다.
"""
import re
from datetime import datetime

from django.utils import timezone

from accounts.errors import Refused

from . import sanitize
from .models import Setting, SettingLog

ACCOUNT_TYPES = ["운영자", "전용", "공동활용"]
UPLOAD_MB_DEFAULT = 10
UPLOAD_MB_CAP = 10  # 기능 목록 Q3: 올리기 한도는 검사 한도(10MB) 이하로만 설정할 수 있다(지금 사이트는 100까지 받았다)
USAGE_PERIOD_DEFAULT = "2027. 1. 1. ~ 2027. 6. 30."


def _row(key):
    row = Setting.objects.filter(pk=key).first()
    return row.value if row and isinstance(row.value, dict) else None


def defaults():
    return {"upload_mb": UPLOAD_MB_DEFAULT, "demo_receipt": True, "correction_days": 0, "round_limit": 0, "site_purge": False,
            "notice_log_days": 0, "bulk_mask_days": 0}


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def app_settings():
    base = defaults()
    saved = _row("app_settings") or {}
    out = {**base, **{k: v for k, v in saved.items() if k in base}}
    mb = _int(out["upload_mb"])
    out["upload_mb"] = UPLOAD_MB_DEFAULT if mb < 1 or mb > UPLOAD_MB_CAP else mb
    out["demo_receipt"] = bool(out["demo_receipt"])
    out["site_purge"] = bool(out["site_purge"])
    for key, top in (("correction_days", 3650), ("round_limit", 100), ("notice_log_days", 3650), ("bulk_mask_days", 3650)):
        value = _int(out[key])
        out[key] = 0 if value < 0 or value > top else value
    out.pop("letter_types", None)  # P030: 공문 기능을 없앴다. 예전에 저장된 값은 읽지 않는다
    return out


def upload_max_mb():
    return app_settings()["upload_mb"]


def upload_max_bytes():
    return upload_max_mb() * 1024 * 1024


# ── 접수 회차 ──────────────────────────────────────────────────────────

def current_round():
    """회차 설정. 없거나 필수 값이 하나라도 비면 「회차 없음」(None): 늘 접수, 사용기간은 고정 문구, 회차 코드 base."""
    r = _row("intake_round")
    if not r:
        return None
    for key in ("id", "name", "start", "end", "use_start", "use_end", "year"):
        if not r.get(key):
            return None
    return r


def round_id():
    r = current_round()
    return str(r["id"]) if r else "base"


def _round_dt(value):
    try:
        return timezone.make_aware(datetime.strptime(str(value), "%Y-%m-%d %H:%M"))
    except ValueError:
        return None


def _date_text(ymd):
    try:
        d = datetime.strptime(str(ymd), "%Y-%m-%d")
    except ValueError:
        return ""
    return f"{d.year}. {d.month}. {d.day}."


def _datetime_text(value):
    d = _round_dt(value)
    return f"{d.year}. {d.month}. {d.day}. {d:%H:%M}" if d else ""


def usage_period_text():
    r = current_round()
    return f'{_date_text(r["use_start"])} ~ {_date_text(r["use_end"])}' if r else USAGE_PERIOD_DEFAULT


def app_usage_period(data):
    for key in ("_usage_period", "period"):
        value = data.get(key)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool) and str(value).strip() != "":
            return str(value)
    return USAGE_PERIOD_DEFAULT


def intake_open(now=None):
    """접수는 회차를 설정해야 열린다(P009). 회차가 없으면 닫힘이다."""
    r = current_round()
    if not r:
        return False
    now = now or timezone.now()
    start, end = _round_dt(r["start"]), _round_dt(r["end"])
    # 지금 사이트는 초 단위 시각으로 견준다: 시작 분의 0초부터 마감 분의 0초까지(양 끝 포함).
    return bool(start and end and start <= now.replace(microsecond=0) <= end)


def intake_window_text():
    r = current_round()
    return f'{_datetime_text(r["start"])} ~ {_datetime_text(r["end"])}' if r else ""


# 새로 쓴 문구(docs/m5/기록-P007-P009.md): 회차가 아예 없을 때는 기간을 적을 수 없다.
NEW_INTAKE_NO_ROUND = "지금은 접수 기간이 아닙니다. 접수 기간이 정해지면 다시 신청해 주세요."


def intake_closed_message():
    if not current_round():
        return NEW_INTAKE_NO_ROUND
    return f"지금은 접수 기간이 아닙니다(접수 기간: {intake_window_text()}). 접수 기간에 다시 신청해 주세요."


def round_stamp(data, app=None):
    """한 번도 제출하지 않은 신청은 저장·첫 제출 때마다 지금 회차를 다시 적고, 접수번호가 생긴 뒤에는 처음 값을 유지한다.

    회차 설정이 없을 때 저장한 작성 중 신청도 앞서 적힌 회차 표시를 그대로 둔다(P009: 그 회차가 끝나면 지울 신청이라는 표시다).
    """
    old = (app.data or {}) if app else {}
    r = current_round()
    if app and (app.receipt or not r):
        for key in ("_round", "_usage_period"):
            if key in old:
                data[key] = old[key]
            else:
                data.pop(key, None)
        return data
    data.pop("_round", None)
    data.pop("_usage_period", None)
    if r:
        data["_round"] = str(r["id"])
        data["_usage_period"] = usage_period_text()
    return data


def receipt_year():
    r = current_round()
    return str(_int(r["year"])) if r else str(timezone.localdate().year)


# ── 저장과 변경 기록 ────────────────────────────────────────────────────

LOG_KEEP = 30


def _store(key, value, user, entry):
    """설정 한 행을 쓰고 변경 기록을 남긴다(설정마다 최근 30건)."""
    if value is None:
        Setting.objects.filter(pk=key).delete()
    else:
        Setting.objects.update_or_create(key=key, defaults={"value": value})
    SettingLog.objects.create(key=key, at=timezone.now(), by=user if user and user.pk else None, entry=entry)
    old = list(SettingLog.objects.filter(key=key).order_by("-pk").values_list("pk", flat=True)[LOG_KEEP:])
    if old:
        SettingLog.objects.filter(pk__in=old).delete()


def _post(post, key):
    value = post.get(key, "")
    return value.strip() if isinstance(value, str) else ""


def _post_list(post, key):
    if hasattr(post, "getlist"):
        return [v for v in post.getlist(key + "[]") + post.getlist(key) if isinstance(v, str)]
    value = post.get(key + "[]", post.get(key, []))
    return [v for v in value if isinstance(v, str)] if isinstance(value, (list, tuple)) else []


def save_app_settings(post, user):
    """신청 운영 설정 저장(admin_post_hpc_app_settings). 첨부 한도만 1~10MB로 좁혔다(Q3)."""
    mb = _post(post, "upload_mb")
    if not sanitize.is_digits(mb) or int(mb) < 1 or int(mb) > UPLOAD_MB_CAP:
        raise Refused(f"첨부 크기 한도는 1~{UPLOAD_MB_CAP}(MB) 사이의 정수로 적어 주세요.")

    def number(key, top, label):
        value = _post(post, key)
        if value == "":
            return 0
        if not sanitize.is_digits(value) or int(value) > top:
            raise Refused(f"{label}은(는) 0~{top} 사이의 정수로 적어 주세요(0 = 끔·제한 없음).")
        return int(value)

    old = app_settings()
    new = {"upload_mb": int(mb), "demo_receipt": _post(post, "demo_receipt") == "1",
           "correction_days": number("correction_days", 3650, "결과 정정 요청 기간"),
           "round_limit": number("round_limit", 100, "회차당 신청 건수 한도"), "site_purge": _post(post, "site_purge") == "1",
           "notice_log_days": number("notice_log_days", 3650, "알림 기록 정리 기간"),
           "bulk_mask_days": number("bulk_mask_days", 3650, "일괄 메일 받는 사람 가림 기간")}
    _store("app_settings", new, user, {"old": old, "new": new})
    return new


# ── 접수 회차 저장·해제 ─────────────────────────────────────────────────

def raw_round():
    return _row("intake_round") or {}


def _strict(value, fmt):
    try:
        return datetime.strptime(value, fmt).strftime(fmt) == value
    except ValueError:
        return False


def save_round(post, user):
    """접수 기간 저장(hpc_round_from_post). 회차 코드는 「새 회차로 시작」을 고를 때만 새로 만든다."""
    current = raw_round()
    name = sanitize.text_field(_post(post, "round_name"))
    if name == "" or len(name) > 60:
        raise Refused("회차 이름을 60자 이내로 입력해 주세요. 예: 2027년 상반기")

    def moment(key, label):
        value = _post(post, key).replace("T", " ")
        if not _strict(value, "%Y-%m-%d %H:%M"):
            raise Refused(f"{label}을(를) 날짜와 시각으로 입력해 주세요.")
        return value

    def day(key, label):
        value = _post(post, key)
        if not _strict(value, "%Y-%m-%d"):
            raise Refused(f"{label}을(를) 날짜로 입력해 주세요.")
        return value

    start, end = moment("intake_start", "접수 시작"), moment("intake_end", "접수 마감")
    if _round_dt(end) <= _round_dt(start):
        raise Refused("접수 마감은 접수 시작보다 뒤여야 합니다.")
    use_start, use_end = day("use_start", "사용 시작일"), day("use_end", "사용 종료일")
    if use_end < use_start:
        raise Refused("사용 종료일은 사용 시작일과 같거나 뒤여야 합니다.")
    year = _post(post, "year")
    if not sanitize.is_digits(year) or int(year) < 2000 or int(year) > 2100:
        raise Refused("사용 연도(접수번호 연도)를 네 자리 숫자로 입력해 주세요.")
    url = _post(post, "notice_url")
    if url != "" and (not re.match(r"\Ahttps?://[^\s]+\Z", url, re.I) or len(url) > 500):
        raise Refused("공식 안내 링크는 http:// 또는 https://로 시작하는 500자 이내 주소로 적어 주세요.")
    if _post(post, "new_round") == "1":
        code = "r" + timezone.localtime().strftime("%Y%m%d%H%M%S")
    else:
        code = str(current.get("id") or "base")
    new = {"id": code, "name": name, "start": start, "end": end, "use_start": use_start, "use_end": use_end,
           "year": int(year), "notice_url": url, "updated": int(timezone.now().timestamp()), "updated_by": user.pk if user else 0}
    _store("intake_round", new, user, {"op": "save", "round": new})
    return new


def clear_round(post, user):
    if _post(post, "confirm_clear") != "1":
        raise Refused("회차 설정 해제 확인란에 체크해 주세요.")
    _store("intake_round", None, user, {"op": "clear", "previous": raw_round() or None})


def round_log():
    return [row.entry for row in SettingLog.objects.filter(key="intake_round").order_by("pk")]


# ── 사유·알림 설정(notify.php) ──────────────────────────────────────────

REASON_STATES = ["needs_revision", "rejected"]
REASON_DEFAULTS = {
    "needs_revision": ["서명·날인 누락", "신청서 항목 기재 오류·누락", "자원 요구량 근거 부족",
                       "과제 정보 확인 필요", "기타"],
    "rejected": ["자원 여건 부족", "과제 적합성 미흡", "동일 과제 중복 신청", "기타"],
}
TIME_RE = re.compile(r"\A([01][0-9]|2[0-3]):[0-5][0-9]\Z")


def notify_defaults():
    return {"reasons": {k: list(v) for k, v in REASON_DEFAULTS.items()}, "receipt_mail": False, "digest": False, "digest_to": [],
            "digest_time": "09:00"}


def reason_list_clean(values):
    """「기타」는 늘 목록 끝에 둔다(지워도 다시 붙는다). 빈 줄·중복은 뺀다."""
    out = []
    for value in values if isinstance(values, (list, tuple)) else []:
        value = sanitize.text_field(str(value))
        if value != "" and value != "기타" and value not in out:
            out.append(value)
    return out + ["기타"]


def notify_settings():
    base = notify_defaults()
    saved = _row("notify_settings") or {}
    out = {**base, **{k: v for k, v in saved.items() if k in base}}
    reasons = out["reasons"] if isinstance(out["reasons"], dict) else {}
    out["reasons"] = {state: reason_list_clean(reasons[state] if isinstance(reasons.get(state), list) else base["reasons"][state])
                      for state in REASON_STATES}
    out["receipt_mail"] = bool(out["receipt_mail"])
    out["digest"] = bool(out["digest"])
    addresses = out["digest_to"] if isinstance(out["digest_to"], list) else []
    out["digest_to"] = [a for a in addresses if isinstance(a, str) and sanitize.is_email(a)]
    if not TIME_RE.match(str(out["digest_time"])):
        out["digest_time"] = "09:00"
    return out


def decision_reasons(state):
    return notify_settings()["reasons"].get(state, [])


def save_notify_settings(post, user):
    """사유·알림 설정 저장(hpc_notify_settings_from_post + admin_post_hpc_notify_settings)."""
    old = notify_settings()
    new = {**old, "reasons": dict(old["reasons"])}
    labels = {"needs_revision": "보완 요청", "rejected": "미선정"}
    for state in REASON_STATES:
        lines = []
        for line in re.split(r"\r\n|[\n\r\x0b\x0c\x85  ]", _post(post, "reasons_" + state)):
            value = sanitize.text_field(line)
            if value == "":
                continue
            if len(value) > 60:
                raise Refused(f"{labels[state]} 사유는 한 줄에 60자 이내로 적어 주세요: {value[:20]}…")
            lines.append(value)
        cleaned = reason_list_clean(lines)
        if len(cleaned) > 20:
            raise Refused(f"{labels[state]} 사유는 「기타」를 빼고 19개까지 둘 수 있습니다.")
        new["reasons"][state] = cleaned
    to = []
    for address in [a for a in re.split(r"[\s,;]+", _post(post, "digest_to")) if a != ""]:
        if not sanitize.is_email(address):
            raise Refused("받는 주소 형식을 확인해 주세요. 주소는 한 줄에 하나씩(또는 쉼표로 나눠) 적습니다.")
        if address.lower() not in [a.lower() for a in to]:
            to.append(address)
    if not to and _post(post, "digest") == "1":
        raise Refused("담당자 묶음 알림을 켜려면 받는 주소를 하나 이상 적어 주세요.")
    if len(to) > 10:
        raise Refused("받는 주소는 10개까지 적을 수 있습니다.")
    when = _post(post, "digest_time")
    if not TIME_RE.match(when):
        raise Refused("보내는 시각을 00:00~23:59 형식(예: 09:00)으로 적어 주세요.")
    new.update(digest_to=to, digest_time=when, receipt_mail=_post(post, "receipt_mail") == "1", digest=_post(post, "digest") == "1")
    # 묶음 알림을 처음 켜면 그때부터 들어온 제출만 센다(켜기 전 신청이 첫 알림에 몰려 나가지 않게).
    if new["digest"] and not old["digest"]:
        set_digest_cursor(timezone.now())
    _store("notify_settings", new, user, {"receipt_mail": new["receipt_mail"], "digest": new["digest"], "digest_to": new["digest_to"],
                                           "digest_time": new["digest_time"], "reasons_changed": new["reasons"] != old["reasons"]})
    return new


def digest_cursor():
    """묶음 알림의 기준 시각(지난번에 보낸 묶음이 센 끝 시각). 없으면 None."""
    row = _row("digest_cursor")
    try:
        return datetime.fromtimestamp(float(row["at"]), tz=timezone.get_default_timezone()) if row else None
    except (KeyError, TypeError, ValueError, OSError):
        return None


def set_digest_cursor(moment):
    Setting.objects.update_or_create(key="digest_cursor", defaults={"value": {"at": moment.timestamp()}})


# ── 일괄 메일 설정(bulk-mail.php) ───────────────────────────────────────

def bulk_settings():
    saved = _row("bulk_settings") or {}
    cap = _int(saved.get("per_hour", 100))
    return {"enabled": bool(saved.get("enabled")), "per_hour": 1 if cap < 1 else (500 if cap > 500 else cap)}


def save_bulk_settings(post, user):
    cap = _post(post, "per_hour")
    if not sanitize.is_digits(cap) or int(cap) < 1 or int(cap) > 500:
        raise Refused("시간당 최대 발송 수는 1~500 사이 숫자로 적어 주세요.")
    new = {"enabled": _post(post, "enabled") == "1", "per_hour": int(cap)}
    _store("bulk_settings", new, user, dict(new))
    return new


# ── 신청서 보관 스위치(M5) ───────────────────────────────────────────────

def archive_settings():
    """내보내기 스위치(지금 사이트의 옵션 hpc_archive_export). 기본 켜짐(운영값과 같다).

    삭제 스위치는 신청 운영 설정의 site_purge 하나다(기본 꺼짐). 지금 사이트의 두 겹 스위치(hpc_archive_purge + site_purge)를 하나로 합쳤다.
    """
    row = _row("archive_settings")
    return {"export": bool(row.get("export", True)) if isinstance(row, dict) else True}


def save_archive_switches(post, user):
    """신청서 보관 화면의 스위치 저장: 내보내기와 삭제(= 신청 운영 설정의 「결과 뒤 사이트 자동 삭제」)."""
    export = _post(post, "export") == "1"
    purge = _post(post, "site_purge") == "1"
    old = archive_settings()
    if old["export"] != export or not Setting.objects.filter(pk="archive_settings").exists():
        _store("archive_settings", {"export": export}, user, {"old": old, "new": {"export": export}})
    current = app_settings()
    if current["site_purge"] != purge:
        _store("app_settings", {**current, "site_purge": purge}, user, {"old": current, "new": {**current, "site_purge": purge}})
    return {"export": export, "site_purge": purge}
