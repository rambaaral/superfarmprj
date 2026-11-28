"""보안 감사 기록과 경보(P031 침입 탐지 2단계, core/audit.py · core/alerts.py)."""
import io
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest import mock

from django.contrib.auth.models import Group
from django.core import mail
from django.core.checks import run_checks
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import IpRule, RateBucket, User
from accounts.tests.test_views import PW, FrozenLimitClock, member, new_ip
from applications import mailer, ops
from applications.models import Application, Mail, Setting
from core import alerts, audit, integrity
from core.models import SecurityEvent

TO = ["alert-a@example.net", "alert-b@example.net"]


def kinds(**filters):
    return list(SecurityEvent.objects.filter(**filters).order_by("pk").values_list("kind", flat=True))


def alert_mails():
    return list(Mail.objects.filter(kind=Mail.SECURITY).order_by("pk"))


class RecordTests(FrozenLimitClock, TestCase):
    def test_login_logout_failure_and_lock_are_recorded_without_the_typed_text(self):
        user, ip = member("audit@example.org"), "203.0.113.77"
        self.client.post("/login/", {"log": "typed-secret@example.org", "pwd": "typed password!!"}, REMOTE_ADDR=ip)
        for _ in range(5):
            self.client.post("/login/", {"log": user.email, "pwd": "wrong password wrong"}, REMOTE_ADDR=ip)
        self.client.post("/login/", {"log": user.email, "pwd": PW}, REMOTE_ADDR=ip)   # 잠겨 있다
        other = Client()
        other.post("/login/", {"log": user.email, "pwd": PW}, REMOTE_ADDR="203.0.113.78")
        other.post("/logout/")
        self.assertEqual(kinds(), ["login.fail"] * 6 + ["login.locked", "login.ok", "logout"])
        first, ok = SecurityEvent.objects.order_by("pk").first(), SecurityEvent.objects.get(kind="login.ok")
        self.assertEqual((first.detail, first.user, first.ip_net, first.path), ({"exists": False, "staff_target": False}, None, "203.0.113.0/24", "/login/"))
        self.assertEqual(SecurityEvent.objects.filter(kind="login.fail").last().detail, {"exists": True, "staff_target": False})
        self.assertEqual((ok.user, ok.staff, ok.ip_net, len(ok.ip_key)), (user, False, "203.0.113.0/24", 64))
        dump = repr(list(SecurityEvent.objects.values()))
        for secret in ("typed-secret", "typed password", "audit@example.org", "203.0.113.77", "203.0.113.78", PW):
            self.assertNotIn(secret, dump)

    def test_privilege_password_and_email_changes(self):
        user = member("plain@example.org")
        user.name = "이름만 바꿈"
        user.save()
        user.last_login = timezone.now()
        user.save(update_fields=["last_login"])
        self.assertEqual(kinds(), [])   # 볼 것이 없는 저장은 적지 않는다
        user.set_password(PW + "!")
        user.save()
        user.email = "plain2@example.org"
        user.save()
        self.assertEqual([(e.kind, e.severity) for e in SecurityEvent.objects.order_by("pk")], [("password.change", "info"), ("email.change", "info")])
        SecurityEvent.objects.all().delete()
        user.is_staff = True
        user.save()
        user.groups.add(Group.objects.get_or_create(name="사이트 관리자")[0])
        user.set_password(PW + "?")
        user.save()
        created = User.objects.create(username="newstaff", email="newstaff@example.org", is_staff=True)
        rows = list(SecurityEvent.objects.order_by("pk"))
        self.assertEqual([(e.kind, e.severity, e.user_id) for e in rows], [
            ("priv.change", "high", user.pk), ("priv.change", "high", user.pk), ("password.change", "high", user.pk),
            ("priv.change", "high", created.pk)])
        self.assertEqual(rows[0].detail, {"changed": {"is_staff": [False, True]}})
        self.assertEqual(rows[1].detail, {"what": "groups", "action": "add", "count": 1})
        self.assertEqual(rows[3].detail, {"created": True, "is_staff": True, "is_superuser": False})

    def test_ip_rules(self):
        rule = IpRule.objects.create(kind=IpRule.BLOCK, network="203.0.113.9", reason="가상")
        allow = IpRule.objects.create(kind=IpRule.ALLOW, network="203.0.113.0/24", reason="가상")
        allow.delete()
        self.assertEqual([(e.kind, e.severity, e.detail["rule_kind"], e.detail["deleted"]) for e in SecurityEvent.objects.order_by("pk")],
                         [("iprule.change", "info", "block", False), ("iprule.change", "high", "allow", False), ("iprule.change", "info", "allow", True)])
        self.assertTrue(rule.pk)

    def test_recording_never_breaks_the_caller(self):
        with mock.patch("core.models.SecurityEvent.objects.create", side_effect=RuntimeError("db")), self.assertLogs("core.audit", "ERROR"):
            self.assertIsNone(audit.record("login.ok"))
            user = member("still@example.org")
            self.assertEqual(self.client.post("/login/", {"log": user.email, "pwd": PW}, REMOTE_ADDR=new_ip())["Location"], "/my-page/")

    def test_retention(self):
        old = SecurityEvent.objects.create(at=timezone.now() - timedelta(days=181), kind="login.ok")
        kept = SecurityEvent.objects.create(at=timezone.now() - timedelta(days=179), kind="login.ok")
        self.assertEqual(audit.purge(), 1)
        self.assertEqual(list(SecurityEvent.objects.values_list("pk", flat=True)), [kept.pk])
        self.assertTrue(old.pk)

    def test_admin_screen_is_read_only_for_site_admins(self):
        SecurityEvent.objects.create(at=timezone.now(), kind="login.ok", ip_net="203.0.113.0/24")
        boss = User.objects.create(username="boss", email="boss@example.org", is_staff=True, is_superuser=True)
        self.client.force_login(boss)
        page = self.client.get("/manage/core/securityevent/")
        self.assertContains(page, "보안 감사 기록")
        self.assertNotContains(page, "/manage/core/securityevent/add/")
        self.assertEqual(self.client.get("/manage/core/securityevent/add/").status_code, 403)
        editor = User.objects.create(username="editor", email="editor@example.org", is_staff=True)
        self.client.force_login(editor)
        self.assertIn(self.client.get("/manage/core/securityevent/").status_code, (302, 403))


