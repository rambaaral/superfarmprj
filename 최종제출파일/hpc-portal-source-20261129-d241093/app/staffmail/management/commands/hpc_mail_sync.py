"""담당자 메일함을 한 번 동기화한다(결정 P022). 5분 예약 작업(hpc_tick)의 「메일함」 단계와 같은 일이다.

    python manage.py hpc_mail_sync

메일함 설정(HPC_MAILBOX_USER·HPC_MAILBOX_PASSWORD)이 없으면 아무것도 하지 않는다. 찍는 것은 숫자와 코드뿐이다(메일 내용은 찍지 않는다).
"""
from django.core.management.base import BaseCommand

from staffmail import sync


class Command(BaseCommand):
    help = "담당자 메일함 동기화(새 메일 가져오기, 첨부 검사, 보관 기간 정리)."

    def handle(self, *args, **options):
        result = sync.tick()
        self.stdout.write(result if isinstance(result, str) else " ".join(f"{key}={value}" for key, value in result.items()))
