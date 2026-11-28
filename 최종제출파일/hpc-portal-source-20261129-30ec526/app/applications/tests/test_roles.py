"""M4 담당자 역할(기능 목록 Q2): 역할 × 담당자 동작 × 상태 전수.

기준 표: docs/m0/parts/B-이용신청-심사.md 3-3(관리자 동작 × 현재 상태)과 과제 지시의 권한 표.
- 비로그인·회원·그룹 없는 is_staff·내용 담당: 담당자 동작이 하나도 안 된다(아무것도 안 바뀐다).
- 심사 담당: 전이·담당자 확정 값·정정 요청은 표대로, 정정 승인·반려는 안 된다.
- 사이트 관리자·superuser: 표대로 전부. 다만 본인이 요청한 정정은 본인이 승인하지 못한다.
"""
from django.contrib.auth.models import Group
from django.db import transaction
from django.test import Client

from accounts import roles
from accounts.errors import Refused
from accounts.models import User
from applications import service
from applications.models import Application, Mail
from core import texts

from .base import AppTestCase, member, role_member

STATES = ["draft", "submitted", "amending", "received", "review", "committee", "needs_revision", "withdraw_requested", "selected",
          "rejected", "withdrawn"]
TARGETS = ["received", "review", "committee", "selected", "rejected", "needs_revision", "withdrawn"]
# B 3-3: 현재 상태 → 일반 전이로 갈 수 있는 상태(철회 요청은 「철회」와 요청 전 단계로의 반려. 시험의 요청 전 단계는 접수 확인)
TRANSITION_TABLE = {
    "draft": [], "submitted": ["received", "needs_revision"], "amending": [], "received": ["review", "needs_revision"],
    "review": ["committee", "rejected", "needs_revision"], "committee": ["selected", "rejected", "needs_revision"],
    "needs_revision": [], "withdraw_requested": ["withdrawn", "received"], "selected": [], "rejected": [], "withdrawn": [],
}
STAFF_VALUE_STATES = [s for s in STATES if s not in ("draft", "withdrawn")]
CORRECTION_TABLE = {"selected": ["rejected", "review"], "rejected": ["selected", "review"]}
NO_ROLE = ["회원", "그룹 없는 is_staff", "내용 담당"]
ACCESS = "t202554b62f8a9ebfa058"  # 이 신청에 접근할 권한이 없습니다.
ADMIN_ONLY = "t8917ce06c2075599dcb5"  # 관리자만 …


def transition_fields(target):
    fields = {"next": target}
    if target in ("needs_revision", "rejected"):
        fields.update(reason="기타", note="가상 사유")
    return fields


class RoleBase(AppTestCase):
    def setUp(self):
        super().setUp()
        self.people = {
            "회원": self.other,
            "그룹 없는 is_staff": self.plain_staff("plain-staff@example.org"),
            "내용 담당": role_member("content@example.org", "내용 담당"),
            "심사 담당": role_member("reviewer@example.org", "심사 담당"),
            "사이트 관리자": role_member("site-admin@example.org", "사이트 관리자"),
            "superuser": self.staff,
        }
        self.site_admin2 = role_member("site-admin-2@example.org", "사이트 관리자")

    @staticmethod
    def plain_staff(email):
        user = member(email, verified=False)
        user.is_staff = True
        user.save()
        return user

    def snapshot(self, app):
        app = self.fresh(app)
        return app.state, app.version, len(app.history), app.data

    def attempt(self, user, op, app, **fields):
        """한 동작을 해 보고 (됐는지, 문구, 뒤 상태)를 돌려준 뒤 되돌린다."""
        sid = transaction.savepoint()
        try:
            self.act(user, op, app, **fields)
            return True, "", self.fresh(app).state
        except Refused as refused:
            return False, refused.message, self.fresh(app).state
        finally:
            transaction.savepoint_rollback(sid)


