"""신청서 양식의 판 관리(결정 P018). 옛 사이트의 templates.php(양식 관리)를 가볍게 되살린 것이다.

- 판 1: 「기존 2027년 상반기 신청서」(legacy). 옛 PHP와 바이트까지 같은 문서를 내는 hwpx.fill_hwpx가 채운다. 고칠 수 없다.
- 판 2: 「[별지 제5호 서식] 초고성능컴퓨터 사용자 계정 신청서」(mapped). 판 1 파일을 고쳐 만든 HWPX(tools/build_template_v2.py)와
  아래 SCHEMA_V2(입력 항목·문구·표의 칸 좌표)로 채운다(mapped.py).
- 신청은 data["_template_id"]로 자기 판을 가리킨다. 새 신청은 「새 신청에 쓰는 판」(is_active) 하나를 쓴다.
- 게시된 판은 고치지 않는다. 복제 → 초안 편집 → 시험 출력 → 활성화(관리 화면 /manage/hpc/templates/, manage_templates.py).

schema(mapped 판)의 모양:
  {"form_no": 머리 문구, "title": 제목,
   "fields": [{"key", "type", "label", "required", "max", "help", "section", "options", "units", "text"} …],   입력 화면의 순서 그대로
   "notice_tables": [쪽 뒤 안내 표의 번호 …],     웹 확인 영역에 그대로 보여 줄 문서의 표(개인정보 안내, 제18조·제21조)
   "doc": {"table": 신청 표 번호, "rows": 행 수, "cols": 열 수, "cells": [{"cell": [행, 열], "kind", …} …]}}
  type: radio / text / email / phone / multicheck / textarea / period / nodes / disk / account / consent / date
  cells.kind: text(template의 {항목}을 값으로 바꿈) / choice(□·■ 한 줄에 하나) / multi(□·■ 여러 개) / consent(동의·미동의) / sign(작성일·서명 줄)
항목 key는 뜻이 정해져 있다(account1·nodes·period 등 — 검사 규칙이 key를 본다). 새 항목은 type "text"와 "x_"로 시작하는 key로만 더한다.
"""
import hashlib
import json
import os
import re

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from accounts.errors import Refused

from .models import ApplicationTemplate
from .uploads import private_dir

RESOURCES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources")
LEGACY_ID, FORM5_ID = 1, 2
LEGACY_SHA = "d6aa445e660414e97cd9ede5faf09466a1a8d33b1bd997635b8d8ed47f799e27"
FORM5_SHA = "b38b2388e42b621eb6e2a31dc006d58bd66f991202750b9e8a512c45c6f53883"
LEGACY_NAME = "기존 2027년 상반기 신청서"
FORM5_NAME = "[별지 제5호 서식] 초고성능컴퓨터 사용자 계정 신청서"
DOMAINS = ["농업기초", "식량", "원예", "축산", "식물", "동물", "미생물", "보건", "의료", "기타"]
FIELD_TYPES = ("radio", "text", "email", "phone", "multicheck", "textarea", "period", "nodes", "disk", "account", "consent", "date")
CELL_KINDS = ("text", "choice", "multi", "consent", "sign")
# 뜻이 정해진 항목. 이 key들은 지우거나 type을 바꿀 수 없다(검사·심사·중복 확인·보관이 쓴다).
CORE_KEYS = {"account_type": "radio", "organization": "text", "department": "text", "position": "text", "name": "text", "email": "email",
             "phone": "phone", "domains": "multicheck", "project": "text", "project_no": "text", "purpose": "textarea",
             "method": "textarea", "period": "period", "nodes": "nodes", "disk": "disk", "programs": "text", "account1": "account",
             "account2": "account", "privacy": "consent", "security": "consent", "date": "date", "approver": "text"}
EXTRA_KEY = re.compile(r"\Ax_[a-z0-9_]{1,24}\Z")
NEW_VERSION_CHANGED = "신청서 양식이 바뀌었습니다. 화면을 새로 고친 뒤 다시 작성해 주세요."

