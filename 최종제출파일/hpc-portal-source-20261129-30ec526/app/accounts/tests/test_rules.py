"""회원 규칙 시험. 기준: docs/m0/parts/A-회원.md, 결정 D037·D038. 메일은 보내지 않고 본문만 확인한다."""
import re
from datetime import timedelta
from unittest import mock

from django.contrib.auth import authenticate
from django.contrib.auth.models import AnonymousUser
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts import guard, keys, limits, signup, withdrawal
from accounts.errors import Refused
from accounts.models import IpRule, LoginLock, PendingSignup, RateBucket, User

URLS = dict(join_url="http://t/join/", login_url="http://t/my-page/", reset_url="http://t/reset/")
PW = "correct horse battery staple"


def ask(email, user=None, ip="198.51.100.7"):
    signup.request_verification(email, current_user=user or AnonymousUser(), ip=ip, **URLS)


def link_parts():
    m = re.search(r"verify=([a-f0-9]{64})&key=([a-f0-9]{64})", mail.outbox[-1].body)
    return m.group(2), m.group(1)


def member(email="m@example.org", verified=True, **extra):
    u = User(username="hpc_" + keys.new_token()[:24], email=email, name="가상 회원", **extra)
    u.set_password(PW)
    if verified:
        u.verified_email_key, u.verified_at = keys.email_key(email), timezone.now()
    u.save()
    return u


