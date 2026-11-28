"""5분 예약 작업: 메일 대기열 → 첨부 검사 → 보관 → 임시 파일 정리 → 챗봇 색인 → 담당자 메일함(applications/ops.py의 TICK_STEPS).

챗봇 색인은 새 처리(HPC_CHAT_PIPELINE=1)가 켜졌을 때만, 담당자 메일함(동기화 → 첨부 검사 → 1년 지난 본문·첨부 정리)은
메일함 설정이 있을 때만 일한다. 꺼져 있으면 「꺼짐」만 적는다.

    python manage.py hpc_tick
"""
from django.core.management.base import BaseCommand

from applications import ops


class Command(BaseCommand):
    help = "5분마다 돌린다: 메일 대기열, 첨부 검사, 신청서 보관, 임시 파일 정리, 챗봇 색인, 담당자 메일함(동기화·첨부 검사·1년 지난 본문 정리). 한 단계가 실패해도 다음 단계는 돈다."

    def handle(self, *args, **options):
        ops.tick(self.stdout.write)
