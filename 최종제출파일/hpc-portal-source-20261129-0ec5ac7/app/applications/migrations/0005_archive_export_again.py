# P008: 수신 확인을 기다리는 동안 새 판(재제출·결과)이 생겼다는 표시.
# P009: 시간 기한이 없어졌다. 옛 규칙(결과 + 6개월)으로 앞날의 기한을 받아 둔 대기 행은 지금 내보낼 것으로 당긴다.

import time

from django.db import migrations, models


def due_now(apps, schema_editor):
    now = int(time.time())
    Archive = apps.get_model("applications", "Archive")
    Archive.objects.filter(state__in=["waiting", "export_failed", "needs_admin", "cancelled"], due_at__gt=now).update(due_at=now)


class Migration(migrations.Migration):

    dependencies = [
        ('applications', '0004_m5_scan_archive'),
    ]

    operations = [
        migrations.AddField(
            model_name='archive',
            name='export_again',
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(due_now, migrations.RunPython.noop),
    ]
