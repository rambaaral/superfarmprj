"""이용신청 동작(지금 사이트 lab.php hpc_process_post()를 옮긴 것).

process(user, post, files)가 한 요청을 한 트랜잭션에서 처리한다: 신청 행을 잠그고(FOR UPDATE) 읽은 뒤 검사하고 쓴다.
검사 순서는 lab.php의 줄 순서 그대로다(「안 됨」 문구가 순서에 따라 갈린다).
거절은 accounts.errors.Refused(문구)로 올린다. 화면은 views.py, 규칙 표는 docs/m0/parts/B-이용신청-심사.md 3절.

담당자 동작(transition·staff·correction_decide)도 여기에 있다. 권한은 accounts.roles(M4)로 판정한다.
메일을 예약하던 자리는 신호 application_changed 하나다(커밋 뒤에 보낸다). 메일 대기열(applications.mailer)이 이 신호를 받는다.
"""
from datetime import date

from django.db import connection, transaction
from django.dispatch import Signal
from django.utils import timezone

from accounts import roles
from accounts.errors import Refused

from . import config, formtpl, rules, sanitize, uploads, validation
from .models import Application, Archive, Counter
from .rules import T

OPS = ["save", "reopen", "cancel_amend", "submit", "transition", "withdraw", "delete", "staff", "correction_request",
       "correction_decide"]

# 신청이 바뀐 뒤(커밋 뒤) 보낸다. 인자: application_id, op, result(화면 결과 종류), actor, notice(정정 승인 때 {from,to,reason}).
# M4의 메일 예약(처리 상태 안내 = op transition, 접수 확인 = op submit, 정정 안내 = result corrected)이 여기에 붙는다.
application_changed = Signal()


class DuplicateWarning(Refused):
    """같은 회차·과제·사용 구분의 본인 신청이 이미 있다. 확인란을 체크하면 저장된다."""

    def __init__(self, message, continue_url):
        super().__init__(message)
        self.continue_url = continue_url


class Input:
    """POST 값 읽개(hpc_input): 글자 하나만 받고 앞뒤 공백을 뗀다. 같은 이름이 여러 개면 마지막 값(PHP와 같음)."""

    def __init__(self, post):
        self.post = post or {}

    def raw(self, key):
        value = self.post.get(key, "")
        return value if isinstance(value, str) else ""

    def __call__(self, key):
        return sanitize.scalar(self.post.get(key, ""))

    def has(self, key):
        return key in self.post

    def list(self, key):
        if hasattr(self.post, "getlist"):
            return [v for v in self.post.getlist(key + "[]") + (self.post.getlist(key) if key + "[]" not in self.post else [])
                    if isinstance(v, str)]
        value = self.post.get(key + "[]", self.post.get(key, []))
        return [v for v in value if isinstance(v, str)] if isinstance(value, (list, tuple)) else []


# ── 권한 ───────────────────────────────────────────────────────────────

def is_admin(user):
    """심사 동작을 하는 담당자: 「심사 담당」「사이트 관리자」 그룹 또는 is_superuser(기능 목록 Q2, accounts.roles).

    지금 사이트의 manage_options 자리다. 그룹이 없는 is_staff와 「내용 담당」은 일반 회원과 같다(남의 신청을 볼 수 없다).
    """
    return roles.is_reviewer(user)


def can_decide_correction(user):
    """결과 정정 승인·반려는 「사이트 관리자」만 한다(Q2)."""
    return roles.is_site_admin(user)


# 새로 쓴 문구(docs/m4/기록.md): 정정을 요청한 사람이 스스로 승인하는 것을 막는다.
NEW_SELF_APPROVAL = "본인이 요청한 정정은 본인이 승인할 수 없습니다. 다른 사이트 관리자가 처리해 주세요."


