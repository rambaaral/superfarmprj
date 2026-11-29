"""5분 예약 작업: 이용신청 메일 대기열을 보낸다.

    python manage.py hpc_send_mail

하는 일(차례로): 정리(지난 일괄 메일 초안·시간 집계, 받는 사람 가림, 알림 기록) → 담당자 묶음 알림 만들기 → 대기열 보내기.
한 통마다 최대 3회, 실패하면 5분 뒤 다시 집는다. 행 잠금으로 동시에 두 번 돌아도 한 통만 나간다(applications/mailer.py).
"""
from django.core.management.base import BaseCommand

from applications import mailer


class Command(BaseCommand):
    help = "이용신청 메일 대기열을 보낸다(5분 예약 작업)."

    def handle(self, *args, **options):
        out = mailer.run()
        self.stdout.write("hpc_send_mail " + " ".join(f"{key}={value}" for key, value in out.items()))
