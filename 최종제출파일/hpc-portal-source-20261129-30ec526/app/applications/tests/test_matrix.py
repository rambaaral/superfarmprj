"""상태 행렬 전수: docs/m0/parts/B-이용신청-심사.md 3-2(신청인 동작 × 상태), 3-3(담당자 동작 × 상태), 4절(상태별 가능 동작).

표를 그대로 시험 자료(아래 표)로 옮겨 모든 칸을 시험한다. 「안 됨」 칸은 문구까지 견준다.
신청은 실제 동작(저장 → 제출 → 접수 확인 …)으로 그 상태까지 끌고 간 것이다.
"""
from django.test import Client
from django.utils.html import escape

from accounts.errors import Refused
from applications import rules
from applications.models import Application

from .base import AppTestCase, form, role_member, upload

STATES = ["draft", "submitted", "amending", "needs_revision", "received", "review", "committee", "withdraw_requested",
          "selected", "rejected", "withdrawn"]

ACCESS = "이 신청에 접근할 권한이 없습니다."
EDIT_ONLY = "작성 중·제출 완료·수정 중·보완 요청 상태의 본인 신청만 수정할 수 있습니다."
RECEIVED_EDIT = ("접수 확인 이후에는 신청 내용을 직접 고칠 수 없습니다. 고칠 내용이 있으면 superfarm@su-pa-fa-mu.com으로 문의해 주세요. "
                 "담당자가 보완 요청을 하면 다시 고칠 수 있습니다.")
REOPEN_ONLY = "제출 완료 상태의 본인 신청만 직접 수정할 수 있습니다. 접수 확인 이후에는 superfarm@su-pa-fa-mu.com으로 문의해 주세요."
CANCEL_ONLY = "수정 중인 신청만 취소할 수 있습니다."
SUBMIT_NO = "지금은 제출할 수 없습니다."
WITHDRAW_NO = ("진행 중인 본인 신청만 철회하거나 철회를 요청할 수 있습니다. 선정 뒤 이용을 그만두는 일(발급 계정 이용 종료)은 "
               "신청 철회와 다른 절차이니 Q&A로 문의해 주세요.")
DELETE_NO = "한 번도 제출하지 않은 작성 중 신청만 삭제할 수 있습니다."
CORRECTION_NO = "결과(선정·미선정)가 난 신청에서, 정정 요청 기간 안에만 정정을 요청할 수 있습니다."
STEP_NO = "허용되지 않는 단계 변경입니다."
ADMIN_ONLY = "관리자만 심사 상태를 변경할 수 있습니다."
STAFF_NO = "작성 중·철회한 신청에는 담당자 확정 값을 적지 않습니다."
NO_PENDING = "처리할 정정 요청이 없습니다."

