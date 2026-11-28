"""이용신청 운영 화면의 주소(/manage/hpc/…). config/urls.py에서 관리 화면(admin.site.urls)보다 앞에 건다."""
from django.urls import path

from . import manage_templates, manage_views

urlpatterns = [
    path("", manage_views.index, name="hpc_manage"),
    path("notify-settings/", manage_views.notify_settings, name="hpc_notify_settings"),
    path("app-settings/", manage_views.app_settings, name="hpc_app_settings"),
    path("intake-round/", manage_views.intake_round, name="hpc_intake_round"),
    path("bulk-mail/", manage_views.bulk_mail, name="hpc_bulk_mail"),
    path("notice-log/", manage_views.notice_log, name="hpc_notice_log"),
    path("operations/", manage_views.operations, name="hpc_operations"),
    path("archive/", manage_views.archive_page, name="hpc_archive"),
    path("templates/", manage_templates.templates_page, name="hpc_templates"),  # 신청서 양식 관리(결정 P018)
]