SCHEMA_V2 = {
    "form_no": "[별지 제5호 서식]",
    "title": "초고성능컴퓨터 사용자 계정 신청서",
    "fields": [
        {"key": "account_type", "type": "radio", "label": "1. 계정 구분", "required": True, "options": [
            {"value": "운영자", "label": "운영자 (센터 및 시스템 운영관련 용역 업체 소속 직원)"},
            {"value": "전용", "label": "전용 (농촌진흥청과 그 소속기관 및 도, 특별자치도 도농업기술원)"},
            {"value": "공동활용", "label": "공동활용 (농진청 외 정부·공공기관, 대학에서 농업 및 생명·보건분야 등)"}]},
        {"key": "organization", "type": "text", "label": "소속 기관", "required": True, "max": 100, "section": "2. 소속 기관/부서명"},
        {"key": "department", "type": "text", "label": "부서명", "required": True, "max": 100},
        {"key": "position", "type": "text", "label": "직급", "required": True, "max": 50, "section": "3. 사용자 인적사항"},
        {"key": "name", "type": "text", "label": "성명", "required": True, "max": 40},
        {"key": "email", "type": "email", "label": "E-Mail", "required": True, "max": 120},
        {"key": "phone", "type": "phone", "label": "전화번호", "required": True},
        {"key": "domains", "type": "multicheck", "label": "4. 업무분야", "required": True, "options": [{"value": v, "label": v} for v in DOMAINS]},
        {"key": "project", "type": "text", "label": "과제명", "required": True, "max": 160, "section": "5. 업무내역",
         "help": "자체 연구는 과제명에 「과제 없음」이라고 적습니다."},
        {"key": "project_no", "type": "text", "label": "과제번호 (선택)", "required": False, "max": 60},
        {"key": "purpose", "type": "textarea", "label": "목적", "required": True, "max": 400},
        {"key": "method", "type": "textarea", "label": "수행내용 및 방법 (상세히 기술)", "required": True, "max": 1500},
        {"key": "period", "type": "period", "label": "사용 기간", "required": True, "section": "6. 시스템자원 사용 요구량(예상치)",
         "help": "접수 회차의 사용 기간 안에서 적습니다."},
        {"key": "nodes", "type": "nodes", "label": "노드 사용량", "required": True},
        {"key": "disk", "type": "disk", "label": "DISK 사용량", "required": True, "units": ["GB", "TB"]},
        {"key": "programs", "type": "text", "label": "7. 이용 프로그램", "required": True, "max": 200, "help": "예: Python, R, bwa 등"},
        {"key": "account1", "type": "account", "label": "계정명 (1안)", "required": True, "section": "8. 사용자 계정"},
        {"key": "account2", "type": "account", "label": "계정명 (2안)", "required": True, "help": "Password는 개별통보됩니다."},
        {"key": "privacy", "type": "consent", "label": "개인정보취급", "required": True,
         "text": "※ 개인정보보호법 제15조 1항(개인정보의 수집·이용)에 의거하여 본인의 개인정보를 제공할 것을 동의 합니다."},
        {"key": "security", "type": "consent", "label": "보안 서약", "required": True,
         "text": "※ 국립농업과학원 초고성능컴퓨터 운영 지침 제18조 및 제21조의 내용을 확인하였음을 동의합니다."},
        {"key": "date", "type": "date", "label": "작성일", "required": True, "section": "작성일과 확인자"},
        {"key": "approver", "type": "text", "label": "확인자(부서장) 성명", "required": True, "max": 40},
    ],
    "notice_tables": [1, 3],
    "doc": {"table": 0, "rows": 19, "cols": 11, "cells": [
        {"cell": [1, 2], "kind": "choice", "field": "account_type", "lines": [
            ["운영자", "운영자 (센터 및 시스템 운영관련 용역 업체 소속 직원)"],
            ["전용", "전용(농촌진흥청과 그 소속기관 및 도, 특별자치도 도농업기술원)"],
            ["공동활용", "공동활용(농진청 외 정부ㆍ공공기관, 대학에서 농업 및 생명ㆍ보건분야 등)"]]},
        {"cell": [2, 2], "kind": "text", "template": "{organization} / {department}"},
        {"cell": [5, 0], "kind": "text", "template": "{position}"},
        {"cell": [5, 2], "kind": "text", "template": "{name}"},
        {"cell": [5, 4], "kind": "text", "template": "{email}"},
        {"cell": [5, 8], "kind": "text", "template": "{phone}"},
        {"cell": [6, 2], "kind": "multi", "field": "domains", "per_line": 5},
        {"cell": [8, 2], "kind": "text", "template": "{project}{project_no_paren}"},
        {"cell": [9, 2], "kind": "text", "template": "{purpose}"},
        {"cell": [10, 2], "kind": "text", "template": "{method}"},
        {"cell": [12, 1], "kind": "text", "template": "{period_start_text} ~\n{period_end_text}"},
        {"cell": [12, 5], "kind": "text", "template": "{nodes} 노드"},
        {"cell": [12, 9], "kind": "text", "template": "{disk} {disk_unit}"},
        {"cell": [13, 2], "kind": "text", "template": "{programs}"},
        {"cell": [15, 2], "kind": "text", "template": "(1안) {account1}  (2안) {account2}"},
        {"cell": [16, 2], "kind": "consent", "field": "privacy"},
        {"cell": [17, 2], "kind": "consent", "field": "security"},
        {"cell": [18, 0], "kind": "sign"},
    ]},
}

