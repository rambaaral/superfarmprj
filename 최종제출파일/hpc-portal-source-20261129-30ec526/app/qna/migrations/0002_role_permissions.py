"""Q&A 관리 권한을 역할 그룹에 붙인다(M6).

관리 화면의 문의 목록·글 고치기(답변·비공개·숨김)는 「내용 담당」과 「사이트 관리자」가 한다. 「심사 담당」에게는 주지 않는다.
글을 관리 화면에서 새로 만들거나 지우는 권한은 아무에게도 주지 않는다(화면에도 그 기능이 없다).
"""
from django.contrib.auth.management import create_permissions
from django.db import migrations

GROUPS = ["사이트 관리자", "내용 담당"]
CODENAMES = ["change_question", "view_question"]


def _permissions(apps):
    return apps.get_model("auth", "Permission").objects.filter(content_type__app_label="qna", codename__in=CODENAMES)


def grant(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for config in apps.get_app_configs():
        config.models_module = True
        create_permissions(config, apps=apps, verbosity=0)
        config.models_module = None
    perms = list(_permissions(apps))
    for name in GROUPS:
        Group.objects.get_or_create(name=name)[0].permissions.add(*perms)


def revoke(apps, schema_editor):
    perms = list(_permissions(apps))
    for group in apps.get_model("auth", "Group").objects.filter(name__in=GROUPS):
        group.permissions.remove(*perms)


class Migration(migrations.Migration):
    dependencies = [("qna", "0001_initial"), ("accounts", "0003_role_groups"),
                    ("auth", "0012_alter_user_first_name_max_length"), ("contenttypes", "0002_remove_content_type_name")]
    operations = [migrations.RunPython(grant, revoke)]
