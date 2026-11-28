"""포럼 관리 화면(/manage/forum/…, 결정 P019).

- 포럼 글·댓글: 「사이트 관리자」와 「내용 담당」이 본다 — 상태(보임·숨김·삭제)와 내용을 고치고, 완전히 지울 수 있다. 새로 만들지는 않는다.
- 포럼 이용 정지: 「사이트 관리자」만 한다(회원·IP 차단 관리와 같은 줄). 정지·해제는 service.suspend()/lift()를 거쳐 이력이 남는다.
  정지 행은 고치지 않는다(사유를 바꾸려면 해제하고 다시 정지한다). 이력은 보기만 한다.
권한은 마이그레이션 0002가 역할 그룹에 붙인다.
"""
from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError

from . import service
from .models import ForumComment, ForumPost, ForumSuspension, ForumSuspensionLog


@admin.register(ForumPost)
class ForumPostAdmin(admin.ModelAdmin):
    list_display = ("id", "title", "author_name", "status", "created")
    list_filter = ("status",)
    search_fields = ("title", "body", "author_name")
    fields = ("title", "body", "status", "author_name", "created", "updated")
    readonly_fields = ("author_name", "created", "updated")

    def has_add_permission(self, request):
        return False


@admin.register(ForumComment)
class ForumCommentAdmin(admin.ModelAdmin):
    list_display = ("id", "post", "author_name", "status", "created")
    list_filter = ("status",)
    search_fields = ("body", "author_name")
    fields = ("post", "body", "status", "author_name", "created", "updated")
    readonly_fields = ("post", "author_name", "created", "updated")

    def has_add_permission(self, request):
        return False


class SuspensionForm(forms.ModelForm):
    class Meta:
        model = ForumSuspension
        fields = ("user", "reason")

    def clean(self):
        data = super().clean()
        user = data.get("user")
        if user is not None:
            if user.is_staff or user.is_superuser:
                raise ValidationError("담당자 계정은 포럼 이용 정지 대상이 아닙니다.")
            if ForumSuspension.objects.filter(user=user).exists():
                raise ValidationError("이미 이용 정지된 회원입니다.")
        if "reason" in data and service._reason(data["reason"]) == "":
            raise ValidationError("정지 사유를 입력해 주세요.")
        return data


@admin.register(ForumSuspension)
class ForumSuspensionAdmin(admin.ModelAdmin):
    list_display = ("user", "reason", "created_by", "created_at")
    search_fields = ("user__email", "user__name", "reason")
    raw_id_fields = ("user",)
    form = SuspensionForm

    def has_change_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        row = service.suspend(obj.user, request.user, obj.reason)
        obj.pk, obj.created_by, obj.created_at = row.pk, row.created_by, row.created_at

    def delete_model(self, request, obj):
        service.lift(obj.user, request.user, "관리 화면에서 해제")

    def delete_queryset(self, request, queryset):
        for row in queryset.select_related("user"):
            service.lift(row.user, request.user, "관리 화면에서 해제")


@admin.register(ForumSuspensionLog)
class ForumSuspensionLogAdmin(admin.ModelAdmin):
    list_display = ("at", "action", "user_ref", "user", "reason", "by")
    list_filter = ("action",)
    search_fields = ("reason", "user__email", "user__name")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