def get(user, app_id, lock=False):
    """신청 읽기(hpc_get). 없는 신청과 남의 신청은 같은 문구로 거절한다."""
    query = Application.objects.select_for_update() if lock else Application.objects
    app = query.filter(pk=app_id).first() if app_id else None
    if not app or (not is_admin(user) and app.owner_id != user.pk):
        raise Refused(T("t202554b62f8a9ebfa058"), 403)   # 화면·내려받기는 403으로 답한다(QA 2026-11-26). 저장·동작 요청(JSON)은 전과 같이 400
    return app


# 보관 작업이 잡고 있는 신청(묶음을 만드는 중, 사이트 삭제가 시작된 뒤)은 바꿀 수 없다. M5가 여기에 검사 함수(app → bool)를 등록한다.
# 제출마다 내보내므로(P008) 전송 대기·보관 확인 완료 상태에서는 심사가 그대로 이어진다.
archive_started_checks = []


def assert_mutable(app):
    if rules.is_purged(app) or any(check(app) for check in archive_started_checks):
        raise Refused(rules.ARCHIVE_STARTED)


def _archive_reopen(app):
    from . import archive

    archive.reopen(app)


NEW_STAFF_CHANGED = "다른 담당자가 먼저 담당자 확정 값을 고쳤습니다. 새로고침한 뒤 다시 적어 주세요."


def _version_check(app, inp, message=None):
    if app.version != sanitize.absint(inp("version")):
        raise Refused(message or T("t65f26329af62ddf36aaa"))


# ── 접수번호 ────────────────────────────────────────────────────────────

def _bump(name):
    """번호표 행을 잠그고 1 올린 값을 돌려준다(같은 트랜잭션이 끝날 때까지 다른 요청은 기다린다)."""
    table = connection.ops.quote_name(Counter._meta.db_table)
    with connection.cursor() as cursor:
        cursor.execute(f"INSERT INTO {table} (name, value) VALUES (%s, 1) ON DUPLICATE KEY UPDATE value = value + 1", [name])
        cursor.execute(f"SELECT value FROM {table} WHERE name = %s FOR UPDATE", [name])
        row = cursor.fetchone()
    return int(row[0]) if row else 0


def _receipt_max(tag):
    prefix = f"HPC-{tag}-"
    top = 0
    values = (list(Application.objects.filter(receipt__startswith=prefix).values_list("receipt", flat=True))
              + list(Archive.objects.filter(receipt__startswith=prefix).values_list("receipt", flat=True)))
    for value in values:
        tail = value[len(prefix):]
        if tail.isdigit():
            top = max(top, int(tail))
    return top


def next_receipt():
    """HPC-{DEMO 또는 연도}-{6자리}. 처음 제출할 때 한 번만. 이미 있는 번호면 가장 큰 번호 뒤로 건너뛴다."""
    tag = "DEMO" if config.app_settings()["demo_receipt"] else config.receipt_year()
    name = "receipt_seq_" + tag
    for _ in range(5):
        n = _bump(name)
        if n < 1:
            break
        receipt = f"HPC-{tag}-{n:06d}"
        # 보관 표에 남은 번호도 본다(신청 행이 없어져도 같은 번호를 다시 주지 않는다).
        if not Application.objects.filter(receipt=receipt).exists() and not Archive.objects.filter(receipt=receipt).exists():
            return receipt
        top = _receipt_max(tag)
        if top >= n:
            Counter.objects.filter(pk=name).update(value=top)
    raise Refused("접수번호를 만들지 못했습니다. 잠시 뒤 다시 제출해 주세요.")


# ── 중복 경고·건수 한도 ──────────────────────────────────────────────────

