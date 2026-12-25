"""团队成员管理。只允许所有者授权自己名下的资源。"""

from functools import cached_property
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.db.models import Value
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError

from core.serializers import validated

from .models import Team
from .models import TeamMember
from .models import TeamMemberPermission


def team_for(user, *, for_update=False):
    """注册时创建团队，邀请时在同一条查询中锁定已存在的团队。"""
    teams = Team.objects.select_for_update() if for_update else Team.objects
    team, _ = teams.get_or_create(
        user=user, defaults={'name': f'{user.username}的团队', 'created_by': user, 'updated_by': user}
    )
    return team


def members(owner):
    """兼容原成员列表的 root 行，预加载用户资料避免逐条查库。"""
    result = [
        {
            'id': 'root',
            'user_id': owner.pk,
            'team_id': owner.pk,
            'username': owner.username,
            'email': owner.email,
            'type': 'manage',
        }
    ]
    for row in TeamMember.objects.filter(team_id=owner.pk).select_related('user').order_by('created_at', 'id'):
        result.append(
            {
                'id': row.pk,
                'user_id': row.user_id,
                'team_id': row.team_id,
                'username': row.user.username,
                'email': row.user.email,
                'type': 'member',
            }
        )
    return result


class InvitationSerializer(serializers.Serializer):
    """按用户名或邮箱添加单个成员。"""

    username_or_email = serializers.CharField(max_length=254)

    def validate_username_or_email(self, value):
        """用户名和邮箱匹配不同账户时拒绝自动选择。"""
        people = get_user_model().objects.filter(Q(username=value) | Q(email__iexact=value), is_active=True)
        ids = list(people.values_list('pk', flat=True)[:2])
        if len(ids) != 1:
            raise ValidationError('请指定唯一且已启用的用户')
        return ids[0]


class MemberIdsSerializer(serializers.ListSerializer):
    """批量添加使用原接口的用户 ID 数组。"""

    child = serializers.IntegerField(min_value=1, max_value=2**63 - 1)

    def validate(self, ids):
        """重复的用户主键在访问数据库前统一拒绝。"""
        if len(set(ids)) != len(ids):
            raise ValidationError('请勿重复添加团队成员')
        return ids


@transaction.atomic
def invite(owner, ids):
    """锁定团队后一次校验整个批次，禁止部分成功及重复邀请。"""
    team = team_for(owner, for_update=True)
    if owner.pk in ids or team.members.filter(user_id__in=ids).exists():
        raise ValidationError('请勿重复添加团队成员或所有者')
    if get_user_model().objects.filter(is_active=True, pk__in=ids).count() != len(ids):
        raise ValidationError('用户不存在或已停用')
    TeamMember.objects.bulk_create(
        [TeamMember(team=team, user_id=pk, created_by=owner, updated_by=owner) for pk in ids]
    )
    return members(owner)


class MemberPath(serializers.Serializer):
    """成员路径只接受虚拟所有者 root 或成员 UUID。"""

    member_id = serializers.CharField(trim_whitespace=False)

    def validate_member_id(self, value):
        """保留无效成员路径的 404 语义，所有者只允许查看。"""
        if value == 'root':
            if self.context['writing']:
                raise PermissionDenied('不能修改或移除团队所有者')
            return None
        try:
            return UUID(value)
        except ValueError as exc:
            raise NotFound('不存在的成员') from exc


def find_member(owner, member_id, *, writing=False):
    """按当前团队限定成员，更新和移除时锁定成员行。"""
    params = validated(MemberPath, {'member_id': member_id}, context={'writing': writing})
    if params['member_id'] is None:
        return None
    queryset = TeamMember.objects.filter(team_id=owner.pk)
    if writing:
        queryset = queryset.select_for_update()
    return get_object_or_404(queryset, pk=params['member_id'])


class OperationsSerializer(serializers.Serializer):
    """管理权限包含使用权限。"""

    USE = serializers.BooleanField()
    MANAGE = serializers.BooleanField()


class GrantSerializer(serializers.Serializer):
    """单个资源的授权。"""

    target_id = serializers.UUIDField()
    type = serializers.ChoiceField(choices=TeamMemberPermission.Target.choices)
    operate = OperationsSerializer()
    follow_role = serializers.BooleanField(default=False)


