"""用户管理与临时密码首次登录流程。"""

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.views import APIView

from core.pagination import page
from core.permissions import AdministratorPermission
from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import ACTION_RESPONSES
from core.swagger_schema import PAGE_PARAMETERS
from core.swagger_schema import StandardResponseSerializer

from .models import User
from .schema import ProfileResponse
from .serializers.account import AccountProfile
from .serializers.management import ManagedPassword
from .serializers.management import NewAccount
from .serializers.management import UserDetails
from .serializers.management import UserFilter
from .serializers.management import protect_administrator


class UserPageResponse(StandardResponseSerializer):
    """分页结果与工作区其他资源使用相同的 records 和 total 字段。"""

    data = serializers.DictField()


def editable_user(user_id):
    """管理员写操作先锁账户再检查保护范围。"""
    user = get_object_or_404(User.objects.select_for_update(), pk=user_id)
    protect_administrator(user)
    return user


class Accounts(APIView):
    """创建普通账户。"""

    permission_classes = [AdministratorPermission]

    @extend_schema(tags=['用户管理'], summary='创建用户', request=NewAccount, responses=ProfileResponse)
    def post(self, request):
        """密码只写，响应中不包含凭据。"""
        serializer = NewAccount(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save(created_by=request.user)
        return StandardResponse(data=AccountProfile(user).data)


class AccountPage(APIView):
    """用户列表与搜索。"""

    permission_classes = [AdministratorPermission]

    @extend_schema(
        operation_id='user_manage_page',
        tags=['用户管理'],
        summary='用户分页',
        parameters=[UserFilter, *PAGE_PARAMETERS],
        responses=UserPageResponse,
    )
    def get(self, request, current_page, page_size):
        """预取本页所有角色组，避免逐个查询。"""
        term = validated(UserFilter, request.query_params).get('email_or_username')
        rows = User.objects.prefetch_related('groups').order_by('-date_joined', 'pk')
        if term:
            rows = rows.filter(Q(username__icontains=term) | Q(email__icontains=term) | Q(nick_name__icontains=term))
        return StandardResponse(data=page(rows, current_page, page_size, lambda user: AccountProfile(user).data))


class AccountDetail(APIView):
    """用户资料、启停和删除。"""

    permission_classes = [AdministratorPermission]

    @extend_schema(tags=['用户管理'], summary='获取用户', responses=ProfileResponse)
    def get(self, request, user_id):
        """查询一条用户记录。"""
        user = get_object_or_404(User.objects.prefetch_related('groups'), pk=user_id)
        return StandardResponse(data=AccountProfile(user).data)

    @extend_schema(tags=['用户管理'], summary='修改用户或启停账户', request=UserDetails, responses=ProfileResponse)
    @transaction.atomic
    def put(self, request, user_id):
        """支持仅调整启用状态。"""
        serializer = UserDetails(editable_user(user_id), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        return StandardResponse(data=AccountProfile(serializer.save(updated_by=request.user)).data)

    @extend_schema(tags=['用户管理'], summary='删除普通用户及其资源', responses=ACTION_RESPONSES)
    @transaction.atomic
    def delete(self, request, user_id):
        """由 Django 外键级联清理团队、资源、对话和索引。"""
        editable_user(user_id).delete()
        return StandardResponse(data=True)


class ResetAccountPassword(APIView):
    """为普通用户发放新的临时密码。"""

    permission_classes = [AdministratorPermission]

    @extend_schema(tags=['用户管理'], summary='管理员重置密码', request=ManagedPassword, responses=ACTION_RESPONSES)
    @transaction.atomic
    def put(self, request, user_id):
        """旧 JWT 的密码摘要立即失效。"""
        serializer = ManagedPassword(editable_user(user_id), data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return StandardResponse(data=True)


class InitialPassword(APIView):
    """首次登录时凭临时密码会话设置正式密码。"""

    @extend_schema(tags=['用户'], summary='首次登录修改密码', request=ManagedPassword, responses=ACTION_RESPONSES)
    @transaction.atomic
    def post(self, request):
        """仅允许修改当前已认证账户，成功后需要重新登录。"""
        user = get_object_or_404(User.objects.select_for_update(), pk=request.user.pk, is_active=True)
        serializer = ManagedPassword(user, data=request.data, context={'request': request, 'initial': True})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return StandardResponse(data=True)
