"""파일 무결성 점검(P031). 설명은 core/integrity.py.

    python manage.py hpc_fim                       빠른 점검(바뀐 파일만 다시 읽는다). 1시간 예약 작업이 같은 일을 한다
    python manage.py hpc_fim --full                모두 다시 읽고 패키지 설치 기록도 본다
    python manage.py hpc_fim --report              마지막 점검이 찾은 것(종류와 경로)
    python manage.py hpc_fim --install-manifest <목록> [--expect-sha <묶음 sha256>] [--accept-added]
                                                   배치 직후: 새 목록과 지금의 공개 폴더·crontab·열쇠를 기준으로 삼는다
"""
from django.core.management.base import BaseCommand, CommandError

from core import integrity


def lines(items):
    for item in items:
        kind, _, where = str(item).partition(":")
        yield f"  {integrity.KIND_LABELS.get(kind, kind)} · {where}"


class Command(BaseCommand):
    help = "파일 무결성 점검: 배치 묶음의 목록과 서버 파일을 견준다."

    def add_arguments(self, parser):
        parser.add_argument("--full", action="store_true")
        parser.add_argument("--report", action="store_true")
        parser.add_argument("--install-manifest", dest="install", default="")
        parser.add_argument("--expect-sha", dest="expect", default="")
        parser.add_argument("--accept-added", dest="accept", action="store_true")

    def handle(self, *args, **options):
        if options["install"]:
            try:
                done, found = integrity.install(options["install"], options["expect"], options["accept"])
            except (OSError, ValueError) as error:
                raise CommandError(str(error))
            for line in lines(f"{kind}:{where}" for kind, where in found):
                self.stdout.write(line)
            if not done:
                raise CommandError("서버 파일이 목록과 달라 기준으로 삼지 않았습니다(위 목록). 침해 여부를 먼저 확인하세요.")
            added = sum(1 for kind, _where in found if kind == "added")
            note = "" if not added else f" · 목록에 없는 파일 {added}개" + ("는 알고 있는 것으로 적었습니다" if options["accept"] else "는 계속 보고됩니다")
            self.stdout.write(f"기준을 새로 삼았습니다: 목록 {integrity.manifest().get('bundle_sha256', '')[:12]}{note}")
            return
        if options["report"]:
            result = integrity.last()
            if not result:
                self.stdout.write("점검 기록이 없습니다.")
                return
            self.stdout.write(f"{result.get('at', '')} · {'전체' if result.get('full') else '빠른'} 점검 · 목록 {result.get('manifest', '')} · {result.get('count', 0)}건")
            for line in lines(result.get("items") or []):
                self.stdout.write(line)
            return
        result = integrity.run(full=True if options["full"] else None)
        if result.get("state"):
            self.stdout.write(result["state"] + ": 목록을 --install-manifest로 먼저 넣으세요.")
            return
        self.stdout.write(f"{'전체' if result['full'] else '빠른'} 점검 · 목록 {result['manifest']} · {result['count']}건")
        for line in lines(result["items"]):
            self.stdout.write(line)