class SignupTests(TestCase):
    def test_new_email_gets_verification_mail_with_live_wording(self):
        ask("New@Example.org")
        self.assertEqual(len(mail.outbox), 1)
        m = mail.outbox[0]
        self.assertEqual(m.to, ["New@Example.org"])
        self.assertEqual(m.subject, "[슈퍼컴퓨팅센터] 회원가입 이메일 인증")
        self.assertTrue(m.body.startswith("슈퍼컴퓨팅센터 이메일 인증 안내\n\n아래 링크를 열고 사이트에서 인증을 계속해 주세요.\nhttp://t/join/?verify="))
        self.assertTrue(m.body.endswith("비밀번호나 신청서 내용을 메일로 보내지 마세요."))
        row = PendingSignup.objects.get()
        key, token = link_parts()
        self.assertEqual(row.email_key, key)
        self.assertEqual(row.token_hash, keys.token_hash(token))  # 토큰 원문은 저장하지 않는다
        self.assertNotIn(token, row.token_hash)
        self.assertAlmostEqual((row.expires - row.created).total_seconds(), 1800, delta=1)

    def test_complete_creates_verified_member_without_logging_in(self):
        ask("new@example.org")
        key, token = link_parts()
        user = signup.complete(key, token, name="홍 길동", password=PW, confirm=PW, current_user=AnonymousUser())
        self.assertTrue(user.username.startswith("hpc_") and len(user.username) == 28)
        self.assertTrue(user.is_email_verified)
        self.assertFalse(user.is_staff)
        self.assertEqual(PendingSignup.objects.count(), 0)
        self.assertEqual(authenticate(username="NEW@example.org", password=PW), user)

    def test_link_is_single_use_and_expires(self):
        ask("new@example.org")
        key, token = link_parts()
        signup.complete(key, token, name="가", password=PW, confirm=PW, current_user=AnonymousUser())
        with self.assertRaisesMessage(Refused, "링크가 만료되었거나 이미 사용되었습니다"):
            signup.complete(key, token, name="가", password=PW, confirm=PW, current_user=AnonymousUser())
        ask("late@example.org", ip="198.51.100.8")
        key, token = link_parts()
        PendingSignup.objects.update(expires=timezone.now() - timedelta(seconds=1))
        self.assertIsNone(signup.pending_for(key, token))

    def test_second_request_replaces_first_link(self):
        ask("new@example.org")
        key, old = link_parts()
        with mock.patch("accounts.limits.hit", return_value=True):
            ask("new@example.org")
        _, new = link_parts()
        self.assertNotEqual(old, new)
        self.assertIsNone(signup.pending_for(key, old))
        self.assertIsNotNone(signup.pending_for(key, new))
        self.assertEqual(PendingSignup.objects.count(), 1)

    def test_input_rules(self):
        for bad in ["", "no-at", "a@b", "x" * 250 + "@example.org"]:
            with self.assertRaisesMessage(Refused, "올바른 이메일 주소를 입력해 주세요."):
                ask(bad)
        ask("new@example.org")
        key, token = link_parts()
        anon = AnonymousUser()
        for name in ["", "가" * 61]:
            with self.assertRaisesMessage(Refused, "이름은 1~60자로 입력해 주세요."):
                signup.complete(key, token, name=name, password=PW, confirm=PW, current_user=anon)
        for pw, cf in [("x" * 14, "x" * 14), ("x" * 129, "x" * 129), (PW, PW + "!")]:
            with self.assertRaisesMessage(Refused, "비밀번호는 15~128자로 입력하고"):
                signup.complete(key, token, name="가", password=pw, confirm=cf, current_user=anon)
        self.assertEqual(User.objects.count(), 0)
        self.assertEqual(PendingSignup.objects.count(), 1)  # 실패해도 링크는 남는다
        signup.complete(key, token, name="가", password="x" * 15, confirm="x" * 15, current_user=anon)

    def test_existing_verified_account_gets_notice_only(self):
        u = member("old@example.org")
        ask("OLD@example.org")
        m = mail.outbox[0]
        self.assertEqual(m.subject, "[슈퍼컴퓨팅센터] 계정 이용 안내")
        self.assertIn("http://t/my-page/", m.body)
        self.assertIn("http://t/reset/", m.body)
        self.assertEqual(PendingSignup.objects.count(), 0)
        u.refresh_from_db()
        self.assertTrue(u.check_password(PW))  # 비밀번호는 바뀌지 않는다

    def test_existing_unverified_account_must_be_logged_in_to_finish(self):
        u = member("old@example.org", verified=False)
        self.assertFalse(u.is_email_verified)
        ask("old@example.org", user=u)
        key, token = link_parts()
        with self.assertRaisesMessage(Refused, "인증을 요청한 기존 계정으로 먼저 로그인해 주세요."):
            signup.complete(key, token, name="", password="", confirm="", current_user=AnonymousUser())
        signup.complete(key, token, name="", password="", confirm="", current_user=u)
        u.refresh_from_db()
        self.assertTrue(u.is_email_verified)
        self.assertTrue(u.check_password(PW))

    def test_logged_in_member_can_only_verify_own_email(self):
        u = member("old@example.org", verified=False)
        with self.assertRaisesMessage(Refused, "현재 로그인한 계정의 이메일로 인증해 주세요."):
            ask("other@example.org", user=u)

    def test_changing_email_makes_member_unverified_again(self):
        u = member("old@example.org")
        u.email = "moved@example.org"
        u.save()
        self.assertFalse(u.is_email_verified)

    def test_staff_counts_as_verified(self):
        self.assertTrue(member("s@example.org", verified=False, is_staff=True).is_email_verified)

    def test_mail_failure_removes_pending_row_and_uses_one_message(self):
        member("old@example.org")
        with mock.patch("accounts.signup.send_mail", side_effect=OSError("smtp down")), self.assertLogs("accounts.signup", "ERROR"):
            for email in ["new@example.org", "old@example.org"]:  # F10: 계정이 있든 없든 같은 문구
                with self.assertRaisesMessage(Refused, "인증 메일을 보내지 못했습니다."):
                    ask(email, ip="198.51.100.%d" % (10 + len(email)))
        self.assertEqual(PendingSignup.objects.count(), 0)

    def test_mail_failure_log_has_only_exception_kind(self):
        """SMTP 예외 글에는 받는 주소가 들 수 있어 기록에는 예외 종류만 남긴다(2026-11-27 최종 점검 C6)."""
        import smtplib

        error = smtplib.SMTPRecipientsRefused({"secret-to@example.org": (550, b"no such user secret-to@example.org")})
        with mock.patch("accounts.signup.send_mail", side_effect=error), self.assertLogs("accounts.signup", "ERROR") as logs:
            with self.assertRaises(Refused):
                ask("secret-to@example.org", ip="198.51.100.77")
        self.assertEqual(logs.output, ["ERROR:accounts.signup:회원 메일 발송 실패: SMTPRecipientsRefused"])
        self.assertTrue(all(record.exc_info is None for record in logs.records))  # Traceback 없음


