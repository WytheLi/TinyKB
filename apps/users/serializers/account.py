"""登录凭据校验和个人资料输出。"""

from django.conf import settings
from django.contrib.auth import authenticate
from django.core.cache import caches
from rest_framework import serializers

from apps.users.models import User
from core.auth_backends import InactiveAccountError
from core.exceptions import AppApiException
from core.permissions import is_administrator
from core.stat_code import StatCode


def validate_captcha(attrs):
    """启用登录验证码后，账户登录和公开应用密码验证共用一次性检查。"""
    if settings.LOGIN_CAPTCHA:
        # Redis 删除仅对第一个提交者成功，错误或重放的验证码不能尝试登录。
        cache = caches['user_cache']
        key = 'login-captcha:' + str(attrs.get('captcha_id'))
        answer = cache.get(key)
        if not answer or not cache.delete(key) or attrs.get('captcha', '').upper() != answer:
            raise serializers.ValidationError('图形验证码错误或已过期')


class LoginSerializer(serializers.Serializer):
    """同一输入框可提交用户名或完整邮箱。"""

    username = serializers.CharField(max_length=254, label='用户名或邮箱')
    password = serializers.CharField(write_only=True, trim_whitespace=False, label='密码')

    captcha = serializers.CharField(required=False, write_only=True, max_length=8)
    captcha_id = serializers.UUIDField(required=False, write_only=True)

    def validate(self, attrs):
        """由 Django 后端校验凭据，将认证结果映射为登录接口的业务响应。"""
        validate_captcha(attrs)
        try:
            user = authenticate(
                request=self.context.get('request'),
                username=attrs['username'],
                password=attrs['password'],
                raise_on_inactive=True,
            )
        except InactiveAccountError as exc:
            raise AppApiException(StatCode.USER_IS_DISABLED, '用户已被禁用') from exc
        if user is None:
            raise AppApiException(StatCode.INCORRECT_USERNAME_AND_PASSWORD, '用户名或密码不正确')
        return {'user': user}


class UserSerializer(serializers.ModelSerializer):
    """个人信息只返回前端所需的三个字段。"""

    class Meta:
        """显式限定字段，避免泄露密码摘要。"""

        model = User
        fields = ('id', 'email', 'username')


class AccountProfile(UserSerializer):
    """本人和管理员可见的资料，团队邀请搜索不暴露手机号。"""

    role = serializers.SerializerMethodField()

    def get_role(self, user) -> str:
        """根据 Django 权限组生成工作区菜单所需的角色。"""
        if is_administrator(user):
            return 'ADMIN'
        return 'USER' if any(group.name == 'USER' for group in user.groups.all()) else 'SESSION'

    class Meta(UserSerializer.Meta):
        """只返回非敏感账户属性。"""

        fields = UserSerializer.Meta.fields + (
            'nick_name',
            'phone',
            'language',
            'role',
            'is_active',
            'must_change_password',
            'date_joined',
        )
