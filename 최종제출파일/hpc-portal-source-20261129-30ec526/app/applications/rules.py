"""이용신청 규칙 가운데 DB를 건드리지 않는 것: 상태·전이 표, 이력 읽기, 정정·철회 판정, 과제 키, 문구.

기준: docs/m0/parts/B-이용신청-심사.md 3·5·6절, 지금 사이트 lab.php·flow.php·app-settings.php·decision-ui.php.
PHP에 직접 적혀 있던 문구는 글자 그대로 옮겼다. 새로 쓴 문구는 NEW_로 시작한다(docs/m3/기록.md 6절).
"""
import hashlib
import re
from datetime import datetime, timedelta

from django.utils import timezone

from core import texts

from . import config

T = texts.text

STATE_KEYS = {
    "draft": "t52296b752eb1223b91b5", "amending": "t8cbe91962728d175f8e0", "submitted": "t89c964d5e39c4da72690",
    "received": "t282ae8d4ec9c92e3b4c6", "review": "t956e824e48c3cceabe71", "committee": "tda0b1d2a00e920ca9863",
    "selected": "te72037deae93fe62f0d6", "rejected": "t2d326bd2009fd4ad9edd", "needs_revision": "t9037a2a179456e84f1bf",
}
STATES = ["draft", "amending", "submitted", "received", "review", "committee", "selected", "rejected",
          "needs_revision", "withdraw_requested", "withdrawn"]
TRANSITIONS = {
    "submitted": ["received", "needs_revision"], "received": ["review", "needs_revision"],
    "review": ["committee", "needs_revision", "rejected"], "committee": ["selected", "rejected", "needs_revision"],
    "needs_revision": [], "selected": [], "rejected": [], "withdraw_requested": ["withdrawn"], "draft": [],
    "withdrawn": [], "amending": [],
}
APPLICANT_EDITABLE = ["draft", "needs_revision", "amending", "submitted"]
SUBMITTABLE = ["draft", "needs_revision", "amending"]
WITHDRAW_STATES = ["submitted", "received", "review", "committee", "amending", "needs_revision"]
RESULT_STATES = ["selected", "rejected"]
# 탈퇴를 막지 않는 상태(parts/A-회원.md 2-5). 그 밖의 상태인 신청이 있으면 탈퇴할 수 없다.
WITHDRAWAL_FREE_STATES = ["draft", "selected", "rejected", "withdrawn"]
DOMAINS = ["농업기초", "식량", "원예", "축산", "식물", "동물", "미생물", "보건", "의료", "기타"]
REASON_STATES = config.REASON_STATES
# 처리 사유 기본 목록(notify.php). 지금 쓰는 목록은 사유·알림 설정에서 읽는다: config.decision_reasons(상태).
REASONS = config.REASON_DEFAULTS
ACCOUNT_MIN, ACCOUNT_MAX = 5, 32
NODES_BASE, NODES_CAP, DISK_CAP, OVER_REASON_MAX = 100, 1000000, 1000000, 500
CONSENT_VERSION = "2027-H1-vf"
USAGE_RULES_VERSION = "2026-11-25-v2"  # 이용 수칙을 운영 지침(훈령 제290호) 기준으로 고쳤다(P017). 앞 판: 2026-10-22-v1
ACTIVE_TEMPLATE = 1  # 양식은 legacy 하나(D036). 신청에는 data["_template_id"]로 판 번호를 적는다.
TEMPLATE_NAME = "기존 2027년 상반기 신청서"
# _official_doc_no·_letter는 공문 기능(P030에서 없앰)이 남긴 예전 자료다. 새로 쓰지 않지만 있던 값은 그대로 잇고 신청인 자료와 섞지 않는다.
STAFF_KEYS = ["_staff", "_official_doc_no", "_letter", "_versions", "_correction"]

