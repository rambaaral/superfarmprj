"""담당자 역할 그룹 세 개(기능 목록 Q2)와 관리 화면 권한.

관리 화면(/manage/)의 회원·IP 차단 목록은 「사이트 관리자」만 다룬다. 심사·설정·일괄 메일 화면의 권한은 그룹 이름으로 판정한다
(accounts.roles). 새 DB에서는 이 마이그레이션이 돌 때 권한 행이 아직 없으므로 여기서 먼저 만든다.
"""
from django.contrib.auth.management import create_permissions
from django.db import migrations

GROUPS = ["사이트 관리자", "심사 담당", "내용 담당"]
SITE_ADMIN_PERMS = ["add_user", "change_user", "view_user", "add_iprule", "change_iprule", "delete_iprule", "view_iprule"]


def create(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    for config in apps.get_app_configs():
        config.models_module = True
        create_permissions(config, apps=apps, verbosity=0)
        config.models_module = None
    groups = {name: Group.objects.get_or_create(name=name)[0] for name in GROUPS}
    perms = Permission.objects.filter(content_type__app_label="accounts", codename__in=SITE_ADMIN_PERMS)
    groups["사이트 관리자"].permissions.add(*perms)


def remove(apps, schema_editor):
    apps.get_model("auth", "Group").objects.filter(name__in=GROUPS).delete()


class Migration(migrations.Migration):
    dependencies = [("accounts", "0002_user_withdrawn_at"), ("auth", "0012_alter_user_first_name_max_length"),
                    ("contenttypes", "0002_remove_content_type_name")]
    operations = [migrations.RunPython(create, remove)]
