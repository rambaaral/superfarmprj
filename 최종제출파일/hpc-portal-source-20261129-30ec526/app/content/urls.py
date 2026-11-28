from django.urls import path

from . import files, views

urlpatterns = [
    path("notices/", views.notices, name="notices"),
    path("faq/", views.faq, name="faq"),
    # 공개 미디어 폴더의 그림
    path("media/<path:path>", files.media, name="media"),
]
