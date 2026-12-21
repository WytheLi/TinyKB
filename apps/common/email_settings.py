"""SMTP 配置和连接验证。只向系统管理员提供配置入口。"""

import base64

from cryptography.fernet import Fernet
from cryptography.fernet import InvalidToken
from django.conf import settings
from django.core.mail.backends.smtp import EmailBackend
from django.utils.crypto import salted_hmac
from rest_framework import serializers

from core.exceptions import AppApiException

from .models import MailConfiguration

MASK = '********'


def mail_cipher():
    """独立的用途标识防止模型密文与 SMTP 密文互用。"""
    key = salted_hmac('tinykb.smtp', 'password', secret=settings.MODEL_ENCRYPTION_KEY, algorithm='sha256')
    return Fernet(base64.urlsafe_b64encode(key.digest()))


def smtp_connection(config):
    """在连接前解密，避免密码进入日志及 API 响应。"""
    try:
        password = mail_cipher().decrypt(config.email_host_password.encode()).decode()
    except InvalidToken as exc:
        raise AppApiException(503, '无法读取邮件配置，请检查加密密钥', 503) from exc
    return EmailBackend(
        host=config.email_host,
        port=config.email_port,
        username=config.email_host_user,
        password=password,
        use_ssl=config.email_use_ssl,
        use_tls=config.email_use_tls,
        timeout=settings.EMAIL_TIMEOUT,
    )


class MailSettingsSerializer(serializers.ModelSerializer):
    """验证 SMTP 服务器，修改连接地址时必须重新输入密码。"""

    email_host = serializers.RegexField(r'^[a-zA-Z0-9][a-zA-Z0-9.-]*$', max_length=253)
    email_port = serializers.IntegerField(min_value=1, max_value=65535)
    email_host_password = serializers.CharField(max_length=2048, trim_whitespace=False, write_only=True)

    class Meta:
        """更新接口只接受邮件相关字段。"""

        model = MailConfiguration
        fields = (
            'email_host',
            'email_port',
            'email_host_user',
            'email_host_password',
            'email_use_tls',
            'email_use_ssl',
            'from_email',
        )

    def validate(self, attrs):
        """测试与保存共用连接流程，测试不会写数据库或发送邮件。"""
        if attrs['email_use_ssl'] and attrs['email_use_tls']:
            raise serializers.ValidationError('SSL 和 STARTTLS 不能同时开启')
        password = attrs['email_host_password']
        if password == MASK:
            connection_fields = ('email_host', 'email_port', 'email_host_user', 'email_use_ssl', 'email_use_tls')
            if not self.instance or any(getattr(self.instance, field) != attrs[field] for field in connection_fields):
                raise serializers.ValidationError('连接信息变更，请重新输入 SMTP 密码')
            attrs['email_host_password'] = self.instance.email_host_password
        else:
            attrs['email_host_password'] = mail_cipher().encrypt(password.encode()).decode()
        try:
            with smtp_connection(MailConfiguration(**attrs)):
                pass
        except (OSError, ValueError, UnicodeError) as exc:
            raise serializers.ValidationError('无法连接邮件服务器，请检查地址、端口、加密方式和凭据') from exc
        return attrs

    def create(self, validated_data):
        """同时首次配置时也只保存一行。"""
        return MailConfiguration.objects.update_or_create(pk=1, defaults=validated_data)[0]

    def to_representation(self, instance):
        """仅返回固定占位符，浏览器不持有持久化的口令。"""
        return {**super().to_representation(instance), 'email_host_password': MASK}
