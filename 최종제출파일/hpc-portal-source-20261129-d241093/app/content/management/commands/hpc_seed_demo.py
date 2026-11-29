from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = ("가상 자료를 넣는다(로컬·화면 비교용): 공지 2, 일정 3, 알림판 2, FAQ 31, 공개 Q&A 7. "
            "여러 번 돌려도 같은 결과다. 운영 자료 이전이 아니다(M8).")

    def handle(self, *args, **options):
        from content import seed as content_seed
        from qna import seed as qna_seed

        result = content_seed.run()
        result["questions"] = qna_seed.run()
        self.stdout.write("가상 자료: " + ", ".join(f"{key} {value}" for key, value in result.items()))