def project_guard(app_id, key, owner_id, data, confirm):
    if _bump("project_lock") < 1:
        raise Refused("중복 신청 확인을 하지 못했습니다. 잠시 뒤 다시 시도해 주세요.")
    limit = config.app_settings()["round_limit"]
    active = Application.objects.select_for_update().filter(owner_id=owner_id).exclude(state__in=["rejected", "withdrawn"])
    if not app_id and limit > 0:
        round_code = rules.app_round(data)
        n = sum(1 for row in active if rules.app_round(row.data) == round_code)
        if n >= limit:
            raise Refused(f"이 회차에는 한 사람이 신청을 {limit}건까지 만들 수 있습니다(지금 {n}건). 기존 신청을 이어서 작성하거나, "
                          "한 번도 제출하지 않은 신청은 삭제한 뒤 다시 시도해 주세요.")
    if key == "":
        return
    kind = rules.app_type(data)
    for row in active.filter(project_key=key).exclude(pk=app_id or 0).order_by("pk"):
        if rules.app_type(row.data) != kind or confirm:
            continue
        which = f"접수번호 {row.receipt}" if row.receipt else "작성 중인 신청"
        view = "apply" if row.state in rules.SUBMITTABLE else "detail"
        raise DuplicateWarning(
            f"같은 회차·과제·사용 구분({kind if kind != '' else '구분 없음'})으로 작성한 본인 신청이 이미 있습니다({which}). "
            "기존 신청을 이어서 작성해 주세요. 그래도 새 신청으로 저장하려면 「새 신청으로 저장」 확인란에 체크하고 다시 저장하세요.",
            app_url(view, id=row.pk))


def dup_others(app):
    """담당자용 「확인 필요」: 같은 과제 키에 다른 신청인의 진행 중 신청 수."""
    if not app.project_key:
        return 0
    return (Application.objects.filter(project_key=app.project_key).exclude(pk=app.pk).exclude(owner_id=app.owner_id)
            .exclude(state__in=["rejected", "withdrawn"]).count())


def app_url(view, **args):
    """화면 주소(hpc_url). 작성은 /application/, 목록·상세·내려받기는 /application-status/."""
    from urllib.parse import urlencode

    base = "/application/" if view == "apply" else "/application-status/"
    return base + "?" + urlencode({"view": view, **args})


# ── 담당자 입력 ─────────────────────────────────────────────────────────

def _staff_input(inp):
    def number(key, cap, label):
        value = inp(key)
        if value == "":
            return None
        if not sanitize.is_digits(value) or int(value) < 1 or int(value) > cap:
            raise Refused(f"{label}은(는) 1 이상의 정수로 적어 주세요(비우면 정하지 않음).")
        return int(value)

    staff = {"alloc_nodes": number("alloc_nodes", rules.NODES_CAP, "배정 승인량(노드)"),
             "alloc_disk": number("alloc_disk", rules.DISK_CAP, "배정 승인량(디스크 GB)")}
    fee = inp("fee_final")
    if fee not in ("", "paid", "free"):
        raise Refused("최종 사용료 구분을 다시 골라 주세요.")
    staff["fee_final"] = fee
    account = inp("issued_account")
    if account != "":
        error = rules.account_error(account)
        if error:
            raise Refused("발급 계정명: " + error)
    staff["issued_account"] = account
    return staff


def _staff_changes(old, new):
    labels = {"alloc_nodes": "배정 승인량(노드)", "alloc_disk": "배정 승인량(디스크)", "fee_final": "최종 사용료 구분",
              "issued_account": "발급 계정명"}
    return [label for key, label in labels.items() if not rules._same(old.get(key), new.get(key))]


def _decision_input(inp, target):
    reason = sanitize.text_field(inp("reason"))
    message = sanitize.textarea_field(inp("note"))
    memo = sanitize.textarea_field(inp("memo"))
    if target in rules.REASON_STATES:
        if reason == "":
            raise Refused("보완 요청·미선정은 처리 사유를 골라야 합니다.")
        if reason not in config.decision_reasons(target):
            raise Refused("고른 처리 사유가 지금 사유 목록에 없습니다. 화면을 새로고침한 뒤 다시 골라 주세요.")
        if reason == "기타" and message == "":
            raise Refused("처리 사유가 「기타」이면 신청인에게 보내는 메시지를 적어 주세요.")
    elif reason != "":
        raise Refused("처리 사유 선택은 보완 요청·미선정에만 씁니다. 다른 단계는 메시지만 적어 주세요.")
    if len(message) > 1000:
        raise Refused("신청인에게 보내는 메시지는 1,000자 이내로 적어 주세요.")
    if len(memo) > 1000:
        raise Refused("내부 메모는 1,000자 이내로 적어 주세요.")
    text = "사유: " + reason + ("\n" + message if message != "" else "") if reason != "" else message
    return {"reason": reason, "message": message, "internal": memo, "text": text}


