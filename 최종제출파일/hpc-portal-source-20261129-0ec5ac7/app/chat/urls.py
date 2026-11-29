from django.urls import path

from . import views

urlpatterns = [
    path("ai-chatbot/", views.page, name="chat"),
    path("ai-chatbot/api/", views.api, name="chat-api"),
]
