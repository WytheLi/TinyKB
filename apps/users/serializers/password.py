"""密码输入规则与两种改密入口。"""

from django.db import transaction
from rest_framework import serializers

from apps.users.models import User
from apps.users.verification import RESET_PASSWORD
from apps.users.verification import EmailVerification
from core.exceptions import AppApiException
from core.stat_code import StatCode


class PasswordPair(serializers.Serializer):
    """所有设置密码的入口都需要二次确认。"""

    password = serializers.CharField(min_length=6, max_length=30, trim_whitespace=False, write_only=True, label='密码')
    re_password = serializers.CharField(
        min_length=6, max_length=30, trim_whitespace=False, write_only=True, label='确认密码'
    )

    def validate(self, attrs):
        """密码不一致时不消耗验证码。"""
        if attrs['password'] != attrs['re_password']:
            raise AppApiException(StatCode.PASSWORD_NOT_EQ_RE_PASSWORD, '密码与确认密码不一致')
        return attrs


class PasswordInputSerializer(PasswordPair):
    """注册、找回和当前用户改密需要额外验证邮箱。"""

    code = serializers.RegexField(r'^[0-9]{6}$', write_only=True, label='六位验证码')


def _reset_password(email, data, *, user_id=None):
    """锁定验证码和目标账户，改密成功后才消费验证码。"""
    with EmailVerification(email, RESET_PASSWORD).verified(data['code']), transaction.atomic():
        users = User.objects.select_for_update().filter(email__iexact=email)
        if user_id is not None:
            users = users.filter(pk=user_id)
        try:
            user = users.get()
        except (User.DoesNotExist, User.MultipleObjectsReturned) as exc:
            raise AppApiException(StatCode.EMAIL_IS_NOT_EXIST, '无法确认该邮箱对应的账户') from exc
        user.set_password(data['password'])
        user.must_change_password = False
        # 仅登录改密有已认证的操作人。局部保存需显式包含 auto_now 字段。
        user.updated_by_id = user_id
        user.save(update_fields=['password', 'must_change_password', 'updated_at', 'updated_by'])
        return user


class PasswordSerializer(PasswordInputSerializer):
    """登录后改密只允许更新当前认证账户。"""

    def update(self, instance, validated_data):
        """从已认证的实例取邮箱和主键，忽略客户端提供的目标账户。"""
        return _reset_password(instance.email, validated_data, user_id=instance.pk)


class RePasswordSerializer(PasswordInputSerializer):
    """忘记密码时通过已验证的邮箱定位账户。"""

    email = serializers.EmailField(max_length=254, label='邮箱')

    def save(self):
        """找回密码没有已登录实例，需在验证码锁内查找唯一的目标用户。"""
        return _reset_password(self.validated_data['email'], self.validated_data)
