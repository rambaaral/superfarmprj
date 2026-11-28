"""글 관리 권한을 역할 그룹에 붙인다(기능 목록 Q2, M6).

공지·일정·알림판·FAQ·본문 그림을 만들고 고치고 지우는 일은 「내용 담당」과 「사이트 관리자」가 한다. 「심사 담당」에게는 주지 않는다.
그룹은 accounts 0003이 만들었다. 새 DB에서는 이 마이그레이션이 돌 때 권한 행이 아직 없을 수 있어 먼저 만든다.
"""
from django.contrib.auth.management import create_permissions
from django.db import migrations

GROUPS = ["사이트 관리자", "내용 담당"]
MODELS = ["notice", "event", "banner", "faq", "image"]
ACTIONS = ["add", "change", "delete", "view"]


def _permissions(apps):
    Permission = apps.get_model("auth", "Permission")
    names = [f"{action}_{model}" for model in MODELS for action in ACTIONS]
    return Permission.objects.filter(content_type__app_label="content", codename__in=names)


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
    Group = apps.get_model("auth", "Group")
    perms = list(_permissions(apps))
    for group in Group.objects.filter(name__in=GROUPS):
        group.permissions.remove(*perms)


class Migration(migrations.Migration):
    dependencies = [("content", "0001_initial"), ("accounts", "0003_role_groups"),
                    ("auth", "0012_alter_user_first_name_max_length"), ("contenttypes", "0002_remove_content_type_name")]
    operations = [migrations.RunPython(grant, revoke)]
