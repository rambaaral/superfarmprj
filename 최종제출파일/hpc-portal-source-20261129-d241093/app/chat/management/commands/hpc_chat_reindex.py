"""챗봇 검색 색인을 원본에 맞춘다(결정 P020).

    python manage.py hpc_chat_reindex            # 바뀐 조각만 다시 쓰고, 임베딩이 빈 조각을 채운다
    python manage.py hpc_chat_reindex --no-embed # 조각만 맞춘다(외부 AI로 아무 요청도 보내지 않는다)

임베딩은 키(HPC_GEMINI_API_KEY)가 있고 새 처리(HPC_CHAT_PIPELINE=1)가 켜져 있을 때만 요청한다. 5분 예약 작업(hpc_tick)도 같은 일을 한다.
"""
from django.core.management.base import BaseCommand

from chat import index


class Command(BaseCommand):
    help = "AI 챗봇 검색 색인을 원본에 맞춘다(바뀐 조각만 다시 임베딩)."

    def add_arguments(self, parser):
        parser.add_argument("--no-embed", action="store_true", help="임베딩을 요청하지 않는다")
        parser.add_argument("--limit", type=int, default=index.EMBED_PER_RUN, help="이번에 임베딩할 조각 수의 상한")

    def handle(self, *args, **options):
        result = index.reindex(embed=not options["no_embed"], limit=max(0, options["limit"]))
        self.stdout.write(" ".join(f"{key}={value}" for key, value in result.items()))
