from django.urls import path

from . import views

urlpatterns = [
    path("application/", views.application, name="application"),
    path("application/preview/", views.preview, name="application_preview"),
    path("application-status/", views.status, name="application_status"),
]
