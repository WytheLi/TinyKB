"""用户注册、邮箱验证、登录会话与密码管理。"""

import base64
import secrets
from io import BytesIO
from uuid import uuid4

from django.conf import settings
from django.core.cache import caches
from drf_spectacular.utils import extend_schema
from PIL import Image
from PIL import ImageDraw
from PIL import ImageFont
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.views import APIView

from apps.common.views import PublicView
from apps.users.schema import DirectoryResponse
from apps.users.schema import ProfileResponse
from apps.users.serializers import CheckCodeSerializer
from apps.users.serializers import LoginSerializer
from apps.users.serializers import PasswordSerializer
from apps.users.serializers import RegisterSerializer
from apps.users.serializers import RePasswordSerializer
from apps.users.serializers import SendEmailSerializer
from apps.users.serializers import UserSerializer
from apps.users.serializers.account import AccountProfile
from apps.users.serializers.directory import DirectoryQuery
from apps.users.verification import RESET_PASSWORD
from apps.users.verification import EmailVerification
from core.authentication import issue_token
from core.permissions import ProfilePermission
from core.permissions import WorkspacePermission
from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import ACTION_RESPONSES
from core.swagger_schema import TEXT_RESPONSES
from core.swagger_schema import ErrorResponse
from core.swagger_schema import StandardResponseSerializer


class Login(PublicView):
    """采用用户名或邮箱登录。"""

    @extend_schema(tags=['用户'], summary='登录', request=LoginSerializer, responses=TEXT_RESPONSES, auth=[])
    def post(self, request):
        """登录成功后按前端契约直接返回令牌字符串。"""
        serializer = LoginSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        # 登录接口没有预先认证，使用已校验的账户归属本次审计记录。
        request.user = serializer.validated_data['user']
        return StandardResponse(data=issue_token(request.user))


class Logout(APIView):
    """主动撤销当前会话。"""

    @extend_schema(tags=['用户'], summary='退出登录', request=None, responses=ACTION_RESPONSES)
    def post(self, request):
        """其他设备上的登录记录互不影响。"""
        request.auth.revoke()
        return StandardResponse(data=True)


class User(APIView):
    """当前用户的基本资料。"""

    permission_classes = [ProfilePermission]
    required_permission = 'users.view_user'

    @extend_schema(
        tags=['用户'], summary='获取当前用户信息', responses={200: ProfileResponse, 'default': ErrorResponse}
    )
    def get(self, request):
        """只读取经 JWT 验证的账户。"""
        return StandardResponse(data=AccountProfile(request.user).data)


class Directory(APIView):
    """根据完整用户名或邮箱查找可邀请账户。"""

    permission_classes = [WorkspacePermission]

    @extend_schema(
        tags=['用户'],
        summary='查找用户',
        parameters=[DirectoryQuery],
        responses={200: DirectoryResponse, 'default': ErrorResponse},
    )
    def get(self, request):
        """只返回邀请所需的基本信息。"""
        query = DirectoryQuery(data=request.query_params)
        query.is_valid(raise_exception=True)
        return StandardResponse(data=UserSerializer(query.matches(), many=True).data)


class Register(PublicView):
    """通过邮箱验证码注册。"""

    @extend_schema(tags=['用户'], summary='用户注册', request=RegisterSerializer, responses=TEXT_RESPONSES, auth=[])
    def post(self, request):
        """验证并创建普通用户。"""
        if not settings.ALLOW_REGISTRATION:
            raise PermissionDenied('自助注册已关闭，请联系管理员')
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return StandardResponse(data='注册成功')


class SendEmail(PublicView):
    """注册或找回密码时发送邮件。"""

    @extend_schema(
        tags=['用户'], summary='发送邮箱验证码', request=SendEmailSerializer, responses=ACTION_RESPONSES, auth=[]
    )
    def post(self, request):
        """只有用途和邮箱校验通过后才发送验证码。"""
        serializer = SendEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.send()
        return StandardResponse(data=True)


class CheckCode(PublicView):
    """找回密码的第一步。"""

    @extend_schema(
        tags=['用户'], summary='校验邮箱验证码', request=CheckCodeSerializer, responses=ACTION_RESPONSES, auth=[]
    )
    def post(self, request):
        """允许在下一步提交新密码时再次使用相同的验证码。"""
        serializer = CheckCodeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return StandardResponse(data=True)


class RePasswordView(PublicView):
    """忘记密码时验证邮箱并设置新密码。"""

    @extend_schema(
        tags=['用户'], summary='通过邮箱找回密码', request=RePasswordSerializer, responses=ACTION_RESPONSES, auth=[]
    )
    def post(self, request):
        """最终写入前必须重新校验验证码。"""
        serializer = RePasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return StandardResponse(data=True)


class SendEmailToCurrentUserView(APIView):
    """当前用户申请改密验证码。"""

    permission_classes = [ProfilePermission]
    required_permission = 'users.change_user'

    @extend_schema(tags=['用户'], summary='发送验证码到当前用户邮箱', request=None, responses=ACTION_RESPONSES)
    def post(self, request):
        """只采用数据库中与当前用户绑定的邮箱。"""
        EmailVerification(request.user.email, RESET_PASSWORD).send()
        return StandardResponse(data=True)


class ResetCurrentUserPasswordView(APIView):
    """从个人菜单修改当前账户密码。"""

    permission_classes = [ProfilePermission]
    required_permission = 'users.change_user'

    @extend_schema(tags=['用户'], summary='修改当前用户密码', request=PasswordSerializer, responses=ACTION_RESPONSES)
    def post(self, request):
        """改密使已有会话摘要失效，并立刻删除当前登录记录。"""
        serializer = PasswordSerializer(instance=request.user, data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        request.auth.revoke()
        return StandardResponse(data=True)


class Captcha(PublicView):
    """为后台登录签发短时有效的图形验证码。"""

    @extend_schema(tags=['用户'], responses=StandardResponseSerializer, auth=[])
    def get(self, request):
        """按随机标识保存答案，避免不同会话互相覆盖。"""
        if not settings.LOGIN_CAPTCHA:
            return StandardResponse(data={'enabled': False})
        answer = ''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(5))
        image = Image.new('RGB', (144, 46), '#f0f5fa')
        canvas = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=28)
        for _ in range(5):
            canvas.line((0, secrets.randbelow(46), 144, secrets.randbelow(46)), fill='#afc4de', width=2)
        for index, letter in enumerate(answer):
            canvas.text((9 + 26 * index, 3 + secrets.randbelow(10)), letter, font=font, fill='#143954')
        buffer = BytesIO()
        image.save(buffer, 'PNG')
        key = uuid4()
        caches['user_cache'].set(f'login-captcha:{key}', answer, 60)
        data = 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode()
        return StandardResponse(data={'enabled': True, 'captcha': data, 'captcha_id': key})


class LanguageInput(serializers.Serializer):
    """只接受工作区支持的语言标识。"""

    language = serializers.ChoiceField(choices=['zh-CN', 'zh-Hant', 'en-US'])


class Language(APIView):
    """当前用户的显示语言偏好。"""

    permission_classes = [WorkspacePermission]

    @extend_schema(tags=['用户'], request=LanguageInput, responses=ACTION_RESPONSES)
    def post(self, request):
        """切换语言不影响其他会话的身份或权限。"""
        request.user.language = validated(LanguageInput, request.data)['language']
        request.user.save(update_fields=['language', 'updated_at'])
        return StandardResponse(data=True)
