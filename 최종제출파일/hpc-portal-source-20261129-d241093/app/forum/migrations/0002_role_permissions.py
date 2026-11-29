"""포럼 관리 권한을 역할 그룹에 붙인다(결정 P019).

- 글·댓글 보기·고치기·지우기: 「사이트 관리자」「내용 담당」. 「심사 담당」에게는 주지 않는다. 새로 만드는 권한은 아무에게도 없다.
- 이용 정지 넣기·해제(지우기)·보기와 이력 보기: 「사이트 관리자」만.
"""
from django.contrib.auth.management import create_permissions
from django.db import migrations

CONTENT = ["change_forumpost", "view_forumpost", "delete_forumpost", "change_forumcomment", "view_forumcomment", "delete_forumcomment"]
SUSPENSION = ["add_forumsuspension", "view_forumsuspension", "delete_forumsuspension", "view_forumsuspensionlog"]
GRANTS = {"사이트 관리자": CONTENT + SUSPENSION, "내용 담당": CONTENT}


def _permissions(apps, codenames):
    return list(apps.get_model("auth", "Permission").objects.filter(content_type__app_label="forum", codename__in=codenames))


def grant(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for config in apps.get_app_configs():
        config.models_module = True
        create_permissions(config, apps=apps, verbosity=0)
        config.models_module = None
    for name, codenames in GRANTS.items():
        Group.objects.get_or_create(name=name)[0].permissions.add(*_permissions(apps, codenames))


def revoke(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for name, codenames in GRANTS.items():
        for group in Group.objects.filter(name=name):
            group.permissions.remove(*_permissions(apps, codenames))


class Migration(migrations.Migration):
    dependencies = [("forum", "0001_initial"), ("accounts", "0003_role_groups"),
                    ("auth", "0012_alter_user_first_name_max_length"), ("contenttypes", "0002_remove_content_type_name")]
    operations = [migrations.RunPython(grant, revoke)]