class GrantsSerializer(serializers.Serializer):
    """按提交的资源更新权限，不影响本次没有提交的项。"""

    team_member_permission_list = GrantSerializer(many=True)

    @cached_property
    def resources(self):
        """共享一个资源目录查询，排序后按类型拆分，避免成员或资源数量引入循环查询。"""
        owner = self.context['request'].user
        sources = {
            'DATASET': owner.datasets,
            'APPLICATION': owner.application_set,
            'MODEL': owner.model_set,
            'TOOL': owner.functionlib_set,
        }
        rows = [qs.order_by().values_list('id', 'name', Value(kind)) for kind, qs in sources.items()]
        result = {kind: {} for kind in sources}
        for pk, name, kind in rows[0].union(*rows[1:], all=True).order_by('name', 'id'):
            result[kind][pk] = name
        return result

    @cached_property
    def assigned(self):
        """成员授权只加载一次，按类型和主键定位，避免逐项读取。"""
        if self.instance is None:
            return {}
        return {(row.auth_target_type, row.target): row for row in self.instance.permissions.all()}

    @cached_property
    def member_roles(self):
        """仅在存在跟随角色的授权时查询一次成员分组，无业务角色的成员不获得查看权。"""
        groups = get_user_model().objects.filter(pk=self.instance.user_id, is_active=True)
        return {'ADMIN' if admin else name for admin, name in groups.values_list('is_superuser', 'groups__name')}

    def permission_matrix(self):
        """返回所有可分配资源，所有者默认具有管理权限。"""
        member = self.instance
        result = {}
        for kind, resources in self.resources.items():
            rows = []
            for target, name in resources.items():
                item = self.assigned.get((kind, target))
                role = bool(item and item.follow_role)
                manage = member is None or bool(item and item.manage)
                use = bool(item and item.use)
                if role:
                    manage = 'ADMIN' in self.member_roles
                    use = 'USER' in self.member_roles
                rows.append(
                    {
                        'id': target,
                        'name': name,
                        'type': kind,
                        'user_id': self.context['request'].user.pk,
                        'member_id': member.pk if member else 'root',
                        'follow_role': role,
                        'operate': {'USE': manage or use, 'MANAGE': manage},
                    }
                )
            result[kind] = rows
        return result

    def validate_team_member_permission_list(self, rows):
        """同一资源只能提交一次，且必须属于当前团队所有者。"""
        seen = set()
        for row in rows:
            key = (row['type'], row['target_id'])
            if key in seen or row['target_id'] not in self.resources[row['type']]:
                raise ValidationError('资源不存在、重复或不属于该团队')
            seen.add(key)
        return rows

    def update(self, instance, validated_data):
        """在成员写锁内批量更新，并同步本次请求的授权索引供响应复用。"""
        owner = self.context['request'].user
        rows = validated_data['team_member_permission_list']
        remove, create, change = [], [], []
        for row in rows:
            key = (row['type'], row['target_id'])
            item = self.assigned.get(key)
            role = row['follow_role']
            manage = not role and row['operate']['MANAGE']
            use = not role and (manage or row['operate']['USE'])
            if not use and not role:
                if item:
                    remove.append(item.pk)
                    del self.assigned[key]
                continue
            if item:
                if (item.use, item.manage, item.follow_role) == (use, manage, role):
                    continue
                item.use, item.manage, item.follow_role, item.updated_by = use, manage, role, owner
                item.updated_at = timezone.now()
                change.append(item)
            else:
                item = TeamMemberPermission(
                    member=instance,
                    auth_target_type=key[0],
                    target=key[1],
                    use=use,
                    manage=manage,
                    follow_role=role,
                    created_by=owner,
                    updated_by=owner,
                )
                create.append(item)
                self.assigned[key] = item
        instance.permissions.filter(pk__in=remove).delete()
        TeamMemberPermission.objects.bulk_create(create)
        TeamMemberPermission.objects.bulk_update(change, ['use', 'manage', 'follow_role', 'updated_by', 'updated_at'])
        return instance
