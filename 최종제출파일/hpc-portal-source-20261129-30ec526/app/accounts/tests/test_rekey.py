"""비밀 열쇠 교체 때의 다시 계산(hpc_rekey, P031 사고 대응 플레이북 5-7절의 예행)."""
import io
import os
import shutil
import tempfile
from pathlib import Path

from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts import keys, limits
from accounts.models import LoginLock, PendingSignup, RateBucket, User

from .test_views import PW, member, new_ip

NEW = "n" * 30 + "#$&=new-key-with-symbols" + "z" * 10


class RekeyTests(TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="hpc-rekey-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.key_file = self.folder / "new-secret.txt"
        self.key_file.write_text(NEW + "\n", encoding="utf-8")
        self.env = self.folder / "hpc-portal.env"
        self.env.write_text("# 가상 환경 파일\nHPC_DB_NAME=x\nHPC_SECRET_KEY=" + settings.SECRET_KEY + "\nHPC_ALERT_TO=a@example.net\n", encoding="utf-8")
        os.chmod(self.env, 0o600)
        self.verified = member("verified@example.org")
        self.unverified = member("unverified@example.org", verified=False)
        self.staff = member("staff@example.org", verified=False, is_staff=True)
        self.changed = member("old@example.org")              # 확인한 뒤 이메일을 바꿔 다시 미확인이 된 회원
        self.changed.email = "new@example.org"
        self.changed.save()
        self.gone = member("gone@example.org")
        self.gone.withdrawn_at, self.gone.is_active, self.gone.verified_email_key = timezone.now(), False, ""
        self.gone.save()
        self.client.post("/login/", {"log": "verified@example.org", "pwd": PW}, REMOTE_ADDR=new_ip())
        Client().post("/login/", {"log": "verified@example.org", "pwd": "wrong password wrong"}, REMOTE_ADDR=new_ip())
        PendingSignup.objects.create(email="p@example.org", email_key=keys.email_key("p@example.org"), token_hash="t" * 64,
                                     expires=timezone.now() + timezone.timedelta(hours=1), created=timezone.now())
        limits.hit("s", "v", 5, 60)
        self.before = {u.pk: (u.email_key, u.verified_email_key, u.is_email_verified) for u in User.objects.all()}

    def run_command(self, **options):
        out = io.StringIO()
        call_command("hpc_rekey", stdout=out, **options)
        return out.getvalue()

    def test_rotation_keeps_every_member_usable(self):
        self.assertTrue(Session.objects.exists() and LoginLock.objects.exists() and RateBucket.objects.exists())
        old_key = settings.SECRET_KEY
        try:
            out = self.run_command(key_file=str(self.key_file), env_file=str(self.env))
            self.assertEqual(settings.SECRET_KEY, NEW)
            self.assertIn("회원 5명 · 이메일 확인 회원 1명(그대로) · 비운 것 pending=1 locks=2 ", out)   # 잠금 행: 로그인 한 번과 실패 한 번
            self.assertNotIn(NEW, out)
            for user in User.objects.all():
                old_email_key, _old_verified, was_verified = self.before[user.pk]
                self.assertNotEqual(user.email_key, old_email_key, user.email)       # 모든 키가 새 열쇠로 바뀌었다
                self.assertEqual(user.is_email_verified, was_verified, user.email)       # 확인 여부는 그대로다
            self.assertEqual(User.objects.get(pk=self.verified.pk).email_key, keys.email_key("verified@example.org"))
            self.assertEqual(User.objects.get(pk=self.gone.pk).email_key, keys.scoped_key("withdrawn", self.gone.username))
            self.assertFalse(User.objects.get(pk=self.changed.pk).is_email_verified)
            self.assertEqual((Session.objects.count(), LoginLock.objects.count(), RateBucket.objects.count(), PendingSignup.objects.count()), (0, 0, 0, 0))
            # 새 열쇠로 이메일 로그인이 된다(다시 시작한 뒤의 웹 프로세스 = 지금 설정)
            for email in ("verified@example.org", "staff@example.org", "new@example.org"):
                self.assertEqual(Client().post("/login/", {"log": email, "pwd": PW}, REMOTE_ADDR=new_ip())["Location"], "/my-page/", email)
            self.assertEqual(self.client.get("/my-page/").status_code, 200)
            self.assertContains(self.client.get("/my-page/"), "hpc-member-login")     # 전의 로그인은 끊겼다
            # 환경 파일: 그 줄만 바뀌고 나머지는 그대로, 권한 600, 새 열쇠 파일은 지워짐
            self.assertEqual(self.env.read_text(encoding="utf-8"), "# 가상 환경 파일\nHPC_DB_NAME=x\nHPC_SECRET_KEY=" + NEW + "\nHPC_ALERT_TO=a@example.net\n")
            self.assertEqual(oct(self.env.stat().st_mode & 0o777), "0o600")
            self.assertFalse(self.key_file.exists())
            from config import envfile

            self.assertEqual(dict(envfile.parse(self.env.read_text(encoding="utf-8")))["HPC_SECRET_KEY"], NEW)   # 기호가 든 열쇠도 그대로 읽힌다
        finally:
            settings.SECRET_KEY = old_key

    def test_old_key_alone_would_break_email_login(self):
        """이 명령 없이 열쇠만 바꾸면 무슨 일이 생기는지(플레이북이 경고하는 것)."""
        with override_settings(SECRET_KEY=NEW):
            self.assertEqual(Client().post("/login/", {"log": "verified@example.org", "pwd": PW}, REMOTE_ADDR=new_ip())["Location"],
                             "/my-page/?login_status=failed")
            self.assertFalse(User.objects.get(pk=self.verified.pk).is_email_verified)

    def test_nothing_changes_when_inputs_are_wrong(self):
        cases = [
            ({}, "하나만"), ({"same": True, "key_file": str(self.key_file)}, "하나만"), ({"same": True, "env_file": str(self.env)}, "바꾸지 않는다"),
            ({"key_file": str(self.folder / "missing.txt")}, "읽을 수 없습니다"),
        ]
        short = self.folder / "short.txt"
        short.write_text("too-short", encoding="utf-8")
        cases.append(({"key_file": str(short)}, "너무 짧거나"))
        no_line = self.folder / "no-line.env"
        no_line.write_text("HPC_DB_NAME=x\n", encoding="utf-8")
        cases.append(({"key_file": str(self.key_file), "env_file": str(no_line)}, "정확히 하나"))
        for options, message in cases:
            with self.subTest(options=options), self.assertRaises(CommandError) as caught:
                self.run_command(**options)
            self.assertIn(message, str(caught.exception))
        self.assertEqual({u.pk: (u.email_key, u.verified_email_key, u.is_email_verified) for u in User.objects.all()}, self.before)
        self.assertTrue(Session.objects.exists())
        self.assertTrue(self.key_file.exists())

    def test_failure_in_the_middle_rolls_everything_back(self):
        from unittest import mock

        with mock.patch.object(Session.objects, "all", side_effect=RuntimeError("db")), self.assertRaises(RuntimeError):
            self.run_command(key_file=str(self.key_file), env_file=str(self.env))
        self.assertNotEqual(settings.SECRET_KEY, NEW)
        self.assertEqual({u.pk: (u.email_key, u.verified_email_key, u.is_email_verified) for u in User.objects.all()}, self.before)
        self.assertIn("HPC_SECRET_KEY=" + settings.SECRET_KEY, self.env.read_text(encoding="utf-8"))

    def test_same_key_resave_after_restoring_an_old_database(self):
        # 다른 열쇠로 만든 값이 든 DB를 되돌려 넣은 상황을 흉내 낸다
        User.objects.filter(pk=self.verified.pk).update(email_key="0" * 64, verified_email_key="0" * 64)
        self.assertEqual(Client().post("/login/", {"log": "verified@example.org", "pwd": PW}, REMOTE_ADDR=new_ip())["Location"],
                         "/my-page/?login_status=failed")
        self.assertIn("이메일 확인 회원 1명(그대로)", self.run_command(same=True))
        user = User.objects.get(pk=self.verified.pk)
        self.assertEqual((user.email_key, user.is_email_verified), (keys.email_key("verified@example.org"), True))
        self.assertEqual(Client().post("/login/", {"log": "verified@example.org", "pwd": PW}, REMOTE_ADDR=new_ip())["Location"], "/my-page/")
