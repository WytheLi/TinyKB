"""由 Django 站点按查看权限开放审计记录。"""

from django.contrib import admin

from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    """审计页面仅允许查看和筛选。"""

    list_display = ('created_at', 'menu', 'operation', 'actor', 'status', 'ip_address')
    list_filter = ('menu', 'status', 'created_at')
    search_fields = ('actor__username', 'operation')
    actions = None

    def has_change_permission(self, request, obj=None):
        """后台禁止编辑已有审计记录。"""
        return False

    has_delete_permission = has_change_permission
    has_add_permission = has_change_permission