class LimitTests(TestCase):
    def test_fixed_window_counts_then_refuses(self):
        self.assertTrue(limits.hit("s", "v", 2, 60, now=1200))
        self.assertTrue(limits.hit("s", "v", 2, 60, now=1259))
        self.assertFalse(limits.hit("s", "v", 2, 60, now=1259))
        self.assertTrue(limits.hit("s", "v", 2, 60, now=1260))  # 다음 창
        self.assertTrue(limits.hit("s", "other", 2, 60, now=1259))

    def test_request_limits_match_current_site(self):
        ask("a@example.org")
        with self.assertRaisesMessage(Refused, "재발송은 60초 후 다시 시도해 주세요."):
            ask("A@example.org ")
        self.assertEqual(len(mail.outbox), 1)
        real = limits.hit
        with mock.patch("accounts.limits.hit", side_effect=lambda s, v, m, sec, now=None: True if s == "email-minute" else real(s, v, m, sec, now)):
            for _ in range(4):
                ask("a@example.org")
            with self.assertRaisesMessage(Refused, "시간당 발송 요청 한도"):
                ask("a@example.org")
        self.assertEqual(len(mail.outbox), 5)

    def test_ip_limit_is_twenty_per_hour(self):
        for i in range(20):
            ask(f"u{i}@example.org", ip="203.0.113.5")
        with self.assertRaisesMessage(Refused, "요청이 많습니다."):
            ask("u99@example.org", ip="203.0.113.5")
        ask("u99@example.org", ip="203.0.113.6")

    def test_cleanup_removes_expired_rows(self):
        ask("a@example.org")
        later = timezone.now() + timedelta(hours=3)
        counts = signup.cleanup(now=later)
        self.assertEqual(counts["pending"], 1)
        self.assertEqual(RateBucket.objects.count(), 0)


class LoginGuardTests(TestCase):
    IP = "198.51.100.20"

    def test_five_failures_lock_pair_for_five_minutes(self):
        t0 = timezone.now()
        for i in range(4):
            guard.record_failure("m@example.org", self.IP, now=t0 + timedelta(seconds=i))
            self.assertFalse(guard.is_locked("m@example.org", self.IP, now=t0 + timedelta(seconds=i)))
        guard.record_failure("M@Example.org", self.IP, now=t0 + timedelta(seconds=5))
        self.assertTrue(guard.is_locked("m@example.org", self.IP, now=t0 + timedelta(seconds=6)))
        self.assertTrue(guard.is_locked("m@example.org", self.IP, now=t0 + timedelta(minutes=4, seconds=59)))
        self.assertFalse(guard.is_locked("m@example.org", self.IP, now=t0 + timedelta(minutes=5, seconds=6)))

    def test_lock_is_per_account_and_ip(self):
        for _ in range(5):
            guard.record_failure("m@example.org", self.IP)
        self.assertFalse(guard.is_locked("m@example.org", "198.51.100.21"))  # 남이 틀려도 본인은 잠기지 않는다
        self.assertFalse(guard.is_locked("other@example.org", self.IP))

    def test_success_and_quiet_period_reset_count(self):
        t0 = timezone.now()
        for i in range(4):
            guard.record_failure("m@example.org", self.IP, now=t0)
        guard.record_success("m@example.org", self.IP)
        guard.record_failure("m@example.org", self.IP, now=t0)
        self.assertFalse(guard.is_locked("m@example.org", self.IP, now=t0))
        for i in range(3):
            guard.record_failure("m@example.org", self.IP, now=t0)
        guard.record_failure("m@example.org", self.IP, now=t0 + timedelta(minutes=16))  # 15분 지나면 처음부터
        self.assertFalse(guard.is_locked("m@example.org", self.IP, now=t0 + timedelta(minutes=16)))

    def test_ip_lock_is_off_by_default(self):
        for i in range(25):
            guard.record_failure(f"u{i}@example.org", self.IP)
        self.assertFalse(guard.is_locked("fresh@example.org", self.IP))
        self.assertFalse(LoginLock.objects.filter(kind="ip").exists())

    @override_settings(HPC_IP_LOCK_ENABLED=True)
    def test_ip_lock_one_hour_then_day_on_third_block(self):
        t = timezone.now()
        for block in range(1, 4):
            for i in range(20):
                guard.record_failure(f"u{block}-{i}@example.org", self.IP, now=t)
            self.assertTrue(guard.is_locked("fresh@example.org", self.IP, now=t + timedelta(minutes=59)))
            if block < 3:
                self.assertFalse(guard.is_locked("fresh@example.org", self.IP, now=t + timedelta(minutes=61)))
                t += timedelta(hours=2)
        self.assertTrue(guard.is_locked("fresh@example.org", self.IP, now=t + timedelta(hours=23)))
        self.assertFalse(guard.is_locked("fresh@example.org", self.IP, now=t + timedelta(hours=25)))

    @override_settings(HPC_IP_LOCK_ENABLED=True)
    def test_allow_list_skips_ip_lock_but_not_pair_lock(self):
        IpRule.objects.create(kind=IpRule.ALLOW, network="198.51.100.0/24", reason="연구실")
        for i in range(25):
            guard.record_failure(f"u{i}@example.org", self.IP)
        self.assertFalse(guard.is_locked("fresh@example.org", self.IP))
        for _ in range(5):
            guard.record_failure("m@example.org", self.IP)
        self.assertTrue(guard.is_locked("m@example.org", self.IP))

    def test_block_list_with_expiry_and_allow_override(self):
        IpRule.objects.create(kind=IpRule.BLOCK, network="203.0.113.0/24", reason="대량 요청")
        IpRule.objects.create(kind=IpRule.BLOCK, network="192.0.2.9", reason="지난 것", expires=timezone.now() - timedelta(days=1))
        self.assertTrue(guard.is_blocked("203.0.113.77"))
        self.assertFalse(guard.is_blocked("192.0.2.9"))
        self.assertFalse(guard.is_blocked("198.51.100.1"))
        self.assertFalse(guard.is_blocked("not-an-ip"))
        IpRule.objects.create(kind=IpRule.ALLOW, network="203.0.113.77", reason="담당자")
        self.assertFalse(guard.is_blocked("203.0.113.77"))


