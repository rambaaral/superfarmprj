"""이용신청 시험 공통 도구. 시험 자료는 모두 가상 자료(example.org)다."""
import io
import json
import shutil
import tempfile
import zipfile
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from accounts import keys
from accounts.models import User
from applications import service
from applications.models import Application, Scan, Setting

TESTDATA = Path(__file__).resolve().parent / "testdata"
PDF = b"%PDF-1.4\n" + b"%" + bytes(range(128, 160)) + b"\n" + b"0" * 200
HWP = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 24 + b"HWP Document File" + b"\x00" * 100
JPEG = (b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
        b"\xff\xc0\x00\x11\x08\x00\x01\x00\x01\x03\x01\x11\x00\x02\x11\x01\x03\x11\x01" + b"\xff\xd9")


def hwpx_bytes(mimetype=b"application/hwp+zip", section=True, extra=()):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("mimetype", mimetype)
        if section:
            z.writestr("Contents/section0.xml", "<x/>")
        for name in extra:
            z.writestr(name, "x")
    return buffer.getvalue()


def cases():
    return json.loads((TESTDATA / "cases.json").read_text(encoding="utf-8"))


def member(email, *, verified=True, is_staff=False, name="가상 회원"):
    user = User(username="hpc_" + keys.scoped_key("t", email)[:24], email=email, name=name, is_staff=is_staff,
                is_superuser=is_staff)
    user.set_password("correct horse battery staple")
    if verified:
        user.verified_email_key, user.verified_at = keys.email_key(email), timezone.now()
    user.save()
    return user


def role_member(email, role, name="가상 담당자"):
    """역할이 있는 담당자(M4): is_staff + 그룹 하나. role은 「사이트 관리자」「심사 담당」「내용 담당」. superuser가 아니다."""
    from django.contrib.auth.models import Group

    user = User(username="hpc_" + keys.scoped_key("t", email)[:24], email=email, name=name, is_staff=True)
    user.set_password("correct horse battery staple")
    user.save()
    user.groups.add(Group.objects.get(name=role))
    return user


def upload(name="signed.pdf", content=PDF):
    return SimpleUploadedFile(name, content, content_type="application/octet-stream")


def form(**over):
    """검사를 통과하는 신청서 입력(가상 자료)."""
    data = {
        "op": "save", "template_id": "1", "account_type": "공동활용", "organization": "가상대학교", "department": "시험학과",
        "position": "연구원", "name": "홍길동", "email": "tester@example.org", "phone_1": "010", "phone_2": "0000",
        "phone_3": "0000", "domains[]": ["식량", "미생물"], "project": "시험용 가상 과제", "project_no": "PJ-000001",
        "purpose": "문서 생성 대조 시험입니다.", "method": "한 줄 설명", "nodes": "2", "disk": "100", "programs": "Python, R",
        "account1": "tester01", "account2": "tester02", "privacy": "1", "security": "1", "date": "2026-11-23",
        "approver": "김부서", "fee": "free", "usage_rules": "1",
    }
    data.update(over)
    return {k: v for k, v in data.items() if v is not None}


def form_from_case(case):
    """cases.json의 저장 모양 자료를 화면 입력으로 바꾼다."""
    p1, p2, p3 = case["phone"].split("-")
    return form(account_type=case["account_type"], organization=case["organization"], department=case["department"],
                position=case["position"], name=case["name"], email=case["email"], phone_1=p1, phone_2=p2, phone_3=p3,
                **{"domains[]": case["domains"]}, project=case["project"], project_no=case["project_no"], purpose=case["purpose"],
                method=case["method"], nodes=str(case["nodes"]), nodes_over_reason=case.get("nodes_over_reason", ""),
                disk=str(case["disk"]), programs=case["programs"], account1=case["account1"], account2=case["account2"],
                date=case["date"], approver=case["approver"], fee=case["fee"])


ROUND = {"id": "r20270601000000", "name": "2027년 하반기", "start": "2020-01-01 00:00", "end": "2099-12-31 23:59",
         "use_start": "2027-07-01", "use_end": "2027-12-31", "year": 2027}


# 접수는 회차를 설정해야 열린다(P009). 시험은 늘 열려 있는 가상 회차에서 시작한다.
# 코드는 회차 설정 전과 같은 base, 사용기간은 고정 문구와 같은 2027년 상반기라 과제 키·문서의 글자가 회차 없던 때와 같다.
OPEN_ROUND = {"id": "base", "name": "가상 상시 회차", "start": "2020-01-01 00:00", "end": "2099-12-31 23:59",
              "use_start": "2027-01-01", "use_end": "2027-06-30"}


