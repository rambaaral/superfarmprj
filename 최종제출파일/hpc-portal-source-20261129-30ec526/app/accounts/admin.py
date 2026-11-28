from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import IpRule, User


@admin.register(User)
class MemberAdmin(UserAdmin):
    list_display = ("email", "name", "is_staff", "email_state", "date_joined")
    search_fields = ("email", "name")
    ordering = ("-date_joined",)
    fieldsets = UserAdmin.fieldsets + (("회원 정보", {"fields": ("name", "verified_at", "notice_version")}),)
    readonly_fields = ("verified_at", "notice_version")

    # 회원 관리는 「사이트 관리자」 그룹이 한다(M4, accounts.roles). 사이트 관리자가 스스로 권한을 올리지 못하게,
    # 최고 관리자(is_superuser) 표시와 개별 권한은 최고 관리자만 바꾸고 최고 관리자 계정은 최고 관리자만 고친다.
    def get_readonly_fields(self, request, obj=None):
        fields = tuple(super().get_readonly_fields(request, obj))
        return fields if request.user.is_superuser else fields + ("is_superuser", "user_permissions")

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.is_superuser and not request.user.is_superuser:
            return False
        return super().has_change_permission(request, obj)

    @admin.display(description="이메일 인증")
    def email_state(self, obj):
        if obj.is_staff:
            return "관리자 (별도 관리)"
        if obj.is_email_verified and obj.verified_at:
            return f"인증 완료 · {obj.verified_at:%Y-%m-%d %H:%M}"
        return "인증 필요"


@admin.register(IpRule)
class IpRuleAdmin(admin.ModelAdmin):
    list_display = ("kind", "network", "reason", "expires", "created")
    list_filter = ("kind",)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)
