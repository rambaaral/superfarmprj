from django.contrib import admin
from django.urls import include, path, re_path

from core import views as core_views

# 관리 화면 첫 쪽에 이용신청 운영 화면으로 가는 길을 더한다(M4).
admin.site.index_template = "applications/manage/index.html"

urlpatterns = [
    # 이용신청 운영 화면(M4). 관리 화면의 모든 주소를 받는 경로보다 앞에 있어야 한다.
    path("manage/hpc/mail/", include("staffmail.urls")),  # 담당자 메일함(P022, 사이트 관리자 전용)
    path("manage/hpc/", include("applications.manage_urls")),
    path("manage/", admin.site.urls),
    path("", include("accounts.urls")),
    path("", include("applications.urls")),
    path("", include("content.urls")),
    path("", include("qna.urls")),
    path("", include("forum.urls")),
    path("", include("training.urls")),
    path("", include("chat.urls")),
    path("", include("core.urls")),
    # 맨 끝: 어디에도 맞지 않는 주소는 공통 틀의 404 화면으로.
    re_path(r"^(?P<path>.*)$", core_views.not_found),
]

handler404 = "core.views.not_found"
