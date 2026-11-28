from django.urls import path

from . import views

urlpatterns = [
    path("join/", views.join, name="join"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("my-page/", views.my_page, name="my_page"),
    path("withdrawal/", views.withdrawal_view, name="withdrawal"),
    path("password-reset/", views.ResetRequestView.as_view(), name="password_reset"),
    path("password-reset/done/", views.ResetDoneView.as_view(), name="password_reset_done"),
    path("password-reset/confirm/<uidb64>/<token>/", views.ResetConfirmView.as_view(), name="password_reset_confirm"),
    path("password-reset/complete/", views.ResetCompleteView.as_view(), name="password_reset_complete"),
]
