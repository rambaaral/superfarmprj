"""관리 화면: AI 챗봇 사용량(읽기 전용). 워드프레스 「설정 > 센터 AI 안내」의 최근 사용량 표에 해당한다. 사이트 관리자만 본다."""
from django.contrib import admin

from accounts import roles

from .models import Usage


@admin.register(Usage)
class UsageAdmin(admin.ModelAdmin):
    list_display = ("day", "calls", "input_tokens", "output_tokens", "failures")
    ordering = ("-day",)

    def has_module_permission(self, request):
        return roles.is_site_admin(request.user)

    def has_view_permission(self, request, obj=None):
        return roles.is_site_admin(request.user)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