BUILTIN = {
    LEGACY_ID: {"name": LEGACY_NAME, "engine": ApplicationTemplate.LEGACY, "source": "resource:application.hwpx", "sha256": LEGACY_SHA,
                "schema": {}},
    FORM5_ID: {"name": FORM5_NAME, "engine": ApplicationTemplate.MAPPED, "source": "resource:application-v2.hwpx", "sha256": FORM5_SHA,
               "schema": SCHEMA_V2},
}


# ── 읽기 ───────────────────────────────────────────────────────────────

def get(template_id):
    try:
        number = int(template_id)
    except (TypeError, ValueError):
        raise Refused("신청서 양식을 찾을 수 없습니다.")
    row = ApplicationTemplate.objects.filter(pk=number).first()
    if row is None and number in BUILTIN:  # 내장 판의 행이 지워졌으면(시험이 표를 비운 뒤 등) 다시 만든다
        ensure_builtin()
        row = ApplicationTemplate.objects.filter(pk=number).first()
    if row is None:
        raise Refused("신청서 양식을 찾을 수 없습니다.")
    return row


def active():
    query = ApplicationTemplate.objects.filter(is_active=True, state=ApplicationTemplate.PUBLISHED).order_by("-pk")
    row = query.first()
    if row is None and not ApplicationTemplate.objects.filter(pk__in=BUILTIN).exists():
        ensure_builtin()
        row = query.first()
    if row is None:
        raise Refused("새 신청에 쓸 신청서 양식이 정해지지 않았습니다. 관리자에게 알려 주세요.")
    return row


def active_id():
    return active().pk


def for_data(data):
    """그 신청이 쓰는 판. 판 번호가 없으면 판 1(옮겨 온 옛 신청)."""
    number = (data or {}).get("_template_id") if isinstance(data, dict) else None
    try:
        return get(int(number or LEGACY_ID))
    except Refused:
        return get(LEGACY_ID)


def is_legacy(template):
    return template.engine == ApplicationTemplate.LEGACY


def file_path(template):
    """양식 HWPX의 실제 경로. 파일이 없거나 해시가 다르면 문서를 만들지 않는다."""
    kind, _, name = str(template.source).partition(":")
    if not re.match(r"\A[A-Za-z0-9._-]{1,100}\Z", name) or ".." in name:
        raise Refused("양식 파일 무결성 확인 실패")
    if kind == "resource":
        path = os.path.join(RESOURCES, name)
        if template.pk == LEGACY_ID:  # 판 1은 시험·호스팅 설정이 가리키는 자리(HPC_TEMPLATE_SOURCE)를 그대로 쓴다
            path = str(getattr(settings, "HPC_TEMPLATE_SOURCE", "") or path)
    elif kind == "private":
        path = private_dir("templates", name)
    else:
        raise Refused("양식 파일 무결성 확인 실패")
    if not os.path.isfile(path) or os.path.islink(path):
        raise Refused("양식 파일 무결성 확인 실패")
    with open(path, "rb") as fh:
        if hashlib.sha256(fh.read()).hexdigest() != template.sha256:
            raise Refused("양식 파일 무결성 확인 실패")
    return path


