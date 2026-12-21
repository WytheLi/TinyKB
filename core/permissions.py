"""业务账户使用 Django 角色组授权。"""

from rest_framework.permissions import IsAuthenticated


def is_administrator(user):
    """管理员来自 Django 超级用户或 ADMIN 组，列表中复用预取的角色。"""
    return user.is_superuser or any(group.name == 'ADMIN' for group in user.groups.all())


class AdministratorPermission(IsAuthenticated):
    """用户与邮件管理仅开放给启用的业务管理员。"""

    def has_permission(self, request, view):
        """每次请求按当前分组鉴权，忽略客户端提交的角色。"""
        user = request.user
        return bool(super().has_permission(request, view) and user.is_active and is_administrator(user))


class ProfilePermission(IsAuthenticated):
    """按视图声明的 Django 权限检查当前账户所属的角色组。"""

    message = '没有权限访问'

    def has_permission(self, request, view):
        """组内权限取并集，未声明权限或未登录时拒绝访问。"""
        if not super().has_permission(request, view):
            return False
        # 每次 JWT 认证都会加载新的用户对象，管理员调整组权限后下一次请求即生效。
        permission = getattr(view, 'required_permission', None)
        return permission in request.user.get_group_permissions()


def can_use_workspace(user):
    """工作区接口和后台任务采用同一组账户状态与角色校验。"""
    return (
        user.is_active
        and not user.must_change_password
        and (user.is_superuser or user.groups.filter(name__in=['USER', 'ADMIN']).exists())
    )


class WorkspacePermission(IsAuthenticated):
    """后台业务只对已启用的 USER、ADMIN 角色或超级用户开放。"""

    def has_permission(self, request, view):
        """公开聊天凭据使用独立的认证入口，不授予工作区权限。"""
        return bool(super().has_permission(request, view) and can_use_workspace(request.user))
