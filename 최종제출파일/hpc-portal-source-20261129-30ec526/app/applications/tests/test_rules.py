"""입력 검사, 접수번호, 중복 경고·건수 한도, 접수 회차, 첨부, 검사 기록, 낙관적 잠금, 신호, 탈퇴 연결.

기준: docs/m0/parts/B-이용신청-심사.md 2·5·6절.
"""
import os
import threading
from datetime import datetime, timedelta
from unittest import mock

from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone

from accounts import withdrawal
from accounts.errors import Refused
from accounts.models import User
from applications import config, rules, sanitize, service, uploads
from applications.models import Application, Counter, Scan, Setting

from .base import HWP, JPEG, PDF, AppTestCase, form, hwpx_bytes, member, no_round, set_round, set_settings, upload


def fields(**over):
    return {k: v for k, v in form(**over).items() if k != "op"}


class ValidationTests(AppTestCase):
    """2-1 legacy 양식 입력 검사(hpc_validate). 순서와 문구가 PHP와 같아야 한다."""

    def refused(self, **over):
        with self.assertRaises(Refused) as caught:
            service.process(self.owner, form(**over), {})
        return caught.exception.message

    def test_saved_shape(self):
        app = self.new_draft(nodes_over_reason="100 이하면 저장하지 않는다")
        self.assertEqual(list(app.data), [
            "organization", "department", "position", "name", "email", "phone", "project", "project_no", "purpose", "method",
            "programs", "account1", "account2", "approver", "account_type", "nodes", "disk", "domains", "fee", "privacy",
            "security", "consent_version", "consented_at", "date", "_usage_rules_version", "_usage_rules_at", "_template_id",
        "_round", "_usage_period"])  # 접수는 회차 안에서만 되므로(P009) 새 신청에는 늘 회차 표시가 붙는다
        self.assertEqual((app.data["phone"], app.data["nodes"], app.data["disk"], app.data["privacy"], app.data["security"]),
                         ("010-0000-0000", 2, 100, True, True))
        self.assertEqual((app.data["consent_version"], app.data["_usage_rules_version"], app.data["_template_id"]),
                         ("2027-H1-vf", "2026-11-25-v2", 1))
        self.assertRegex(app.data["consented_at"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        self.assertEqual(app.data["domains"], ["식량", "미생물"])
        self.assertEqual(app.project_key, rules.project_key(app.data))

    def test_required_and_length(self):
        head = "필수 입력과 글자 수를 확인해 주세요: "
        for key, top in (("organization", 100), ("department", 100), ("position", 50), ("name", 40), ("email", 120),
                         ("project", 160), ("purpose", 400), ("method", 1500), ("programs", 200), ("approver", 40)):
            with self.subTest(key=key):
                self.assertEqual(self.refused(**{key: ""}), head + key)
                self.assertEqual(self.refused(**{key: "   "}), head + key)
                self.assertEqual(self.refused(**{key: "가" * (top + 1)}), head + key)
        self.assertEqual(self.refused(project_no="가" * 61), head + "project_no")
        self.assertEqual(self.new_draft(project_no="", project="가" * 160).data["project_no"], "")

    def test_each_rule_message(self):
        table = [
            ({"account_type": "기타"}, "계정 구분을 선택해 주세요."),
            ({"account_type": None}, "계정 구분을 선택해 주세요."),
            ({"email": "not-an-email"}, "이메일 형식을 확인해 주세요."),
            ({"email": "a@b"}, "이메일 형식을 확인해 주세요."),
            ({"phone_1": "0"}, "전화번호 세 칸을 숫자로 입력해 주세요 (예: 02-123-4567, 010-1234-5678)."),
            ({"phone_2": "12"}, "전화번호 세 칸을 숫자로 입력해 주세요 (예: 02-123-4567, 010-1234-5678)."),
            ({"phone_3": "123a"}, "전화번호 세 칸을 숫자로 입력해 주세요 (예: 02-123-4567, 010-1234-5678)."),
            ({"account1": "abc"}, "희망 계정명은 영문 소문자·숫자·밑줄(_)만 써서 5자 이상으로 입력해 주세요."),
            ({"account1": "Tester01"}, "희망 계정명은 영문 소문자·숫자·밑줄(_)만 써서 5자 이상으로 입력해 주세요."),
            ({"account2": "a" * 33}, "희망 계정명이 너무 깁니다. 입력 한도(32자) 안에서 줄여 주세요."),
            ({"account2": "tester01"}, "계정명 1안과 2안을 다르게 입력해 주세요."),
            ({"nodes": "0"}, "노드 수는 1 이상의 정수로 적어 주세요."),
            ({"nodes": "1.5"}, "노드 수는 1 이상의 정수로 적어 주세요."),
            ({"nodes": "1000001"}, "노드 수는 1 이상의 정수로 적어 주세요."),
            ({"disk": ""}, "디스크 용량는 1 이상의 정수로 적어 주세요."),
            ({"disk": "-1"}, "디스크 용량는 1 이상의 정수로 적어 주세요."),
            ({"nodes": "101"}, "100노드를 넘게 요청하려면 「100노드 초과 사유」를 적어 주세요. 초과 요청은 자동 승인되지 않고 담당자가 따로 확인합니다."),
            ({"nodes": "101", "nodes_over_reason": "가" * 501}, "100노드 초과 사유는 500자 이내로 적어 주세요."),
            ({"domains[]": []}, "업무분야를 선택해 주세요."),
            ({"domains[]": ["없는 분야"]}, "업무분야를 선택해 주세요."),
            ({"fee": ""}, "사용료 구분을 선택해 주세요."),
            ({"fee": "유상사용 신청"}, "사용료 구분을 선택해 주세요."),
            ({"privacy": ""}, "개인정보와 보안 서약 동의가 필요합니다."),
            ({"security": "on"}, "개인정보와 보안 서약 동의가 필요합니다."),
            ({"date": "2026-02-30"}, "작성일을 확인해 주세요."),
            ({"date": "2026/11/23"}, "작성일을 확인해 주세요."),
            ({"date": ""}, "작성일을 확인해 주세요."),
            ({"usage_rules": ""}, "이용 수칙을 확인하고 동의해 주세요."),
            ({"template_id": "2"}, "신청 양식이 변경되었습니다. 작성 화면을 새로 열어 주세요."),
        ]
        for over, message in table:
            with self.subTest(over=over):
                self.assertEqual(self.refused(**over), message)
        self.assertEqual(Application.objects.count(), 0)

    def test_order_of_checks(self):
        # 양식 번호 → 항목 길이 → 계정 구분 → 이메일 → … → 이용 수칙(맨 뒤)
        self.assertEqual(self.refused(template_id="9", organization=""), "신청 양식이 변경되었습니다. 작성 화면을 새로 열어 주세요.")
        self.assertEqual(self.refused(organization="", account_type="x"), "필수 입력과 글자 수를 확인해 주세요: organization")
        self.assertEqual(self.refused(account_type="x", email="x"), "계정 구분을 선택해 주세요.")
        self.assertEqual(self.refused(date="x", usage_rules=""), "작성일을 확인해 주세요.")

    def test_over_request_and_boundaries(self):
        app = self.new_draft(nodes="100", nodes_over_reason="쓰지 않음")
        self.assertNotIn("nodes_over_reason", app.data)
        app = self.new_draft(nodes="1000000", nodes_over_reason="  가상 초과 사유  ", disk="1000000", project_no="PJ-2")
        self.assertEqual((app.data["nodes"], app.data["nodes_over_reason"], app.data["disk"]), (1000000, "가상 초과 사유", 1000000))
        self.assertTrue(rules.over_request(app.data))
        app = self.new_draft(account1="a" * 32, account2="b_c_1", project_no="PJ-3", phone_1="02", phone_2="123", phone_3="4567")
        self.assertEqual(app.data["phone"], "02-123-4567")

    def test_values_are_cleaned_like_wordpress(self):
        app = self.new_draft(organization="  가상 <b>대학교</b>  ", purpose="첫 줄\n둘째 줄 %41 <script>alert(1)</script>끝",
                             department="A & B", position="1 < 2", **{"domains[]": ["미생물", "식량", "식량"]})
        self.assertEqual(app.data["organization"], "가상 대학교")
        self.assertEqual(app.data["purpose"], "첫 줄\n둘째 줄 끝")
        self.assertEqual(app.data["department"], "A & B")
        self.assertEqual(app.data["position"], "1 &lt; 2")
        self.assertEqual(app.data["domains"], ["식량", "미생물"], "선택지 순서대로 저장한다")

    def test_sanitize_helpers(self):
        self.assertEqual(sanitize.text_field(" 여러\n줄 \t 글 "), "여러 줄 글")
        self.assertEqual(sanitize.textarea_field(" 여러\n줄 "), "여러\n줄")
        self.assertTrue(sanitize.is_email("tester@example.org"))
        for bad in ("a@b", "@example.org", "a@example..org", "a b@example.org", "a@-example.org", "a@example.org."):
            self.assertFalse(sanitize.is_email(bad), bad)
        self.assertEqual(sanitize.file_name("../../가상 신청서 (최종)\\v2.PDF"), "v2.PDF")
        self.assertEqual(sanitize.file_name("서명 본<1>.pdf"), "서명-본1.pdf")
        self.assertEqual((sanitize.absint("12abc"), sanitize.absint("-7"), sanitize.absint(""), sanitize.absint("x")), (12, 7, 0, 0))


class ReceiptTests(AppTestCase):
    """5-1 접수번호."""

    def test_format_and_moment(self):
        app = self.new_draft()
        self.assertEqual(app.receipt, "", "저장만으로는 접수번호가 없다")
        app = self.submit(app)
        self.assertEqual(app.receipt, "HPC-DEMO-000001")
        second = self.submit(self.new_draft(project_no="PJ-2"))
        self.assertEqual(second.receipt, "HPC-DEMO-000002")
        # 재제출 때는 그대로
        app = self.move(app, "needs_revision")
        self.assertEqual(self.submit(app).receipt, "HPC-DEMO-000001")
        self.assertEqual(Counter.objects.get(pk="receipt_seq_DEMO").value, 2)

    def test_year_tag_when_demo_is_off(self):
        set_settings(demo_receipt=False)
        year = timezone.localdate().year
        self.assertEqual(self.submit(self.new_draft()).receipt, f"HPC-{year}-000001")
        set_round(year=2031)
        self.assertEqual(self.submit(self.new_draft(project_no="PJ-2")).receipt, "HPC-2031-000001", "회차가 있으면 회차의 사용 연도")

    def test_skips_numbers_already_taken(self):
        now = timezone.now()
        Application.objects.create(owner=self.other, state="selected", receipt="HPC-DEMO-000001", created=now, updated=now)
        Application.objects.create(owner=self.other, state="selected", receipt="HPC-DEMO-000007", created=now, updated=now)
        self.assertEqual(self.submit(self.new_draft()).receipt, "HPC-DEMO-000008", "이미 있는 번호면 가장 큰 번호 뒤로")

    def test_failed_submit_does_not_issue_a_number_or_keep_files(self):
        app = self.new_draft()
        with self.assertRaises(Refused):
            self.act(self.owner, "submit", app, files={"signed": upload(), "extra": upload("추가.txt", b"hello world")}, attest="1")
        self.assertEqual(self.fresh(app).receipt, "")
        self.assertFalse(Counter.objects.filter(pk="receipt_seq_DEMO").exists())
        folder = os.path.join(self.private, "uploads")
        self.assertEqual(os.listdir(folder) if os.path.isdir(folder) else [], [], "실패한 제출이 올린 파일은 지운다")
        self.assertEqual(Scan.objects.count(), 0)


class ReceiptConcurrencyTests(TransactionTestCase):
    """순번의 동시성: 여러 요청이 한꺼번에 뽑아도 번호가 겹치거나 빠지지 않는다(연결마다 따로 트랜잭션)."""

    def test_parallel_numbers_are_unique_and_dense(self):
        from django.db import transaction

        results, errors = [], []

        def worker():
            try:
                for _ in range(5):
                    with transaction.atomic():
                        results.append(service.next_receipt())
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(sorted(results), [f"HPC-DEMO-{n:06d}" for n in range(1, 41)])


class DuplicateAndLimitTests(AppTestCase):
    """5-3 과제 키, 본인 중복 경고, 회차당 건수 한도."""

    def test_project_key(self):
        key = rules.project_key
        base = {"project": "가상 과제", "project_no": "PJ-1"}
        self.assertRegex(key(base), r"^base\|n:[a-f0-9]{40}$")
        self.assertEqual(key(base), key({"project": "다른 이름", "project_no": "  pj-1 "}), "과제번호는 공백·대소문자를 무시한다")
        self.assertEqual(key({"project": "가상  과제　A", "project_no": ""}), key({"project": " 가상 과제 a ", "project_no": ""}))
        self.assertRegex(key({"project": "가상 과제", "project_no": ""}), r"^base\|t:[a-f0-9]{40}$")
        self.assertNotEqual(key(base), key({**base, "_round": "r20270601000000"}))
        self.assertTrue(key({**base, "_round": "r2027!!"}).startswith("r2027|n:"))
        for name in ("", "과제 없음", "과제없음", " 과 제 없 음 "):
            self.assertEqual(key({"project": name, "project_no": ""}), "", name)
        self.assertEqual(key({**base, "_purged": True}), "")
        self.assertEqual(key(None), "")

    def test_own_duplicate_warns_and_confirm_passes(self):
        first = self.new_draft()
        with self.assertRaises(service.DuplicateWarning) as caught:
            service.process(self.owner, form(), {})
        self.assertEqual(caught.exception.message,
                         "같은 회차·과제·사용 구분(공동활용)으로 작성한 본인 신청이 이미 있습니다(작성 중인 신청). 기존 신청을 이어서 작성해 주세요. "
                         "그래도 새 신청으로 저장하려면 「새 신청으로 저장」 확인란에 체크하고 다시 저장하세요.")
        self.assertEqual(caught.exception.continue_url, f"/application/?view=apply&id={first.pk}")
        self.assertEqual(Application.objects.count(), 1)
        service.process(self.owner, form(confirm_duplicate="1"), {})
        self.assertEqual(Application.objects.count(), 2)

    def test_duplicate_points_to_detail_when_existing_is_submitted(self):
        first = self.submit(self.new_draft())
        with self.assertRaises(service.DuplicateWarning) as caught:
            service.process(self.owner, form(), {})
        self.assertIn(f"(접수번호 {first.receipt})", caught.exception.message)
        self.assertEqual(caught.exception.continue_url, f"/application-status/?view=detail&id={first.pk}")

    def test_not_a_duplicate(self):
        self.new_draft()
        service.process(self.owner, form(account_type="전용"), {})  # 사용 구분이 다르면 경고하지 않는다
        service.process(self.other, form(), {})  # 다른 사람의 같은 과제는 막지 않는다
        service.process(self.owner, form(project_no="", project="과제 없음"), {})
        service.process(self.owner, form(project_no="", project="과제 없음"), {})  # 키가 없으면 판정하지 않는다
        self.assertEqual(Application.objects.count(), 5)
        staff_view = Application.objects.filter(owner=self.owner).order_by("pk").first()
        self.assertEqual(service.dup_others(staff_view), 1, "담당자 화면의 「확인 필요」 건수")

    def test_rejected_and_withdrawn_do_not_count(self):
        for state in ("rejected", "withdrawn"):
            self.build(state)
        service.process(self.owner, form(), {})  # 경고 없이 저장된다

    def test_saving_existing_also_checks(self):
        self.new_draft()
        second = self.new_draft(project_no="PJ-2")
        with self.assertRaises(service.DuplicateWarning):
            self.act(self.owner, "save", second, **fields())
        self.act(self.owner, "save", second, **fields(confirm_duplicate="1"))

    def test_round_limit_counts_only_when_creating(self):
        set_settings(round_limit=2)
        self.new_draft()
        second = self.new_draft(project_no="PJ-2")
        with self.assertRaises(Refused) as caught:
            service.process(self.owner, form(project_no="PJ-3"), {})
        self.assertEqual(caught.exception.message,
                         "이 회차에는 한 사람이 신청을 2건까지 만들 수 있습니다(지금 2건). 기존 신청을 이어서 작성하거나, "
                         "한 번도 제출하지 않은 신청은 삭제한 뒤 다시 시도해 주세요.")
        self.act(self.owner, "save", second, **fields(project_no="PJ-2", purpose="기존 신청 저장은 세지 않는다"))
        service.process(self.other, form(project_no="PJ-3"), {})  # 다른 사람은 따로 센다
        self.act(self.owner, "delete", second, confirm_delete="1")
        service.process(self.owner, form(project_no="PJ-3"), {})
        set_round()  # 다른 회차는 따로 센다
        service.process(self.owner, form(project_no="PJ-4"), {})


class RoundTests(AppTestCase):
    """5-2 접수 기간(회차). 접수는 회차를 설정해야 열린다(P009). 회차 설정이 없으면 닫힘이다(전에는 늘 열림이었다)."""

    def test_no_round_is_closed(self):
        draft = self.new_draft()  # 회차가 있을 때 만든 작성 중 신청
        revision = self.build("needs_revision", project_no="PJ-2")
        amending = self.build("amending", project_no="PJ-3")
        self.assertTrue(config.intake_open())
        self.assertEqual((draft.data["_round"], draft.data["_usage_period"]), ("base", "2027. 1. 1. ~ 2027. 6. 30."))
        self.assertTrue(draft.project_key.startswith("base|"))
        no_round()
        self.assertIsNone(config.current_round())
        self.assertFalse(config.intake_open())
        self.assertEqual((config.round_id(), config.usage_period_text()), ("base", "2027. 1. 1. ~ 2027. 6. 30."))
        closed = "지금은 접수 기간이 아닙니다. 접수 기간이 정해지면 다시 신청해 주세요."  # 회차가 없어 기간을 적을 수 없다
        self.assertEqual(config.intake_closed_message(), closed)
        with self.assertRaises(Refused) as caught:
            service.process(self.owner, form(project_no="PJ-9"), {})  # 새 신청 만들기
        self.assertEqual(caught.exception.message, closed)
        self.assertEqual(Application.objects.count(), 3)
        self.act(self.owner, "save", draft, **fields(purpose="기존 작성 중 신청은 저장된다"))
        self.assertEqual(self.fresh(draft).data["_round"], "base", "회차가 없을 때 저장해도 앞서 적힌 회차 표시는 남는다")
        with self.assertRaises(Refused) as caught:
            self.submit(self.fresh(draft))  # 처음 제출
        self.assertEqual(caught.exception.message, closed)
        self.assertEqual((self.fresh(draft).state, self.fresh(draft).receipt), ("draft", ""))
        self.assertEqual(self.submit(revision).state, "submitted")  # 보완 요청 뒤 재제출은 회차 밖에서도 된다
        self.assertEqual(self.submit(amending).state, "submitted")  # 수정 재제출도 된다

    def test_round_opens_the_intake_from_start_to_end(self):
        no_round()
        self.assertFalse(config.intake_open())
        set_round(start="2027-03-01 09:00", end="2027-03-31 18:00")
        at = lambda text: timezone.make_aware(datetime.strptime(text, "%Y-%m-%d %H:%M:%S"))  # noqa: E731
        self.assertEqual([config.intake_open(at(t)) for t in ("2027-03-01 08:59:59", "2027-03-01 09:00:00", "2027-03-31 18:00:00",
                                                              "2027-03-31 18:00:01")], [False, True, True, False])
        set_round()  # 지금이 접수 기간 안인 회차
        self.assertEqual(service.process(self.owner, form(), {})["result"], "save")

    def test_incomplete_round_counts_as_none(self):
        for missing in ("id", "name", "start", "end", "use_start", "use_end", "year"):
            set_round(**{missing: ""})
            self.assertIsNone(config.current_round(), missing)

    def test_window_is_inclusive_to_the_minute(self):
        set_round(start="2027-03-01 09:00", end="2027-03-31 18:00")
        at = lambda text: timezone.make_aware(datetime.strptime(text, "%Y-%m-%d %H:%M:%S"))  # noqa: E731
        self.assertFalse(config.intake_open(at("2027-03-01 08:59:59")))
        self.assertTrue(config.intake_open(at("2027-03-01 09:00:00")))
        self.assertTrue(config.intake_open(at("2027-03-31 18:00:00")))
        self.assertFalse(config.intake_open(at("2027-03-31 18:00:01")))
        self.assertEqual(config.intake_closed_message(),
                         "지금은 접수 기간이 아닙니다(접수 기간: 2027. 3. 1. 09:00 ~ 2027. 3. 31. 18:00). 접수 기간에 다시 신청해 주세요.")

    def test_closed_round_refuses_new_application_and_first_submit_only(self):
        draft = self.new_draft()
        revision = self.build("needs_revision", project_no="PJ-2")
        amending = self.build("amending", project_no="PJ-3")
        set_round(start="2020-01-01 00:00", end="2020-01-31 18:00")
        closed = "지금은 접수 기간이 아닙니다(접수 기간: 2020. 1. 1. 00:00 ~ 2020. 1. 31. 18:00). 접수 기간에 다시 신청해 주세요."
        with self.assertRaises(Refused) as caught:
            service.process(self.owner, form(project_no="PJ-9"), {})
        self.assertEqual(caught.exception.message, closed)
        self.act(self.owner, "save", draft, **fields(purpose="기존 작성 중 신청은 저장된다"))
        with self.assertRaises(Refused) as caught:
            self.submit(self.fresh(draft))
        self.assertEqual(caught.exception.message, closed)
        self.assertEqual(self.submit(revision).state, "submitted")
        self.assertEqual(self.submit(amending).state, "submitted")

    def test_round_is_stamped_until_first_submit_then_kept(self):
        app = self.new_draft()
        set_round()
        self.act(self.owner, "save", app, **fields())
        app = self.fresh(app)
        self.assertEqual((app.data["_round"], app.data["_usage_period"]), ("r20270601000000", "2027. 7. 1. ~ 2027. 12. 31."))
        self.assertTrue(app.project_key.startswith("r20270601000000|"))
        set_round(id="r20280101000000", use_start="2028-01-01", use_end="2028-06-30")
        app = self.submit(app)  # 첫 제출 때 지금 회차로 다시 적는다
        self.assertEqual((app.data["_round"], app.data["_usage_period"]), ("r20280101000000", "2028. 1. 1. ~ 2028. 6. 30."))
        no_round()
        self.act(self.owner, "save", app, **fields(purpose="접수번호가 생긴 뒤"))
        app = self.fresh(app)
        self.assertEqual(app.data["_round"], "r20280101000000", "접수번호가 생긴 뒤에는 처음 값을 유지한다")

    def test_submit_takes_no_letter(self):
        """P030: 공문 기능은 없다. 최종 신청서만으로 제출되고, 옛 칸 이름으로 보낸 것은 받지 않으며, 접수 확인에 공문 확인이 필요 없다."""
        set_settings(letter_types=["운영자", "전용", "공동활용"])  # 예전에 저장된 설정이 남아 있어도 읽지 않는다
        self.assertNotIn("letter_types", config.app_settings())
        app = self.new_draft()
        self.act(self.owner, "submit", app, files={"signed": upload(), "official": upload("공문.pdf")}, attest="1",
                 official_ref="가상 발송", official_doc_no="가상-2026-7")
        app = self.fresh(app)
        self.assertEqual([f["type"] for f in app.files], ["signed"])
        self.assertNotIn("_letter", app.data)
        self.assertNotIn("_official_doc_no", app.data)
        self.assertEqual(app.history[-1]["text"], "최종 제출 · 제출본 1")
        self.act(self.staff, "transition", app, next="received")
        self.assertEqual(self.fresh(app).state, "received")


class SubmissionRecordTests(AppTestCase):
    def test_versions_and_history_text(self):
        app = self.submit(self.new_draft())
        self.assertEqual(app.history[-1]["text"], "최종 제출 · 제출본 1")
        self.assertEqual((app.history[-1]["submission"], app.history[-1]["changed"], app.history[-1]["return"]), (1, [], "submitted"))
        self.assertEqual(app.data["_versions"][0]["data"], rules.public_data(app.data))
        self.act(self.owner, "save", app, **fields(purpose="고친 목적", nodes="8"))
        saved = self.fresh(app)
        self.assertEqual(saved.history[-1]["text"], "변경 내용: 사용 목적 변경, 노드 수 2 → 8")
        self.assertEqual(saved.history[-1]["previous_version"], app.version)
        app = self.submit(saved)
        self.assertEqual(app.history[-1]["text"], "최종 제출 · 제출본 2 (바뀐 항목 2개)")
        self.assertEqual(app.history[-1]["changed"], ["purpose", "nodes"])
        self.assertEqual([v["n"] for v in app.data["_versions"]], [1, 2])
        self.assertEqual(len(app.files), 2, "서명본은 제출할 때마다 새로 올리고 예전 것은 남는다")
        app = self.move(self.move(app, "received"), "needs_revision")
        app = self.submit(app)
        self.assertEqual(app.history[-1]["text"], "최종 제출 · 제출본 3 (바뀐 항목 0개) · 돌아간 단계: 접수 확인")

    def test_save_without_changes(self):
        app = self.new_draft()
        self.act(self.owner, "save", app, **fields())
        self.assertEqual(self.fresh(app).history[-1]["text"], "작성 내용 저장 (항목 변경 없음)")


class UploadTests(AppTestCase):
    """6절 첨부."""

    def try_submit(self, **files):
        app = self.new_draft(project_no=f"PJ-{Application.objects.count() + 1}")
        files.setdefault("signed", upload())
        self.act(self.owner, "submit", app, files=files, attest="1")
        return self.fresh(app)

    def refused(self, **files):
        with self.assertRaises(Refused) as caught:
            self.try_submit(**files)
        return caught.exception.message

    def test_signed_is_required_every_time(self):
        app = self.new_draft()
        with self.assertRaises(Refused) as caught:
            self.act(self.owner, "submit", app, attest="1")
        self.assertEqual(caught.exception.message, "서명 또는 날인한 신청서를 첨부해 주세요.")
        app = self.move(self.submit(app), "needs_revision")
        with self.assertRaises(Refused) as caught:
            self.act(self.owner, "submit", app, attest="1")
        self.assertEqual(caught.exception.message, "서명 또는 날인한 신청서를 첨부해 주세요.")

    def test_accepted_types(self):
        app = self.try_submit(signed=upload("서명본.PDF"), extra=upload("사진.jpeg", JPEG))
        self.assertEqual([(f["type"], f["ext"]) for f in app.files], [("signed", "pdf"), ("extra", "jpeg")])
        app = self.try_submit(signed=upload("서명본.hwp", HWP))
        self.assertEqual([(f["type"], f["ext"]) for f in app.files], [("signed", "hwp")])
        app = self.try_submit(signed=upload("서명본.hwpx", hwpx_bytes()), extra=upload("추가.pdf"))
        self.assertEqual([f["ext"] for f in app.files], ["hwpx", "pdf"])

    def test_content_must_match_extension(self):
        wrong = "실제 HWP·HWPX·PDF 문서만 첨부할 수 있습니다."
        wrong_extra = "추가파일은 실제 PDF·HWP·HWPX·JPEG 파일만 첨부할 수 있습니다."
        for name, content in (("서명본.pdf", HWP), ("서명본.hwp", PDF), ("서명본.hwp", HWP[:8] + b"\x00" * 200),
                              ("서명본.hwpx", PDF), ("서명본.hwpx", hwpx_bytes(mimetype=b"application/zip")),
                              ("서명본.hwpx", hwpx_bytes(section=False)), ("서명본.hwpx", hwpx_bytes(extra=["../evil.txt"])),
                              ("서명본.hwpx", hwpx_bytes(extra=[f"f{i}" for i in range(500)])),
                              ("서명본.jpg", JPEG), ("서명본.exe", PDF), ("서명본", PDF), ("서명본.docx", PDF)):
            with self.subTest(name=name, size=len(content)):
                self.assertEqual(self.refused(signed=upload(name, content)), wrong)
        for name, content in (("추가.jpg", PDF), ("추가.jpeg", b"\xff\xd8\xff" + b"0" * 50), ("추가.png", JPEG), ("추가.txt", b"hello world")):
            with self.subTest(name=name):
                self.assertEqual(self.refused(extra=upload(name, content)), wrong_extra)

    def test_size_limits(self):
        message = "첨부파일은 파일당 10MB 이하로 올려 주세요. 이 크기는 사이트 업로드 설정값이며 기관 기준이 아닙니다."
        self.assertEqual(self.refused(signed=upload("서명본.pdf", b"%PDF-1")), message, "8바이트 미만")
        self.assertEqual(self.refused(signed=upload("서명본.pdf", PDF + b"0" * (10 * 1024 * 1024))), message)
        self.try_submit(signed=upload("서명본.pdf", (PDF + b"0" * (10 * 1024 * 1024))[:10 * 1024 * 1024]))  # 꼭 10MB는 받는다
        set_settings(upload_mb=1)
        self.assertEqual(self.refused(signed=upload("서명본.pdf", PDF + b"0" * (1024 * 1024))),
                         "첨부파일은 파일당 1MB 이하로 올려 주세요. 이 크기는 사이트 업로드 설정값이며 기관 기준이 아닙니다.")

    def test_limit_setting_cannot_exceed_scan_limit(self):
        """기능 목록 Q3: 올리기 한도는 검사 한도(10MB) 이하로만 설정된다."""
        for saved, effective in ((0, 10), (1, 1), (10, 10), (11, 10), (100, 10), ("abc", 10), (None, 10)):
            set_settings(upload_mb=saved)
            self.assertEqual(config.upload_max_mb(), effective, saved)
        self.assertLessEqual(config.UPLOAD_MB_CAP * 1024 * 1024, uploads.SCAN_LIMIT)

    def test_stored_privately_with_token_name_and_queued_scan(self):
        app = self.try_submit(signed=upload("../가상 서명본 (최종).pdf"), extra=upload("추가.pdf"))
        entry = app.files[0]
        self.assertEqual(sorted(entry), ["at", "ext", "name", "sha256", "token", "type"])
        self.assertRegex(entry["token"], r"^[a-f0-9]{40}$")
        self.assertEqual(entry["name"], "가상-서명본-최종.pdf")
        path = os.path.join(self.private, "uploads", entry["token"] + ".pdf")
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(oct(os.stat(path).st_mode & 0o777), "0o600")
        self.assertEqual(oct(os.stat(os.path.dirname(path)).st_mode & 0o777), "0o700")
        self.assertEqual(uploads.file_sha(path), entry["sha256"])
        from django.conf import settings

        for public in (str(settings.BASE_DIR), str(settings.STATIC_ROOT)):
            self.assertFalse(os.path.realpath(path).startswith(os.path.realpath(public) + os.sep), "웹에서 닿는 폴더 밖이어야 한다")
        scans = {s.token: s for s in Scan.objects.all()}
        self.assertEqual(len(scans), 2)
        self.assertEqual((scans[entry["token"]].state, scans[entry["token"]].ext, scans[entry["token"]].sha, scans[entry["token"]].checked),
                         ("queued", "pdf", entry["sha256"], 0))
        self.assertEqual(uploads.scan_label(entry), "검사 대기")

    def test_download_refused_until_scan_is_clean(self):
        app = self.try_submit()
        entry = app.files[0]
        waiting = ("첨부파일 안전성 검사 완료 전에는 다운로드할 수 없습니다. 검사 대기 또는 검사 오류 상태입니다. "
                   "잠시 후 다시 확인하거나 운영자에게 문의해 주세요.")
        for state in ("queued", "blocked", "error"):
            Scan.objects.filter(pk=entry["token"]).update(state=state)
            with self.subTest(state=state), self.assertRaises(Refused) as caught:
                uploads.require_clean(entry)
            self.assertEqual(caught.exception.message, waiting)
        Scan.objects.filter(pk=entry["token"]).update(state="clean")
        path = uploads.require_clean(entry)
        self.assertTrue(path.endswith(entry["token"] + ".pdf"))
        # 기록이 없던 파일은 내려받으려 할 때 「대기」로 등록되고 거절된다
        Scan.objects.all().delete()
        with self.assertRaises(Refused):
            uploads.require_clean(entry)
        self.assertEqual(Scan.objects.get(pk=entry["token"]).state, "queued")
        # 검사 기록과 맞지 않거나 파일이 바뀌었으면 통과여도 거절
        Scan.objects.filter(pk=entry["token"]).update(state="clean", sha="0" * 64)
        with self.assertRaises(Refused) as caught:
            uploads.require_clean(entry)
        self.assertEqual(caught.exception.message, "첨부파일 검사 정보가 일치하지 않습니다.")
        Scan.objects.filter(pk=entry["token"]).update(sha=entry["sha256"])
        with open(path, "ab") as fh:
            fh.write(b"tampered")
        with self.assertRaises(Refused) as caught:
            uploads.require_clean(entry)
        self.assertEqual(caught.exception.message, "첨부파일 무결성을 확인할 수 없습니다.")
        os.unlink(path)
        with self.assertRaises(Refused) as caught:
            uploads.require_clean(entry)
        self.assertEqual(caught.exception.message, "첨부파일 무결성을 확인할 수 없습니다.")
        with self.assertRaises(Refused) as caught:
            uploads.require_clean({**entry, "token": "../../etc/passwd"})
        self.assertEqual(caught.exception.message, "첨부파일 검사 정보가 올바르지 않습니다.")

    def test_draft_delete_removes_row_files_and_documents(self):
        from applications import documents

        app = self.new_draft()
        folder = os.path.dirname(documents.document(app, "hwpx"))
        self.assertTrue(os.path.isdir(folder))
        self.act(self.owner, "delete", app, confirm_delete="1")
        self.assertFalse(Application.objects.filter(pk=app.pk).exists())
        self.assertFalse(os.path.exists(folder))


class LockingAndSignalTests(AppTestCase):
    def test_stale_version_is_refused_for_every_action(self):
        stale = "다른 화면에서 변경됐습니다. 새로고침해 주세요."
        table = [
            ("draft", self.owner, "save", fields(), stale),
            ("submitted", self.owner, "reopen", {}, stale),
            ("amending", self.owner, "cancel_amend", {}, "신청이 변경되었습니다. 새로고침 후 다시 확인해 주세요."),
            ("draft", self.owner, "submit", {"attest": "1"}, stale),
            ("submitted", self.owner, "withdraw", {"confirm_withdraw": "1"}, stale),
            ("draft", self.owner, "delete", {"confirm_delete": "1"}, stale),
            ("selected", self.owner, "correction_request", {"correction_reason": "가상"}, stale),
            ("submitted", self.staff, "transition", {"next": "received"}, stale),
            ("submitted", self.staff, "staff", {"alloc_nodes": "1"}, stale),
            ("selected", self.staff, "correction_decide", {"decision": "decline", "correction_note": "가상"}, stale),
        ]
        for n, (state, user, op, extra, message) in enumerate(table):
            for wrong in (lambda v: v - 1, lambda v: v + 1, lambda v: ""):
                with self.subTest(op=op, wrong=wrong(5)):
                    app = self.build(state, project_no=f"PJ-{n}")
                    with self.assertRaises(Refused) as caught:
                        self.act(user, op, app, files={"signed": upload()}, version=str(wrong(app.version)), **extra)
                    self.assertEqual(caught.exception.message, message)
                    after = self.fresh(app)
                    self.assertEqual((after.state, after.version), (app.state, app.version))
                    Application.objects.filter(pk=app.pk).delete()

    def test_two_tabs_second_save_loses(self):
        app = self.new_draft()
        self.act(self.owner, "save", app, version=str(app.version), **fields(purpose="첫 화면"))
        with self.assertRaises(Refused):
            self.act(self.owner, "save", app, version=str(app.version), **fields(purpose="둘째 화면"))
        self.assertEqual(self.fresh(app).data["purpose"], "첫 화면")

    def test_unknown_op(self):
        for op in ("", "approve", "SAVE", "message"):
            with self.assertRaises(Refused) as caught:
                service.process(self.owner, {"op": op}, {})
            self.assertEqual(caught.exception.message, "지원하지 않는 요청입니다.")

    def test_purged_application_cannot_change(self):
        app = self.build("submitted")
        Application.objects.filter(pk=app.pk).update(data={"_template_id": 1, "_purged": True, "_round": "base"})
        for op, extra in (("save", fields()), ("reopen", {}), ("withdraw", {"confirm_withdraw": "1"}),
                          ("submit", {"attest": "1"}), ("delete", {"confirm_delete": "1"}), ("cancel_amend", {})):
            with self.subTest(op=op), self.assertRaises(Refused) as caught:
                self.act(self.owner, op, app, **extra)
            self.assertEqual(caught.exception.message, "보관이 시작된 신청은 변경할 수 없습니다.")
        with self.assertRaises(Refused) as caught:
            self.act(self.staff, "transition", app, next="received")
        self.assertEqual(caught.exception.message, "보관이 시작된 신청은 변경할 수 없습니다.")

    def test_archive_hook_blocks_changes(self):
        """M5(보관)가 붙을 자리: 등록한 검사가 참이면 「보관이 시작된 신청」."""
        app = self.new_draft()
        service.archive_started_checks.append(lambda a: a.pk == app.pk)
        self.addCleanup(service.archive_started_checks.clear)
        with self.assertRaises(Refused) as caught:
            self.act(self.owner, "save", app, **fields())
        self.assertEqual(caught.exception.message, "보관이 시작된 신청은 변경할 수 없습니다.")

    def test_signal_after_commit_only_on_success(self):
        """메일 예약(M4)이 붙을 자리: 성공한 동작마다 신호 하나. 거절된 동작은 보내지 않는다."""
        seen = []

        def listen(sender, **kwargs):
            seen.append((kwargs["op"], kwargs["result"], kwargs["application_id"], kwargs["notice"], kwargs["actor"].pk))

        service.application_changed.connect(listen)
        self.addCleanup(service.application_changed.disconnect, listen)
        app = self.new_draft()
        with self.assertRaises(Refused):
            self.act(self.owner, "submit", app, files={"signed": upload()})
        app = self.submit(app)
        app = self.move(app, "received")
        self.act(self.owner, "withdraw", app, confirm_withdraw="1")
        self.assertEqual(seen, [("save", "save", app.pk, None, self.owner.pk), ("submit", "submit", app.pk, None, self.owner.pk),
                                ("transition", "transition", app.pk, None, self.staff.pk),
                                ("withdraw", "withdraw_request", app.pk, None, self.owner.pk)])

    def test_history_times_are_seoul_strings(self):
        fixed = timezone.make_aware(datetime(2026, 12, 31, 23, 59, 58), timezone=timezone.get_fixed_timezone(0))  # UTC
        with mock.patch("applications.service.timezone.now", return_value=fixed), \
                mock.patch("applications.rules.timezone.now", return_value=fixed):
            app = self.new_draft()
        self.assertEqual(app.history[0]["at"], "2027-01-01 08:59:58")
        self.assertEqual(app.history[0]["by"], self.owner.pk)
        self.assertEqual(rules.kst_history(app.history[0]["at"]), "2027-01-01 08:59 KST")

    def test_correction_window(self):
        app = self.build("selected")
        self.assertTrue(rules.correction_open(app))
        set_settings(correction_days=7)
        self.assertTrue(rules.correction_open(app))
        self.assertFalse(rules.correction_open(app, timezone.now() + timedelta(days=8)))
        with mock.patch("applications.service.timezone.now", return_value=timezone.now() + timedelta(days=8)):
            with self.assertRaises(Refused) as caught:
                self.act(self.owner, "correction_request", app, correction_reason="가상")
        self.assertEqual(caught.exception.message, "결과(선정·미선정)가 난 신청에서, 정정 요청 기간 안에만 정정을 요청할 수 있습니다.")


class WithdrawalLinkTests(AppTestCase):
    """탈퇴 연결(parts/A-회원.md 2-5, D037·D040)."""

    BLOCKED = ("진행 중인 신청이 있어 탈퇴할 수 없습니다. 접수·심사·보완 처리가 끝난 뒤 다시 시도하거나, "
               "전문가 검토 전이면 신청을 철회한 뒤 다시 시도해 주세요.")

    def test_blocker_for_every_state(self):
        free = {"draft", "selected", "rejected", "withdrawn"}
        for n, state in enumerate(rules.STATES):
            with self.subTest(state=state):
                user = member(f"leaver-{n}@example.org")
                self.build(state, user=user)
                self.assertEqual(withdrawal.eligibility(user), None if state in free else self.BLOCKED)

    def test_withdraw_refused_while_application_in_progress(self):
        self.build("submitted")
        with self.assertRaises(Refused) as caught:
            withdrawal.withdraw(self.owner, password="correct horse battery staple", confirmed=True)
        self.assertEqual(caught.exception.message, self.BLOCKED)
        self.assertIsNone(User.objects.get(pk=self.owner.pk).withdrawn_at)

    def test_withdrawal_keeps_applications_but_erases_never_submitted_drafts(self):
        from applications import documents, render

        selected = self.build("selected")
        withdrawn = self.build("withdrawn", project_no="PJ-2")
        draft = self.new_draft(project_no="PJ-3")
        returned = self.build("rejected", project_no="PJ-4")
        folder = os.path.dirname(documents.document(draft, "hwpx"))
        kept_file = os.path.join(self.private, "uploads", selected.files[0]["token"] + ".pdf")
        with self.captureOnCommitCallbacks(execute=True):
            withdrawal.withdraw(self.owner, password="correct horse battery staple", confirmed=True)
        self.assertFalse(Application.objects.filter(pk=draft.pk).exists(), "한 번도 제출하지 않은 작성 중 신청은 지운다")
        self.assertFalse(os.path.exists(folder))
        for app in (selected, withdrawn, returned):
            after = self.fresh(app)
            self.assertEqual((after.owner_id, after.state, after.data, after.files), (self.owner.pk, app.state, app.data, app.files))
        self.assertTrue(os.path.isfile(kept_file), "남는 신청의 첨부는 그대로 둔다")
        self.assertEqual(self.fresh(selected).owner.display_name, "탈퇴자")
        self.assertEqual(render.applicant_cell(Application.objects.select_related("owner").get(pk=selected.pk)), "탈퇴자")

    def test_application_survives_member_purge_after_a_year(self):
        from applications import render

        app = self.build("selected")
        withdrawal.withdraw(self.owner, password="correct horse battery staple", confirmed=True)
        self.assertEqual(withdrawal.purge_expired(timezone.now() + timedelta(days=366)), 1)
        after = Application.objects.select_related("owner").get(pk=app.pk)
        self.assertIsNone(after.owner_id)
        self.assertEqual(after.data["name"], "홍길동", "신청서 내용은 신청 쪽 보관 기간이 끝날 때까지 둔다")
        self.assertEqual(render.applicant_cell(after), "탈퇴자")
