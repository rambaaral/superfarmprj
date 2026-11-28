"""담당자 메일함의 계정과 연결을 확인한다(결정 P022). **사람이 직접 돌릴 때만 연결한다. 메일을 보내지 않고, 가져오지도 않는다.**

    python manage.py hpc_mail_selftest

하는 일: IMAP 로그인 → 받은편지함을 읽기 전용으로 열어 메일 수만 센다 → 로그아웃. SMTP 로그인 → 바로 끊는다.
찍는 것: 단계별 성공 여부와 숫자뿐이다(계정·서버 이름·메일 내용·서버가 준 오류 글자는 찍지 않는다).
"""
import imaplib
import smtplib

from django.core.management.base import BaseCommand, CommandError

from staffmail import conf, sync


class Command(BaseCommand):
    help = "담당자 메일함 연결 확인(IMAP·SMTP 로그인만, 아무것도 보내거나 가져오지 않는다)."

    def handle(self, *args, **options):
        if not conf.configured():
            raise CommandError("메일함 설정이 없다(HPC_MAILBOX_USER, HPC_MAILBOX_PASSWORD).")
        if not conf.live():
            raise CommandError("개발 모드에서는 메일 서버에 연결하지 않는다.")
        ok = True
        try:
            connection = conf.open_imap()
            try:
                typ, data = connection.select(sync.FOLDER, readonly=True)
                count = int(data[0]) if typ == "OK" and data and data[0] else -1
                typ2, validity = connection.response("UIDVALIDITY")
                self.stdout.write(f"imap login=ok folder={'ok' if typ == 'OK' else 'FAIL'} messages={count} uidvalidity={'yes' if validity and validity[0] else 'no'}")
                ok = ok and typ == "OK"
            finally:
                connection.logout()
        except imaplib.IMAP4.error:
            ok = False
            self.stdout.write("imap login=FAIL")
        except OSError:
            ok = False
            self.stdout.write("imap connect=FAIL")
        try:
            smtp = conf.smtp_connection()
            smtp.open()
            smtp.close()
            self.stdout.write(f"smtp login=ok from_address_set={'yes' if conf.address() else 'no'}")
        except smtplib.SMTPAuthenticationError:
            ok = False
            self.stdout.write("smtp login=FAIL")
        except (smtplib.SMTPException, OSError):
            ok = False
            self.stdout.write("smtp connect=FAIL")
        if not ok:
            raise CommandError("실패한 단계가 있다.")