def fingerprint(template):
    """시험 출력을 통과한 상태의 지문: 파일·항목 설정·고친 횟수 가운데 하나라도 바뀌면 달라진다."""
    payload = "|".join([template.sha256, json.dumps(template.schema, ensure_ascii=False, sort_keys=True), str(template.revision),
                        template.engine])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def tested(template):
    return bool(template.tested_hash) and template.tested_hash == fingerprint(template)


def fields(template):
    return list((template.schema or {}).get("fields") or [])


def field(template, key):
    return next((f for f in fields(template) if f.get("key") == key), None)


def options(template, key):
    spec = field(template, key) or {}
    return [str(o.get("value", "")) for o in spec.get("options") or []]


# ── 바꾸기(관리 화면이 부른다) ─────────────────────────────────────────

def ensure_builtin():
    """내장 판 1·2의 행이 없으면 만든다(마이그레이션과 시험이 부른다). 이미 있는 행은 건드리지 않는다."""
    now = timezone.now()
    for number, spec in BUILTIN.items():
        ApplicationTemplate.objects.get_or_create(pk=number, defaults={
            **spec, "state": ApplicationTemplate.PUBLISHED, "revision": 1, "is_active": number == FORM5_ID,
            "created_at": now, "updated_at": now})
    for row in ApplicationTemplate.objects.filter(pk__in=BUILTIN, tested_hash=""):
        row.tested_hash = fingerprint(row)
        row.save(update_fields=["tested_hash"])


def activate(template_id):
    """게시된 판(또는 시험을 통과한 초안)을 새 신청에 쓰는 판으로 정한다. 기존 신청은 자기 판을 그대로 쓴다."""
    with transaction.atomic():
        row = ApplicationTemplate.objects.select_for_update().get(pk=int(template_id))
        if row.state != ApplicationTemplate.PUBLISHED and not tested(row):
            raise Refused("최신 설정으로 시험 출력을 먼저 통과해야 활성화할 수 있습니다.")
        file_path(row)
        ApplicationTemplate.objects.exclude(pk=row.pk).filter(is_active=True).update(is_active=False)
        row.state, row.is_active, row.updated_at = ApplicationTemplate.PUBLISHED, True, timezone.now()
        row.save(update_fields=["state", "is_active", "updated_at"])
    return row

# ── 관리 화면의 동작: 복제 → 초안 편집 → 시험 출력 → 활성화 ─────────────────────────────────
UPLOAD_MAX_BYTES = 5 * 1024 * 1024
DERIVED_NAMES = {"project_no_paren", "period_start_text", "period_end_text", "period_start", "period_end", "disk_unit", "nodes_over_reason"}
NEW_STALE = "다른 화면에서 양식이 바뀌었습니다. 화면을 새로 고친 뒤 다시 해 주세요."
NEW_NOT_DRAFT = "게시된 양식은 고칠 수 없습니다. 복제해서 초안을 만든 뒤 고쳐 주세요."
NEW_LEGACY_CLONE = "판 1(기존 신청서)은 예전 방식 전용이라 복제할 수 없습니다. 그 뒤의 판을 복제해 주세요."


def _text(value, top, name, required=True):
    value = " ".join(str(value or "").split())
    if (value == "" and required) or len(value) > top:
        raise Refused(f"{name}: 1~{top}자로 적어 주세요." if required else f"{name}: {top}자 이내로 적어 주세요.")
    return value


