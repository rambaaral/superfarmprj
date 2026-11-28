"""비밀 열쇠(HPC_SECRET_KEY)를 바꿀 때 DB의 열쇠 기반 값을 다시 계산한다(P031 사고 대응 플레이북 5-7절).

왜 필요한가: 이메일 로그인은 `HMAC(SECRET_KEY, 이메일)`인 accounts_user.email_key로 계정을 찾고, 이메일 확인 여부는
verified_email_key == email_key로 판정한다. 환경 파일의 열쇠만 바꾸면 모든 회원이 이메일로 로그인하지 못하고
담당자가 아닌 회원은 모두 「이메일 미확인」이 된다. Django의 SECRET_KEY_FALLBACKS는 이 값에 쓰이지 않는다.

    python manage.py hpc_rekey --new-key-file <새 열쇠가 든 파일>                DB만 새 열쇠로 다시 계산한다(환경 파일은 손으로 바꾼다)
    python manage.py hpc_rekey --new-key-file <파일> --write-env <환경 파일>      DB를 다시 계산한 뒤 환경 파일의 HPC_SECRET_KEY 줄만 바꾼다
    python manage.py hpc_rekey --same                                           열쇠는 그대로, 지금 열쇠로 다시 계산만(옛 DB를 되돌려 넣은 뒤)

하는 일(한 트랜잭션): 회원마다 email_key를 새 열쇠로 다시 계산 → 확인됐던 회원만 verified_email_key를 맞춤 →
가입 대기·로그인 잠금·횟수 제한 통·세션을 모두 비움(모두 옛 열쇠로 만든 값이거나 끊겨야 하는 것).
열쇠는 화면에 내지 않는다. 새 열쇠 파일은 --write-env가 끝나면 지운다.

끊기는 것: 모든 로그인, 보내 둔 비밀번호 재설정·가입 인증 링크, 사용 모의의 브라우저 진도 키, 보안 감사 기록의 IP 표지 연속성.
돌린 뒤 곧바로 앱을 다시 시작한다(다시 시작하기 전의 웹 프로세스는 옛 열쇠를 쓴다 — 그 사이에는 이메일 로그인이 안 된다).
"""
import os
from pathlib import Path

from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import LoginLock, PendingSignup, RateBucket, User

LINE = "HPC_SECRET_KEY="


class Command(BaseCommand):
    help = "비밀 열쇠를 바꿀 때 회원의 이메일 키를 다시 계산하고 세션·잠금·횟수 제한을 비운다."

    def add_arguments(self, parser):
        parser.add_argument("--new-key-file", dest="key_file", default="")
        parser.add_argument("--write-env", dest="env_file", default="")
        parser.add_argument("--same", action="store_true")

    def handle(self, *args, **options):
        same, key_file, env_file = options["same"], options["key_file"], options["env_file"]
        if same == bool(key_file):
            raise CommandError("--new-key-file <파일> 또는 --same 가운데 하나만 준다.")
        if same and env_file:
            raise CommandError("--same은 환경 파일을 바꾸지 않는다.")
        new, lines = settings.SECRET_KEY, []
        if key_file:
            try:
                new = Path(key_file).read_text(encoding="utf-8").strip()
            except OSError:
                raise CommandError("새 열쇠 파일을 읽을 수 없습니다.") from None
            if len(new) < 50 or "\n" in new or new == settings.SECRET_KEY:
                raise CommandError("새 열쇠가 너무 짧거나(50자 미만) 여러 줄이거나 지금 열쇠와 같습니다.")
        if env_file:   # 먼저 읽고 검사한다. 여기서 실패하면 아무것도 바뀌지 않는다
            try:
                lines = Path(env_file).read_text(encoding="utf-8-sig").splitlines()
            except OSError:
                raise CommandError("환경 파일을 읽을 수 없습니다.") from None
            if sum(line.startswith(LINE) for line in lines) != 1:
                raise CommandError("환경 파일에 HPC_SECRET_KEY 줄이 정확히 하나 있어야 합니다.")
            if not os.access(env_file, os.W_OK):
                raise CommandError("환경 파일에 쓸 수 없습니다.")
        users = list(User.objects.all())
        verified = {u.pk for u in users if u.verified_email_key and u.verified_email_key == u.email_key}   # 저장된 값끼리 견준다
        old = settings.SECRET_KEY
        try:
            with transaction.atomic():
                settings.SECRET_KEY = new   # accounts.keys는 부를 때마다 이 값을 읽는다
                for user in users:
                    user.save()   # email_key(탈퇴 회원은 탈퇴 키)를 지금 열쇠로 다시 계산한다
                    if user.pk in verified:
                        User.objects.filter(pk=user.pk).update(verified_email_key=user.email_key)
                cleared = {"pending": PendingSignup.objects.all().delete()[0], "locks": LoginLock.objects.all().delete()[0],
                           "buckets": RateBucket.objects.all().delete()[0], "sessions": Session.objects.all().delete()[0]}
                after = sum(1 for u in User.objects.all() if u.verified_email_key and u.verified_email_key == u.email_key)
                if after != len(verified):
                    raise CommandError(f"이메일 확인 회원 수가 달라졌습니다({len(verified)} → {after}). 되돌렸습니다.")
        except Exception:
            settings.SECRET_KEY = old
            raise
        if env_file:
            out = [(LINE + new) if line.startswith(LINE) else line for line in lines]
            temp = Path(str(env_file) + ".rekey.tmp")
            temp.write_text("\n".join(out) + "\n", encoding="utf-8")
            os.chmod(temp, 0o600)
            os.replace(temp, env_file)
            Path(key_file).unlink()
        self.stdout.write(f"회원 {len(users)}명 · 이메일 확인 회원 {len(verified)}명(그대로) · 비운 것 "
                          + " ".join(f"{k}={v}" for k, v in cleared.items()))
        if key_file and not env_file:
            self.stdout.write("환경 파일의 HPC_SECRET_KEY 줄을 새 열쇠로 바꾼 뒤 앱을 다시 시작하세요. 그 전에는 이메일 로그인이 되지 않습니다.")
        elif env_file:
            self.stdout.write("환경 파일을 바꿨고 새 열쇠 파일을 지웠습니다. 지금 앱을 다시 시작하세요.")
