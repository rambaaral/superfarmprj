from django.contrib import admin

from accounts import roles

from .models import SecurityEvent


@admin.register(SecurityEvent)
class SecurityEventAdmin(admin.ModelAdmin):
    """보안 감사 기록(P031): 사이트 관리자만 본다. 넣기·고치기·지우기는 없다(기록은 코드만 쓰고 보관 기간이 지나면 예약 작업이 지운다)."""

    list_display = ("at", "kind", "severity", "user", "staff", "ip_net", "path")
    list_filter = ("severity", "kind", "staff")
    date_hierarchy = "at"
    ordering = ("-at",)
    readonly_fields = [f.name for f in SecurityEvent._meta.fields]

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
