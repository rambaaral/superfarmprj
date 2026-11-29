"""메일 대기열(F5), 신호 연결, 담당자 묶음 알림(F3·F6·F7), 일괄 메일, 정리.

기준: docs/m0/parts/C-메일-예약작업-보관.md 1–5절, notify.php·status-notices.php·bulk-mail.php, 기능 목록 4절.
메일은 실제로 나가지 않는다(locmem). 웹 요청은 대기열에 넣기만 하고, 보내는 일은 mailer.run()(= 명령 hpc_send_mail)이 한다.
"""
import threading
from datetime import datetime, timedelta
from io import StringIO
from unittest import mock

from django.conf import settings
from django.core import mail
from django.core.management import call_command
from django.db import connection
from django.test import Client, TransactionTestCase
from django.utils import timezone

from accounts.errors import Refused
from accounts.models import User
from applications import config, mailer, service
from applications.models import Application, BulkCampaign, BulkDraft, Counter, Digest, Mail, Setting, SettingLog

from .base import AppTestCase, member, role_member, no_round

MIN5 = timedelta(minutes=5)


def at(text):
    return timezone.make_aware(datetime.strptime(text, "%Y-%m-%d %H:%M"))


def notify(**values):
    Setting.objects.update_or_create(key="notify_settings", defaults={"value": values})


def bulk_on(per_hour=100, enabled=True):
    Setting.objects.update_or_create(key="bulk_settings", defaults={"value": {"enabled": enabled, "per_hour": per_hour}})