def open_round(**over):
    value = {**OPEN_ROUND, "year": timezone.localdate().year, **over}
    Setting.objects.update_or_create(key="intake_round", defaults={"value": value})


def no_round():
    Setting.objects.filter(key="intake_round").delete()


def set_round(**over):
    Setting.objects.update_or_create(key="intake_round", defaults={"value": {**ROUND, **over}})


def set_settings(**values):
    Setting.objects.update_or_create(key="app_settings", defaults={"value": values})


class AppTestCase(TestCase):
    """비공개 폴더를 시험마다 임시 폴더로 바꾸고, 신청을 원하는 상태까지 실제 동작으로 끌고 가는 도구를 준다."""

    def setUp(self):
        super().setUp()
        self.private = tempfile.mkdtemp(prefix="hpc-test-private-")
        self.enterContext(self.settings(HPC_PRIVATE_DIR=self.private))
        self.addCleanup(shutil.rmtree, self.private, True)
        open_round()
        # 이 묶음의 시험은 판 1(기존 신청서, 옛 PHP 기준값과 견주는 양식)로 돈다. 판 2는 test_form5.py가 따로 본다(결정 P018).
        from applications import formtpl

        formtpl.ensure_builtin()
        formtpl.activate(formtpl.LEGACY_ID)
        self.owner = member("owner@example.org")
        self.other = member("other@example.org", name="다른 회원")
        self.staff = member("staff@example.org", verified=False, is_staff=True, name="가상 담당자")

    # ── 동작 ──
    def act(self, user, op, app=None, files=None, **fields):
        post = {"op": op, **fields}
        if app is not None:
            app = Application.objects.get(pk=app.pk)
            post.setdefault("id", str(app.pk))
            post.setdefault("version", str(app.version))
            if op == "staff":   # 화면의 숨은 칸: 담당자 확정 값을 마지막으로 고친 때(P031)
                post.setdefault("staff_at", str(((app.data or {}).get("_staff") or {}).get("at") or ""))
        return service.process(user, post, files or {})

    def fresh(self, app):
        return Application.objects.get(pk=app.pk)

    def new_draft(self, user=None, **over):
        over.setdefault("confirm_duplicate", "1")  # 같은 과제로 여러 건을 만드는 시험이 중복 경고에 걸리지 않게
        result = service.process(user or self.owner, form(**over), {})
        return Application.objects.get(pk=result["id"])

    def submit(self, app, user=None, **fields):
        fields.setdefault("attest", "1")
        self.act(user or self.owner, "submit", app, files={"signed": upload()}, **fields)
        return self.fresh(app)

    def move(self, app, target, **fields):
        if target in ("needs_revision", "rejected"):
            fields.setdefault("reason", "기타")
            fields.setdefault("note", "가상 사유")
        self.act(self.staff, "transition", app, next=target, **fields)
        return self.fresh(app)

    def build(self, state, *, received=None, user=None, **over):
        """신청 한 건을 그 상태로 만든다. received: 접수 확인 이력을 넣을지(상태가 정하지 않을 때만 뜻이 있다)."""
        app = self.new_draft(user, **over)
        if state == "draft":
            return app
        app = self.submit(app, user)
        if state in ("submitted", "amending", "needs_revision", "withdrawn") and not received:
            pass
        else:
            app = self.move(app, "received")
        if state == "submitted":
            if received:  # 접수 확인 → 보완 요청(제출 완료부터 다시) → 재제출
                app = self.move(app, "needs_revision", revision_return="submitted")
                app = self.submit(app, user)
            return app
        if state == "amending":
            if received:
                app = self.move(app, "needs_revision", revision_return="submitted")
                app = self.submit(app, user)
            service.process(user or self.owner, {**form(**over), "id": str(app.pk), "version": str(app.version),
                                                 "purpose": "고친 목적", "confirm_duplicate": "1"}, {})
            return self.fresh(app)
        if state == "needs_revision":
            return self.move(app, "needs_revision")
        if state == "withdrawn":
            self.act(user or self.owner, "withdraw", app, confirm_withdraw="1")
            if received:  # 접수 확인 뒤에는 철회 요청 → 담당자 확인
                self.act(self.staff, "transition", app, next="withdrawn")
            return self.fresh(app)
        if state == "received":
            return app
        if state == "withdraw_requested":
            self.act(user or self.owner, "withdraw", app, confirm_withdraw="1")
            return self.fresh(app)
        app = self.move(app, "review")
        if state == "review":
            return app
        app = self.move(app, "committee")
        if state == "committee":
            return app
        if state in ("selected", "rejected"):
            return self.move(app, state)
        raise AssertionError(state)

    def mark_clean(self, app):
        Scan.objects.filter(pk__in=[f["token"] for f in app.files]).update(state="clean", result="scan_passed")