def check_schema(schema, shapes):
    """항목 설정을 검사해 정리한 것을 돌려준다. shapes는 양식 파일의 표 모양 [(행, 열) …](mapped.hwpx_shape).
    뜻이 정해진 항목(CORE_KEYS)은 모두 있어야 하고 종류를 바꿀 수 없다. 새 항목은 글자 한 칸(text)과 x_로 시작하는 이름만."""
    if not isinstance(schema, dict):
        raise Refused("항목 설정을 읽을 수 없습니다.")
    out = {"form_no": _text(schema.get("form_no"), 60, "머리 문구", False), "title": _text(schema.get("title"), 120, "제목")}
    seen, fields_out = set(), []
    for spec in schema.get("fields") or []:
        if not isinstance(spec, dict):
            raise Refused("항목 설정을 읽을 수 없습니다.")
        key, kind = str(spec.get("key", "")), str(spec.get("type", ""))
        if key in seen:
            raise Refused(f"항목 이름이 겹칩니다: {key}")
        seen.add(key)
        if key in CORE_KEYS:
            if kind != CORE_KEYS[key]:
                raise Refused(f"{key}: 이 항목의 종류는 바꿀 수 없습니다.")
        elif not EXTRA_KEY.match(key) or kind != "text":
            raise Refused(f"{key}: 새 항목은 x_로 시작하는 이름(영문 소문자·숫자·밑줄)의 글자 칸만 더할 수 있습니다.")
        item = {"key": key, "type": kind, "label": _text(spec.get("label"), 120, f"{key} 이름"),
                "required": bool(spec.get("required"))}
        for name, top in (("help", 300), ("section", 120), ("text", 400)):
            if spec.get(name):
                item[name] = _text(spec.get(name), top, f"{key} {name}", False)
        if kind in ("text", "email", "textarea"):
            try:
                item["max"] = int(spec.get("max") or 200)
            except (TypeError, ValueError):
                raise Refused(f"{key}: 글자 수 한도를 숫자로 적어 주세요.")
            if not 1 <= item["max"] <= 4000:
                raise Refused(f"{key}: 글자 수 한도는 1~4000입니다.")
        if kind in ("radio", "multicheck"):
            options, values = [], set()
            for option in spec.get("options") or []:
                value = _text((option or {}).get("value"), 60, f"{key} 선택지 값")
                if value in values:
                    raise Refused(f"{key}: 선택지 값이 겹칩니다({value}).")
                values.add(value)
                options.append({"value": value, "label": _text((option or {}).get("label") or value, 200, f"{key} 선택지 이름")})
            if not options:
                raise Refused(f"{key}: 선택지를 하나 이상 적어 주세요.")
            if key == "account_type" and [o["value"] for o in options] != ["운영자", "전용", "공동활용"]:
                raise Refused("계정 구분의 값(운영자·전용·공동활용)은 바꿀 수 없습니다. 이름(설명)만 고칠 수 있습니다.")
            item["options"] = options
        if kind == "disk":
            units = [str(u) for u in spec.get("units") or [] if str(u) in ("GB", "TB")]
            item["units"] = units or ["GB"]
        fields_out.append(item)
    missing = [key for key in CORE_KEYS if key not in seen]
    if missing:
        raise Refused("빠진 기본 항목이 있습니다: " + ", ".join(missing))
    for key in ("privacy", "security"):
        next(f for f in fields_out if f["key"] == key)["required"] = True  # 동의 없이는 신청할 수 없다
    out["fields"] = fields_out
    tables = schema.get("notice_tables") or []
    if not isinstance(tables, list) or any(not isinstance(n, int) or not 0 <= n < len(shapes) for n in tables):
        raise Refused("안내 표 번호가 양식 파일의 표 범위를 벗어납니다.")
    out["notice_tables"] = tables
    doc = schema.get("doc") or {}
    try:
        table, rows, cols = int(doc.get("table")), int(doc.get("rows")), int(doc.get("cols"))
    except (TypeError, ValueError):
        raise Refused("칸 좌표 설정: 표 번호·행 수·열 수를 숫자로 적어 주세요.")
    if not 0 <= table < len(shapes) or shapes[table] != (rows, cols):
        raise Refused(f"칸 좌표 설정의 표({table}번, {rows}행 {cols}열)가 양식 파일과 맞지 않습니다. 양식 파일의 표: {shapes}")
    known = seen | DERIVED_NAMES
    cells = []
    for spec in doc.get("cells") or []:
        try:
            row, col = (int(v) for v in spec["cell"])
            kind = str(spec["kind"])
        except (KeyError, TypeError, ValueError):
            raise Refused("칸 좌표 설정을 읽을 수 없습니다.")
        if kind not in CELL_KINDS or not (0 <= row < rows and 0 <= col < cols):
            raise Refused(f"칸 좌표 설정: [{row}, {col}] {kind}을(를) 쓸 수 없습니다.")
        item = {"cell": [row, col], "kind": kind}
        if kind == "text":
            template = str(spec.get("template", ""))
            if len(template) > 400:
                raise Refused("칸 좌표 설정: 글자 틀은 400자 이내입니다.")
            unknown = [name for name in re.findall(r"\{([a-z0-9_]{1,40})\}", template) if name not in known]
            if unknown:
                raise Refused("칸 좌표 설정: 모르는 항목 이름 — " + ", ".join(unknown))
            item["template"] = template
        else:
            if kind != "sign":
                field_key = str(spec.get("field", ""))
                if field_key not in seen:
                    raise Refused(f"칸 좌표 설정: 모르는 항목 이름 — {field_key}")
                item["field"] = field_key
            if kind == "choice":
                item["lines"] = [[_text(v, 60, "선택지 값"), _text(label, 200, "선택지 글자")] for v, label in spec.get("lines") or []]
            if kind == "multi":
                item["per_line"] = max(1, min(20, int(spec.get("per_line") or 5)))
        cells.append(item)
    if not cells:
        raise Refused("칸 좌표 설정이 비어 있습니다.")
    out["doc"] = {"table": table, "rows": rows, "cols": cols, "cells": cells}
    return out