class SignalQueueTests(AppTestCase):
    """어떤 동작이 대기열에 무엇을 넣는지(C 2.1절). 기본 설정에서는 처리 상태 안내·정정 안내만 생긴다."""

    def test_default_settings_queue_nothing_on_submit_and_applicant_actions(self):
        app = self.build("submitted")
        self.act(self.owner, "reopen", app)
        self.assertEqual(Mail.objects.count(), 0, "접수 확인 메일은 기본 꺼짐")
        self.act(self.owner, "withdraw", app, confirm_withdraw="1")  # 접수 확인 전 바로 철회: 메일 없음
        self.assertEqual(Mail.objects.count(), 0)
        self.assertEqual(mailer.run(), {"cleanup": 0, "digest": "off", "sent": 0, "failed": 0, "skipped": 0, "bulk": "off"})
        self.assertEqual(len(mail.outbox), 0)

    def test_every_staff_transition_queues_one_status_notice_with_php_body(self):
        app = self.build("submitted")
        seen = []
        for target in ("received", "review", "committee", "selected"):
            app = self.move(app, target)
            row = Mail.objects.get(dedupe=f"status:{app.pk}:{app.version}")
            seen.append(row.meta["state"])
            self.assertEqual((row.kind, row.status, row.tries, row.user_id, row.application_id, row.app_version),
                             ("status", "queued", 0, self.owner.pk, app.pk, app.version))
            self.assertEqual(row.subject, "[슈퍼컴퓨팅센터·모의] 이용신청 처리 상태 안내")
            self.assertEqual(row.body, mailer.status_body(app.pk, app.receipt, target))
            self.assertIn(f"http://127.0.0.1:8098/application-status/?view=detail&id={app.pk}", row.body)
        self.assertEqual(seen, ["received", "review", "committee", "selected"])
        self.assertEqual(Mail.objects.count(), 4)
        self.assertEqual(len(mail.outbox), 0, "웹 요청 안에서는 보내지 않는다")

    def test_reason_message_and_due_date_are_not_in_the_mail(self):
        """status-notices.php: 사유·메시지·보완 기한은 본문에 넣지 않고 링크로만 안내한다."""
        app = self.build("submitted")
        due = (timezone.localdate() + timedelta(days=7)).isoformat()
        app = self.move(app, "needs_revision", reason="서명·날인 누락", note="신청인에게 보내는 가상 메시지", memo="가상 내부 메모",
                        revision_due=due)
        body = Mail.objects.get(application=app).body
        for hidden in ("서명·날인 누락", "신청인에게 보내는 가상 메시지", "가상 내부 메모", due):
            self.assertNotIn(hidden, body)
        self.assertIn("로그인하여 보완 사유를 확인하고 수정 후 다시 제출해 주세요.", body)

    def test_withdraw_request_confirm_and_decline_queue_notices(self):
        app = self.build("withdraw_requested")
        self.assertEqual(Mail.objects.filter(meta__state="withdraw_requested").count(), 0, "철회 요청 자체는 신청인 메일이 없다")
        before = Mail.objects.count()
        self.act(self.staff, "transition", app, next="received")  # 반려
        row = Mail.objects.order_by("-pk").first()
        self.assertEqual((Mail.objects.count(), row.meta["state"]), (before + 1, "received"))
        other = self.build("withdraw_requested", project_no="PJ-W2")
        self.act(self.staff, "transition", other, next="withdrawn")
        self.assertEqual(Mail.objects.order_by("-pk").first().meta["state"], "withdrawn")

    def test_correction_approve_queues_correction_notice_and_decline_queues_nothing(self):
        app = self.build("selected")
        Mail.objects.all().delete()
        self.act(self.owner, "correction_request", app, correction_reason="가상 요청")
        self.act(self.staff, "correction_decide", app, decision="decline", correction_note="가상 반려")
        self.assertEqual(Mail.objects.count(), 0, "정정 반려에는 메일이 없다")
        self.act(self.owner, "correction_request", app, correction_reason="가상 요청 2")
        self.act(self.staff, "correction_decide", app, decision="approve", correction_to="rejected", correction_note="가상 정정 사유")
        row = Mail.objects.get()
        app = self.fresh(app)
        self.assertEqual((row.kind, row.subject), ("correction", "[슈퍼컴퓨팅센터·모의] 이용신청 결과 정정 안내"))
        self.assertEqual(row.body, mailer.status_body(app.pk, app.receipt, "rejected",
                                                      {"from": "selected", "to": "rejected", "reason": "가상 정정 사유"}))
        self.assertIn("결과가 정정되었습니다: 선정 → 미선정\n정정 사유: 가상 정정 사유\n", row.body)

    def test_staff_values_and_saves_queue_nothing(self):
        app = self.build("received")
        Mail.objects.all().delete()
        self.act(self.staff, "staff", app, alloc_nodes="2")
        self.assertEqual(Mail.objects.count(), 0)

    def test_receipt_mail_only_when_enabled(self):
        notify(receipt_mail=True)
        app = self.build("submitted")
        row = Mail.objects.get()
        self.assertEqual((row.kind, row.subject, row.meta["kind"]), ("receipt", "[슈퍼컴퓨팅센터·모의] 이용신청 제출 완료 안내", "submit"))
        self.assertIn(f"접수번호: {app.receipt}\n구분: 제출\n", row.body)
        app = self.move(app, "needs_revision", revision_return="submitted")
        app = self.submit(app)
        again = Mail.objects.filter(kind="receipt").order_by("-pk").first()
        self.assertEqual((again.meta["kind"], Mail.objects.filter(kind="receipt").count()), ("resubmit", 2))
        self.assertIn("보완·수정한 이용신청을 다시 제출했습니다(재제출 · 제출 완료).", again.body)

    def test_same_application_version_is_queued_once(self):
        app = self.move(self.build("submitted"), "received")
        self.assertIsNone(mailer.queue_status(app))
        self.assertEqual(Mail.objects.count(), 1)

    def test_enqueue_failure_does_not_break_the_transition(self):
        app = self.build("submitted")
        with mock.patch.object(mailer, "queue_status", side_effect=RuntimeError("가상 오류")), self.assertLogs("hpc.mail", "ERROR"):
            self.act(self.staff, "transition", app, next="received")
        self.assertEqual(self.fresh(app).state, "received")

    def test_web_requests_never_send(self):
        app = self.build("submitted")
        client = Client()
        client.force_login(self.staff)
        response = client.post("/application-status/", {"op": "transition", "id": app.pk, "version": app.version, "next": "received"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual((Mail.objects.count(), len(mail.outbox)), (1, 0))


class SendTests(AppTestCase):
    """보내기: 3회·5분 재시도, 밀린 건 다시 집기, 실패 기록, 받는 사람은 보낼 때의 계정 이메일."""

    def setUp(self):
        super().setUp()
        self.app = self.move(self.build("submitted"), "received")
        self.row = Mail.objects.get()
        self.t0 = timezone.now() + timedelta(seconds=1)

    def test_send_once(self):
        out = StringIO()
        call_command("hpc_send_mail", stdout=out)
        self.assertIn("hpc_send_mail cleanup=0 digest=off sent=1 failed=0 skipped=0 bulk=off", out.getvalue())
        row = Mail.objects.get()
        self.assertEqual((row.status, row.tries, row.to, row.log[-1]["ok"]), ("sent", 1, "owner@example.org", True))
        message = mail.outbox[0]
        self.assertEqual((message.to, message.cc, message.bcc, message.from_email, message.subject, message.body),
                         (["owner@example.org"], [], [], settings.DEFAULT_FROM_EMAIL, row.subject, row.body))
        self.assertEqual(message.attachments, [])
        self.assertEqual(mailer.run()["sent"], 0)
        self.assertEqual(len(mail.outbox), 1, "보낸 것은 다시 보내지 않는다")

    def test_three_tries_five_minutes_apart_then_failed_with_log(self):
        with mock.patch.object(mailer, "_deliver", side_effect=OSError("가상 발송 오류")) as deliver:
            self.assertEqual(mailer.run(self.t0)["failed"], 1)
            row = Mail.objects.get()
            self.assertEqual((row.status, row.tries, row.next_try), ("queued", 1, self.t0 + MIN5))
            self.assertEqual(mailer.run(self.t0 + timedelta(minutes=4, seconds=59))["failed"], 0, "5분이 지나기 전에는 다시 집지 않는다")
            self.assertEqual(mailer.run(self.t0 + MIN5)["failed"], 1)
            self.assertEqual(Mail.objects.get().tries, 2)
            self.assertEqual(mailer.run(self.t0 + 2 * MIN5)["failed"], 1)
            row = Mail.objects.get()
            self.assertEqual((row.status, row.tries), ("failed", 3))
            self.assertEqual([(e["ok"], e["note"]) for e in row.log], [(False, "발송 오류: OSError")] * 3)
            for later in (3, 4, 100):
                self.assertEqual(mailer.run(self.t0 + later * MIN5)["failed"], 0)
            self.assertEqual(deliver.call_count, 3)
        self.assertEqual(len(mail.outbox), 0)

    def test_retry_succeeds_on_second_try(self):
        with mock.patch.object(mailer, "_deliver", side_effect=OSError):
            mailer.run(self.t0)
        self.assertEqual(mailer.run(self.t0 + MIN5)["sent"], 1)
        row = Mail.objects.get()
        self.assertEqual((row.status, row.tries, [e["ok"] for e in row.log]), ("sent", 2, [False, True]))

    def test_backend_that_reports_nothing_sent_counts_as_failure(self):
        with mock.patch.object(mailer, "_deliver", return_value=False):
            mailer.run(self.t0)
        self.assertEqual(Mail.objects.get().log[-1]["note"], "메일 시스템이 받지 않음")

    def test_stalled_rows_are_picked_up_by_a_later_run(self):
        """F5: 예약 작업이 한동안 돌지 않아 밀린 건도 다음 실행 때 집는다(지금 사이트는 처리 상태 안내에 이 보완이 없었다)."""
        Mail.objects.update(next_try=self.t0 - timedelta(days=3), created=self.t0 - timedelta(days=3))
        self.assertEqual(mailer.run(self.t0)["sent"], 1)

    def test_recipient_is_the_account_email_at_send_time(self):
        self.owner.email = "moved@example.org"
        self.owner.save()
        mailer.run(self.t0)
        self.assertEqual(mail.outbox[0].to, ["moved@example.org"])

    def test_missing_or_withdrawn_account_uses_tries_and_fails(self):
        self.owner.withdrawn_at = timezone.now()
        self.owner.save()
        for i in range(3):
            mailer.run(self.t0 + i * MIN5)
        row = Mail.objects.get()
        self.assertEqual((row.status, row.tries, row.log[-1]["note"]), ("failed", 3, "계정이 없음"))
        self.assertEqual(len(mail.outbox), 0)

    def test_receipt_row_is_not_sent_after_the_setting_is_turned_off(self):
        notify(receipt_mail=True)
        app = self.build("submitted", project_no="PJ-OFF")
        notify(receipt_mail=False)
        mailer.run(self.t0 + MIN5)
        row = Mail.objects.get(kind="receipt", application=app)
        self.assertEqual((row.status, row.tries, row.log[-1]["note"]), ("cancelled", 0, "보내지 않음(설정 꺼짐)"))
        self.assertEqual([m.subject for m in mail.outbox], ["[슈퍼컴퓨팅센터·모의] 이용신청 처리 상태 안내"])


class ConcurrentSendTests(TransactionTestCase):
    """동시에 두 번 돌려도 한 통만 나간다(행 잠금 FOR UPDATE SKIP LOCKED, MariaDB 10.11)."""

    def test_two_runners_one_mail(self):
        owner = member("concurrent@example.org")
        now = timezone.now()
        app = Application.objects.create(owner=owner, state="received", receipt="HPC-DEMO-000001", created=now, updated=now)
        mailer.queue_status(app)
        self.assertEqual(Mail.objects.count(), 1)
        inside, release = threading.Event(), threading.Event()
        delivered, results = [], {}

        def slow_deliver(row, to):
            delivered.append(to)
            inside.set()
            release.wait(10)
            return True

        def runner(name):
            try:
                results[name] = mailer.send_due(now + timedelta(seconds=1))
            finally:
                connection.close()

        with mock.patch.object(mailer, "_deliver", side_effect=slow_deliver):
            first = threading.Thread(target=runner, args=("first",))
            first.start()
            self.assertTrue(inside.wait(10), "첫 실행이 보내는 중이어야 한다")
            second = threading.Thread(target=runner, args=("second",))
            second.start()
            second.join(10)
            self.assertFalse(second.is_alive(), "둘째 실행은 잠긴 행을 기다리지 않고 건너뛴다")
            self.assertEqual(results["second"]["sent"], 0)
            release.set()
            first.join(10)
        self.assertEqual((delivered, results["first"]["sent"]), (["concurrent@example.org"], 1))
        row = Mail.objects.get()
        self.assertEqual((row.status, row.tries), ("sent", 1))
        self.assertEqual(mailer.send_due(now + timedelta(minutes=10))["sent"], 0)


class DigestTests(AppTestCase):
    """담당자 묶음 알림(C 3절). F7 주소마다 한 통, F6 다 실패하면 기준 시각을 옮기지 않는다, F3 철회 요청 반려는 재제출이 아니다."""

    TO = ["team-a@example.org", "team-b@example.org"]

    def on(self, to=None, when="09:00"):
        notify(digest=True, digest_to=self.TO if to is None else to, digest_time=when)

    def day(self, offset, clock="09:30"):
        return at(f"{(timezone.localdate() + timedelta(days=offset)).isoformat()} {clock}")

    def test_off_by_default(self):
        self.build("submitted")
        self.assertEqual(mailer.digest_run(self.day(1)), "off")
        self.assertEqual((Digest.objects.count(), Mail.objects.count()), (0, 0))

    def test_no_recipients_touches_nothing(self):
        notify(digest=True, digest_to=[])
        self.build("submitted")
        self.assertEqual(mailer.digest_run(self.day(1)), "no_recipients")
        self.assertEqual((Digest.objects.count(), config.digest_cursor()), (0, None))

    def test_not_before_the_set_time_and_once_a_day(self):
        self.on(when="23:59")
        config.set_digest_cursor(timezone.now() - timedelta(hours=1))
        self.build("submitted")
        self.assertEqual(mailer.digest_run(self.day(0, "23:58")), "early")
        self.assertEqual(mailer.digest_run(self.day(0, "23:59")), "queued")
        self.assertEqual(mailer.digest_run(self.day(0, "23:59")), "done")
        self.assertEqual(Mail.objects.filter(kind="digest").count(), 2)

    def test_one_mail_per_address_f7(self):
        self.on()
        config.set_digest_cursor(timezone.now() - timedelta(hours=1))
        app = self.build("submitted")
        now = self.day(1)
        self.assertEqual(mailer.digest_run(now), "queued")
        rows = list(Mail.objects.filter(kind="digest").order_by("pk"))
        self.assertEqual([r.to for r in rows], self.TO)
        self.assertEqual(len({r.body for r in rows}), 1)
        self.assertIn(f"1. {app.receipt} · 제출 · ", rows[0].body)
        self.assertEqual(mailer.send_due(now)["sent"], 2)
        self.assertEqual([m.to for m in mail.outbox], [[self.TO[0]], [self.TO[1]]], "받는 사람 칸에는 주소 하나씩")
        digest = Digest.objects.get()
        self.assertEqual((digest.status, digest.count, digest.to_addr), ("sent", 1, self.TO))
        self.assertEqual(config.digest_cursor(), now.replace(microsecond=0) if now.microsecond else now)

    def test_zero_items_records_none_and_moves_cursor(self):
        self.on()
        now = self.day(1)
        self.assertEqual(mailer.digest_run(now), "none")
        self.assertEqual((Digest.objects.get().status, Mail.objects.count(), config.digest_cursor()), ("none", 0, now))

    def test_all_addresses_failing_three_times_keeps_cursor_and_items_return_next_day_f6(self):
        self.on()
        cursor = timezone.now() - timedelta(hours=1)
        config.set_digest_cursor(cursor)
        first = self.build("submitted")
        day1 = self.day(1)
        self.assertEqual(mailer.digest_run(day1), "queued")
        with mock.patch.object(mailer, "_deliver", side_effect=OSError):
            for i in range(3):
                mailer.send_due(day1 + i * MIN5)
        self.assertEqual(Digest.objects.get().status, "failed")
        self.assertEqual(set(Mail.objects.filter(kind="digest").values_list("status", "tries")), {("failed", 3)})
        self.assertEqual(config.digest_cursor(), cursor, "기준 시각을 옮기지 않는다")
        self.assertEqual(mailer.digest_run(day1 + timedelta(hours=1)), "done", "같은 날에는 다시 만들지 않는다")
        # 다음 날: 어제 못 보낸 건이 다시 들어가고 그 뒤에 들어온 건도 함께 간다
        second = self.build("submitted", project_no="PJ-DAY2")
        Application.objects.filter(pk=second.pk).update(history=[{**e, "at": (day1 + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")}
                                                                 for e in second.history])
        day2 = self.day(2)
        self.assertEqual(mailer.digest_run(day2), "queued")
        digest = Digest.objects.get(day=timezone.localtime(day2).date())
        self.assertEqual([item["id"] for item in digest.items], [first.pk, second.pk])
        self.assertEqual(mailer.send_due(day2)["sent"], 2)
        self.assertEqual(config.digest_cursor(), day2)
        # 보낸 뒤에는 다음 날 목록에 다시 들지 않는다
        self.assertEqual(mailer.digest_run(self.day(3)), "none")

    def test_partial_failure_counts_as_sent(self):
        """받는 주소 가운데 하나라도 나갔으면 보낸 것으로 보고 기준 시각을 옮긴다(실패한 주소는 대기열 기록에 남는다)."""
        self.on()
        config.set_digest_cursor(timezone.now() - timedelta(hours=1))
        self.build("submitted")
        day1 = self.day(1)
        mailer.digest_run(day1)

        def deliver(row, to):
            if to == self.TO[0]:
                raise OSError
            return True

        with mock.patch.object(mailer, "_deliver", side_effect=deliver):
            for i in range(3):
                mailer.send_due(day1 + i * MIN5)
        self.assertEqual(dict(Mail.objects.filter(kind="digest").values_list("to", "status")),
                         {self.TO[0]: "failed", self.TO[1]: "sent"})
        self.assertEqual((Digest.objects.get().status, config.digest_cursor()), ("sent", day1))

    def test_withdraw_request_decline_is_not_counted_as_resubmit_f3(self):
        self.on()
        config.set_digest_cursor(timezone.now() - timedelta(hours=1))
        app = self.build("withdraw_requested")
        self.act(self.staff, "transition", app, next="received")  # 반려: 접수 확인으로 돌아감
        app = self.fresh(app)
        self.assertEqual(app.history[-1]["type"], "withdraw_declined")
        items = mailer.digest_items(timezone.now() - timedelta(hours=1), timezone.now() + timedelta(minutes=1))
        self.assertEqual([i["kind"] for i in items if i["id"] == app.pk], ["submit", "withdraw_request"])
        # 옮겨 온 옛 자료의 반려 이벤트(이전 단계 이름 + withdraw_declined=true)도 세지 않는다
        legacy = self.build("submitted", project_no="PJ-LEGACY")
        history = list(legacy.history) + [{"type": "submitted", "at": legacy.history[-1]["at"], "by": 1, "text": "철회 요청 반려",
                                           "withdraw_declined": True}]
        Application.objects.filter(pk=legacy.pk).update(history=history)
        items = mailer.digest_items(timezone.now() - timedelta(hours=1), timezone.now() + timedelta(minutes=1))
        self.assertEqual([i["kind"] for i in items if i["id"] == legacy.pk], ["submit"])

    def test_all_kinds_and_resubmit(self):
        self.on(to=["team-a@example.org"])
        config.set_digest_cursor(timezone.now() - timedelta(hours=1))
        app = self.move(self.build("submitted"), "needs_revision", revision_return="submitted")
        app = self.submit(app)
        selected = self.build("selected", project_no="PJ-SEL")
        self.act(self.owner, "correction_request", selected, correction_reason="가상")
        mailer.digest_run(self.day(1))
        body = Mail.objects.get(kind="digest").body
        for expected in (" · 제출 · ", " · 재제출 · ", " · 결과 정정 요청(관리자 승인 필요) · ", "   지금 상태: 선정"):
            self.assertIn(expected, body)

    def test_cursor_older_than_seven_days_falls_back_to_last_day(self):
        self.on()
        config.set_digest_cursor(timezone.now() - timedelta(days=30))
        now = self.day(1)
        mailer.digest_run(now)
        self.assertEqual(Digest.objects.get().window_from, now - timedelta(days=1))


class BulkMailTests(AppTestCase):
    """일괄 메일(C 4절): 대상 조건, 미리 보기 → 발송 → 중지, 시간당 상한, 기록, 받는 사람 가림."""

    def setUp(self):
        super().setUp()
        self.admin = role_member("bulk-admin@example.org", "사이트 관리자")
        self.people = []
        for i in range(3):
            user = member(f"selected-{i}@example.org", name=f"가상 선정자 {i}")
            self.people.append((user, self.build("selected", user=user, project=f"가상 과제 {i}", project_no=f"PJ-B{i}", name=f"신청인{i}")))
        Mail.objects.all().delete()
        self.ids = [app.pk for _, app in self.people]
        # 보내는 기준 시각: 지금보다 뒤의 「몇 시 10분」(KST 정각 기준 상한 시험이 같은 시간 안에서 +40분까지 쓴다).
        # M4에서는 고정 시각(2026-11-24 10:10)이었는데, 대기열 행은 실제 지금 시각으로 만들어지므로 그 시각이 지나자
        # 「아직 보낼 때가 아닌 행」이 되어 시험이 깨졌다(M6에서 발견). 언제 돌려도 같도록 지금 기준으로 잡는다.
        self.t0 = (timezone.localtime() + timedelta(hours=2)).replace(minute=10, second=0, microsecond=0)

    def preview(self, ids=None, subject="선정 안내 {접수번호}", body="{이름} 님, {과제명} 안내입니다."):
        return mailer.bulk_preview(self.admin, "", "selected", ids or self.ids, subject, body)

    def send(self, token, **over):
        n = str(BulkDraft.objects.get(pk=token).data["n"])
        return mailer.bulk_send(self.admin, token, over.get("confirm", "1"), over.get("n", n))

    def test_candidates_people_and_exclusions(self):
        extra = self.build("selected", user=self.people[0][0], project="가상 과제 둘째", project_no="PJ-B0-2")
        gone = member("gone@example.org")
        lost = self.build("selected", user=gone, project_no="PJ-GONE")
        gone.withdrawn_at = timezone.now()
        gone.save()
        self.build("rejected", project_no="PJ-REJ")
        candidates = mailer.bulk_candidates("", "selected")
        self.assertEqual(set(candidates), set(self.ids) | {extra.pk, lost.pk})
        self.assertEqual((candidates[lost.pk]["email"], candidates[lost.pk]["user"]), ("", False))
        people, skipped = mailer.bulk_people(list(candidates.values()))
        self.assertEqual((len(people), [s["id"] for s in skipped]), (3, [lost.pk]))
        merged = next(p for p in people if p["email"] == "selected-0@example.org")
        self.assertEqual((merged["ids"], merged["titles"]), ([self.people[0][1].pk, extra.pk], ["가상 과제 0", "가상 과제 둘째"]))
        self.assertEqual(mailer.bulk_candidates("no-such-round", "selected"), {})
        self.assertEqual(mailer.bulk_candidates("", "draft"), {}, "작성 중은 고를 수 없다")
        self.assertEqual(mailer.bulk_mask("selected-0@example.org"), "se***@example.org")
        self.assertEqual(mailer.bulk_mask("ab@example.org"), "a***@example.org")

    def test_preview_sends_nothing_and_send_is_refused_while_disabled(self):
        token = self.preview()
        self.assertEqual((BulkDraft.objects.count(), BulkCampaign.objects.count(), Mail.objects.count()), (1, 0, 0))
        with self.assertRaises(Refused) as caught:
            self.send(token)
        self.assertIn("「일괄 메일 보내기」 설정이 꺼져 있어 보내지 않았습니다.", caught.exception.message)
        self.assertEqual((BulkCampaign.objects.count(), Mail.objects.count(), BulkDraft.objects.count()), (0, 0, 1))

    def test_input_checks(self):
        cases = [
            (dict(subject=" "), "메일 제목을 적어 주세요."), (dict(subject="가" * 101), "메일 제목은 100자 이내로 적어 주세요."),
            (dict(body=""), "메일 본문을 적어 주세요."), (dict(body="가" * 5001), "메일 본문은 5,000자 이내로 적어 주세요."),
        ]
        for over, message in cases:
            with self.subTest(**{k: v[:5] for k, v in over.items()}), self.assertRaises(Refused) as caught:
                self.preview(**over)
            self.assertEqual(caught.exception.message, message)
        for args, message in [(("", "draft", self.ids), "신청 상태를 다시 골라 주세요."), (("나쁜 회차!", "selected", self.ids), "회차를 다시 골라 주세요."),
                              (("", "selected", []), "받을 신청을 하나 이상 골라 주세요.")]:
            with self.assertRaises(Refused) as caught:
                mailer.bulk_resolve(*args)
            self.assertEqual(caught.exception.message, message)
        with self.assertRaises(Refused) as caught:
            mailer.bulk_resolve("", "selected", self.ids + [999999])
        self.assertIn("고른 신청 중 1건이 지금 조건(회차·상태)에 맞지 않습니다.", caught.exception.message)

    def test_send_confirmations(self):
        bulk_on()
        token = self.preview()
        for over, message in [(dict(confirm=""), "「3명에게 보냅니다」 확인란에 체크해 주세요."),
                              (dict(n="2"), "확인한 받는 사람 수가 미리 보기와 다릅니다. 미리 보기를 다시 확인해 주세요.")]:
            with self.assertRaises(Refused) as caught:
                self.send(token, **over)
            self.assertEqual(caught.exception.message, message)
        other = role_member("other-admin@example.org", "사이트 관리자")
        with self.assertRaises(Refused) as caught:
            mailer.bulk_send(other, token, "1", "3")
        self.assertEqual(caught.exception.message, "미리 보기 정보가 없거나 기한(하루)이 지났습니다. 처음부터 다시 해 주세요.")
        # 미리 보기 뒤 신청 상태가 바뀌면 거절
        self.act(self.people[0][0], "correction_request", self.people[0][1], correction_reason="가상")
        self.act(self.staff, "correction_decide", self.people[0][1], decision="approve", correction_to="review", correction_note="가상")
        with self.assertRaises(Refused) as caught:
            self.send(token)
        self.assertIn("고른 신청 중 1건이 지금 조건(회차·상태)에 맞지 않습니다.", caught.exception.message)
        self.assertEqual(BulkCampaign.objects.count(), 0)

    def test_send_creates_one_campaign_one_row_per_person_and_sends_individually(self):
        bulk_on()
        token = self.preview()
        campaign, made = self.send(token)
        again, made_again = mailer.bulk_send(self.admin, token, "1", "3")
        self.assertEqual((made, made_again, again.pk, BulkCampaign.objects.count()), (True, False, campaign.pk, 1))
        self.assertEqual((campaign.status, campaign.n, campaign.apps, BulkDraft.objects.count()), ("queued", 3, 3, 0))
        rows = list(campaign.mails.order_by("pk"))
        self.assertEqual([(r.kind, r.status, r.meta["i"]) for r in rows], [("bulk", "queued", 1), ("bulk", "queued", 2), ("bulk", "queued", 3)])
        receipt = self.fresh(self.people[0][1]).receipt
        self.assertEqual(rows[0].subject, f"선정 안내 {receipt}")  # P029: 머리말 없이 쓴 그대로
        self.assertTrue(rows[0].body.startswith("신청인0 님, 가상 과제 0 안내입니다."))
        self.assertNotIn("※ 모의 신청", rows[0].body)  # P029: 꼬리말 없음
        self.assertEqual(len(mail.outbox), 0)
        out = mailer.run(self.t0)
        self.assertEqual((out["sent"], out["bulk"]), (3, "sending"))
        self.assertEqual(sorted(m.to for m in mail.outbox), [[f"selected-{i}@example.org"] for i in range(3)])
        self.assertTrue(all(m.cc == [] and m.bcc == [] for m in mail.outbox))
        campaign.refresh_from_db()
        self.assertEqual((campaign.status, mailer.bulk_counts(campaign)["sent"], mailer.hour_used(self.t0)), ("done", 3, 3))

    def test_long_filled_subject_is_stored_and_sent(self):
        """제목 100자 한도는 바꿔 넣기 전 글자 수다. 과제명이 긴 신청을 여러 건 가진 사람의 제목은 훨씬 길어질 수 있다."""
        bulk_on()
        user, first = self.people[0]
        long_a, long_b = "가" * 160, "나" * 160
        Application.objects.filter(pk=first.pk).update(data={**first.data, "project": long_a})
        extra = self.build("selected", user=user, project=long_b, project_no="PJ-LONG")
        Mail.objects.all().delete()  # 방금 만든 신청의 처리 상태 안내는 이 시험의 대상이 아니다
        token = self.preview(ids=[first.pk, extra.pk], subject="{과제명} / {과제명} / {접수번호}")
        campaign, made = self.send(token)
        row = campaign.mails.get()
        self.assertTrue(made)
        self.assertGreater(len(row.subject), 600)
        self.assertTrue(row.subject.startswith(f"{long_a}, {long_b} / {long_a}, {long_b} / "))
        self.assertEqual(mailer.run(self.t0)["sent"], 1)
        self.assertEqual(mail.outbox[0].subject, row.subject)

    def test_hourly_cap_across_runs(self):
        bulk_on(per_hour=2)
        campaign, _ = self.send(self.preview())
        out = mailer.run(self.t0)
        self.assertEqual((out["sent"], out["bulk"], len(mail.outbox)), (2, "cap", 2))
        self.assertEqual(mailer.run(self.t0 + timedelta(minutes=40))["sent"], 0, "같은 시간(KST 정각 기준)에는 더 보내지 않는다")
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, "queued")
        self.assertEqual(mailer.run(self.t0 + timedelta(minutes=50))["sent"], 1, "다음 시간이 되면 이어서 보낸다")
        campaign.refresh_from_db()
        self.assertEqual((campaign.status, len(mail.outbox)), ("done", 3))

    def test_failed_attempts_use_cap_slots_and_retry_three_times(self):
        bulk_on(per_hour=500)
        campaign, _ = self.send(self.preview(ids=self.ids[:1]))
        with mock.patch.object(mailer, "_deliver", side_effect=OSError):
            for i in range(3):
                mailer.run(self.t0 + i * MIN5)
        row = campaign.mails.get()
        campaign.refresh_from_db()
        self.assertEqual((row.status, row.tries, mailer.hour_used(self.t0), campaign.status), ("failed", 3, 3, "done"))

    def test_cancel_stops_the_rest(self):
        bulk_on(per_hour=1)
        campaign, _ = self.send(self.preview())
        mailer.run(self.t0)
        self.assertEqual(mailer.bulk_cancel(campaign, self.admin), 2)
        campaign.refresh_from_db()
        self.assertEqual((campaign.status, campaign.cancelled_by_id), ("cancelled", self.admin.pk))
        self.assertEqual(mailer.bulk_counts(campaign), {"queued": 0, "sent": 1, "failed": 0, "skipped": 0, "cancelled": 2})
        self.assertEqual(mailer.run(self.t0 + timedelta(hours=2))["sent"], 0)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mailer.bulk_cancel(campaign, self.admin), 0, "이미 중지한 묶음")

    def test_turning_the_setting_off_pauses_and_on_resumes(self):
        bulk_on()
        campaign, _ = self.send(self.preview())
        bulk_on(enabled=False)
        self.assertEqual(mailer.run(self.t0)["bulk"], "off")
        self.assertEqual((len(mail.outbox), mailer.bulk_counts(campaign)["queued"]), (0, 3))
        bulk_on()
        self.assertEqual(mailer.run(self.t0 + MIN5)["sent"], 3)

    def test_recipient_without_account_at_send_time_is_skipped(self):
        bulk_on()
        campaign, _ = self.send(self.preview())
        user = self.people[1][0]
        user.withdrawn_at = timezone.now()
        user.save()
        out = mailer.run(self.t0)
        self.assertEqual((out["sent"], out["skipped"]), (2, 1))
        row = campaign.mails.get(status="skipped")
        self.assertEqual((row.tries, row.log[-1]["note"], mailer.hour_used(self.t0)), (0, "계정이 없음", 2))
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, "done")

    def test_recipient_masking_after_configured_days_and_cleanup(self):
        bulk_on()
        campaign, _ = self.send(self.preview())
        mailer.run(self.t0)
        old_draft = self.preview()
        BulkDraft.objects.filter(pk=old_draft).update(created=timezone.now() - timedelta(days=2))
        Counter.objects.create(name="bulk_hour_2020010100", value=5)
        mailer.housekeeping(timezone.now() + timedelta(days=400))
        self.assertEqual(campaign.mails.first().to, "selected-0@example.org", "기본 0 = 가리지 않음")
        self.assertFalse(BulkDraft.objects.filter(pk=old_draft).exists())
        self.assertFalse(Counter.objects.filter(pk="bulk_hour_2020010100").exists())
        Setting.objects.create(key="app_settings", value={"bulk_mask_days": 30})
        mailer.housekeeping(timezone.now() + timedelta(days=29))
        self.assertEqual(campaign.mails.first().to, "selected-0@example.org")
        mailer.housekeeping(timezone.now() + timedelta(days=31))
        row = campaign.mails.order_by("pk").first()
        campaign.refresh_from_db()
        self.assertEqual((row.to, row.user_id, row.meta["name"], row.meta["titles"], row.status), ("se***@example.org", None, "", [], "sent"))
        self.assertTrue(campaign.scrubbed and campaign.subject and campaign.body)


class CleanupTests(AppTestCase):
    def test_notice_log_cleanup_respects_days_and_keeps_current_result_notice(self):
        done = self.build("selected")
        moving = self.move(self.build("submitted", project_no="PJ-MOVE"), "received")
        mailer.run(timezone.now() + timedelta(seconds=1))
        self.assertEqual(Mail.objects.filter(status="sent").count(), Mail.objects.count())
        later = timezone.now() + timedelta(days=100)
        self.assertEqual(mailer.notice_log_cleanup(later), 0, "기본 0 = 지우지 않음")
        Setting.objects.create(key="app_settings", value={"notice_log_days": 30})
        total = Mail.objects.count()
        self.assertEqual(mailer.notice_log_cleanup(timezone.now() + timedelta(days=29)), 0)
        removed = mailer.notice_log_cleanup(later)
        self.assertEqual(removed, total - 1)
        kept = Mail.objects.get()
        self.assertEqual((kept.application_id, kept.app_version), (done.pk, self.fresh(done).version),
                         "결과가 난 신청의 지금 버전 안내 기록은 남긴다(보관 절차용)")
        self.assertFalse(Mail.objects.filter(application=moving).exists())


class DefaultsTests(AppTestCase):
    def test_everything_is_off_by_default(self):
        self.assertEqual(config.notify_settings(), {"reasons": config.REASON_DEFAULTS, "receipt_mail": False, "digest": False,
                                                    "digest_to": [], "digest_time": "09:00"})
        self.assertEqual(config.bulk_settings(), {"enabled": False, "per_hour": 100})
        no_round()  # 시험 기본 회차를 걷어낸 처음 상태
        self.assertIsNone(config.current_round())
        self.assertFalse(config.intake_open())  # 회차가 없으면 접수는 닫힘이다(P009)
        self.assertEqual(config.app_settings(), {"upload_mb": 10, "demo_receipt": True, "correction_days": 0, "round_limit": 0,
                                                 "site_purge": False, "notice_log_days": 0, "bulk_mask_days": 0})
        self.assertEqual((SettingLog.objects.count(), User.objects.filter(is_superuser=True).count()), (0, 1))
        self.assertEqual(settings.DEFAULT_FROM_EMAIL, "no-reply@example.org")
        self.assertEqual(settings.EMAIL_BACKEND, "django.core.mail.backends.locmem.EmailBackend")
        self.assertTrue(service.application_changed.has_listeners())