# ── 문구(PHP 리터럴 그대로) ─────────────────────────────────────────────
# 알림 메일 꼬리말(mailer.MOCK_LINE)에만 쓴다. 화면 본문의 모의 신청 경고는 2026-11-26 UI 다듬기 1번(P026)에서 지웠다 — 맨 위·맨 아래 고지만 남김.
MOCK_LABEL = "모의 신청 — 실제 접수·승인이 아님"
FEE_NOTE = "유상·무상은 신청 희망 구분이며 최종 적용은 심사 결과와 해당 회차 이용조건에 따릅니다"
NEXT_STEPS = "승인 조건 확인→계정 발급 안내 확인→교육 및 접속 준비→작업 제출 연습"
RETENTION_TEXT = "운영 기준 확정 전 — 자동 삭제 안 함"
RECEIVED_EDIT = ("접수 확인 이후에는 신청 내용을 직접 고칠 수 없습니다. 고칠 내용이 있으면 superfarm@su-pa-fa-mu.com으로 문의해 주세요. "
                 "담당자가 보완 요청을 하면 다시 고칠 수 있습니다.")
ARCHIVE_STARTED = "보관이 시작된 신청은 변경할 수 없습니다."
WITHDRAW_REFUSED = ("진행 중인 본인 신청만 철회하거나 철회를 요청할 수 있습니다. 선정 뒤 이용을 그만두는 일(발급 계정 이용 종료)은 "
                    "신청 철회와 다른 절차이니 Q&A로 문의해 주세요.")
STATE_HELP = {
    "submitted": "제출 완료: 신청서를 사이트에 올린 단계입니다. 아직 담당자가 확인하지 않았습니다(접수 확인 전).",
    "received": "접수 확인: 담당자가 제출 서류를 확인해 심사 대상으로 받은 단계입니다. 선정(이용 승인)이 아닙니다.",
    "review": "전문가 검토: 모의 심사가 진행 중입니다. 결과(선정·미선정)는 아직 정해지지 않았습니다.",
    "committee": "위원회 심의: 모의 심사가 진행 중입니다. 결과(선정·미선정)는 아직 정해지지 않았습니다.",
    "selected": "선정: 모의 심사 결과 선정된 단계입니다. 실제 HPC 계정 발급이나 자원 배정이 아닙니다.",
    "rejected": "미선정: 모의 심사 결과 선정되지 않았습니다.",
    "needs_revision": "보완 요청: 담당자가 보완을 요청했습니다. 고친 뒤 다시 제출해야 심사가 이어집니다.",
    "amending": "수정 중: 고친 내용을 다시 제출해야 접수 절차가 이어집니다.",
    "withdrawn": "철회: 신청인이 철회한 신청입니다.",
    "withdraw_requested": "철회 요청: 신청인이 철회를 요청했습니다. 담당자가 확인하면 철회됩니다(기록은 지우지 않음).",
}
# 새로 쓴 문구
NEW_WITHDRAW_DECLINED_LABEL = "철회 요청 반려"  # F3: 반려 전용 이벤트의 이름표
NEW_PREVIEW_LIMIT = "미리보기 요청이 많습니다. 잠시 뒤 다시 시도해 주세요."
NEW_WITHDRAWN_APPLICANT = "탈퇴자"  # D037·D040: 탈퇴한 신청인 표시(User.display_name과 같은 글자)


def copy(key, fallback, stale="", variables=None):
    """hpc_copy(): 화면 문구를 읽되, 비었거나 예전 규칙이 남은 문구이면 코드 문구를 쓴다. {MB} 같은 바꿔 넣기를 한다."""
    value = T(key)
    if value.strip() == "" or (stale and re.search(stale, value)):
        value = fallback
    for name, replacement in (variables or {}).items():
        value = value.replace(name, replacement)
    return value


def state_labels():
    labels = {k: T(v) for k, v in STATE_KEYS.items()}
    labels["withdraw_requested"] = "철회 요청"
    labels["withdrawn"] = "철회"
    return {k: labels[k] for k in STATES}


