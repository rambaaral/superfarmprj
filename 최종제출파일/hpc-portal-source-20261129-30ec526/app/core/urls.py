from django.templatetags.static import static
from django.urls import path
from django.utils.functional import lazy
from django.views.generic import RedirectView

from . import pages, views

urlpatterns = [
    # 안내 페이지: 본문 파일이 있는 페이지마다 그 주소(한글 주소 포함)를 그대로 받는다.
    *[path(page["path"].lstrip("/"), views.info_page, {"name": page["name"]}, name="page-" + page["name"])
      for page in pages.all_pages() if page.get("body")],
    # 이용자 포럼(/forum/…)은 forum 앱이 받는다(P019)
    path("", views.home, name="home"),
    path("healthz", views.healthz, name="healthz"),
    path("robots.txt", views.robots, name="robots"),
    # <link rel="icon">이 없는 단독 화면(가입·탈퇴)에서 브라우저가 찾는 주소
    path("favicon.ico", RedirectView.as_view(url=lazy(static, str)("theme/assets/favicon.ico"), permanent=False)),
]
