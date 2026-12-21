"""处理邮箱注册、账户创建和初始角色分配。"""

from django.contrib.auth.models import Group
from django.db import IntegrityError
from django.db import router
from django.db import transaction
from rest_framework import serializers

from apps.setting.team import team_for
from apps.users.fields import normalize_email
from apps.users.models import User
from apps.users.verification import REGISTER
from apps.users.verification import EmailVerification
from core.exceptions import AppApiException
from core.stat_code import StatCode

from .password import PasswordInputSerializer


class RegistrationUsernameField(serializers.CharField):
    """在长度校验和查重前，按 Django 原生管理器的规则规范化用户名。"""

    def to_internal_value(self, data):
        """保证校验值与 create_user 最终保存的用户名一致。"""
        return User.normalize_username(super().to_internal_value(data)).strip()


class RegisterSerializer(PasswordInputSerializer):
    """注册时仅接收普通账户字段，初始角色由服务端决定。"""

    DEFAULT_GROUP = 'USER'

    email = serializers.EmailField(max_length=254, label='邮箱')
    username = RegistrationUsernameField(min_length=6, max_length=20, label='用户名')

    def validate_email(self, value):
        """以统一的邮箱格式查重、校验验证码和写入数据库。"""
        return normalize_email(value)

    @staticmethod
    def _check_unique(users, email, username):
        """校验邮箱和用户名，兼容历史数据中大小写不同的邮箱。"""
        if users.filter(email__iexact=email).exists():
            raise AppApiException(StatCode.EMAIL_IS_EXIST, '邮箱已经被注册，请勿重复注册')
        if users.filter(username=username).exists():
            raise AppApiException(StatCode.USERNAME_IS_EXIST, '用户名已被使用')

    def create(self, validated_data):
        """在同一事务内创建用户并绑定默认组，写入失败时保留验证码供重试。"""
        email = validated_data['email']
        username = validated_data['username']
        db = router.db_for_write(User)
        users = User.objects.db_manager(db)
        with EmailVerification(email, REGISTER).verified(validated_data['code']):
            self._check_unique(users, email, username)
            try:
                with transaction.atomic(using=db):
                    group = Group.objects.using(db).get(name=self.DEFAULT_GROUP)
                    # 只传入注册必需字段，禁止客户端指定后台权限和角色。
                    user = users.create_user(username=username, email=email, password=validated_data['password'])
                    user.groups.add(group)
                    # 团队与账户一起提交，避免留下缺少所有者的资源。
                    team_for(user)
            except Group.DoesNotExist as exc:
                raise AppApiException(503, '默认角色组未配置，请联系管理员', 503) from exc
            except IntegrityError:
                # 并发注册可能在首次查重后抢先写入。回滚后复查，其他约束错误交给中间件。
                self._check_unique(users, email, username)
                raise
            return user