class RoleDefinitionTests(RoleBase):
    def test_groups_exist_from_migration(self):
        self.assertEqual(set(Group.objects.values_list("name", flat=True)), {"사이트 관리자", "심사 담당", "내용 담당"})
        perms = set(Group.objects.get(name="사이트 관리자").permissions.values_list("codename", flat=True))
        # M6: 글(공지·일정·알림판·FAQ·본문 그림) 관리와 Q&A 변경·보기 권한이 「내용 담당」「사이트 관리자」에 붙었다.
        content = {f"{action}_{model}" for model in ("notice", "event", "banner", "faq", "faqcategory", "image") for action in ("add", "change", "delete", "view")}
        content |= {"change_question", "view_question"}
        # P019: 포럼 글·댓글 관리는 「내용 담당」「사이트 관리자」, 포럼 이용 정지와 그 이력은 「사이트 관리자」만
        content |= {f"{action}_{model}" for model in ("forumpost", "forumcomment") for action in ("change", "delete", "view")}
        suspension = {"add_forumsuspension", "view_forumsuspension", "delete_forumsuspension", "view_forumsuspensionlog"}
        self.assertEqual(perms, {"add_user", "change_user", "view_user", "add_iprule", "change_iprule", "delete_iprule", "view_iprule"}
                         | content | suspension)
        self.assertEqual(Group.objects.get(name="심사 담당").permissions.count(), 0)
        self.assertEqual(set(Group.objects.get(name="내용 담당").permissions.values_list("codename", flat=True)), content)

    def test_role_predicates(self):
        expect = {  # (심사 동작, 사이트 관리자 동작, 내용 동작)
            "회원": (False, False, False), "그룹 없는 is_staff": (False, False, False), "내용 담당": (False, False, True),
            "심사 담당": (True, False, False), "사이트 관리자": (True, True, True), "superuser": (True, True, True),
        }
        for name, user in self.people.items():
            user = User.objects.get(pk=user.pk)
            self.assertEqual((roles.is_reviewer(user), roles.is_site_admin(user), roles.is_content_editor(user)), expect[name], name)

    def test_group_without_is_staff_closed_or_withdrawn_account_has_no_role(self):
        from django.utils import timezone

        user = member("group-only@example.org")
        user.groups.add(Group.objects.get(name="사이트 관리자"))
        self.assertFalse(roles.is_reviewer(User.objects.get(pk=user.pk)), "is_staff가 아니면 그룹이 있어도 담당자가 아니다")
        closed = role_member("closed@example.org", "사이트 관리자")
        closed.is_active = False
        closed.save()
        self.assertFalse(roles.is_site_admin(User.objects.get(pk=closed.pk)))
        gone = role_member("gone@example.org", "심사 담당")
        gone.withdrawn_at = timezone.now()
        gone.save()
        self.assertFalse(roles.is_reviewer(User.objects.get(pk=gone.pk)))
        from django.contrib.auth.models import AnonymousUser

        self.assertFalse(roles.is_reviewer(AnonymousUser()))
        self.assertFalse(roles.is_reviewer(None))