# ── 3-2 신청인 동작 × 현재 상태 → 다음 상태. 값: 다음 상태 글자 = 됨, ("no", 문구) = 안 됨, "deleted" = 행 삭제 ──
# 철회 칸은 (접수 확인 이력 없음, 이력 있음) 두 값이다. None은 그 조합이 생기지 않는 칸(이력을 직접 고쳐서 따로 시험).
APPLICANT = {
    "draft": {"save": "draft", "reopen": ("no", REOPEN_ONLY), "cancel_amend": ("no", CANCEL_ONLY), "submit": "submitted",
              "withdraw": (("no", WITHDRAW_NO), None), "delete": "deleted", "correction_request": ("no", CORRECTION_NO)},
    "submitted": {"save": "amending", "reopen": "submitted", "cancel_amend": ("no", CANCEL_ONLY), "submit": ("no", SUBMIT_NO),
                  "withdraw": ("withdrawn", "withdraw_requested"), "delete": ("no", DELETE_NO),
                  "correction_request": ("no", CORRECTION_NO)},
    "amending": {"save": "amending", "reopen": ("no", REOPEN_ONLY), "cancel_amend": "submitted", "submit": "submitted",
                 "withdraw": ("withdrawn", "withdraw_requested"), "delete": ("no", DELETE_NO),
                 "correction_request": ("no", CORRECTION_NO)},
    "needs_revision": {"save": "needs_revision", "reopen": ("no", REOPEN_ONLY), "cancel_amend": ("no", CANCEL_ONLY),
                       "submit": "submitted", "withdraw": ("withdrawn", "withdraw_requested"), "delete": ("no", DELETE_NO),
                       "correction_request": ("no", CORRECTION_NO)},
    "received": {"save": ("no", RECEIVED_EDIT), "reopen": ("no", RECEIVED_EDIT), "cancel_amend": ("no", CANCEL_ONLY),
                 "submit": ("no", SUBMIT_NO), "withdraw": (None, "withdraw_requested"), "delete": ("no", DELETE_NO),
                 "correction_request": ("no", CORRECTION_NO)},
    "review": {"save": ("no", EDIT_ONLY), "reopen": ("no", REOPEN_ONLY), "cancel_amend": ("no", CANCEL_ONLY),
               "submit": ("no", SUBMIT_NO), "withdraw": (None, "withdraw_requested"), "delete": ("no", DELETE_NO),
               "correction_request": ("no", CORRECTION_NO)},
    "committee": {"save": ("no", EDIT_ONLY), "reopen": ("no", REOPEN_ONLY), "cancel_amend": ("no", CANCEL_ONLY),
                  "submit": ("no", SUBMIT_NO), "withdraw": (None, "withdraw_requested"), "delete": ("no", DELETE_NO),
                  "correction_request": ("no", CORRECTION_NO)},
    "withdraw_requested": {"save": ("no", EDIT_ONLY), "reopen": ("no", REOPEN_ONLY), "cancel_amend": ("no", CANCEL_ONLY),
                           "submit": ("no", SUBMIT_NO), "withdraw": (None, ("no", WITHDRAW_NO)), "delete": ("no", DELETE_NO),
                           "correction_request": ("no", CORRECTION_NO)},
    "selected": {"save": ("no", EDIT_ONLY), "reopen": ("no", REOPEN_ONLY), "cancel_amend": ("no", CANCEL_ONLY),
                 "submit": ("no", SUBMIT_NO), "withdraw": (None, ("no", WITHDRAW_NO)), "delete": ("no", DELETE_NO),
                 "correction_request": "selected"},
    "rejected": {"save": ("no", EDIT_ONLY), "reopen": ("no", REOPEN_ONLY), "cancel_amend": ("no", CANCEL_ONLY),
                 "submit": ("no", SUBMIT_NO), "withdraw": (None, ("no", WITHDRAW_NO)), "delete": ("no", DELETE_NO),
                 "correction_request": "rejected"},
    "withdrawn": {"save": ("no", EDIT_ONLY), "reopen": ("no", REOPEN_ONLY), "cancel_amend": ("no", CANCEL_ONLY),
                  "submit": ("no", SUBMIT_NO), "withdraw": (("no", WITHDRAW_NO), ("no", WITHDRAW_NO)), "delete": ("no", DELETE_NO),
                  "correction_request": ("no", CORRECTION_NO)},
}
APPLICANT_OPS = ["save", "reopen", "cancel_amend", "submit", "withdraw", "delete", "correction_request"]

# ── 3-3 담당자 전이: 현재 상태 → 됨인 다음 상태. 표에 없는 칸은 모두 「허용되지 않는 단계 변경입니다.」 ──
TARGETS = ["received", "review", "committee", "selected", "rejected", "needs_revision", "withdrawn", "submitted", "draft",
           "amending", "withdraw_requested"]
STAFF_MOVES = {
    "draft": [], "submitted": ["received", "needs_revision"], "amending": [], "received": ["review", "needs_revision"],
    "review": ["committee", "rejected", "needs_revision"], "committee": ["selected", "rejected", "needs_revision"],
    "needs_revision": [], "withdraw_requested": ["withdrawn"],  # + 반려: 요청 때 기록한 이전 단계(따로 시험)
    "selected": [], "rejected": [], "withdrawn": [],
}
STAFF_VALUES_OK = {s: s not in ("draft", "withdrawn") for s in STATES}
CORRECTION_TARGETS = {"selected": ["rejected", "review"], "rejected": ["selected", "review"]}


