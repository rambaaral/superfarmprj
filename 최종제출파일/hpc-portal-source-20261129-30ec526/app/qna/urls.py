from django.urls import path

from . import views

urlpatterns = [
    path("qna/", views.board, name="qna"),
]
