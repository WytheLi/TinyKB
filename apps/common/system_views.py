"""公开产品信息和服务端 SMTP 管理。"""

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.views import APIView

from core.permissions import AdministratorPermission
from core.response import StandardResponse
from core.swagger_schema import ACTION_RESPONSES
from core.swagger_schema import StandardResponseSerializer

from .email_settings import MailSettingsSerializer
from .models import MailConfiguration
from .views import PublicView


class SystemResponse(StandardResponseSerializer):
    """可选的全局配置项。"""

    data = serializers.DictField()


class SystemProfile(PublicView):
    """登录页及关于弹窗可读取版本和开放注册状态。"""

    @extend_schema(tags=['系统参数'], summary='获取 TinyKB 版本与注册选项', auth=[], responses=SystemResponse)
    def get(self, request):
        """不公开密钥、依赖版本或环境文件。"""
        return StandardResponse(
            data={
                'version': settings.TINYKB_VERSION,
                'allow_registration': settings.ALLOW_REGISTRATION,
                'login_captcha': settings.LOGIN_CAPTCHA,
            }
        )


class EmailSetting(APIView):
    """管理员可测试连接并更新注册、找回密码使用的服务。"""

    permission_classes = [AdministratorPermission]

    @extend_schema(tags=['邮箱设置'], summary='查看邮箱设置', responses=SystemResponse)
    def get(self, request):
        """未设置数据库配置时返回空对象。"""
        row = MailConfiguration.objects.filter(pk=1).first()
        return StandardResponse(data=MailSettingsSerializer(row).data if row else {})

    @extend_schema(
        tags=['邮箱设置'], summary='测试 SMTP 连接', request=MailSettingsSerializer, responses=ACTION_RESPONSES
    )
    def post(self, request):
        """测试通过后立即关闭连接。"""
        serializer = MailSettingsSerializer(MailConfiguration.objects.filter(pk=1).first(), data=request.data)
        serializer.is_valid(raise_exception=True)
        return StandardResponse(data=True)

    @extend_schema(tags=['邮箱设置'], summary='保存邮箱设置', request=MailSettingsSerializer, responses=SystemResponse)
    def put(self, request):
        """连接成功后才替换原配置。"""
        row = MailConfiguration.objects.filter(pk=1).first()
        serializer = MailSettingsSerializer(row, data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=request.user, created_by=row.created_by if row else request.user)
        return StandardResponse(data=serializer.data)