class WithdrawalTests(TestCase):
    def setUp(self):
        self._b, self._e = list(withdrawal.blockers), list(withdrawal.erasers)

    def tearDown(self):
        withdrawal.blockers[:], withdrawal.erasers[:] = self._b, self._e

    def test_account_closes_at_once_and_member_info_stays_one_year(self):
        u = member()
        seen = []
        withdrawal.erasers.append(lambda user: seen.append(user.pk))
        self.client.force_login(u)
        withdrawal.withdraw(u, password=PW, confirmed=True)
        self.assertEqual(seen, [u.pk])
        self.assertEqual(self.client.get("/healthz").wsgi_request.user.is_authenticated, False)
        u.refresh_from_db()
        self.assertIsNotNone(u.withdrawn_at)
        self.assertEqual((u.email, u.name), ("m@example.org", "가상 회원"))  # 회원 정보는 남는다
        self.assertEqual(u.display_name, "탈퇴자")
        self.assertFalse(u.is_email_verified)
        self.assertFalse(u.has_usable_password())
        self.assertIsNone(authenticate(username="m@example.org", password=PW))
        with self.assertRaisesMessage(Refused, "이미 탈퇴한 계정입니다."):
            withdrawal.withdraw(u, password=PW, confirmed=True)
        # D040: 탈퇴 뒤 1년이 지나면 지운다
        now = timezone.now()
        self.assertEqual(withdrawal.purge_expired(now + timedelta(days=364)), 0)
        self.assertEqual(withdrawal.purge_expired(now + timedelta(days=366)), 1)
        self.assertFalse(User.objects.filter(pk=u.pk).exists())

    def test_same_email_can_join_again_after_withdrawal(self):
        u = member("back@example.org")
        withdrawal.withdraw(u, password=PW, confirmed=True)
        ask("back@example.org")
        self.assertEqual(mail.outbox[-1].subject, "[슈퍼컴퓨팅센터] 회원가입 이메일 인증")
        key, token = link_parts()
        new = signup.complete(key, token, name="다시", password=PW, confirm=PW, current_user=AnonymousUser())
        self.assertNotEqual(new.pk, u.pk)
        self.assertEqual(User.objects.filter(email="back@example.org").count(), 2)

    def test_refusals(self):
        u = member()
        with self.assertRaisesMessage(Refused, "동의해 주세요"):
            withdrawal.withdraw(u, password=PW, confirmed=False)
        with self.assertRaisesMessage(Refused, "현재 비밀번호가 일치하지 않습니다."):
            withdrawal.withdraw(u, password="wrong", confirmed=True)
        withdrawal.blockers.append(lambda user: "진행 중인 신청이 있어 탈퇴할 수 없습니다.")
        with self.assertRaisesMessage(Refused, "진행 중인 신청"):
            withdrawal.withdraw(u, password=PW, confirmed=True)
        self.assertTrue(User.objects.filter(pk=u.pk).exists())
        staff = member("s@example.org", is_staff=True)
        with self.assertRaisesMessage(Refused, "일반 회원 계정만"):
            withdrawal.withdraw(staff, password=PW, confirmed=True)

    def test_password_attempts_are_limited(self):
        u = member()
        for _ in range(5):
            with self.assertRaisesMessage(Refused, "일치하지 않습니다"):
                withdrawal.withdraw(u, password="wrong", confirmed=True)
        with self.assertRaisesMessage(Refused, "15분 뒤"):
            withdrawal.withdraw(u, password=PW, confirmed=True)