class ApplicantMatrixTests(AppTestCase):
    """3-2 표."""

    def fields_for(self, op):
        return {
            "save": {k: v for k, v in form(purpose="행렬 시험으로 고친 목적", confirm_duplicate="1").items() if k != "op"},
            "submit": {"attest": "1"},
            "withdraw": {"confirm_withdraw": "1", "reason": "가상 철회 사유"},
            "delete": {"confirm_delete": "1"},
            "correction_request": {"correction_reason": "가상 정정 사유"},
        }.get(op, {})

    def run_cell(self, state, op, expected, received):
        app = self.build(state, received=received)
        self.assertEqual(app.state, state)
        self.assertEqual(rules.ever_received(app), bool(received) or state in ("received", "review", "committee", "withdraw_requested",
                                                                                 "selected", "rejected"))
        before = (app.state, app.version, app.data, len(app.history))
        files = {"signed": upload()} if op == "submit" else {}
        if isinstance(expected, tuple):
            with self.assertRaises(Refused) as caught:
                self.act(self.owner, op, app, files=files, **self.fields_for(op))
            self.assertEqual(caught.exception.message, expected[1])
            after = self.fresh(app)
            self.assertEqual((after.state, after.version, after.data, len(after.history)), before, "거절된 요청은 아무것도 바꾸지 않는다")
            return
        result = self.act(self.owner, op, app, files=files, **self.fields_for(op))
        if expected == "deleted":
            self.assertFalse(Application.objects.filter(pk=app.pk).exists())
            self.assertEqual(result["redirect"], "/application-status/?view=status&saved=1&result=delete")
            return
        after = self.fresh(app)
        self.assertEqual(after.state, expected)
        # 3-4: 버전은 reopen·정정 요청만 그대로, 나머지는 1 오른다
        self.assertEqual(after.version, app.version + (0 if op in ("reopen", "correction_request") else 1))
        if op == "reopen":
            self.assertEqual((after.data, len(after.history)), (app.data, len(app.history)), "수정 시작은 아무것도 바꾸지 않는다(F2)")
            self.assertEqual(result["redirect"], f"/application/?view=apply&id={app.pk}&saved=1&result=reopen")
        if op == "correction_request":
            self.assertEqual(after.data["_correction"]["role"], "applicant")
            self.assertEqual(after.data["_correction"]["reason"], "가상 정정 사유")
            self.assertEqual(after.history[-1]["type"], "correction_requested")

    def test_every_cell(self):
        cells = 0
        for state in STATES:
            for op in APPLICANT_OPS:
                expected = APPLICANT[state][op]
                variants = [(False, expected[0]), (True, expected[1])] if op == "withdraw" else [(None, expected)]
                for received, want in variants:
                    if want is None:
                        continue
                    with self.subTest(state=state, op=op, received=received):
                        self.run_cell(state, op, want, received)
                        cells += 1
        self.assertEqual(cells, 11 * 6 + 15)  # 철회 칸은 이력 유무 두 갈래 가운데 생길 수 있는 15칸

    def test_no_application_row(self):
        """표의 (없음) 줄: 저장은 새 작성 중 신청을 만들고, 나머지는 「안 됨」."""
        result = self.act(self.owner, "save", **{k: v for k, v in form().items() if k != "op"})
        app = Application.objects.get(pk=result["id"])
        self.assertEqual((app.state, app.version, app.receipt), ("draft", 1, ""))
        self.assertEqual([e["type"] for e in app.history], ["save"])
        self.assertEqual(app.history[0]["text"], "신청 작성 시작")
        for op in APPLICANT_OPS[1:]:
            for missing in ("", "0", "999999"):
                with self.subTest(op=op, id=missing), self.assertRaises(Refused) as caught:
                    self.act(self.owner, op, id=missing, version="1", **self.fields_for(op))
                self.assertEqual(caught.exception.message, ACCESS)

    def test_received_states_without_received_history_withdraw_at_once(self):
        """표의 괄호: 접수 확인 이력이 없는 자료라면 접수 확인·검토·심의 상태에서도 바로 철회된다(판정은 상태가 아니라 이력)."""
        for state in ("received", "review", "committee"):
            with self.subTest(state=state):
                app = self.build(state)
                Application.objects.filter(pk=app.pk).update(history=[e for e in app.history if e["type"] != "received"])
                self.act(self.owner, "withdraw", app, confirm_withdraw="1")
                self.assertEqual(self.fresh(app).state, "withdrawn")

    def test_resubmit_returns_to_stage_chosen_at_revision_request(self):
        for stage, choice, expected in (("received", "", "received"), ("review", "", "review"), ("committee", "", "committee"),
                                        ("review", "submitted", "submitted"), ("submitted", "", "submitted")):
            with self.subTest(stage=stage, choice=choice):
                app = self.build(stage)
                app = self.move(app, "needs_revision", revision_return=choice)
                app = self.submit(app)
                self.assertEqual(app.state, expected)
                self.assertEqual(app.history[-1]["return"], expected)

    def test_amending_withdraw_restores_submitted_copy_and_project_key(self):
        """수정 중 철회는 내용을 수정 전 제출본으로 되돌린다. F4: 과제 키도 그 내용으로 다시 계산한다."""
        app = self.build("submitted")
        key_before, data_before = app.project_key, app.data
        self.act(self.owner, "save", app, **{k: v for k, v in form(project_no="PJ-CHANGED").items() if k != "op"})
        amending = self.fresh(app)
        self.assertNotEqual(amending.project_key, key_before)
        self.act(self.owner, "withdraw", amending, confirm_withdraw="1")
        after = self.fresh(app)
        self.assertEqual(after.state, "withdrawn")
        self.assertEqual(rules.public_data(after.data), rules.public_data(data_before))
        self.assertEqual(after.project_key, key_before)
        self.assertFalse(any("previous_data" in e for e in after.history), "수정 전 사본은 이력에 남기지 않는다")

    def test_cancel_amend_restores(self):
        app = self.build("submitted")
        self.act(self.owner, "save", app, **{k: v for k, v in form(purpose="고친 목적").items() if k != "op"})
        amending = self.fresh(app)
        self.assertEqual(amending.history[-2]["type"], "amend_snapshot")
        self.assertEqual(amending.history[-2]["previous_data"]["purpose"], "문서 생성 대조 시험입니다.")
        self.act(self.owner, "cancel_amend", amending)
        after = self.fresh(app)
        self.assertEqual((after.state, after.data["purpose"]), ("submitted", "문서 생성 대조 시험입니다."))
        self.assertEqual(after.history[-1]["text"], "수정을 취소하고 이전 제출본으로 복원했습니다.")
        self.assertFalse(any("previous_data" in e for e in after.history))

    def test_cancel_amend_by_staff_and_missing_snapshot(self):
        app = self.build("amending")
        self.act(self.staff, "cancel_amend", app)
        self.assertEqual(self.fresh(app).state, "submitted")
        app = self.build("amending", project_no="PJ-2")
        Application.objects.filter(pk=app.pk).update(history=[e for e in app.history if e["type"] != "amend_snapshot"])
        with self.assertRaises(Refused) as caught:
            self.act(self.owner, "cancel_amend", app)
        self.assertEqual(caught.exception.message, "복원할 제출본을 확인할 수 없습니다. 담당자에게 문의해 주세요.")

    def test_confirm_boxes_and_reason_limits(self):
        cases = [
            ("submitted", False, "withdraw", {}, "철회 확인란에 체크해 주세요. 철회하면 되돌릴 수 없습니다."),
            ("received", None, "withdraw", {}, "철회 요청 확인란에 체크해 주세요."),
            ("submitted", False, "withdraw", {"confirm_withdraw": "1", "reason": "가" * 501}, "철회 사유는 500자 이내로 입력해 주세요."),
            ("draft", None, "delete", {}, "삭제 확인란에 체크해 주세요. 삭제하면 되돌릴 수 없습니다."),
            ("selected", None, "correction_request", {}, "정정 요청 사유를 1,000자 이내로 적어 주세요."),
            ("selected", None, "correction_request", {"correction_reason": "가" * 1001}, "정정 요청 사유를 1,000자 이내로 적어 주세요."),
            ("draft", None, "submit", {}, "최종 문서 확인에 체크해 주세요."),
        ]
        for state, received, op, fields, message in cases:
            with self.subTest(state=state, op=op, fields=list(fields)), self.assertRaises(Refused) as caught:
                self.act(self.owner, op, self.build(state, received=received), files={"signed": upload()}, **fields)
            self.assertEqual(caught.exception.message, message)

    def test_second_correction_request_refused(self):
        app = self.build("selected")
        self.act(self.owner, "correction_request", app, correction_reason="첫 요청")
        with self.assertRaises(Refused) as caught:
            self.act(self.owner, "correction_request", app, correction_reason="둘째 요청")
        self.assertEqual(caught.exception.message, "이미 처리를 기다리는 정정 요청이 있습니다.")

    def test_other_member_gets_access_error_for_every_action(self):
        for state in ("draft", "submitted", "selected"):
            app = self.build(state)
            for op in APPLICANT_OPS:
                with self.subTest(state=state, op=op), self.assertRaises(Refused) as caught:
                    self.act(self.other, op, app, files={"signed": upload()}, **self.fields_for(op))
                self.assertEqual(caught.exception.message, ACCESS)
                self.assertEqual(self.fresh(app).version, app.version)


