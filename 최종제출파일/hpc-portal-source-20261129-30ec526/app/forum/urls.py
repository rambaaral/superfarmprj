from django.urls import path

from . import views

# 주소는 늘 걸어 두고, 포럼이 꺼져 있는지는 요청마다 본다(views.gate → 없는 주소).
urlpatterns = [
    path("forum/", views.listing, name="forum"),
    path("forum/write/", views.write, name="forum_write"),
    path("forum/<int:pk>/", views.document, name="forum_post"),
    path("forum/<int:pk>/edit/", views.edit, name="forum_edit"),
    path("forum/<int:pk>/delete/", views.delete, name="forum_delete"),
    path("forum/<int:pk>/hide/", views.hide, name="forum_hide"),
    path("forum/<int:pk>/comment/", views.comment_add, name="forum_comment"),
    path("forum/comment/<int:pk>/edit/", views.comment_edit, name="forum_comment_edit"),
    path("forum/comment/<int:pk>/delete/", views.comment_delete, name="forum_comment_delete"),
    path("forum/comment/<int:pk>/hide/", views.comment_hide, name="forum_comment_hide"),
]
