"""使用 Django 自带的组管理权限，在业务账户页面维护角色归属。"""

from django.contrib import admin

from .models import User


@admin.register(User)
class BusinessUserAdmin(admin.ModelAdmin):
    """业务账户仅展示基本信息和分组，不公开密码摘要与单独授权入口。"""

    list_display = ('username', 'email', 'is_active', 'role_names')
    list_filter = ('is_active', 'groups')
    search_fields = ('username', 'email')
    fields = ('username', 'email', 'is_active', 'groups')
    readonly_fields = ('username', 'email')
    filter_horizontal = ('groups',)

    def save_model(self, request, obj, form, change):
        """以实际登录的管理员记录本次修改，忽略客户端传入的操作人。"""
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)

    def get_queryset(self, request):
        """预取组信息，避免列表中的每个账户都单独查询角色。"""
        return super().get_queryset(request).prefetch_related('groups')

    @admin.display(description='角色组')
    def role_names(self, obj):
        """一个业务账户可以同时拥有多个角色。"""
        return '、'.join(group.name for group in obj.groups.all()) or '未分组'

    def has_add_permission(self, request):
        """业务账户沿用邮箱验证注册流程。"""
        return False

    def has_change_permission(self, request, obj=None):
        """后台调整角色组需要同时拥有业务账户与 Django 组的管理权限。"""
        return super().has_change_permission(request, obj) and request.user.has_perm('auth.change_group')