class StaffMatrixTests(AppTestCase):
    """3-3 표."""

    def move_fields(self, target):
        fields = {"next": target}
        if target in ("needs_revision", "rejected"):
            fields.update(reason="기타", note="가상 사유")
        return fields

    def test_every_transition_cell(self):
        cells = 0
        for state in STATES:
            for target in TARGETS:
                with self.subTest(state=state, target=target):
                    app = self.build(state)
                    allowed = target in STAFF_MOVES[state]
                    if state == "withdraw_requested" and target == "received":
                        allowed = True  # 반려: 요청 전 단계(이 자료는 접수 확인에서 요청했다)
                    if allowed:
                        self.act(self.staff, "transition", app, **self.move_fields(target))
                        after = self.fresh(app)
                        self.assertEqual((after.state, after.version), (target, app.version + 1))
                    else:
                        with self.assertRaises(Refused) as caught:
                            self.act(self.staff, "transition", app, **self.move_fields(target))
                        self.assertEqual(caught.exception.message, STEP_NO)
                        self.assertEqual(self.fresh(app).version, app.version)
                    cells += 1
        self.assertEqual(cells, 11 * 11)

    def test_withdraw_request_decline_goes_back_to_recorded_stage_as_dedicated_event(self):
        """철회 요청 반려 → 요청 때 기록한 이전 단계. F3: 이전 단계 이름이 아니라 전용 이벤트로 적는다."""
        for stage in ("submitted", "received", "review", "committee", "needs_revision"):
            with self.subTest(stage=stage):
                if stage == "submitted":
                    app = self.build("submitted", received=True)
                elif stage == "needs_revision":
                    app = self.move(self.build("received"), "needs_revision", revision_due="2099-12-31")
                else:
                    app = self.build(stage)
                self.act(self.owner, "withdraw", app, confirm_withdraw="1")
                requested = self.fresh(app)
                self.assertEqual((requested.state, requested.history[-1]["previous_state"]), ("withdraw_requested", stage))
                self.assertEqual(sorted(rules.next_states(requested)), sorted({"withdrawn", stage}))
                for other in ("submitted", "received", "review", "committee", "needs_revision"):
                    if other != stage:
                        with self.assertRaises(Refused) as caught:
                            self.act(self.staff, "transition", requested, next=other)
                        self.assertEqual(caught.exception.message, STEP_NO)
                submitted_before = sum(1 for e in requested.history if e["type"] == "submitted")
                self.act(self.staff, "transition", requested, next=stage, note="아직 철회하지 않습니다")
                after = self.fresh(app)
                self.assertEqual(after.state, stage)
                last = after.history[-1]
                self.assertEqual((last["type"], last["to"]), ("withdraw_declined", stage))
                self.assertEqual(last["text"], "철회 요청 반려 · 이전 단계로 돌아감\n아직 철회하지 않습니다")
                self.assertEqual(sum(1 for e in after.history if e["type"] == "submitted"), submitted_before, "재제출로 세지 않는다")
                self.assertEqual(rules.latest_decision(after), last, "「최근 처리」는 반려를 보여 준다")
                self.assertEqual(rules.event_label("withdraw_declined"), "철회 요청 반려")
                if stage == "needs_revision":  # 보완 기한·돌아갈 단계는 실제 보완 요청 이벤트의 것을 쓴다
                    self.assertEqual(rules.revision_return(after), "received")
                    self.assertIn("보완 제출 기한: 2099-12-31", rules.revision_note(after))

    def test_withdraw_request_with_unknown_previous_stage_has_no_decline_choice(self):
        app = self.build("withdraw_requested")
        history = list(app.history)
        history[-1] = {**history[-1], "previous_state": "amending"}
        Application.objects.filter(pk=app.pk).update(history=history)
        self.assertEqual(rules.next_states(self.fresh(app)), ["withdrawn"])

    def test_withdraw_request_confirm(self):
        app = self.build("withdraw_requested")
        self.act(self.staff, "transition", app, next="withdrawn", note="확인했습니다", reason="기타")
        after = self.fresh(app)
        self.assertEqual(after.state, "withdrawn")
        self.assertEqual(after.history[-1]["text"], "철회 요청 확인 · 철회\n확인했습니다")
        self.assertNotIn("reason", after.history[-1], "철회 요청 처리는 사유 선택 없이 메시지만")
        with self.assertRaises(Refused) as caught:
            self.act(self.staff, "transition", self.build("withdraw_requested", project_no="PJ-3"), next="withdrawn", memo="가" * 1001)
        self.assertEqual(caught.exception.message, "메시지·내부 메모는 1,000자 이내로 적어 주세요.")

    def test_transition_conditions(self):
        # 사유
        app = self.build("submitted")
        for fields, message in (
            ({"next": "needs_revision"}, "보완 요청·미선정은 처리 사유를 골라야 합니다."),
            ({"next": "needs_revision", "reason": "없는 사유"}, "고른 처리 사유가 지금 사유 목록에 없습니다. 화면을 새로고침한 뒤 다시 골라 주세요."),
            ({"next": "needs_revision", "reason": "기타"}, "처리 사유가 「기타」이면 신청인에게 보내는 메시지를 적어 주세요."),
            ({"next": "received", "reason": "기타"},
             "처리 사유 선택은 보완 요청·미선정에만 씁니다. 다른 단계는 메시지만 적어 주세요."),
            ({"next": "received", "note": "가" * 1001}, "신청인에게 보내는 메시지는 1,000자 이내로 적어 주세요."),
            ({"next": "received", "memo": "가" * 1001}, "내부 메모는 1,000자 이내로 적어 주세요."),
            ({"next": "needs_revision", "reason": "서명·날인 누락", "revision_due": "내일"}, "보완 제출 기한을 날짜로 적어 주세요."),
            ({"next": "needs_revision", "reason": "서명·날인 누락", "revision_due": "2020-01-01"}, "보완 제출 기한은 오늘이나 그 뒤여야 합니다."),
            ({"next": "needs_revision", "reason": "서명·날인 누락", "revision_return": "review"},
             "다시 제출한 뒤 돌아갈 단계는 「제출 완료(처음부터)」나 지금 단계만 고를 수 있습니다."),
        ):
            with self.subTest(fields=fields), self.assertRaises(Refused) as caught:
                self.act(self.staff, "transition", app, **fields)
            self.assertEqual(caught.exception.message, message)
        # 사유·메시지·내부 메모가 이력에 따로 남는다
        self.act(self.staff, "transition", app, next="needs_revision", reason="서명·날인 누락", note="날인이 없습니다", memo="내부용")
        event = self.fresh(app).history[-1]
        self.assertEqual((event["type"], event["text"], event["reason"], event["message"], event["internal"]),
                         ("needs_revision", "사유: 서명·날인 누락\n날인이 없습니다", "서명·날인 누락", "날인이 없습니다", "내부용"))
        self.assertEqual(event["revision"], {"due": "", "return": "submitted"})

    def test_received_needs_no_letter_confirmation(self):
        """P030: 공문 기능은 없다. 접수 확인에 공문 수신 확인이 필요 없고 공문 상태를 적지 않는다."""
        app = self.build("submitted")
        self.assertNotIn("_letter", app.data)
        self.act(self.staff, "transition", app, next="received")
        after = self.fresh(app)
        self.assertEqual(after.state, "received")
        self.assertNotIn("_letter", after.data)

    def test_old_letter_records_are_kept_but_not_used(self):
        """공문 기능이 있던 때의 자료(_letter·_official_doc_no)는 그대로 남고, 접수 확인을 막지 않는다."""
        app = self.build("submitted")
        old = {"required": True, "mode": "sent", "sent_info": "가상 발송", "sent_at": "", "received_at": "", "received_by": 0}
        Application.objects.filter(pk=app.pk).update(data={**app.data, "_letter": old, "_official_doc_no": "가상-1"})
        app = self.fresh(app)
        self.act(self.staff, "staff", app, alloc_nodes="4")
        self.act(self.staff, "transition", self.fresh(app), next="received")
        after = self.fresh(app)
        self.assertEqual((after.state, after.data["_letter"], after.data["_official_doc_no"]), ("received", old, "가상-1"))
        self.assertNotIn("_letter", rules.public_data(after.data))

    def test_over_request_needs_allocation_before_selection(self):
        app = self.build("committee", nodes="128", nodes_over_reason="가상 초과 사유")
        with self.assertRaises(Refused) as caught:
            self.act(self.staff, "transition", app, next="selected")
        self.assertEqual(caught.exception.message, "100노드 초과 요청입니다. 자동 승인하지 않으므로 「담당자 확정 값」에서 배정 승인량(노드)을 "
                                                   "먼저 적은 뒤 선정해 주세요.")
        self.act(self.staff, "staff", app, alloc_nodes="64")
        self.act(self.staff, "transition", app, next="selected")
        self.assertEqual(self.fresh(app).state, "selected")

    def test_staff_values_every_state(self):
        for state in STATES:
            with self.subTest(state=state):
                app = self.build(state)
                if STAFF_VALUES_OK[state]:
                    self.act(self.staff, "staff", app, alloc_nodes="4", alloc_disk="50", fee_final="paid", issued_account="hpc_user1")
                    after = self.fresh(app)
                    self.assertEqual((after.state, after.version), (state, app.version), "상태와 버전은 그대로")
                    staff = after.data["_staff"]
                    self.assertEqual((staff["alloc_nodes"], staff["alloc_disk"], staff["fee_final"], staff["issued_account"], staff["by"]),
                                     (4, 50, "paid", "hpc_user1", self.staff.pk))
                    self.assertEqual(after.history[-1]["type"], "staff")
                    self.assertTrue(after.history[-1]["text"].startswith("담당자 확정 값 변경: 배정 승인량(노드), 배정 승인량(디스크), "
                                                                       "최종 사용료 구분, 발급 계정명"))
                else:
                    with self.assertRaises(Refused) as caught:
                        self.act(self.staff, "staff", app, alloc_nodes="4")
                    self.assertEqual(caught.exception.message, STAFF_NO)

    def test_staff_values_input(self):
        app = self.build("submitted")
        for fields, message in (
            ({"alloc_nodes": "0"}, "배정 승인량(노드)은(는) 1 이상의 정수로 적어 주세요(비우면 정하지 않음)."),
            ({"alloc_disk": "1000001"}, "배정 승인량(디스크 GB)은(는) 1 이상의 정수로 적어 주세요(비우면 정하지 않음)."),
            ({"fee_final": "half"}, "최종 사용료 구분을 다시 골라 주세요."),
            ({"issued_account": "AB"}, "발급 계정명: 희망 계정명은 영문 소문자·숫자·밑줄(_)만 써서 5자 이상으로 입력해 주세요."),
        ):
            with self.subTest(fields=fields), self.assertRaises(Refused) as caught:
                self.act(self.staff, "staff", app, **fields)
            self.assertEqual(caught.exception.message, message)
        # P030: 공문 기능은 없다. 옛 칸 이름으로 보내도 아무것도 적지 않는다.
        self.act(self.staff, "staff", app, letter_field="1", letter_received="1", official_doc_no="가상-2026-1")
        after = self.fresh(app)
        self.assertEqual(after.history[-1]["text"], "담당자 확정 값 변경: 변경 없음")
        self.assertNotIn("_letter", after.data)
        self.assertNotIn("_official_doc_no", after.data)
        self.act(self.staff, "staff", app)
        self.assertEqual(self.fresh(app).history[-1]["text"], "담당자 확정 값 변경: 변경 없음")

    def test_applicant_save_keeps_staff_values(self):
        app = self.build("submitted")
        self.act(self.staff, "staff", app, alloc_nodes="4")
        self.act(self.owner, "save", app, **{k: v for k, v in form(purpose="고침").items() if k != "op"})
        after = self.fresh(app)
        self.assertEqual(after.data["_staff"]["alloc_nodes"], 4)
        self.assertEqual(len(after.data["_versions"]), 1)

    def test_correction_decide_every_state(self):
        for state in STATES:
            with self.subTest(state=state, pending=False), self.assertRaises(Refused) as caught:
                self.act(self.staff, "correction_decide", self.build(state), decision="approve", correction_to="review",
                         correction_note="가상")
            self.assertEqual(caught.exception.message, NO_PENDING)
        for state, targets in CORRECTION_TARGETS.items():
            for target in targets:
                with self.subTest(state=state, target=target):
                    app = self.build(state)
                    self.act(self.owner, "correction_request", app, correction_reason="가상 요청 사유")
                    result = self.act(self.staff, "correction_decide", app, decision="approve", correction_to=target,
                                      correction_note="가상 처리 사유")
                    after = self.fresh(app)
                    self.assertEqual((after.state, after.version), (target, app.version + 1))
                    self.assertNotIn("_correction", after.data)
                    event = after.history[-1]
                    self.assertEqual(event["type"], target)
                    self.assertEqual(event["text"], f"결과 정정: {rules.state_label(state)} → {rules.state_label(target)} · 사유: 가상 처리 사유")
                    self.assertEqual((event["correction"]["from"], event["correction"]["to"], event["correction"]["role"],
                                      event["correction"]["request_reason"]), (state, target, "applicant", "가상 요청 사유"))
                    self.assertEqual((result["result"], result["notice"]), ("corrected", {"from": state, "to": target,
                                                                                         "reason": "가상 처리 사유"}))
            with self.subTest(state=state, target="same"):
                app = self.build(state)
                self.act(self.owner, "correction_request", app, correction_reason="가상")
                for fields, message in (
                    ({"decision": "approve", "correction_to": state, "correction_note": "가상"}, "정정할 결과를 다시 골라 주세요."),
                    ({"decision": "approve", "correction_to": "committee", "correction_note": "가상"}, "정정할 결과를 다시 골라 주세요."),
                    ({"decision": "approve", "correction_to": "review"}, "정정 처리 사유(신청인에게 보임)를 1,000자 이내로 적어 주세요."),
                    ({"decision": "", "correction_note": "가상"}, "승인 또는 반려를 골라 주세요."),
                ):
                    with self.assertRaises(Refused) as caught:
                        self.act(self.staff, "correction_decide", app, **fields)
                    self.assertEqual(caught.exception.message, message)
                result = self.act(self.staff, "correction_decide", app, decision="decline", correction_note="가상 반려 사유")
                after = self.fresh(app)
                self.assertEqual((after.state, after.version, result["result"]), (state, app.version, "correction_declined"))
                self.assertNotIn("_correction", after.data)
                self.assertEqual((after.history[-1]["type"], after.history[-1]["text"]),
                                 ("correction_declined", "정정 요청 반려 · 사유: 가상 반려 사유"))

    def test_correction_to_selected_needs_allocation_for_over_request(self):
        app = self.build("rejected", nodes="128", nodes_over_reason="가상 초과 사유")
        self.act(self.staff, "correction_request", app, correction_reason="담당자 요청")
        self.assertEqual(self.fresh(app).data["_correction"]["role"], "staff")
        # M4: 요청한 사람은 스스로 승인하지 못한다. 다른 사이트 관리자가 처리한다.
        decider = role_member("site-admin-decider@example.org", "사이트 관리자")
        with self.assertRaises(Refused) as caught:
            self.act(decider, "correction_decide", app, decision="approve", correction_to="selected", correction_note="가상")
        self.assertEqual(caught.exception.message, "100노드 초과 요청입니다. 「담당자 확정 값」에서 배정 승인량(노드)을 먼저 적은 뒤 선정으로 "
                                                   "정정해 주세요.")

    def test_members_cannot_use_staff_actions(self):
        app = self.build("selected")
        self.act(self.owner, "correction_request", app, correction_reason="가상")
        for user in (self.owner, self.other):
            for op, fields in (("transition", {"next": "review"}), ("staff", {"alloc_nodes": "1"}),
                               ("correction_decide", {"decision": "decline", "correction_note": "가상"})):
                with self.subTest(user=user.email, op=op), self.assertRaises(Refused) as caught:
                    self.act(user, op, app, **fields)
                # 전이는 신청을 먼저 읽으므로 남의 신청이면 접근 문구가 먼저다. 담당자 값·정정 처리는 권한 검사가 먼저다.
                expected = ACCESS if (op == "transition" and user is self.other) else ADMIN_ONLY
                self.assertEqual(caught.exception.message, expected)
        with self.assertRaises(Refused) as caught:
            self.act(self.other, "correction_request", app, correction_reason="가상")
        self.assertEqual(caught.exception.message, ACCESS)


