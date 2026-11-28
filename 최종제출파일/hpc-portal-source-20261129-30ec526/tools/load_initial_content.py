"""초기 자료(공지·FAQ·FAQ 분류·일정·알림판과 첨부 파일)를 새 사이트에 넣는다.

이 파일은 제출 패키지에서 새로 더한 도구다(원본 앱 코드에는 없다). 앱 코드는 바꾸지 않고 Django의 loaddata를 부른다.

쓰는 법(패키지 맨 위 폴더에서, `migrate`를 마친 뒤):

    python tools/load_initial_content.py            처음 한 번. 글 표가 비어 있을 때만 넣는다
    python tools/load_initial_content.py --check    넣지 않고 무엇을 할지만 보인다
    python tools/load_initial_content.py --force    글이 이미 있어도 같은 번호의 글을 덮어쓴다(다른 글은 그대로)

하는 일:
1. initial-data/media/ 의 파일을 공개 미디어 폴더(설정 MEDIA_ROOT, 환경 변수 HPC_MEDIA_DIR)로 복사한다.
   같은 이름의 다른 파일이 이미 있으면 멈춘다(--force면 덮어쓴다).
2. 공지·FAQ·일정·알림판이 하나도 없으면, 마이그레이션이 만든 기본 FAQ 분류를 지우고
   initial-data/content-live.json(운영 사이트에서 내보낸 글)을 loaddata로 넣는다. 한 트랜잭션이다.
3. 넣은 뒤의 개수를 보인다.

환경 변수(또는 패키지 맨 위의 hpc-portal.env)는 웹 서버와 같은 것을 쓴다.
"""
import argparse
import filecmp
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "initial-data"
FIXTURE = DATA / "content-live.json"
MEDIA = DATA / "media"


def main():
    parser = argparse.ArgumentParser(description="초기 자료(공지·FAQ·일정·알림판과 첨부)를 넣는다.")
    parser.add_argument("--check", action="store_true", help="넣지 않고 할 일만 보인다")
    parser.add_argument("--force", action="store_true", help="글·파일이 이미 있어도 덮어쓴다")
    args = parser.parse_args()

    sys.path.insert(0, str(ROOT / "app"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django

    django.setup()
    from django.conf import settings
    from django.core.management import call_command
    from django.db import transaction

    from content.models import Banner, Event, Faq, FaqCategory, Notice

    media_root = Path(settings.MEDIA_ROOT)
    plan, clash = [], []
    for source in sorted(p for p in MEDIA.rglob("*") if p.is_file()):
        target = media_root / source.relative_to(MEDIA)
        if target.exists():
            if not filecmp.cmp(source, target, shallow=False):
                clash.append(target)
            continue
        plan.append((source, target))
    existing = {name: model.objects.count() for name, model in
                (("공지", Notice), ("FAQ", Faq), ("일정", Event), ("알림판", Banner))}
    print(f"미디어 폴더: {media_root}")
    print(f"복사할 파일 {len(plan)}개, 이미 같은 파일 {sum(1 for p in MEDIA.rglob('*') if p.is_file()) - len(plan) - len(clash)}개, "
          f"이름은 같고 내용이 다른 파일 {len(clash)}개")
    print("지금 글 수: " + ", ".join(f"{k} {v}" for k, v in existing.items()) + f", FAQ 분류 {FaqCategory.objects.count()}")
    if args.check:
        return
    if clash and not args.force:
        raise SystemExit("같은 이름의 다른 파일이 미디어 폴더에 있어 멈췄다(--force로 덮어쓴다):\n  " + "\n  ".join(map(str, clash)))
    if any(existing.values()) and not args.force:
        raise SystemExit("글이 이미 있어 멈췄다. 같은 번호의 글을 덮어써도 되면 --force를 준다.")

    for source, target in plan + [(MEDIA / t.relative_to(media_root), t) for t in clash]:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    with transaction.atomic():
        if not Faq.objects.exists():
            # 마이그레이션(content 0005)이 만든 기본 분류 6개. 고정 자료의 분류 5개로 바꾼다(FAQ가 없을 때만).
            FaqCategory.objects.all().delete()
        call_command("loaddata", str(FIXTURE), verbosity=1)
    after = {name: model.objects.count() for name, model in
             (("공지", Notice), ("FAQ", Faq), ("FAQ 분류", FaqCategory), ("일정", Event), ("알림판", Banner))}
    print("넣은 뒤: " + ", ".join(f"{k} {v}" for k, v in after.items()))
    if getattr(settings, "HPC_CHAT", {}).get("pipeline"):
        print("챗봇 새 처리가 켜져 있다: python manage.py hpc_chat_reindex 로 색인을 맞춘다(5분 예약 작업도 한다).")


if __name__ == "__main__":
    main()