def store_upload(upload):
    """올린 HWPX를 검사해 비공개 폴더 templates/<해시>.hwpx 로 둔다. (source, sha256)을 돌려준다.
    검사: 크기, HWPX 묶음 모양(uploads._is_hwpx: mimetype·본문 파일·항목 수·풀린 크기·경로), XML을 바깥 참조 없이 읽을 수 있는지."""
    from . import mapped, uploads
    from .hwpx import TemplateError

    if upload is None or upload.size < 100 or upload.size > UPLOAD_MAX_BYTES:
        raise Refused(f"양식 파일은 {UPLOAD_MAX_BYTES // (1024 * 1024)}MB 이하의 HWPX로 올려 주세요.")
    if not str(upload.name).lower().endswith(".hwpx"):
        raise Refused("양식 파일은 HWPX(.hwpx)만 올릴 수 있습니다.")
    blob = b"".join(upload.chunks())
    if not uploads._is_hwpx(blob):
        raise Refused("올린 파일이 HWPX 문서가 아닙니다.")
    sha = hashlib.sha256(blob).hexdigest()
    folder = private_dir("templates")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = os.path.join(folder, sha + ".hwpx")
    if not os.path.isfile(path):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(blob)
    try:
        mapped.hwpx_shape(path)
    except TemplateError as error:
        os.unlink(path)
        raise Refused(str(error))
    return "private:" + sha + ".hwpx", sha


def clone(template_id, user):
    """게시된 판(또는 초안)을 본떠 초안을 만든다. 양식 파일은 같은 것을 가리킨다(파일은 해시 이름이라 바뀌지 않는다)."""
    source = get(template_id)
    if is_legacy(source):
        raise Refused(NEW_LEGACY_CLONE)
    file_path(source)
    now = timezone.now()
    return ApplicationTemplate.objects.create(
        name=(source.name + " 복사본")[:120], state=ApplicationTemplate.DRAFT, engine=source.engine, revision=1, schema=source.schema,
        source=source.source, sha256=source.sha256, tested_hash="", is_active=False, created_by=user, created_at=now, updated_at=now)


def _locked_draft(template_id, revision):
    row = ApplicationTemplate.objects.select_for_update().filter(pk=int(template_id)).first()
    if row is None:
        raise Refused("신청서 양식을 찾을 수 없습니다.")
    if row.state != ApplicationTemplate.DRAFT:
        raise Refused(NEW_NOT_DRAFT)
    if int(revision or 0) != row.revision:
        raise Refused(NEW_STALE)
    return row