class StateScreenMatrixTests(AppTestCase):
    """4절 상태별 가능 동작: 상세 화면에 보이는 양식과 실제 동작이 표와 같은지."""

    # 상태: (내용 수정, 서명본 제출·첨부 추가, 철회(요청), 정정 요청, 삭제)
    TABLE = {
        "draft": (True, True, "", False, True),
        "submitted": (True, False, "now", False, False),
        "amending": (True, True, "now", False, False),
        "needs_revision": (True, True, "now", False, False),
        "received": (False, False, "request", False, False),
        "review": (False, False, "request", False, False),
        "committee": (False, False, "request", False, False),
        "withdraw_requested": (False, False, "", False, False),
        "selected": (False, False, "", True, False),
        "rejected": (False, False, "", True, False),
        "withdrawn": (False, False, "", False, False),
    }

    def test_every_row(self):
        client = Client()
        client.force_login(self.owner)
        for state, (edit, submit, withdraw, correction, delete) in self.TABLE.items():
            with self.subTest(state=state):
                app = self.build(state)
                html = client.get(f"/application-status/?view=detail&id={app.pk}").content.decode()
                self.assertEqual('name="op" value="submit"' in html, submit)
                self.assertEqual('enctype="multipart/form-data"' in html, submit, "첨부는 제출 양식에서만 올린다")
                self.assertEqual('name="op" value="withdraw"' in html, withdraw != "")
                self.assertEqual("<summary>신청 철회</summary>" in html, withdraw == "now")
                self.assertEqual("<summary>철회 요청</summary>" in html, withdraw == "request")
                self.assertEqual('name="op" value="correction_request"' in html, correction)
                self.assertEqual('name="op" value="delete"' in html, delete)
                self.assertEqual('name="op" value="reopen"' in html, state == "submitted")
                self.assertEqual('name="op" value="cancel_amend"' in html, state == "amending")
                for staff_op in ("transition", "staff", "correction_decide"):
                    self.assertNotIn(f'name="op" value="{staff_op}"', html, "담당자 양식은 M4")
                # 문서 내려받기는 모든 상태에서 된다
                for fmt in ("hwpx", "hwp", "pdf"):
                    self.assertIn(f'href="/application-status/?view=download&amp;id={app.pk}&amp;format={fmt}"', html)
                self.assertEqual(client.get(f"/application-status/?view=download&id={app.pk}&format=hwpx").status_code, 200)
                # 내용 수정: 작성 화면이 열리는지
                page = client.get(f"/application/?view=apply&id={app.pk}").content.decode()
                self.assertEqual('name="op" value="save"' in page, edit)
                if not edit:
                    self.assertIn(escape(RECEIVED_EDIT) if state == "received" else "수정할 수 없는 신청입니다.", page)
                # 올린 파일을 바꾸거나 지우는 동작은 없다
                self.assertNotIn("delete_file", html)
                # 안내 문구
                self.assertEqual("선정 뒤 이용을 그만두는 일(발급된 계정의 이용 종료)은 신청 철회와 다른 절차입니다." in html, state == "selected")
                self.assertEqual("같은 과제로 다시 신청하려면 새 신청을 작성해 주세요." in html, state == "withdrawn")

    def test_first_submit_only_inside_intake_window_but_resubmit_always(self):
        from .base import set_round

        client = Client()
        client.force_login(self.owner)
        draft = self.build("draft")
        revision = self.build("needs_revision", project_no="PJ-2")
        set_round(start="2020-01-01 00:00", end="2020-01-31 18:00")  # 접수 마감이 지난 회차
        html = client.get(f"/application-status/?view=detail&id={draft.pk}").content.decode()
        self.assertNotIn('name="op" value="submit"', html)
        self.assertIn("지금은 접수 기간이 아닙니다(접수 기간: 2020. 1. 1. 00:00 ~ 2020. 1. 31. 18:00). 접수 기간에 다시 신청해 주세요.", html)
        html = client.get(f"/application-status/?view=detail&id={revision.pk}").content.decode()
        self.assertIn('name="op" value="submit"', html, "보완 요청 뒤 재제출은 기간 밖에도 받는다")
        self.assertEqual(self.submit(revision).state, "submitted")
