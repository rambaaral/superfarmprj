"""홈 알림판 그림을 같은 자리의 WebP 사본으로 바꾼다(2026-11-29).

운영의 알림판은 워드프레스에서 옮긴 PNG다(1024px 0.6MB, 1536px 1.2–1.3MB, 원본 1.7–1.8MB). 워드프레스는 플러그인으로
같은 이름의 .webp를 냈다 — Django는 올린 파일을 그대로 낸다. 같은 폴더에 같은 이름의 .webp를 올려 둔 뒤 이 명령으로
알림판의 그림·크기별 사본 기록(variants)을 .webp로 바꾼다.

    python manage.py hpc_banner_webp            # 무엇이 바뀌는지와 크기 비교만 보인다(아무것도 바꾸지 않는다)
    python manage.py hpc_banner_webp --apply    # 바꾼다

- .webp가 없거나, 그림 크기(가로·세로)가 원래 기록과 다르면 그 알림판은 건드리지 않는다.
- 원래 PNG 파일은 지우지 않는다(되돌리기: 기록만 되돌리면 된다 — 바꾸기 전 값을 출력한다).
"""
import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from content import images
from content.models import Banner

SWAP = (".png", ".jpg", ".jpeg")


def webp_twin(name):
    lower = name.lower()
    for ext in SWAP:
        if lower.endswith(ext):
            return name[: -len(ext)] + ".webp"
    return None


def _size(path):
    with open(path, "rb") as handle:
        return images.size(handle.read(64 * 1024))


class Command(BaseCommand):
    help = "홈 알림판의 PNG·JPEG 그림 기록을 같은 자리의 WebP 사본으로 바꾼다(기본은 미리 보기)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="실제로 바꾼다")

    def handle(self, *args, apply=False, **options):
        root = Path(settings.MEDIA_ROOT)
        before_total = after_total = changed = 0
        for banner in Banner.objects.order_by("pk"):
            entries = [{"file": banner.image.name, "w": banner.width, "h": banner.height}] if banner.image else []
            entries += list(banner.variants or [])
            plan, problem = [], ""
            for entry in entries:
                name = entry.get("file") or ""
                twin = webp_twin(name)
                if twin is None:
                    continue
                old, new = root / name, root / twin
                if not new.is_file():
                    problem = f"WebP 없음: {twin}"
                    break
                width, height = _size(new)
                if (entry.get("w"), entry.get("h")) != (width, height):
                    problem = f"크기 다름: {twin} {width}x{height} (기록 {entry.get('w')}x{entry.get('h')})"
                    break
                old_bytes = old.stat().st_size if old.is_file() else 0
                plan.append((name, twin, old_bytes, new.stat().st_size))
            if problem:
                self.stdout.write(f"알림판 {banner.pk}: 건너뜀 — {problem}")
                continue
            if not plan:
                self.stdout.write(f"알림판 {banner.pk}: 바꿀 것 없음")
                continue
            for name, twin, old_bytes, new_bytes in plan:
                self.stdout.write(f"알림판 {banner.pk}: {Path(name).name} {old_bytes:,} → {Path(twin).name} {new_bytes:,} 바이트")
            # 같은 파일이 image와 variants에 두 번 나올 수 있다 — 합계는 파일마다 한 번
            unique = {name: (old_bytes, new_bytes) for name, _, old_bytes, new_bytes in plan}
            before_total += sum(v[0] for v in unique.values())
            after_total += sum(v[1] for v in unique.values())
            changed += 1
            if apply:
                self.stdout.write(f"알림판 {banner.pk} 바꾸기 전 기록: " + json.dumps(
                    {"image": banner.image.name, "variants": banner.variants}, ensure_ascii=False))
                swap = {name: twin for name, twin, _, _ in plan}
                with transaction.atomic():
                    banner.image.name = swap.get(banner.image.name, banner.image.name)
                    banner.variants = [{**v, "file": swap.get(v.get("file"), v.get("file"))} for v in banner.variants or []]
                    banner.save(update_fields=["image", "variants", "updated"])
        self.stdout.write(f"{'바꿈' if apply else '미리 보기'}: 알림판 {changed}개, 파일 합계 {before_total:,} → {after_total:,} 바이트")
