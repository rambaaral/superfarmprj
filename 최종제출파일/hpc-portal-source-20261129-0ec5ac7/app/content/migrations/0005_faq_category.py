"""FAQ 분류를 표로(2026-11-26 사이트 보완 2번).

1. FaqCategory 표를 만들고 Faq.category(비워 둘 수 있게)를 더한다.
2. 지금의 분류 6개를 방문자 화면의 이름·순서 그대로 만들고(옛 값은 key에 「wp:」를 붙여), FAQ마다 분류를 잇는다.
   「센터 소개」(g5)는 코드에 있던 안내 문장·공식 자료 링크를 칸으로 옮기고, 배지 「센터를 이해하는 11가지 질문」은
   화면에 보이던 그대로 「2025년 자료」로 바꿔 둔다(화면의 특례 코드를 없앤다).
3. Faq.category를 반드시 있게 하고 옛 group 칸을 지운다.
4. 「내용 담당」「사이트 관리자」에게 분류 권한을 준다(0002와 같은 방식).
되돌리면 group 값을 key에서 다시 채운다.
"""
from django.contrib.auth.management import create_permissions
from django.db import migrations, models
import django.db.models.deletion

import content.models

CATEGORIES = [  # key, 이름(방문자 화면 이름), 안내 문장, 링크, 링크 글자
    ("", "홈페이지 이용", "", "", ""),
    ("g1", "접속·인증", "", "", ""),
    ("g2", "자원·작업", "", "", ""),
    ("g3", "소프트웨어", "", "", ""),
    ("g4", "데이터·저장공간", "", "", ""),
    ("g5", "센터 소개", "2025년 9월 공식 자료 기준입니다. 수치·일정·향후 계획은 현재와 다를 수 있습니다.",
     "https://www.korea.kr/docViewer/skin/doc.html?fn=383572919aa3711d00b106a153b7dc39&rs=/docViewer/result/2025.10/14/383572919aa3711d00b106a153b7dc39",
     "공식 자료 보기"),
]
OLD_NOTE, NEW_NOTE = "센터를 이해하는 11가지 질문", "2025년 자료"
GROUPS = ["사이트 관리자", "내용 담당"]


def forward(apps, schema_editor):
    Category, Faq = apps.get_model("content", "FaqCategory"), apps.get_model("content", "Faq")
    made = {}
    for order, (key, name, intro, url, label) in enumerate(CATEGORIES, start=1):
        made[key] = Category.objects.create(name=name, order=order * 10, intro=intro, link_url=url, link_label=label, key="wp:" + key)
    for faq in Faq.objects.all():
        faq.category = made.get(faq.group, made[""])
        if faq.group == "g5" and faq.note.endswith(OLD_NOTE):  # 운영 값은 「FAQ 14 · 센터를 …」처럼 번호가 앞에 붙어 있다 — 번호는 둔다
            faq.note = faq.note[:-len(OLD_NOTE)] + NEW_NOTE
        faq.save(update_fields=["category", "note"])


def backward(apps, schema_editor):
    Faq = apps.get_model("content", "Faq")
    for faq in Faq.objects.select_related("category"):
        faq.group = faq.category.key.removeprefix("wp:") if faq.category_id else ""
        if faq.group == "g5" and faq.note.endswith(NEW_NOTE):
            faq.note = faq.note[:-len(NEW_NOTE)] + OLD_NOTE
        faq.save(update_fields=["group", "note"])


def grant(apps, schema_editor):
    Group, Permission = apps.get_model("auth", "Group"), apps.get_model("auth", "Permission")
    for config in apps.get_app_configs():
        config.models_module = True
        create_permissions(config, apps=apps, verbosity=0)
        config.models_module = None
    perms = list(Permission.objects.filter(content_type__app_label="content",
                                           codename__in=[f"{a}_faqcategory" for a in ("add", "change", "delete", "view")]))
    for name in GROUPS:
        Group.objects.get_or_create(name=name)[0].permissions.add(*perms)


class Migration(migrations.Migration):
    dependencies = [("content", "0004_faq176_mail_contact"), ("auth", "0012_alter_user_first_name_max_length"),
                    ("contenttypes", "0002_remove_content_type_name")]

    operations = [
        migrations.CreateModel(
            name="FaqCategory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=40, unique=True, verbose_name="이름")),
                ("order", models.IntegerField(default=0, help_text="작은 수가 먼저 나옵니다.", verbose_name="순서")),
                ("intro", models.CharField(blank=True, help_text="분류 맨 위에 작게 보이는 한 줄(선택).", max_length=200, verbose_name="안내 문장")),
                ("link_url", models.URLField(blank=True, verbose_name="안내 링크 주소")),
                ("link_label", models.CharField(blank=True, max_length=40, verbose_name="안내 링크 글자")),
                ("key", models.CharField(blank=True, db_index=True, default="", editable=False, max_length=20)),
            ],
            options={"verbose_name": "FAQ 분류", "verbose_name_plural": "FAQ 분류", "ordering": ["order", "pk"]},
        ),
        migrations.AddField(model_name="faq", name="category", field=models.ForeignKey(
            null=True, on_delete=django.db.models.deletion.PROTECT, related_name="faqs", to="content.faqcategory", verbose_name="분류")),
        migrations.RunPython(forward, backward),
        migrations.AlterField(model_name="faq", name="category", field=models.ForeignKey(
            default=content.models.first_category, on_delete=django.db.models.deletion.PROTECT, related_name="faqs",
            to="content.faqcategory", verbose_name="분류")),
        migrations.RemoveField(model_name="faq", name="group"),
        migrations.RunPython(grant, migrations.RunPython.noop),
    ]