def _revision_input(inp, app):
    due = inp("revision_due")
    if due != "":
        if not validation.valid_date(due):
            raise Refused("보완 제출 기한을 날짜로 적어 주세요.")
        if date.fromisoformat(due) < timezone.localdate():
            raise Refused("보완 제출 기한은 오늘이나 그 뒤여야 합니다.")
    target = inp("revision_return") or app.state
    if target not in ("submitted", app.state):
        raise Refused("다시 제출한 뒤 돌아갈 단계는 「제출 완료(처음부터)」나 지금 단계만 고를 수 있습니다.")
    return {"due": due, "return": target}


# ── 한 요청 처리 ────────────────────────────────────────────────────────

def process(user, post, files=None):
    """한 동작을 처리하고 {redirect, id, op, result, notice}를 돌려준다. 거절은 Refused."""
    inp = post if isinstance(post, Input) else Input(post)
    files = files if files is not None else {}
    op = inp("op")
    if op not in OPS:
        raise Refused(T("tdef94cb9e22dfa7aef36"))
    app_id = sanitize.absint(inp("id"))
    new_files, deleted_files = [], []
    state = {"result": op, "notice": None, "id": app_id}
    try:
        with transaction.atomic():
            _run(user, op, inp, files, app_id, new_files, deleted_files, state)
    except Exception:
        for entry in new_files:  # 제출이 실패하면 그 요청에서 올린 파일을 지운다
            uploads.remove(entry)
        raise
    app_id = state["id"]
    if op == "delete":
        uploads.delete_app_files(app_id, deleted_files)
        result = {"redirect": app_url("status", saved=1, result="delete"), "id": app_id, "op": op, "result": "delete",
                  "notice": None}
    else:
        view = "apply" if op == "reopen" else "detail"
        result = {"redirect": app_url(view, id=app_id, saved=1, result=state["result"]), "id": app_id, "op": op,
                  "result": state["result"], "notice": state["notice"]}
    application_changed.send(sender=Application, application_id=app_id, op=op, result=result["result"], actor=user,
                             notice=result["notice"])
    return result