def save_draft(template_id, revision, name, schema, upload=None):
    """초안을 고친다. 고치면 시험 출력 지문이 지워진다(다시 시험해야 활성화할 수 있다)."""
    from . import mapped

    with transaction.atomic():
        row = _locked_draft(template_id, revision)
        if upload is not None:
            row.source, row.sha256 = store_upload(upload)
        shapes = mapped.hwpx_shape(file_path(row))
        row.name = _text(name, 120, "양식 이름")
        row.schema = check_schema(schema, shapes)
        row.revision += 1
        row.tested_hash = ""
        row.updated_at = timezone.now()
        row.save()
    return row


def example(template):
    """시험 출력에 넣는 가상 값(항목 설정에서 만든다)."""
    data = {"_template_id": template.pk}
    for spec in fields(template):
        key, kind = spec["key"], spec.get("type")
        if kind == "radio":
            data[key] = options(template, key)[0]
        elif kind == "multicheck":
            data[key] = options(template, key)[:2]
        elif kind == "consent":
            data[key] = True
        elif kind == "period":
            data["period_start"], data["period_end"] = "2027-01-01", "2027-06-30"
        elif kind == "nodes":
            data[key] = 2
        elif kind == "disk":
            data[key], data["disk_unit"] = 100, (spec.get("units") or ["GB"])[0]
        elif kind == "date":
            data[key] = timezone.localdate().isoformat()
        elif kind == "phone":
            data[key] = "010-0000-0000"
        elif kind == "email":
            data[key] = "tester@example.org"
        elif kind == "account":
            data[key] = "tester01" if key == "account1" else "tester02"
        else:
            data[key] = "가상 " + str(spec.get("label") or key)[:20]
    return data


def test_outputs(template, formats=("hwpx", "hwp", "pdf")):
    """가상 값으로 문서를 만들어 본다. {형식: 바이트}를 돌려준다. 하나라도 실패하면 Refused."""
    import tempfile

    from . import documents

    folder = private_dir("preview")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    work = tempfile.mkdtemp(prefix="preview-template-", dir=folder)
    try:
        filled = os.path.join(work, "application.hwpx")
        documents.fill(example(template), filled, file_path(template), template)
        out = {}
        for fmt in formats:
            path = filled if fmt == "hwpx" else documents.convert(filled, os.path.join(work, "application." + fmt), fmt)
            with open(path, "rb") as fh:
                out[fmt] = fh.read()
        return out
    finally:
        import shutil

        shutil.rmtree(work, ignore_errors=True)


def run_test(template_id, revision):
    """시험 출력(HWPX·HWP·PDF 세 가지)을 통과하면 지문을 적는다."""
    with transaction.atomic():
        row = _locked_draft(template_id, revision)
        test_outputs(row)
        row.tested_hash = fingerprint(row)
        row.updated_at = timezone.now()
        row.save(update_fields=["tested_hash", "updated_at"])
    return row


def publish(template_id, revision):
    """시험을 통과한 초안을 게시하고 새 신청에 쓰는 판으로 정한다."""
    with transaction.atomic():
        row = _locked_draft(template_id, revision)
        if not tested(row):
            raise Refused("최신 설정으로 시험 출력을 먼저 통과해야 활성화할 수 있습니다.")
    return activate(row.pk)


def delete_draft(template_id, revision):
    with transaction.atomic():
        row = _locked_draft(template_id, revision)
        source = row.source
        row.delete()
    if source.startswith("private:") and not ApplicationTemplate.objects.filter(source=source).exists():
        try:
            os.unlink(private_dir("templates", source.split(":", 1)[1]))
        except (OSError, Refused):
            pass


def usage_count(template_id):
    """그 판으로 낸 신청 수(판 번호가 없는 옛 신청은 판 1로 센다)."""
    from .models import Application

    count = Application.objects.filter(data___template_id=int(template_id)).count()
    if int(template_id) == LEGACY_ID:
        count += Application.objects.exclude(data__has_key="_template_id").count()
    return count