@override_settings(HPC_ALERT_TO=TO)
class AlertTests(FrozenLimitClock, TestCase):
    def setUp(self):
        super().setUp()
        self.staff = User(username="opsstaff", email="ops@example.org", is_staff=True)
        self.staff.set_password(PW)
        self.staff.save()
        SecurityEvent.objects.all().delete()
        Mail.objects.all().delete()
        RateBucket.objects.all().delete()   # 위에서 담당자 계정을 만들 때 나간 경보가 쓴 횟수를 지운다

    def test_no_recipient_means_records_only(self):
        with override_settings(HPC_ALERT_TO=[]):
            self.staff.is_superuser = True
            self.staff.save()
        self.assertEqual((kinds(), alert_mails()), (["priv.change"], []))

    def test_privilege_change_alerts_every_recipient_once(self):
        self.staff.is_superuser = True
        self.staff.save()
        rows = alert_mails()
        self.assertEqual([m.to for m in rows], TO)
        self.assertEqual(rows[0].subject, "[127.0.0.1:8098 보안] 권한이 바뀜")
        self.assertIn(f"회원 번호 {self.staff.pk}", rows[0].body)
        self.assertIn("바뀐 것: changed", rows[0].body)
        for secret in ("ops@example.org", "opsstaff"):
            self.assertNotIn(secret, rows[0].body)
        self.assertEqual(mailer.send_one(rows[0].pk, timezone.now()), "sent")   # 대기열이 이 종류를 to 주소로 보낸다
        self.assertEqual((mail.outbox[-1].to, mail.outbox[-1].subject), ([TO[0]], rows[0].subject))

    def test_staff_login_failures_alert_at_the_fifth_and_only_once_per_window(self):
        for n in range(8):
            self.client.post("/login/", {"log": "ops@example.org", "pwd": "wrong password wrong"}, REMOTE_ADDR=f"203.0.113.{n + 1}")
            self.assertEqual(len(alert_mails()), 0 if n < 4 else 2, n)
        self.assertEqual({m.subject for m in alert_mails()}, {"[127.0.0.1:8098 보안] 담당자 계정 로그인 실패가 몰림"})
        self.assertIn("IP 범위 203.0.113.0/24", alert_mails()[0].body)
        self.assertNotIn("203.0.113.5", alert_mails()[0].body.replace("203.0.113.0/24", ""))

    def test_member_failures_do_not_alert_below_the_site_threshold(self):
        user = member("m@example.org")
        for n in range(8):
            self.client.post("/login/", {"log": user.email, "pwd": "wrong password wrong"}, REMOTE_ADDR=f"203.0.113.{n + 1}")
        self.assertEqual(alert_mails(), [])

    def test_staff_login_from_a_new_place_alerts_once(self):
        for _ in range(2):
            Client().post("/login/", {"log": "ops@example.org", "pwd": PW}, REMOTE_ADDR="203.0.113.10")
        self.assertEqual([m.subject for m in alert_mails()], ["[127.0.0.1:8098 보안] 담당자가 새 위치에서 로그인"] * 2)   # 받는 곳 둘, 한 번씩
        Client().post("/login/", {"log": "ops@example.org", "pwd": PW}, REMOTE_ADDR="198.51.100.10")
        self.assertEqual(len(alert_mails()), 4)
        user = member("m2@example.org")
        Client().post("/login/", {"log": user.email, "pwd": PW}, REMOTE_ADDR="203.0.113.20")
        self.assertEqual(len(alert_mails()), 4)   # 회원의 로그인은 알리지 않는다

    def test_allow_rule_and_staff_password_alert(self):
        IpRule.objects.create(kind=IpRule.BLOCK, network="203.0.113.9", reason="가상")
        self.assertEqual(alert_mails(), [])
        IpRule.objects.create(kind=IpRule.ALLOW, network="203.0.113.0/24", reason="가상")
        self.staff.set_password(PW + "!")
        self.staff.save()
        self.assertEqual([m.subject.split("] ")[1] for m in alert_mails()], ["IP 허용 규칙이 추가됨"] * 2 + ["담당자 비밀번호가 바뀜"] * 2)

    def test_hourly_cap_suppresses_and_counts(self):
        with mock.patch.object(alerts, "ALERT_HOUR_MAX", 3):
            for n in range(4):
                alerts.raise_alert("priv", [f"가상 {n}"], key=str(n))
        self.assertEqual(len(alert_mails()), 3)
        from accounts import limits

        self.assertEqual(limits.count("alert-suppressed", "all", 86400), 5)

    def test_direct_database_change_is_found_by_the_snapshot(self):
        self.assertEqual(audit.snapshot_check(), 0)   # 첫 실행은 지금 모습을 적기만 한다
        self.staff.is_superuser = True
        self.staff.save()   # 신호를 거친 변경: 기록이 있으므로 다시 알리지 않는다
        self.assertEqual(audit.snapshot_check(), 0)
        Mail.objects.all().delete()
        sneaky = member("sneaky@example.org")
        User.objects.filter(pk=sneaky.pk).update(is_staff=True, is_superuser=True)   # 신호 없이(DB 직접)
        self.assertEqual(audit.snapshot_check(), 1)
        row = SecurityEvent.objects.get(kind="priv.snapshot")
        self.assertEqual((row.user_id, row.detail["before"], row.detail["after"]), (sneaky.pk, None, [True, True, True, []]))
        self.assertEqual([m.subject.split("] ")[1] for m in alert_mails()], ["권한이 기록 없이 바뀜(DB 직접 변경 의심)"] * 2)
        self.assertEqual(audit.snapshot_check(), 0)

    def test_downloads_denied_and_mass(self):
        from applications.tests.base import form
        from applications import service

        owner, thief = member("owner-a@example.org"), member("thief@example.org")
        from applications.tests.base import open_round
        from applications import formtpl

        open_round()
        formtpl.ensure_builtin()
        formtpl.activate(formtpl.LEGACY_ID)
        app = Application.objects.get(pk=service.process(owner, form(confirm_duplicate="1"), {})["id"])
        SecurityEvent.objects.all().delete()
        self.client.force_login(thief)
        for n in range(6):
            response = self.client.get(f"/application-status/?view=download&id={app.pk}&format=hwpx", REMOTE_ADDR="203.0.113.30")
            self.assertEqual(response.status_code, 403)
            self.assertEqual(len(alert_mails()), 0 if n < 4 else 2, n)
        self.assertEqual(kinds(kind__startswith="download"), ["download.denied"] * 6)
        self.assertEqual(alert_mails()[0].subject.split("] ")[1], "남의 신청 내려받기 시도가 몰림")
        self.client.force_login(owner)
        with mock.patch("applications.documents.document", return_value=__file__), mock.patch.object(alerts, "MEMBER_DOWNLOADS", (3600, 3)):
            for _ in range(3):
                self.assertEqual(self.client.get(f"/application-status/?view=download&id={app.pk}&format=hwpx").status_code, 200)
        ok = SecurityEvent.objects.filter(kind="download.ok").last()
        self.assertEqual((ok.user, ok.detail), (owner, {"application": app.pk, "what": "hwpx"}))
        self.assertEqual(alert_mails()[-1].subject.split("] ")[1], "내려받기가 몰림")

    def test_file_integrity_findings_alert_when_they_change(self):
        result = {"at": "x", "full": False, "count": 1, "items": ["exec-file:webroot/x.php"], "manifest": "abc"}
        with mock.patch.object(integrity, "manifest", return_value={"files": {}, "bundle_sha256": "abc"}), \
                mock.patch.object(integrity, "_read", return_value={}), mock.patch.object(integrity, "_write"), \
                mock.patch.object(integrity, "check_app", return_value=[("exec-file", "webroot/x.php")]), \
                mock.patch.object(integrity, "check_static", return_value=[]), mock.patch.object(integrity, "check_webroot", return_value=[]), \
                mock.patch.object(integrity, "check_account", return_value=[]), mock.patch.object(integrity, "check_private", return_value=[]), \
                mock.patch.object(integrity, "check_packages", return_value=[]):
            integrity.run(full=False)
            integrity.run(full=False)   # 같은 것을 다시 찾으면 다시 알리지 않는다
        self.assertEqual(kinds(), ["fim"])
        self.assertEqual(len(alert_mails()), 2)
        self.assertIn("- exec-file:webroot/x.php", alert_mails()[0].body)
        self.assertTrue(result)

    def test_stalled_jobs_are_reported_directly_and_not_too_often(self):
        stale = (datetime.now(dt_timezone.utc) - timedelta(minutes=40)).isoformat()
        Setting.objects.update_or_create(key="ops_tick_ok", defaults={"value": {"at": stale}})
        self.assertEqual(alerts.watch("hourly"), 0)   # 성공한 적이 없는 작업은 알리지 않는다(관리 화면 경고가 맡는다)
        self.assertEqual(alerts.watch("tick"), 1)
        self.assertEqual((mail.outbox[-1].to, mail.outbox[-1].subject), (TO, "[127.0.0.1:8098 보안] 예약 작업이 멈춤"))
        self.assertIn("5분 예약 작업(hpc_tick)", mail.outbox[-1].body)
        self.assertEqual((alerts.watch("tick"), len(mail.outbox)), (0, 1))   # 6시간에 한 번
        self.assertEqual(alert_mails(), [])   # 대기열을 거치지 않는다
        fresh = datetime.now(dt_timezone.utc).isoformat()
        Setting.objects.update_or_create(key="ops_hourly_ok", defaults={"value": {"at": fresh}})
        self.assertEqual(alerts.watch("hourly"), 0)

    def test_daily_summary_once_a_day_after_eight(self):
        early = datetime(2026, 11, 29, 7, 59, tzinfo=alerts.KST)
        self.assertEqual(alerts.daily_summary(early), 0)
        SecurityEvent.objects.create(at=early - timedelta(hours=1), kind="login.ok")
        SecurityEvent.objects.create(at=early - timedelta(hours=2), kind="priv.change", severity="high")
        SecurityEvent.objects.create(at=early - timedelta(hours=30), kind="login.fail")   # 24시간 밖
        morning = datetime(2026, 11, 29, 8, 7, tzinfo=alerts.KST)
        self.assertEqual(alerts.daily_summary(morning), 2)
        row = alert_mails()[0]
        self.assertTrue(row.subject.startswith("[127.0.0.1:8098 보안] 2026-11-29 확인 필요 "), row.subject)
        self.assertIn("지난 24시간: 높음 등급 기록 1건", row.body)
        self.assertIn("기록 수: login.ok 1, priv.change 1", row.body)
        self.assertIn("예약 작업: 멈춤", row.body)   # 시험에서는 성공 기록이 없다
        self.assertEqual(alerts.daily_summary(morning + timedelta(hours=3)), 0)
        self.assertEqual(alerts.daily_summary(morning + timedelta(days=1)), 2)

    def test_hourly_and_tick_steps(self):
        out = io.StringIO()
        call_command("hpc_hourly", stdout=out)
        self.assertRegex(out.getvalue(), r"hpc_hourly security\(보안 점검\): changed=0 cron=0 summary=\d purged=0")
        self.assertTrue(ops.last("hourly")["ok"])
        self.assertEqual(ops._watch(), {"cron": 0})
        self.assertEqual([key for key, _l, _f in ops.TICK_STEPS][-1], "watch")

    def test_deploy_check_warns_when_no_recipient(self):
        with override_settings(DEBUG=False, HPC_CSP_MODE="enforce"):
            self.assertNotIn("hpc.W011", [m.id for m in run_checks(include_deployment_checks=True)])
            with override_settings(HPC_ALERT_TO=[]):
                self.assertIn("hpc.W011", [m.id for m in run_checks(include_deployment_checks=True)])