def state_label(state):
    return state_labels().get(state, state)


def event_label(kind):
    extra = {"correction_requested": "결과 정정 요청", "correction_declined": "정정 요청 반려", "staff": "담당자 확정 값",
             "cancel_amend": "수정 취소", "withdraw_declined": NEW_WITHDRAW_DECLINED_LABEL}
    labels = state_labels()
    if kind in labels:
        return labels[kind]
    return extra.get(kind, T("tea11c1e2bee2a4ae18f9"))


def upload_size_message():
    return copy("tb4708e0441fec09a96c3",
                "첨부파일은 파일당 {MB}MB 이하로 올려 주세요. 이 크기는 사이트 업로드 설정값이며 기관 기준이 아닙니다.",
                r"[0-9]+\s*MB", {"{MB}": str(config.upload_max_mb())})


def account_rule_text():
    return copy("te7e617a1b957f1a6274d", "희망 계정명은 영문 소문자·숫자·밑줄(_)만 써서 5자 이상으로 입력해 주세요.", r"20\s*자")


def account_help_text():
    return copy("tfb13e426a99ba068a80d",
                "희망 계정명은 사이트 로그인과 별개이며, 영문 소문자·숫자·밑줄(_)만 써서 5자 이상으로 입력합니다. 입력이 통과해도 그 이름으로 "
                "발급된다는 뜻은 아니며, 중복·예약어 확인 뒤 담당자가 발급 계정명을 따로 정합니다. Password는 문서에 “개별통보”로 유지됩니다.",
                r"20\s*자")


def nodes_label():
    """옛 양식(판 1)의 노드 칸 이름. 괄호 설명은 2026-11-26 사이트 보완 4번에서 지웠다(범위·초과 사유 검사는 그대로)."""
    return "노드 수"


def resource_note():
    return copy("t231714362c9de32b15b6",
                "과제번호가 있으면 입력하고, 자체 연구는 과제명에 “과제 없음”을 표시하세요. 노드 수·디스크 용량은 1 이상으로 적습니다. "
                "100노드를 넘게 요청하면 초과 사유를 꼭 적어 주세요. 초과 요청은 자동 승인되지 않고 담당자가 따로 확인합니다.",
                r"100\s*노드\s*초과는\s*별도\s*공문")


def account_error(value):
    value = str(value)
    if len(value.encode("utf-8")) > ACCOUNT_MAX:
        return f"희망 계정명이 너무 깁니다. 입력 한도({ACCOUNT_MAX}자) 안에서 줄여 주세요."
    if not re.match(r"\A[a-z0-9_]{%d,}\Z" % ACCOUNT_MIN, value):
        return account_rule_text()
    return ""


# ── 시각 ───────────────────────────────────────────────────────────────

def stamp(now=None):
    """이력에 적는 시각: 서울 시각 문자열(지금 사이트의 current_time('mysql'))."""
    return timezone.localtime(now or timezone.now()).strftime("%Y-%m-%d %H:%M:%S")


def event(kind, text, user, now=None):
    return {"at": stamp(now), "by": user.pk if user else 0, "type": kind, "text": text}


