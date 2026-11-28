"""신청서 입력 검사. 지금 사이트 lab.php hpc_validate()(legacy 양식)와, 미리보기가 쓰는 templates.php hpc_schema_validate().

검사 순서와 문구는 PHP와 같다. inp는 입력 읽개(service.Input): inp(key) = 앞뒤 공백을 뗀 글자, inp.list(key) = 목록.
"""
import re
from datetime import date

from accounts.errors import Refused

from . import config, rules, sanitize
from .rules import T

LIMITS = {"organization": 100, "department": 100, "position": 50, "name": 40, "email": 120, "phone": 30, "project": 160,
          "project_no": 60, "purpose": 400, "method": 1500, "programs": 200, "account1": 200, "account2": 200,
          "approver": 40}
OVER_REASON_REQUIRED = ("100노드를 넘게 요청하려면 「100노드 초과 사유」를 적어 주세요. 초과 요청은 자동 승인되지 않고 담당자가 따로 확인합니다.")


def phone_parts(inp, strict=False):
    parts = [inp("phone_%d" % i) for i in (1, 2, 3)]
    if strict and not (re.match(r"\A[0-9]{2,4}\Z", parts[0]) and re.match(r"\A[0-9]{3,4}\Z", parts[1])
                       and re.match(r"\A[0-9]{4}\Z", parts[2])):
        raise Refused(T("t08a6ffce207f3373a2d9"))
    return "" if "".join(parts) == "" else "-".join(parts)


