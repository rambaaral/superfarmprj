"""P031 보안 점검의 낮음 발견: 횟수 제한의 IP 묶음, 로그인 시도 먼저 세기, 사용자명 글자 그대로 비교."""
from unittest import mock

from django.test import TestCase

from accounts import backends, guard, views
from accounts.models import LoginLock, User

from .test_views import PW, FrozenLimitClock, member, new_ip


class RateKeyTests(FrozenLimitClock, TestCase):
    def test_ipv4_stays_and_ipv6_is_grouped_by_64(self):
        self.assertEqual(guard.rate_key("10.0.0.1"), "10.0.0.1")
        self.assertEqual(guard.rate_key("2001:db8:1:2::a"), "2001:db8:1:2::/64")
        self.assertEqual(guard.rate_key("2001:db8:1:2:ffff::1"), guard.rate_key("2001:db8:1:2::a"))
        self.assertNotEqual(guard.rate_key("2001:db8:1:3::1"), guard.rate_key("2001:db8:1:2::a"))
        self.assertEqual(guard.rate_key("::ffff:10.0.0.1"), "10.0.0.1")
        self.assertEqual(guard.rate_key("unknown"), "unknown")

    def test_addresses_in_one_ipv6_line_share_the_login_cap(self):
        with mock.patch.object(views, "LOGIN_IP_MAX", 2):
            for n, status in ((1, "failed"), (2, "failed"), (3, "locked")):
                response = self.client.post("/login/", {"log": f"nobody{n}@example.org", "pwd": PW}, REMOTE_ADDR=f"2001:db8:9:9::{n}")
                self.assertEqual(response["Location"], "/my-page/?login_status=" + status, n)
            other = self.client.post("/login/", {"log": "nobody@example.org", "pwd": PW}, REMOTE_ADDR="2001:db8:9:a::1")
            self.assertEqual(other["Location"], "/my-page/?login_status=failed")


class LoginReserveTests(TestCase):
    def test_attempt_is_counted_before_the_password_is_checked(self):
        user, ip = member("race@example.org"), new_ip()
        seen = []

        def check(*args, **kwargs):
            seen.append(LoginLock.objects.get(key=guard._pair_key(user.email, ip)).fails)
            return None

        with mock.patch.object(backends.EmailBackend, "authenticate", side_effect=check):
            response = self.client.post("/login/", {"log": user.email, "pwd": "wrong password wrong"}, REMOTE_ADDR=ip)
        self.assertEqual((seen, response["Location"]), ([1], "/my-page/?login_status=failed"))

    def test_fifth_reservation_locks_and_the_sixth_is_refused(self):
        ip = new_ip()
        self.assertEqual([guard.reserve_attempt("m@example.org", ip) for _ in range(6)], [True] * 5 + [False])
        self.assertTrue(guard.is_locked("m@example.org", ip))
        self.assertEqual(LoginLock.objects.get(kind="pair").fails, 0)   # 잠긴 뒤의 시도는 세지 않는다

    def test_success_clears_the_reserved_attempt(self):
        user, ip = member("ok@example.org"), new_ip()
        for _ in range(3):
            self.assertEqual(self.client.post("/login/", {"log": user.email, "pwd": PW}, REMOTE_ADDR=ip)["Location"], "/my-page/")
            self.client.logout()
        self.assertEqual(LoginLock.objects.get(kind="pair").fails, 0)


class ResetTimingTests(TestCase):
    def test_reset_answers_after_the_same_minimum_time_either_way(self):
        from django.test import override_settings

        member("timing@example.org")
        with override_settings(HPC_RESET_MIN_SECONDS=2.0), mock.patch.object(views.time, "sleep") as sleep:
            for email in ("timing@example.org", "missing@example.org"):
                self.assertEqual(self.client.post("/password-reset/", {"email": email}, REMOTE_ADDR=new_ip()).status_code, 302)
            waits = [call.args[0] for call in sleep.call_args_list]
            self.assertEqual(len(waits), 2)
            for wait in waits:   # 둘 다 하한까지 남은 시간만큼 기다린다(처리에 쓴 시간을 뺀 값)
                self.assertTrue(0 < wait <= 2.0, wait)
            self.assertEqual(self.client.post("/password-reset/", {"email": "not an email"}, REMOTE_ADDR=new_ip()).status_code, 400)
            self.assertEqual(len(sleep.call_args_list), 2)   # 거절된 요청은 기다리지 않는다


class UsernameExactTests(TestCase):
    def test_only_the_exact_username_logs_in(self):
        user = User(username="opsadmin", email="ops@example.org", name="가상 담당자", is_staff=True)
        user.set_password(PW)
        user.save()
        for variant in ("Opsadmin", "OPSADMIN", "ópsadmin"):   # DB 대조 규칙으로는 같은 행이 나오는 입력들
            response = self.client.post("/login/", {"log": variant, "pwd": PW}, REMOTE_ADDR=new_ip())
            self.assertEqual(response["Location"], "/my-page/?login_status=failed", variant)
        self.assertEqual(self.client.post("/login/", {"log": "opsadmin", "pwd": PW}, REMOTE_ADDR=new_ip())["Location"], "/my-page/")