class RoleMatrixTests(RoleBase):
    """역할 × 동작 × 상태. 「안 됨」은 아무것도 바뀌지 않는 것까지 본다."""

    def build_all(self):
        apps = {}
        for state in STATES:
            app = self.build(state, received=True if state == "withdraw_requested" else None, project_no=f"PJ-ROLE-{state}")
            if state in CORRECTION_TABLE:  # 신청인이 정정을 요청해 둔 결과 신청
                self.act(self.owner, "correction_request", app, correction_reason="가상 정정 요청")
            apps[state] = self.fresh(app)
        return apps

    def test_every_cell(self):
        apps = self.build_all()
        cells = 0
        for state, app in apps.items():
            before = self.snapshot(app)
            for role, user in self.people.items():
                allowed_role = role not in NO_ROLE
                # 전이: 대상 7개
                for target in TARGETS:
                    with self.subTest(role=role, state=state, op="transition", target=target):
                        ok, message, after = self.attempt(user, "transition", app, **transition_fields(target))
                        expect = allowed_role and target in TRANSITION_TABLE[state]
                        self.assertEqual(ok, expect, message)
                        if ok:
                            self.assertEqual(after, target)
                        elif not allowed_role:
                            self.assertEqual(message, texts.text(ACCESS))
                        self.assertEqual(self.snapshot(app), before)
                        cells += 1
                # 담당자 확정 값
                with self.subTest(role=role, state=state, op="staff"):
                    ok, message, _ = self.attempt(user, "staff", app, alloc_nodes="4")
                    self.assertEqual(ok, allowed_role and state in STAFF_VALUE_STATES, message)
                    if not allowed_role:
                        self.assertEqual(message, texts.text(ADMIN_ONLY))
                    self.assertEqual(self.snapshot(app), before)
                    cells += 1
                # 정정 처리: 승인(대상 3개)·반려
                decider = role in ("사이트 관리자", "superuser")
                for target in ("selected", "rejected", "review"):
                    with self.subTest(role=role, state=state, op="correction approve", target=target):
                        ok, message, after = self.attempt(user, "correction_decide", app, decision="approve", correction_to=target,
                                                          correction_note="가상 처리 사유")
                        self.assertEqual(ok, decider and target in CORRECTION_TABLE.get(state, []), message)
                        if ok:
                            self.assertEqual(after, target)
                        elif not decider:
                            self.assertEqual(message, texts.text(ADMIN_ONLY))
                        self.assertEqual(self.snapshot(app), before)
                        cells += 1
                with self.subTest(role=role, state=state, op="correction decline"):
                    ok, message, _ = self.attempt(user, "correction_decide", app, decision="decline", correction_note="가상 반려 사유")
                    self.assertEqual(ok, decider and state in CORRECTION_TABLE, message)
                    if not decider:
                        self.assertEqual(message, texts.text(ADMIN_ONLY))
                    cells += 1
                # 남의 신청의 수정 취소(담당자도 됨)
                with self.subTest(role=role, state=state, op="cancel_amend"):
                    ok, message, _ = self.attempt(user, "cancel_amend", app)
                    self.assertEqual(ok, allowed_role and state == "amending", message)
                    cells += 1
        self.assertEqual(cells, len(STATES) * len(self.people) * (len(TARGETS) + 1 + 3 + 1 + 1))

    def test_correction_request_by_staff_roles(self):
        """결과 정정 「요청」: 심사 담당 이상은 남의 신청에도 요청할 수 있다. 그 밖의 역할은 접근 문구."""
        for state in STATES:
            app = self.build(state, received=True if state == "withdraw_requested" else None, project_no=f"PJ-REQ-{state}")
            before = self.snapshot(app)
            for role, user in self.people.items():
                with self.subTest(role=role, state=state):
                    ok, message, _ = self.attempt(user, "correction_request", app, correction_reason="담당자 요청")
                    self.assertEqual(ok, role not in NO_ROLE and state in CORRECTION_TABLE, message)
                    if role in NO_ROLE:
                        self.assertEqual(message, texts.text(ACCESS))
                    self.assertEqual(self.snapshot(app), before)

    def test_requester_cannot_approve_own_request(self):
        for name in ("사이트 관리자", "superuser"):
            requester = self.people[name]
            with self.subTest(requester=name):
                app = self.build("selected", project_no=f"PJ-SELF-{requester.pk}")
                self.act(requester, "correction_request", app, correction_reason="담당자 요청")
                with self.assertRaises(Refused) as caught:
                    self.act(requester, "correction_decide", app, decision="approve", correction_to="rejected", correction_note="가상")
                self.assertEqual(caught.exception.message, service.NEW_SELF_APPROVAL)
                self.assertEqual(self.fresh(app).state, "selected")
                self.assertIn("_correction", self.fresh(app).data)
                # 심사 담당은 누가 요청했든 처리하지 못한다
                with self.assertRaises(Refused) as caught:
                    self.act(self.people["심사 담당"], "correction_decide", app, decision="approve", correction_to="rejected",
                             correction_note="가상")
                self.assertEqual(caught.exception.message, texts.text(ADMIN_ONLY))
                # 다른 사이트 관리자는 승인한다
                self.act(self.site_admin2, "correction_decide", app, decision="approve", correction_to="rejected", correction_note="가상")
                self.assertEqual(self.fresh(app).state, "rejected")

    def test_owner_who_is_site_admin_cannot_approve_own_applicant_request(self):
        admin = self.people["사이트 관리자"]
        app = self.build("selected", user=admin, project_no="PJ-OWN-ADMIN")
        self.act(admin, "correction_request", app, correction_reason="본인 신청의 요청")
        self.assertEqual(self.fresh(app).data["_correction"]["role"], "applicant")
        with self.assertRaises(Refused) as caught:
            self.act(admin, "correction_decide", app, decision="approve", correction_to="review", correction_note="가상")
        self.assertEqual(caught.exception.message, service.NEW_SELF_APPROVAL)

    def test_requester_may_decline_own_request(self):
        admin = self.people["사이트 관리자"]
        app = self.build("rejected", project_no="PJ-SELF-DECLINE")
        self.act(admin, "correction_request", app, correction_reason="잘못 낸 요청")
        self.act(admin, "correction_decide", app, decision="decline", correction_note="요청을 거둡니다")
        after = self.fresh(app)
        self.assertEqual(after.state, "rejected")
        self.assertNotIn("_correction", after.data)


