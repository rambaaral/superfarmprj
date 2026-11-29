from django.conf import settings
from django.urls import path

from . import views

urlpatterns = [
    path("usage-training/", views.edu, {"key": "home"}, name="edu-home"),
    path("usage-training/supercomputer/", views.edu, {"key": "ch1"}, name="edu-ch1"),
    path("usage-training/linux-cli/", views.edu, {"key": "ch2"}, name="edu-ch2"),
    path("usage-training/pbs-alps/", views.edu, {"key": "ch3"}, name="edu-ch3"),
    path("usage-training/python-r/", views.edu, {"key": "ch4"}, name="edu-ch4"),
    path("usage-simulation/", views.simulation, name="simulation"),
]
# 로컬 개발 전용: 실제 실행 런타임 묶음(저장소 밖 폴더)을 같은 사이트 경로로 내준다. 운영은 웹 서버가 내준다.
if settings.DEBUG and settings.HPC_RUNTIME_DIR and views.runtime_url():
    urlpatterns.append(path(views.runtime_url().lstrip("/") + "<path:path>", views.runtime_file, name="runtime-file"))