def valid_date(value):
    if not re.match(r"\A\d{4}-\d{2}-\d{2}\Z", value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def over_reason(nodes, raw):
    """100노드 초과 사유. 100 이하이면 저장하지 않는다(None)."""
    if int(nodes) <= rules.NODES_BASE:
        return None
    reason = sanitize.textarea_field(sanitize.trim(str(raw)))
    if reason == "":
        raise Refused(OVER_REASON_REQUIRED)
    if len(reason) > rules.OVER_REASON_MAX:
        raise Refused(f"100노드 초과 사유는 {rules.OVER_REASON_MAX}자 이내로 적어 주세요.")
    return reason


def validate(inp):
    """legacy 양식의 고정 항목 검사. 통과하면 저장할 내용(dict, 키 순서는 PHP와 같다)."""
    phone = phone_parts(inp, True) if inp.has("phone_1") else None
    d = {}
    for key, top in LIMITS.items():
        raw = phone if key == "phone" and phone is not None else inp(key)
        d[key] = sanitize.textarea_field(raw)
        if (d[key] == "" and key != "project_no") or len(d[key]) > top:
            raise Refused(T("tbae8193edf85f6b6ab6d") + key)
    d["account_type"] = inp("account_type")
    if d["account_type"] not in config.ACCOUNT_TYPES:
        raise Refused(T("tb3c179509209b7000637"))
    if not sanitize.is_email(d["email"]):
        raise Refused(T("ta60c19afae9625a6ac94"))
    if not re.match(r"\A[0-9+() -]{7,30}\Z", d["phone"]):
        raise Refused(T("tac742591c6e24dac9602"))
    for key in ("account1", "account2"):
        error = rules.account_error(d[key])
        if error:
            raise Refused(error)
    if d["account1"] == d["account2"]:
        raise Refused(T("t588ca529a640186197d3"))
    for key, top in (("nodes", rules.NODES_CAP), ("disk", rules.DISK_CAP)):
        raw = inp(key)
        if not sanitize.is_digits(raw) or int(raw) < 1 or int(raw) > top:
            raise Refused(("노드 수" if key == "nodes" else "디스크 용량") + "는 1 이상의 정수로 적어 주세요.")
        d[key] = int(raw)
    reason = over_reason(d["nodes"], inp("nodes_over_reason"))
    if reason is not None:
        d["nodes_over_reason"] = reason
    chosen = [sanitize.text_field(v) for v in inp.list("domains")]
    d["domains"] = [v for v in rules.DOMAINS if v in chosen]
    if not d["domains"]:
        raise Refused(T("t52142612c5cba41587d1"))
    d["fee"] = inp("fee")
    if d["fee"] not in ("paid", "free"):
        raise Refused(T("t0b0f93c8ae3aa070d3b7"))
    if inp("privacy") != "1" or inp("security") != "1":
        raise Refused(T("td8b60eab859d67f54433"))
    d["privacy"] = True
    d["security"] = True
    d["consent_version"] = rules.CONSENT_VERSION
    d["consented_at"] = rules.stamp()
    day = inp("date")
    if not valid_date(day):
        raise Refused(T("t4d583d5790a32bedb825"))
    d["date"] = day
    return d





# ── 미리보기용: 양식 1(legacy)의 기본 항목 목록을 필수 검사 없이 확인한다(editor.php wp_ajax_hpc_live_preview) ──
# (항목, 이름, 종류, 최대)
PREVIEW_FIELDS = [
    ("organization", "소속기관", "text", 200), ("department", "부서", "text", 200), ("position", "직급", "text", 200),
    ("name", "신청인 성명", "text", 200), ("email", "이메일", "email", 200), ("phone", "전화번호", "text", 200),
    ("domains", "업무분야", "multicheck", 200), ("project", "과제명", "text", 200), ("project_no", "과제번호", "text", 200),
    ("purpose", "연구 목적", "textarea", 1500), ("method", "수행내용 및 방법", "textarea", 1500),
    ("period", "사용기간", "fixed", 200), ("nodes", "노드 수", "number", 100), ("disk", "디스크 용량", "number", 1000000),
    ("programs", "이용 프로그램", "text", 200), ("account1", "희망 계정명 1안", "text", 200),
    ("account2", "희망 계정명 2안", "text", 200), ("privacy", "개인정보 안내 확인 및 동의", "checkbox", 200),
    ("security", "보안 서약 확인 및 동의", "checkbox", 200), ("date", "작성일", "date", 200),
    ("signer", "신청인 이름 (날인란)", "text", 200), ("approver", "확인자·부서장 이름", "text", 200),
    ("fee", "사용료 구분", "select", 200),
]


def preview_data(inp, today):
    """저장하지 않은 입력으로 문서에 넣을 내용을 만든다. 필수 검사는 하지 않고 형식만 본다."""
    d = {}
    length = 0
    for key, label, kind, top in PREVIEW_FIELDS:
        if kind == "fixed":
            value = config.usage_period_text()
        elif kind == "multicheck":
            value = []
            for item in inp.list(key):
                if item not in rules.DOMAINS:
                    raise Refused(f"{label}: 허용되지 않는 선택입니다.")
                if item not in value:
                    value.append(item)
        elif kind == "checkbox":
            value = inp.raw(key) == "1"
        else:
            value = sanitize.textarea_field(inp(key))
            if value != "":
                if kind == "number":
                    limit = rules.NODES_CAP if key == "nodes" else top
                    if not sanitize.is_digits(value) or int(value) > limit or int(value) < 1:
                        raise Refused(f"{label}: 1~{limit} 범위의 정수를 입력하세요.")
                    value = int(value)
                elif len(value) > top:
                    raise Refused(f"{label}: 글자 수를 줄여 주세요.")
                if key in ("account1", "account2"):
                    error = rules.account_error(value)
                    if error:
                        raise Refused(f"{label}: {error}")
                if kind == "email" and not sanitize.is_email(value):
                    raise Refused(f"{label}: 이메일을 확인해 주세요.")
                if kind == "date" and not valid_date(value):
                    raise Refused(f"{label}: 날짜를 확인해 주세요.")
                if kind == "select" and value not in ("paid", "free"):
                    raise Refused(f"{label}: 선택지를 확인해 주세요.")
        length += len("".join(value) if isinstance(value, list) else ("1" if value is True else "" if value is False else str(value)))
        d[key] = value
    if d["account1"] != "" and d["account1"] == d["account2"]:
        raise Refused("희망 계정명 2안은 1안과 다르게 입력해 주세요.")
    if isinstance(d["nodes"], int):
        reason = over_reason(d["nodes"], inp("nodes_over_reason"))
        if reason is not None:
            d["nodes_over_reason"] = reason
            length += len(reason)
    if length > 12000:
        raise Refused("전체 입력 내용은 12,000자 이하로 작성해 주세요.")
    d["phone"] = phone_parts(inp) if inp.has("phone_1") else d.get("phone", "")
    kind = inp.raw("account_type")
    d["account_type"] = kind if kind in config.ACCOUNT_TYPES else ""
    d["date"] = d["date"] or today
    return d


# ── mapped 판(판 2부터, 결정 P018): 판의 schema에 적힌 항목대로 검사한다 ─────────────────────────
NEW_CONSENT_REQUIRED = "개인정보취급과 보안 서약에 모두 「동의」해야 신청할 수 있습니다. 「미동의」로는 저장되지 않습니다."
NEW_PERIOD_ORDER = "사용 기간의 종료일은 시작일과 같거나 그 뒤여야 합니다."


def period_limits():
    """접수 회차의 사용 기간(시작일, 종료일). 회차가 없으면 (None, None)."""
    r = config.current_round()
    if not r:
        return None, None
    start, end = str(r["use_start"]), str(r["use_end"])
    return (start, end) if valid_date(start) and valid_date(end) else (None, None)


def period_range_message():
    start, end = period_limits()
    return f"사용 기간은 접수 회차의 사용 기간({config.usage_period_text()}) 안에서 적어 주세요." if start and end else ""


def validate_mapped(inp, template, strict=True, today=""):
    """mapped 판의 입력 검사. strict=False는 미리보기용: 빈 칸은 그대로 두고 형식만 본다.
    통과하면 저장할 내용(키 순서는 schema의 항목 순서). 뜻이 정해진 항목(계정명·노드·기간 등)의 규칙은 판 1과 같다."""
    from . import formtpl

    d = {}
    for spec in formtpl.fields(template):
        key, kind, label = spec.get("key"), spec.get("type"), str(spec.get("label") or spec.get("key"))
        required = bool(spec.get("required")) and strict
        top = int(spec.get("max") or 200)
        if kind == "radio":
            value = inp.raw(key) if inp.raw(key) in formtpl.options(template, key) else ""
            if value == "" and required:
                raise Refused(f"{label}: 하나를 선택해 주세요.")
            d[key] = value
        elif kind == "multicheck":
            chosen = [sanitize.text_field(v) for v in inp.list(key)]
            d[key] = [v for v in formtpl.options(template, key) if v in chosen]
            if not d[key] and required:
                raise Refused(f"{label}: 하나 이상 선택해 주세요.")
        elif kind == "phone":
            value = phone_parts(inp, strict) if inp.has("phone_1") else sanitize.textarea_field(inp(key))
            if value != "" and not re.match(r"\A[0-9+() -]{7,30}\Z", value):
                raise Refused(T("tac742591c6e24dac9602"))
            if value == "" and required:
                raise Refused(f"{label}: 입력해 주세요.")
            d[key] = value
        elif kind == "period":
            start, end = inp("period_start"), inp("period_end")
            for value in (start, end):
                if value != "" and not valid_date(value):
                    raise Refused(f"{label}: 날짜를 확인해 주세요.")
            if (start == "" or end == "") and required:
                raise Refused(f"{label}: 시작일과 종료일을 적어 주세요.")
            if start and end:
                if start > end:
                    raise Refused(NEW_PERIOD_ORDER)
                low, high = period_limits()
                if low and high and (start < low or end > high):  # 회차의 사용 기간을 넘을 수 없다
                    raise Refused(period_range_message())
            d["period_start"], d["period_end"] = start, end
        elif kind in ("nodes", "disk"):
            raw = inp(key)
            limit = rules.NODES_CAP if kind == "nodes" else rules.DISK_CAP
            if raw == "" and not required:
                d[key] = ""
            elif not sanitize.is_digits(raw) or int(raw) < 1 or int(raw) > limit:
                raise Refused(f"{label}: 1 이상의 정수로 적어 주세요.")
            else:
                d[key] = int(raw)
            if kind == "nodes" and isinstance(d[key], int):
                reason = over_reason(d[key], inp("nodes_over_reason"))
                if reason is not None:
                    d["nodes_over_reason"] = reason
            if kind == "disk":
                units = [str(u) for u in spec.get("units") or ["GB"]]
                unit = inp.raw("disk_unit")
                d["disk_unit"] = unit if unit in units else units[0]
        elif kind == "consent":
            raw = inp.raw(key)
            d[key] = True if raw == "1" else False if raw == "0" else None
            if required and d[key] is not True:
                raise Refused(NEW_CONSENT_REQUIRED)
        elif kind == "date":
            value = inp(key) or (today if not strict else "")
            if value == "" and not required:
                d[key] = ""
            elif not valid_date(value):
                raise Refused(T("t4d583d5790a32bedb825"))
            else:
                d[key] = value
        else:  # text, textarea, email, account
            value = sanitize.textarea_field(inp(key))
            if value == "" and required:
                raise Refused(f"{label}: 입력해 주세요.")
            if len(value) > (rules.ACCOUNT_MAX if kind == "account" else top):
                raise Refused(f"{label}: 글자 수를 줄여 주세요({top}자 이내).")
            if value != "":
                if kind == "email" and not sanitize.is_email(value):
                    raise Refused(T("ta60c19afae9625a6ac94"))
                if kind == "account":
                    error = rules.account_error(value)
                    if error:
                        raise Refused(error)
            d[key] = value
    if d.get("account1") and d.get("account1") == d.get("account2"):
        raise Refused(T("t588ca529a640186197d3"))
    if strict:
        d["consent_version"] = rules.CONSENT_VERSION
        d["consented_at"] = rules.stamp()
    elif sum(len("".join(v) if isinstance(v, list) else str(v)) for v in d.values() if v not in (None, True, False)) > 12000:
        raise Refused("전체 입력 내용은 12,000자 이하로 작성해 주세요.")
    return d