def event_time(e):
    try:
        return timezone.make_aware(datetime.strptime(str(e.get("at", "")), "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return None


def kst_history(value):
    try:
        return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%d %H:%M") + " KST"
    except ValueError:
        return str(value)


# ── 이력 읽기 ──────────────────────────────────────────────────────────

def last_event(app, kinds):
    kinds = [kinds] if isinstance(kinds, str) else kinds
    for e in reversed(app.history or []):
        if e.get("type") in kinds:
            return e
    return None


def is_purged(app):
    return bool((app.data or {}).get("_purged"))


def deletable(app):
    """한 번도 제출하지 않은 작성 중 신청만 지울 수 있다."""
    if app.state != "draft" or app.receipt:
        return False
    return not any(e.get("type") == "submitted" for e in app.history or [])


def ever_received(app):
    return any(e.get("type") == "received" for e in app.history or [])


def withdraw_mode(app):
    """접수 확인 이력이 없으면 바로 철회('now'), 있으면 철회 요청('request'). 대상 상태가 아니면 ''."""
    if app.state not in WITHDRAW_STATES:
        return ""
    return "request" if ever_received(app) else "now"


def withdraw_prev(app):
    e = last_event(app, "withdraw_requested") or {}
    prev = str(e.get("previous_state", ""))
    return prev if prev in ("submitted", "received", "review", "committee", "needs_revision") else ""


def next_states(app):
    out = list(TRANSITIONS.get(app.state, []))
    if app.state == "withdraw_requested":
        prev = withdraw_prev(app)
        if prev and prev not in out:
            out.append(prev)
    return out


def amend_snapshot(history):
    """수정 전 제출본(가장 최근의 amend_snapshot 이벤트). 옛 「amending」 이벤트 자료의 대비 가지는 옮기지 않았다(기록 4절)."""
    for e in reversed(history):
        if e.get("type") == "amend_snapshot" and "previous_data" in e:
            return e
    return None


def history_trim(history, keep_snapshot):
    """수정 전 사본(previous_data)은 수정 중인 동안의 최신 amend_snapshot 하나에만 남긴다."""
    keep = None
    if keep_snapshot:
        for i, e in enumerate(history):
            if e.get("type") == "amend_snapshot" and "previous_data" in e:
                keep = i
    return [e if i == keep or "previous_data" not in e else {k: v for k, v in e.items() if k != "previous_data"}
            for i, e in enumerate(history)]


CHANGE_LABELS = {"nodes": "노드 수", "disk": "저장 공간", "project": "과제명", "purpose": "사용 목적", "method": "활용 방법",
                 "organization": "소속 기관", "phone": "전화번호", "email": "이메일"}


def _same(a, b):
    return type(a) is type(b) and a == b  # PHP ===


def change_summary(before, after):
    parts = []
    for key, value in after.items():
        if key.startswith("_") or key in ("consented_at", "consent_version") or (key in before and _same(before[key], value)):
            continue
        label = CHANGE_LABELS.get(key, key)
        if key in ("nodes", "disk"):
            parts.append(f'{label} {before.get(key, "")} → {value}')
        else:
            parts.append(f"{label} 변경")
    return "변경 내용: " + ", ".join(parts) if parts else "작성 내용 저장 (항목 변경 없음)"


def latest_decision(app):
    """상세·목록의 「최근 처리」. 그 뒤에 다시 제출했으면 보이지 않는다. F3: 철회 요청 반려 전용 이벤트도 처리로 본다."""
    for e in reversed(app.history or []):
        kind = e.get("type", "")
        if kind == "submitted":
            return None
        if (kind in STATES and kind not in ("draft", "amending")) or kind == "withdraw_declined":
            return e
    return None


# ── 담당자 값·정정·보완 ────────────────────────────────────────────

def carry_staff(data, app):
    """신청인 저장·수정 취소·철회로 내용을 바꿀 때 담당자 값·제출본·정정 요청은 지금 값 그대로 잇는다."""
    if not app:
        return data
    old = app.data or {}
    for key in STAFF_KEYS:
        if key in old:
            data[key] = old[key]
        else:
            data.pop(key, None)
    return data


def staff_values(data):
    saved = data.get("_staff") if isinstance(data, dict) and isinstance(data.get("_staff"), dict) else {}
    return {"alloc_nodes": None, "alloc_disk": None, "fee_final": "", "issued_account": "", **saved}


def over_request(data):
    if not isinstance(data, dict) or "nodes" not in data:
        return False
    try:
        return int(data["nodes"]) > NODES_BASE
    except (TypeError, ValueError):
        return False


def fee_label(value):
    return {"paid": "유상사용", "free": "무상사용", "유상사용 신청": "유상사용", "무상사용 신청": "무상사용"}.get(str(value), str(value))


def correction_pending(app):
    pending = (app.data or {}).get("_correction")
    return pending if isinstance(pending, dict) else None


def correction_open(app, now=None):
    if app.state not in RESULT_STATES or is_purged(app):
        return False
    days = config.app_settings()["correction_days"]
    if days <= 0:
        return True
    e = last_event(app, app.state)
    at = event_time(e) if e else None
    return not at or (now or timezone.now()) <= at + timedelta(days=days)


def correction_targets(app):
    return [s for s in ("selected", "rejected", "review") if s != app.state]


def revision_event(app):
    for e in reversed(app.history or []):
        if e.get("type") == "needs_revision" and not e.get("withdraw_declined"):
            return e
    return None


def revision_return(app):
    e = revision_event(app) or {}
    target = str((e.get("revision") or {}).get("return", ""))
    return target if target in ("submitted", "received", "review", "committee") else "submitted"


def revision_note(app):
    e = revision_event(app)
    if not e:
        return ""
    revision = e.get("revision") or {}
    parts = []
    due = revision.get("due") or ""
    if due != "":
        late = " (기한 지남 — 제출은 받지만 담당자 확인이 필요합니다)" if str(due) < timezone.localdate().isoformat() else ""
        parts.append(f"보완 제출 기한: {due}{late}")
    target = revision_return(app)
    tail = "(접수 확인부터 다시)" if target == "submitted" else "(심사 단계를 처음으로 되돌리지 않음)"
    parts.append(f"다시 제출하면 「{state_label(target)}」 단계로 돌아갑니다{tail}.")
    return " ".join(parts)


def public_data(data):
    return {k: v for k, v in (data or {}).items() if not str(k).startswith("_")}


def version_push(data, at, user):
    """제출할 때마다 그때의 내용(밑줄 키 제외)·시각·바뀐 항목을 data._versions에 쌓는다."""
    versions = data.get("_versions") if isinstance(data.get("_versions"), list) else []
    current = public_data(data)
    previous = versions[-1].get("data") if versions else None
    changed = []
    if isinstance(previous, dict):
        for key in list(dict.fromkeys(list(previous) + list(current))):
            if key != "consented_at" and not (key in previous and key in current and _same(previous[key], current[key])):
                changed.append(key)
    entry = {"n": len(versions) + 1, "at": at, "by": user.pk, "changed": changed, "data": current}
    data["_versions"] = versions + [entry]
    return data, entry


# ── 과제 키(중복 판정) ──────────────────────────────────────────────────

def _norm(value):
    return re.sub(r"[ \t\n\r\f\v 　]+", " ", str(value)).strip(" \t\n\r\0\x0b").lower()


def _is_scalar(value):
    return isinstance(value, (str, int, float))


def app_round(data):
    return re.sub(r"[^A-Za-z0-9_-]", "", str((data or {}).get("_round", "") or "")) or "base"


def app_type(data):
    return str(data.get("account_type", "") or "") if isinstance(data, dict) else ""


def project_key(data):
    """회차 코드|n:과제번호 해시, 과제번호가 없으면 회차 코드|t:과제명 해시. 「과제 없음」과 보관 완료 신청은 키가 없다."""
    if not isinstance(data, dict) or data.get("_purged"):
        return ""
    round_code = app_round(data)
    number = _norm(data["project_no"]) if _is_scalar(data.get("project_no")) else ""
    if number != "":
        return f"{round_code}|n:" + hashlib.sha256(number.encode("utf-8")).hexdigest()[:40]
    name = _norm(data["project"]) if _is_scalar(data.get("project")) else ""
    compact = name.replace(" ", "")
    if compact in ("", "과제없음"):
        return ""
    return f"{round_code}|t:" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:40]
