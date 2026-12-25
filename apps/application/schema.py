"""为应用接口声明外层标准响应和对话凭证。"""

from drf_spectacular.extensions import OpenApiAuthenticationExtension
from drf_spectacular.utils import inline_serializer
from rest_framework import serializers

from core.swagger_schema import ErrorResponse
from core.swagger_schema import StandardResponseSerializer

from .authentication import ApplicationAuthentication
from .serializers import ApplicationListSerializer
from .serializers import ApplicationSerializer
from .serializers import ChatSerializer
from .serializers import KeySerializer
from .serializers import LinkSerializer
from .serializers import ProfileSerializer
from .serializers import RecordSerializer


class ChatScheme(OpenApiAuthenticationExtension):
    """说明应用调用端和普通管理接口支持的授权方式。"""

    target_class = ApplicationAuthentication
    name = 'ApplicationCredential'
    priority = 2

    def get_security_definition(self, auto_schema):
        """文档中允许填写完整的 Authorization 头。"""
        return {
            'type': 'apiKey',
            'in': 'header',
            'name': 'Authorization',
            'description': '用户 JWT 或 Bearer 后接公开会话令牌、应用 API Key。',
        }


def response(name, data, *, paged=False):
    """复用序列化字段生成文档，所有分页结构都与项目分页函数保持一致。"""
    if paged:
        data = inline_serializer(
            name=name,
            fields={
                'total': serializers.IntegerField(),
                'current': serializers.IntegerField(),
                'size': serializers.IntegerField(),
                'records': data,
            },
        )
    schema = type(name + 'Response', (StandardResponseSerializer,), {'data': data})
    return {200: schema, 'default': ErrorResponse}


DETAIL = response('ApplicationDetail', ApplicationSerializer())
APPLICATIONS = response('ApplicationList', ApplicationListSerializer(many=True))
APPLICATION_PAGE = response('ApplicationPage', ApplicationListSerializer(many=True), paged=True)
PROFILE = response('ApplicationProfile', ProfileSerializer())
LINK = response('ApplicationLink', LinkSerializer())
KEYS = response('ApplicationKeys', KeySerializer(many=True))
KEY = response('ApplicationKey', KeySerializer())
CHATS = response('ApplicationChats', ChatSerializer(many=True))
CHAT_PAGE = response('ApplicationChatPage', ChatSerializer(many=True), paged=True)
RECORD = response('ApplicationRecord', RecordSerializer())
RECORDS = response('ApplicationRecords', RecordSerializer(many=True))
RECORD_PAGE = response('ApplicationRecordPage', RecordSerializer(many=True), paged=True)
RELATED = response('ApplicationResources', serializers.ListField(child=serializers.DictField()))