class RoleScreenTests(RoleBase):
    """주소로 보내는 요청(/application-status/)이 같은 표를 따르는지. 비로그인은 로그인 화면으로 간다."""

    def post(self, user, **fields):
        client = Client()
        if user:
            client.force_login(user)
        return client.post("/application-status/", fields)

    def test_anonymous_every_staff_action_every_state(self):
        client = Client()
        for state in STATES:
            app = self.build(state, received=True if state == "withdraw_requested" else None, project_no=f"PJ-ANON-{state}")
            before = self.snapshot(app)
            posts = [{"op": "transition", **transition_fields(t)} for t in TARGETS]
            posts += [{"op": "staff", "alloc_nodes": "4"},
                      {"op": "correction_decide", "decision": "approve", "correction_to": "review", "correction_note": "가상"},
                      {"op": "correction_decide", "decision": "decline", "correction_note": "가상"},
                      {"op": "correction_request", "correction_reason": "가상"}, {"op": "cancel_amend"}]
            for fields in posts:
                with self.subTest(state=state, **fields):
                    response = client.post("/application-status/", {**fields, "id": app.pk, "version": app.version})
                    self.assertEqual(response.status_code, 302)
                    self.assertTrue(response["Location"].startswith("/my-page/?redirect_to="))
                    self.assertEqual(self.snapshot(app), before)
            self.assertEqual(client.get(f"/application-status/?view=detail&id={app.pk}").status_code, 302)

    def test_post_by_role(self):
        for role, user in self.people.items():
            allowed = role not in NO_ROLE
            with self.subTest(role=role):
                app = self.build("submitted", project_no=f"PJ-POST-{user.pk}")
                response = self.post(user, op="transition", id=app.pk, version=app.version, next="received")
                self.assertEqual(response.status_code, 302 if allowed else 400)
                self.assertEqual(self.fresh(app).state, "received" if allowed else "submitted")
                app = self.fresh(app)
                response = self.post(user, op="staff", id=app.pk, version=app.version, alloc_nodes="8")
                self.assertEqual(response.status_code, 302 if allowed else 400)
                self.assertEqual("_staff" in self.fresh(app).data, allowed)
                if not allowed:
                    self.assertContains(response, texts.text(ADMIN_ONLY), status_code=400)

    def test_correction_decide_post_by_role(self):
        for role, user in self.people.items():
            with self.subTest(role=role):
                app = self.build("selected", project_no=f"PJ-DECIDE-{user.pk}")
                self.act(self.owner, "correction_request", app, correction_reason="가상")
                app = self.fresh(app)
                response = self.post(user, op="correction_decide", id=app.pk, version=app.version, decision="approve",
                                     correction_to="rejected", correction_note="가상 처리 사유")
                decider = role in ("사이트 관리자", "superuser")
                self.assertEqual(response.status_code, 302 if decider else 400)
                self.assertEqual(self.fresh(app).state, "rejected" if decider else "selected")

    def test_csrf_is_enforced_for_staff_posts(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.people["사이트 관리자"])
        app = self.build("submitted")
        response = client.post("/application-status/", {"op": "transition", "id": app.pk, "version": app.version, "next": "received"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.fresh(app).state, "submitted")
        self.assertEqual(Mail.objects.count(), 0)

    def test_reading_other_peoples_applications(self):
        app = self.build("submitted")
        self.mark_clean(app)
        token = app.files[0]["token"]
        for role, user in self.people.items():
            allowed = role not in NO_ROLE
            with self.subTest(role=role):
                client = Client()
                client.force_login(user)
                detail = client.get(f"/application-status/?view=detail&id={app.pk}")
                self.assertEqual(detail.status_code, 200 if allowed else 403)   # 권한 없음은 403(QA 2026-11-26)
                self.assertEqual("시험용 가상 과제" in detail.content.decode(), allowed)
                self.assertEqual(texts.text(ACCESS) in detail.content.decode(), not allowed)
                listing = client.get("/application-status/").content.decode()
                self.assertEqual(f"view=detail&amp;id={app.pk}" in listing, allowed)
                self.assertEqual(client.get(f"/application-status/?view=download&id={app.pk}&file={token}").status_code,
                                 200 if allowed else 403)
                self.assertEqual(client.get(f"/application-status/?view=download&id={app.pk}&format=hwpx").status_code,
                                 200 if allowed else 403)
                self.assertEqual(client.get(f"/application/?view=apply&id={app.pk}").status_code, 403)   # 담당자도 남의 신청은 고칠 수 없다(2026-11-27: 200이었다)
                self.assertNotIn('name="op" value="save"', client.get(f"/application/?view=apply&id={app.pk}").content.decode(),
                                 "작성 화면은 담당자도 남의 신청을 열 수 없다")
        self.assertEqual(Application.objects.get(pk=app.pk).state, "submitted")
