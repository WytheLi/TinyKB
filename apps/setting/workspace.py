"""默认工作区和按成员分配的资源权限。"""

from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers

from apps.users.serializers.account import AccountProfile
from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import StandardResponseSerializer

from . import team
from .models import TeamMember
from .models import TeamMemberPermission
from .views import WorkspaceView


class WorkspaceUsers(WorkspaceView):
    """账户目录只返回本人和已加入当前团队的成员。"""

    @extend_schema(tags=['工作区'], responses=StandardResponseSerializer)
    def get(self, request):
        """复用团队目录，成员标识和账户主键分开返回。"""
        return StandardResponse(data=team.members(request.user))


class WorkspaceProfile(WorkspaceView):
    """沿用 Django 用户组作为默认空间的角色来源。"""

    @extend_schema(tags=['工作区'], responses=StandardResponseSerializer)
    def get(self, request):
        """提供当前用户身份、角色和实际可选的工作区。"""
        user = AccountProfile(request.user).data
        space = {'id': 'default', 'name': '默认工作区', 'role': user['role']}
        return StandardResponse(data={**user, 'workspace_id': 'default', 'workspace_list': [space]})


class PermissionFlags(serializers.Serializer):
    """跟随角色和固定权限互斥。"""

    VIEW = serializers.BooleanField()
    MANAGE = serializers.BooleanField()
    ROLE = serializers.BooleanField(default=False)


class ResourceGrant(serializers.Serializer):
    """授权的资源及权限类型。"""

    target_id = serializers.UUIDField()
    auth_type = serializers.ChoiceField(choices=['ROLE', 'PERMISSION'])
    permission = PermissionFlags()


class Assignment(serializers.Serializer):
    """批量授权复用团队成员矩阵，保持两个入口的权限一致。"""

    user_resource_permission_list = ResourceGrant(many=True, max_length=5000)


class ResourcePermissions(WorkspaceView):
    """当前资源所有者对每位成员的逐项授权。"""

    def matrix(self, request, user_id, resource, *, data=None):
        """锁定指定团队的成员，校验全部目标属于当前资源所有者。"""
        kind = resource.upper()
        if kind == 'KNOWLEDGE':
            kind = 'DATASET'
        if kind not in TeamMemberPermission.Target.values:
            raise serializers.ValidationError('资源类型无效')
        rows = TeamMember.objects.filter(team_id=request.user.pk)
        if data is not None:
            rows = rows.select_for_update()
        member = get_object_or_404(rows, user_id=user_id)
        grants = team.GrantsSerializer(member, context={'request': request})
        if data is not None:
            updates = [
                {
                    'target_id': entry['target_id'],
                    'type': kind,
                    'follow_role': entry['auth_type'] == 'ROLE',
                    'operate': {'USE': entry['permission']['VIEW'], 'MANAGE': entry['permission']['MANAGE']},
                }
                for entry in data
            ]
            grants.validate_team_member_permission_list(updates)
            grants.update(member, {'team_member_permission_list': updates})
        return StandardResponse(
            data=[
                {
                    'id': item['id'],
                    'name': item['name'],
                    'user_id': user_id,
                    'auth_target_type': resource.upper(),
                    'auth_type': 'ROLE' if item['follow_role'] else 'PERMISSION',
                    'permission': {
                        'VIEW': item['operate']['USE'],
                        'MANAGE': item['operate']['MANAGE'],
                        'ROLE': item['follow_role'],
                    },
                }
                for item in grants.permission_matrix()[kind]
            ]
        )

    @extend_schema(tags=['工作区'], responses=StandardResponseSerializer)
    def get(self, request, user_id, resource):
        """查询可授权资源和该成员当前权限。"""
        return self.matrix(request, user_id, resource)

    @extend_schema(tags=['工作区'], request=Assignment, responses=StandardResponseSerializer)
    @transaction.atomic
    def put(self, request, user_id, resource):
        """只改动这次提交的授权，禁止跨团队分配资源。"""
        data = validated(Assignment, request.data)
        return self.matrix(request, user_id, resource, data=data['user_resource_permission_list'])
