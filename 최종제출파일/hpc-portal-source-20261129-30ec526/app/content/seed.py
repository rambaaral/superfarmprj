"""가상 자료(로컬·시험용). 운영 자료 이전은 M8의 일이다.

M1이 홈에 박아 두었던 고정 자료(공지 2건·알림판 2장·일정 3건, seed/home.json)와 운영 비로그인 화면에서 본 공개 글
(공지 본문 2건, FAQ 31건, seed/demo.json)을 모델에 넣는다. 번호(pk)는 운영 주소와 같게 넣는다(/notices/?notice_id=80, /faq/#faq-174).
여러 번 돌려도 같은 결과다(번호·제목으로 찾아 덮어쓴다). 그림 파일은 seed/uploads/에서 공개 미디어 폴더로 복사한다.
"""
import json
import shutil
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from django.conf import settings

from . import images
from .models import PUBLISH, Banner, Event, Faq, FaqCategory, Notice

SEED_DIR = Path(__file__).resolve().parent / "seed"
KST = ZoneInfo("Asia/Seoul")


def load(name):
    return json.loads((SEED_DIR / name).read_text(encoding="utf-8"))


def _copy(relative):
    """seed/ 아래 그림 하나를 공개 미디어 폴더의 같은 경로로 복사하고 (가로, 세로)를 돌려준다."""
    source, target = SEED_DIR / relative, Path(settings.MEDIA_ROOT) / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists() or target.stat().st_size != source.stat().st_size:
        shutil.copyfile(source, target)
    return images.size(source.read_bytes())


def run():
    home, demo = load("home.json"), load("demo.json")
    bodies = {n["id"]: n for n in demo["notices"]}
    for item in home["notices"]:
        notice_id = int(item["url"].rsplit("=", 1)[1])
        day = date.fromisoformat(item["date"].replace(".", "-"))
        Notice.objects.update_or_create(pk=notice_id, defaults={
            "title": item["title"], "body": bodies.get(notice_id, {}).get("body", ""), "status": PUBLISH,
            "published_at": datetime(day.year, day.month, day.day, 9, 0, tzinfo=KST)})
    for item in home["events"]:
        Event.objects.update_or_create(title=item["title"], defaults={
            "body": item["description"], "start": date.fromisoformat(item["start"]), "end": date.fromisoformat(item["end"]),
            "status": PUBLISH})
    for order, item in enumerate(home["banners"], start=1):
        notice_id = int(item["url"].rsplit("=", 1)[1])
        variants = []
        for entry in item["srcset"]:  # srcset 순서 그대로 둔다(화면에 같은 순서로 낸다)
            relative = entry["src"].removeprefix("fixture/")
            width, height = _copy(relative)
            variants.append({"file": relative, "w": width, "h": height})
        original = max(variants, key=lambda v: v["w"])
        Banner.objects.update_or_create(notice_id=notice_id, defaults={
            "title": item["alt"], "image": original["file"], "width": original["w"], "height": original["h"],
            "variants": variants, "order": order, "status": PUBLISH})
    categories = {c.key.removeprefix("wp:"): c for c in FaqCategory.objects.exclude(key="")}  # 0005가 만든 분류(key = wp:옛 분류 값)
    for item in demo["faqs"]:
        note = item["note"]
        if item["group"] == "g5" and note.endswith("센터를 이해하는 11가지 질문"):  # content 0005와 같은 바꿈(앞 번호는 둔다)
            note = note[:-len("센터를 이해하는 11가지 질문")] + "2025년 자료"
        Faq.objects.update_or_create(pk=item["id"], defaults={
            "title": item["title"], "body": item["body"], "category": categories.get(item["group"]) or categories[""], "note": note,
            "order": item["order"], "status": PUBLISH})
    return {"notices": Notice.objects.count(), "events": Event.objects.count(), "banners": Banner.objects.count(),
            "faqs": Faq.objects.count()}
