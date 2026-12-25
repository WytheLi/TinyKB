"""统一处理资源级授权，列表过滤和单项操作共享相同的权限条件。"""

from django.db.models import Exists
from django.db.models import OuterRef
from django.db.models import Q
from rest_framework.exceptions import PermissionDenied

from .models import TeamMemberPermission


def visible(queryset, user, kind, permission='USE'):
    """只能访问自己或所属团队授权的资源，授权还必须匹配当前资源所有者。"""
    if permission not in ('USE', 'MANAGE') or not user.is_authenticated or not user.is_active:
        return queryset.none()
    if kind == 'MODEL':
        if permission == 'MANAGE':
            return queryset.filter(user=user)
        return queryset.filter(Q(user=user) | Q(permission_type='PUBLIC', user__is_active=True))
    if kind not in TeamMemberPermission.Target.values:
        return queryset.none()
    grants = TeamMemberPermission.objects.filter(
        member__team_id=OuterRef('user_id'), member__user=user, target=OuterRef('pk'), auth_target_type=kind
    )
    allowed = Q(manage=True) if permission == 'MANAGE' else Q(manage=True) | Q(use=True)
    return queryset.filter(Q(user=user) | Exists(grants.filter(allowed)))


def require_access(obj, user, kind, permission='USE'):
    """共享资源每次操作都重新核对授权，移除成员后立即失效。"""
    if not visible(type(obj).objects.filter(pk=obj.pk), user, kind, permission).exists():
        raise PermissionDenied('无权操作该资源')
    return obj
