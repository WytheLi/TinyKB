"""统一处理资源级授权，列表过滤和单项操作共享相同的权限条件。"""

from django.db.models import Exists
from django.db.models import OuterRef
from django.db.models import Q
from rest_framework.exceptions import PermissionDenied

from .models import TeamMemberPermission


def grant_filter(permission='USE'):
    """列表和跨资源预取使用同一授权条件，角色变化不依赖缓存中的静态勾选项。"""
    allowed = Q(manage=True) if permission == 'MANAGE' else Q(manage=True) | Q(use=True)
    # 跟随角色的授权在分组变化时立即生效，显式授权不依赖旧角色。
    role = Q(member__user__is_superuser=True) | Q(member__user__groups__name='ADMIN')
    if permission == 'USE':
        role |= Q(member__user__groups__name='USER')
    return Q(follow_role=False) & allowed | Q(follow_role=True) & role


def visible(queryset, user, kind, permission='USE'):
    """只能访问自己或所属团队授权的资源，授权还必须匹配当前资源所有者。"""
    if permission not in ('USE', 'MANAGE') or not user.is_authenticated or not user.is_active:
        return queryset.none()
    if kind not in TeamMemberPermission.Target.values:
        return queryset.none()
    grants = TeamMemberPermission.objects.filter(
        member__team_id=OuterRef('user_id'), member__user=user, target=OuterRef('pk'), auth_target_type=kind
    )
    shared = Q(Exists(grants.filter(grant_filter(permission))))
    if kind in ('MODEL', 'TOOL') and permission == 'USE':
        shared |= Q(permission_type='PUBLIC')
    return queryset.filter(Q(user=user) | (Q(user__is_active=True) & shared))


def require_access(obj, user, kind, permission='USE'):
    """共享资源每次操作都重新核对授权，移除成员后立即失效。"""
    if not visible(type(obj).objects.filter(pk=obj.pk), user, kind, permission).exists():
        raise PermissionDenied('无权操作该资源')
    return obj
