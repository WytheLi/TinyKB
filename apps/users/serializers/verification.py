"""区分发送资格校验与找回密码时的验证码预校验。"""

from django.conf import settings
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from apps.users.models import User
from apps.users.verification import PURPOSES
from apps.users.verification import REGISTER
from apps.users.verification import RESET_PASSWORD
from apps.users.verification import EmailVerification
from core.exceptions import AppApiException
from core.stat_code import StatCode


class VerificationInputSerializer(serializers.Serializer):
    """只允许注册与重置密码两种验证码用途。"""

    email = serializers.EmailField(max_length=254, label='邮箱')
    type = serializers.ChoiceField(choices=tuple(PURPOSES), label='验证码用途')


class SendEmailSerializer(VerificationInputSerializer):
    """根据账户状态判断是否允许发送对应用途的验证码。"""

    def validate(self, attrs):
        """仅注册允许未注册邮箱，找回密码要求邮箱已绑定。"""
        if attrs['type'] == REGISTER and not settings.ALLOW_REGISTRATION:
            raise PermissionDenied('自助注册已关闭，请联系管理员')
        exists = User.objects.filter(email__iexact=attrs['email']).exists()
        if attrs['type'] == REGISTER and exists:
            raise AppApiException(StatCode.EMAIL_IS_EXIST, '邮箱已经被注册，请勿重复注册')
        if attrs['type'] == RESET_PASSWORD and not exists:
            raise AppApiException(StatCode.EMAIL_IS_NOT_EXIST, '邮箱尚未注册，请先注册')
        return attrs

    def send(self):
        """发送已通过用途和邮箱校验的请求。"""
        attrs = self.validated_data
        EmailVerification(attrs['email'], attrs['type']).send()


class CheckCodeSerializer(VerificationInputSerializer):
    """分步找回密码时的验证码预校验。"""

    code = serializers.RegexField(r'^[0-9]{6}$', write_only=True, label='六位验证码')

    def validate(self, attrs):
        """本步骤只检查验证码，最终注册或改密时还需重新校验。"""
        EmailVerification(attrs['email'], attrs['type']).check(attrs['code'])
        return attrs
