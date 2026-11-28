"""1시간 예약 작업: hpc_cleanup의 일(가입 대기·횟수 제한·로그인 실패 기록 정리, 탈퇴 1년 지난 회원 정보 삭제).

    python manage.py hpc_hourly
"""
from django.core.management.base import BaseCommand

from applications import ops


class Command(BaseCommand):
    help = "1시간마다 돌린다: 회원 쪽 정리(hpc_cleanup과 같은 일). 겹쳐 돌지 않고 마지막 실행을 기록한다."

    def handle(self, *args, **options):
        ops.hourly(self.stdout.write)
