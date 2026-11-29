from django.urls import path

from . import views

# /manage/hpc/mail/ 아래(config/urls.py). 모두 사이트 관리자 전용이다(views.gate).
urlpatterns = [
    path("", views.inbox, name="staffmail"),
    path("sent/", views.sent, name="staffmail_sent"),
    path("compose/", views.compose, name="staffmail_compose"),
    path("<int:pk>/", views.message, name="staffmail_message"),
    path("<int:pk>/reply/", views.reply, name="staffmail_reply"),
    path("<int:pk>/flag/", views.flag, name="staffmail_flag"),
    path("<int:pk>/retry/", views.retry, name="staffmail_retry"),
    path("<int:pk>/delete/", views.delete, name="staffmail_delete"),
    path("trash/empty/", views.empty_trash, name="staffmail_empty_trash"),
    path("bulk/", views.bulk, name="staffmail_bulk"),
    path("sync/", views.sync_now, name="staffmail_sync"),
    path("signature/", views.signature, name="staffmail_signature"),
    path("attachment/<int:pk>/", views.attachment, name="staffmail_attachment"),
]
