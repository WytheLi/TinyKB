"""独立的聊天入口复用应用鉴权，应用标识只从已经校验的令牌取得。"""

from django.shortcuts import get_object_or_404
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import PermissionDenied

from apps.common.views import PublicView
from apps.users.views import Captcha
from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import StandardResponseSerializer

from . import attachments
from . import chat_views
from . import invocation
from . import views
from .authentication import ApplicationAuth
from .models import ApplicationAccessToken
from .serializers import LinkQuery


class AuthProfile(PublicView):
    """令牌兑换前只展示公开链接需要的验证方式。"""

    @extend_schema(
        tags=['应用分享'],
        summary='公开访问验证方式',
        parameters=[LinkQuery],
        responses=StandardResponseSerializer,
        auth=[],
    )
    def get(self, request):
        """不暴露应用配置、实际密码和访问者身份。"""
        data = validated(LinkQuery, request.query_params)
        link = get_object_or_404(
            ApplicationAccessToken,
            access_token=data['access_token'],
            is_active=True,
            application__user__is_active=True,
        )
        return StandardResponse(data={'authentication': link.authentication, 'authentication_type': 'password'})


def client_view(view, *, bind_application=True):
    """独立聊天路径不接收 application_id，禁止把平台用户令牌当成应用凭据。"""

    class ClientView(view):
        """为已有的调用视图补充经过身份校验的应用编号。"""

        schema = None

        def initial(self, request, *args, **kwargs):
            """认证后再取应用编号，沿用原视图的权限核对。"""
            super().initial(request, *args, **kwargs)
            # 独立客户端没有后台日志权限，API 密钥使用原有应用调用路径。
            if not isinstance(request.auth, ApplicationAuth) or not request.auth.public:
                raise PermissionDenied()
            if bind_application:
                self.kwargs['application_id'] = request.auth.application_id

    return ClientView.as_view()


urlpatterns = [
    path('captcha', Captcha.as_view(schema=None)),
    path('profile', AuthProfile.as_view()),
    path('auth/anonymous', views.Exchange.as_view(schema=None)),
    path('application/profile', client_view(views.Profile, bind_application=False)),
    path('embed', views.Embed.as_view(schema=None)),
    path('open', client_view(chat_views.ChatOpen)),
    path('chat_message/<uuid:chat_id>', client_view(chat_views.Message, bind_application=False)),
    path('speech_to_text', client_view(invocation.SpeechToText)),
    path('text_to_speech', client_view(invocation.TextToSpeech)),
    path('oss/file', client_view(attachments.ChatUpload, bind_application=False)),
    path('oss/file/<uuid:file_id>', client_view(attachments.ChatDownload, bind_application=False)),
    path('vote/chat/<uuid:chat_id>/chat_record/<uuid:chat_record_id>', client_view(chat_views.Vote)),
    path('historical_conversation', client_view(invocation.ClientHistory)),
    path('historical_conversation/<int:current_page>/<int:page_size>', client_view(invocation.ClientHistory)),
    path('historical_conversation/<uuid:chat_id>', client_view(invocation.ClientDelete)),
    path('historical_conversation/<uuid:chat_id>/record/<uuid:chat_record_id>', client_view(chat_views.RecordDetail)),
    path('historical_conversation_record/<uuid:chat_id>', client_view(chat_views.Records)),
    path(
        'historical_conversation_record/<uuid:chat_id>/<int:current_page>/<int:page_size>',
        client_view(chat_views.RecordPage),
    ),
]