def _run(user, op, inp, files, app_id, new_files, deleted_files, state):  # noqa: C901 - lab.php와 같은 순서로 한 곳에 둔다
    now = timezone.now()

    def event(kind, text):
        return rules.event(kind, text, user, now)

    def save(app, **extra):
        for key, value in extra.items():
            setattr(app, key, value)
        app.updated = now
        app.save()
        from . import archive  # 보관 표를 신청 상태에 맞춘다(hpca_sync). 신청 행을 잠근 같은 트랜잭션 안이다

        # 서명본을 붙여 제출할 때마다, 그리고 결과가 정해질 때 한 판씩 내보낸다(P007·P008). 내보내기는 예약 작업이 한다.
        archive.sync(app, submitted=op == "submit")

    if op == "save":
        app = get(user, app_id, True) if app_id else None
        if app:
            assert_mutable(app)
        if not app and not config.intake_open(now):  # 접수 기간 밖에는 새 신청을 만들지 않는다
            raise Refused(config.intake_closed_message())
        # 새 신청은 지금 쓰는 판으로, 이미 있는 신청은 처음 저장한 판 그대로(결정 P018).
        template = formtpl.for_data(app.data) if app else formtpl.active()
        if not app and sanitize.absint(inp("template_id")) != template.pk:
            raise Refused(T("t6b688240a80c14c2fb02"))
        data = validation.validate(inp) if formtpl.is_legacy(template) else validation.validate_mapped(inp, template)
        if inp("usage_rules") != "1":
            raise Refused(T("t64abcce793c07367ebb6"))
        data["_usage_rules_version"] = rules.USAGE_RULES_VERSION
        data["_usage_rules_at"] = rules.stamp(now)
        data["_template_id"] = template.pk
        data = config.round_stamp(data, app)
        data = rules.carry_staff(data, app)  # 담당자 확정 값은 신청인 저장으로 지워지지 않는다
        if app:
            if app.owner_id != user.pk or app.state not in rules.APPLICANT_EDITABLE:
                raise Refused(rules.RECEIVED_EDIT if app.state == "received" else T("t5e3d7695736943594da8"))
            _version_check(app, inp)
        key = rules.project_key(data)
        project_guard(app_id, key, app.owner_id if app else user.pk, data, inp("confirm_duplicate") == "1")
        if app:
            history = list(app.history or [])
            before = app.state
            if before == "submitted":
                history.append({**event("amend_snapshot", "수정 전 제출본 보관"), "previous_state": before,
                                "previous_data": app.data})
                app.state = "amending"
            history.append({**event("save", rules.change_summary(app.data or {}, data)), "previous_version": app.version})
            history = rules.history_trim(history, before in ("submitted", "received", "amending"))
            save(app, data=data, project_key=key, version=app.version + 1, history=history)
        else:
            app = Application.objects.create(owner=user, state="draft", data=data, project_key=key, files=[],
                                             history=[event("save", T("t542a5a90f0a6cd187178"))], created=now, updated=now)
            state["id"] = app.pk
    elif op == "reopen":
        app = get(user, app_id, True)
        assert_mutable(app)
        if app.owner_id != user.pk or app.state != "submitted":
            raise Refused(rules.RECEIVED_EDIT if app.state == "received" else T("tdd467a725f4f2726ea19"))
        _version_check(app, inp)
        # 작성 화면을 여는 것만으로는 제출본을 바꾸지 않는다(상태는 첫 저장 때 「수정 중」이 된다).
    elif op == "cancel_amend":
        app = get(user, app_id, True)
        assert_mutable(app)
        if (app.owner_id != user.pk and not is_admin(user)) or app.state != "amending":
            raise Refused("수정 중인 신청만 취소할 수 있습니다.")
        _version_check(app, inp, "신청이 변경되었습니다. 새로고침 후 다시 확인해 주세요.")
        history = list(app.history or [])
        snapshot = rules.amend_snapshot(history)
        if (not snapshot or snapshot.get("previous_state") not in ("submitted", "received")
                or not isinstance(snapshot.get("previous_data"), dict)):
            raise Refused("복원할 제출본을 확인할 수 없습니다. 담당자에게 문의해 주세요.")
        restored = dict(snapshot["previous_data"])
        key = rules.project_key(restored)  # 되돌린 제출본은 중복 경고 없이 복원
        history.append(event("cancel_amend", "수정을 취소하고 이전 제출본으로 복원했습니다."))
        history = rules.history_trim(history, False)
        restored = rules.carry_staff(restored, app)
        save(app, state=snapshot["previous_state"], data=restored, project_key=key, history=history, version=app.version + 1)
    elif op == "withdraw":
        # 접수 확인 전에는 바로 철회(마지막 상태), 접수 확인 뒤에는 「철회 요청」 → 담당자 확인 → 철회. 기록은 지우지 않는다.
        app = get(user, app_id, True)
        assert_mutable(app)
        mode = rules.withdraw_mode(app)
        if app.owner_id != user.pk or mode == "":
            raise Refused(rules.WITHDRAW_REFUSED)
        _version_check(app, inp)
        if inp("confirm_withdraw") != "1":
            raise Refused("철회 확인란에 체크해 주세요. 철회하면 되돌릴 수 없습니다." if mode == "now" else "철회 요청 확인란에 체크해 주세요.")
        reason = sanitize.textarea_field(inp("reason"))
        if len(reason) > 500:
            raise Refused("철회 사유는 500자 이내로 입력해 주세요.")
        history = list(app.history or [])
        data = app.data
        previous = app.state
        if app.state == "amending":  # 수정 중이면 마지막으로 제출한 내용으로 되돌린 뒤 철회(요청)한다
            snapshot = rules.amend_snapshot(history)
            if snapshot and isinstance(snapshot.get("previous_data"), dict):
                data = rules.carry_staff(dict(snapshot["previous_data"]), app)
                previous = str(snapshot.get("previous_state") or "submitted")
        if mode == "now":
            history.append(event("withdrawn", "신청인 철회 · 사유: " + reason if reason != "" else "신청인 철회"))
            target = "withdrawn"
        else:
            history.append({**event("withdraw_requested", "신청인 철회 요청 · 사유: " + reason if reason != "" else "신청인 철회 요청"),
                            "previous_state": previous})
            target = "withdraw_requested"
            state["result"] = "withdraw_request"
        history = rules.history_trim(history, False)
        # F4: 내용을 제출본으로 되돌렸으면 과제 키도 그 내용으로 다시 계산한다(지금 사이트는 수정 중이던 키를 남겼다).
        save(app, state=target, data=data, project_key=rules.project_key(data), history=history, version=app.version + 1)
    elif op == "delete":
        app = get(user, app_id, True)
        assert_mutable(app)
        if app.owner_id != user.pk or not rules.deletable(app):
            raise Refused("한 번도 제출하지 않은 작성 중 신청만 삭제할 수 있습니다.")
        _version_check(app, inp)
        if inp("confirm_delete") != "1":
            raise Refused("삭제 확인란에 체크해 주세요. 삭제하면 되돌릴 수 없습니다.")
        deleted_files.extend(app.files or [])
        app.delete()
    elif op == "staff":
        # 담당자만 「담당자 확정 값」을 고친다. 상태·알림·버전은 그대로다.
        if not is_admin(user):
            raise Refused(T("t8917ce06c2075599dcb5"))
        app = get(user, app_id, True)
        if app.state in ("draft", "withdrawn"):
            raise Refused("작성 중·철회한 신청에는 담당자 확정 값을 적지 않습니다.")
        if rules.is_purged(app):
            raise Refused("보관을 마치고 사이트에서 지운 신청에는 담당자 확정 값을 적지 않습니다.")
        _version_check(app, inp)
        # 이 동작은 버전을 올리지 않으므로, 화면을 열었을 때의 「마지막으로 고친 때」가 지금과 다르면 다른 담당자가 먼저 고친 것이다(P031)
        if inp("staff_at") != str(rules.staff_values(app.data or {}).get("at") or ""):
            raise Refused(NEW_STAFF_CHANGED)
        _archive_reopen(app)  # 결과가 난 뒤에 바뀌면 새 세대로 다시 보관한다(결과 전에는 다음 제출·결과 때 나간다)
        staff = _staff_input(inp)
        data = dict(app.data or {})
        changes = _staff_changes(rules.staff_values(data), staff)
        staff["at"] = rules.stamp(now)
        staff["by"] = user.pk
        data["_staff"] = staff
        history = list(app.history or [])
        history.append(event("staff", "담당자 확정 값 변경: " + (", ".join(changes) if changes else "변경 없음")))
        save(app, data=data, history=history)
    elif op == "correction_request":
        # 결과(선정·미선정) 뒤 정정 요청. 신청인(본인) 또는 담당자. 버전은 올리지 않는다.
        app = get(user, app_id, True)
        is_owner = app.owner_id == user.pk
        if not is_owner and not is_admin(user):
            raise Refused(T("t8917ce06c2075599dcb5"))
        if rules.is_purged(app):
            raise Refused("보관을 마치고 사이트에서 지운 신청은 정정할 수 없습니다.")
        _version_check(app, inp)
        if not rules.correction_open(app, now):
            raise Refused("결과(선정·미선정)가 난 신청에서, 정정 요청 기간 안에만 정정을 요청할 수 있습니다.")
        if rules.correction_pending(app):
            raise Refused("이미 처리를 기다리는 정정 요청이 있습니다.")
        reason = sanitize.textarea_field(inp("correction_reason"))
        if reason == "" or len(reason) > 1000:
            raise Refused("정정 요청 사유를 1,000자 이내로 적어 주세요.")
        data = dict(app.data or {})
        role = "applicant" if is_owner else "staff"
        data["_correction"] = {"by": user.pk, "role": role, "at": rules.stamp(now), "reason": reason}
        history = list(app.history or [])
        history.append(event("correction_requested", f"결과 정정 요청({'신청인' if role == 'applicant' else '담당자'}) · 사유: {reason}"))
        save(app, data=data, history=history)
    elif op == "correction_decide":
        if not can_decide_correction(user):
            raise Refused(T("t8917ce06c2075599dcb5"))
        app = get(user, app_id, True)
        _version_check(app, inp)
        pending = rules.correction_pending(app)
        if not pending:
            raise Refused("처리할 정정 요청이 없습니다.")
        note = sanitize.textarea_field(inp("correction_note"))
        if note == "" or len(note) > 1000:
            raise Refused("정정 처리 사유(신청인에게 보임)를 1,000자 이내로 적어 주세요.")
        data = dict(app.data or {})
        data.pop("_correction", None)
        history = list(app.history or [])
        decision = inp("decision")
        if decision == "decline":
            history.append(event("correction_declined", "정정 요청 반려 · 사유: " + note))
            state["result"] = "correction_declined"
            save(app, data=data, history=history)
        elif decision == "approve":
            if int(pending.get("by") or 0) == user.pk:  # 요청한 사람이 스스로 승인하지 못한다(is_superuser도 같다)
                raise Refused(NEW_SELF_APPROVAL)
            if rules.is_purged(app) or app.state not in rules.RESULT_STATES:
                raise Refused("결과(선정·미선정) 상태의 신청만 정정할 수 있습니다.")
            target = inp("correction_to")
            if target not in rules.correction_targets(app):
                raise Refused("정정할 결과를 다시 골라 주세요.")
            if target == "selected" and rules.over_request(data) and rules.staff_values(data)["alloc_nodes"] is None:
                raise Refused("100노드 초과 요청입니다. 「담당자 확정 값」에서 배정 승인량(노드)을 먼저 적은 뒤 선정으로 정정해 주세요.")
            # 결과 이벤트는 바뀐 뒤 상태로 적는다. 전·후·사유·요청은 correction 키에.
            ev = event(target, f"결과 정정: {rules.state_label(app.state)} → {rules.state_label(target)} · 사유: {note}")
            ev["correction"] = {"from": app.state, "to": target, "reason": note, "requested_by": int(pending.get("by") or 0),
                                "requested_at": str(pending.get("at", "")), "request_reason": str(pending.get("reason", "")),
                                "role": str(pending.get("role", ""))}
            history.append(ev)
            history = rules.history_trim(history, False)
            state["result"] = "corrected"
            state["notice"] = {"from": app.state, "to": target, "reason": note}
            _archive_reopen(app)
            save(app, state=target, data=data, history=history, version=app.version + 1)
        else:
            raise Refused("승인 또는 반려를 골라 주세요.")
    elif op == "submit":
        app = get(user, app_id, True)
        assert_mutable(app)
        history = list(app.history or [])
        _version_check(app, inp)
        if app.owner_id != user.pk or app.state not in rules.SUBMITTABLE:
            raise Refused(T("t3be34b290f84a593d631"))
        # 처음 제출(접수번호 없음)만 접수 기간 안에 받는다. 보완 요청·수정 뒤 재제출은 기간 밖에도 받는다.
        first = app.receipt == ""
        if first and not config.intake_open(now):
            raise Refused(config.intake_closed_message())
        data = config.round_stamp(dict(app.data or {}), app)
        key = rules.project_key(data)  # 제출 때는 중복 경고 없음(저장할 때 경고)
        if inp("attest") != "1":
            raise Refused(T("tddce055a94701e47d28d"))
        new_files.append(uploads.store(files, "signed", True))
        extra = uploads.store(files, "extra", False)
        if extra:
            new_files.append(extra)
        # P030: 공문 기능은 없다. 제출은 최종 신청서와 추가파일(선택)만 받고, 공문 상태를 적지 않는다.
        stamp = rules.stamp(now)
        for entry in new_files:
            uploads.record(entry)
        # 제출본을 새 버전으로 보존. 보완 요청 뒤 재제출은 보완 요청 때 정한 단계로 돌아간다.
        data, ver = rules.version_push(data, stamp, user)
        target = rules.revision_return(app) if app.state == "needs_revision" else "submitted"
        text = (T("t3b7b5817907901d8abc9") + f" · 제출본 {ver['n']}" + (f" (바뀐 항목 {len(ver['changed'])}개)" if ver["n"] > 1 else "")
                + (" · 돌아간 단계: " + rules.state_label(target) if target != "submitted" else ""))
        history.append({**event("submitted", text), "submission": ver["n"], "changed": ver["changed"], "return": target})
        history = rules.history_trim(history, False)
        receipt = app.receipt or next_receipt()
        save(app, state=target, receipt=receipt, data=data, project_key=key, files=list(app.files or []) + new_files,
             history=history, version=app.version + 1)
    elif op == "transition":
        app = get(user, app_id, True)
        assert_mutable(app)
        history = list(app.history or [])
        _version_check(app, inp)
        if not is_admin(user):
            raise Refused(T("t8917ce06c2075599dcb5"))
        target = inp("next")
        if target not in rules.next_states(app):
            raise Refused(T("t2f9cc9fe8115236fc917"))
        declined = app.state == "withdraw_requested" and target != "withdrawn"
        if app.state == "withdraw_requested":  # 철회 요청 확인(철회) 또는 반려(요청 전 단계로). 사유 선택 없이 메시지만.
            message = sanitize.textarea_field(inp("note"))
            memo = sanitize.textarea_field(inp("memo"))
            if len(message) > 1000 or len(memo) > 1000:
                raise Refused("메시지·내부 메모는 1,000자 이내로 적어 주세요.")
            head = "철회 요청 확인 · 철회" if target == "withdrawn" else "철회 요청 반려 · 이전 단계로 돌아감"
            decision = {"reason": "", "message": message, "internal": memo, "text": head + ("\n" + message if message != "" else "")}
        else:
            decision = _decision_input(inp, target)
        data = dict(app.data or {})
        # 100노드 초과 요청은 자동 승인하지 않는다. 담당자가 배정 승인량(노드)을 적어야 선정할 수 있다.
        if target == "selected" and rules.over_request(data) and rules.staff_values(data)["alloc_nodes"] is None:
            raise Refused("100노드 초과 요청입니다. 자동 승인하지 않으므로 「담당자 확정 값」에서 배정 승인량(노드)을 먼저 적은 뒤 선정해 주세요.")
        # F3: 철회 요청 반려는 돌아간 단계 이름이 아니라 전용 이벤트로 적는다(묶음 알림이 재제출로 세지 않게).
        ev = event("withdraw_declined" if declined else target, decision["text"])
        for name in ("reason", "message", "internal"):
            if decision[name] != "":
                ev[name] = decision[name]
        if declined:
            ev["to"] = target
        if target == "needs_revision" and app.state != "withdraw_requested":
            ev["revision"] = _revision_input(inp, app)  # 보완 기한·돌아갈 단계
        history.append(ev)
        history = rules.history_trim(history, False)
        save(app, state=target, version=app.version + 1, history=history)
