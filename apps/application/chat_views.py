"""正式问答、临时预览及对话日志管理。"""

from django.core.cache import cache
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.renderers import JSONRenderer

from apps.dataset.models import Dataset
from apps.dataset.services import paragraph_data
from apps.setting.access import visible
from core.locks import redis_lock
from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import ACTION_RESPONSES
from core.swagger_schema import PAGE_PARAMETERS
from core.swagger_schema import TEXT_RESPONSES
from core.swagger_schema import ErrorResponse

from . import schema
from .authentication import ApplicationAuth
from .authentication import application_for
from .chat import chat_key
from .chat import open_chat
from .chat import stream_answer
from .models import Chat
from .serializers import ChatSerializer
from .serializers import ImproveInput
from .serializers import LogQuery
from .serializers import MessageInput
from .serializers import RecordSerializer
from .serializers import SourceInput
from .serializers import VoteInput
from .services import chat_list
from .services import get_record
from .services import improve
from .services import record_list
from .services import vote
from .views import InvocationView
from .views import ManagementView
from .views import serialized_list


class ChatOpen(InvocationView):
    """打开正式会话。"""

    @extend_schema(tags=['应用会话'], summary='新建应用会话', responses=TEXT_RESPONSES)
    def get(self, request, application_id):
        """会话标识与访问者绑定。"""
        app = application_for(request, application_id)
        return StandardResponse(data=open_chat(request, application=app))


class PreviewOpen(ManagementView):
    """编辑应用时的临时预览。"""

    @extend_schema(tags=['应用会话'], summary='打开预览会话', request=SourceInput, responses=TEXT_RESPONSES)
    def post(self, request):
        """未保存的配置也可以进行对话测试。"""
        return StandardResponse(data=open_chat(request, data=validated(SourceInput, request.data)))


class EventStreamRenderer(JSONRenderer):
    """允许客户端显式请求 SSE，实际响应由 StreamingHttpResponse 逐条写入。"""

    media_type = 'text/event-stream'
    format = 'sse'


class Message(InvocationView):
    """基于已打开的正式或临时会话回答问题。"""

    renderer_classes = [JSONRenderer, EventStreamRenderer]

    @extend_schema(
        tags=['应用会话'],
        summary='流式问答',
        request=MessageInput,
        responses={(200, 'text/event-stream'): OpenApiTypes.STR, 'default': ErrorResponse},
    )
    def post(self, request, chat_id):
        """以包含 chat_id、id、content、operate 和 is_end 的事件输出回复。"""
        question = validated(MessageInput, request.data)['message']
        return stream_answer(request, chat_id, question)


class Logs(InvocationView):
    """对话日志列表。"""

    @extend_schema(tags=['对话日志'], summary='查询会话', parameters=[LogQuery], responses=schema.CHATS)
    def get(self, request, application_id):
        """按摘要和时间范围筛选会话。"""
        app = application_for(request, application_id, logs=True)
        return serialized_list(chat_list(app, validated(LogQuery, request.query_params)), ChatSerializer)


class LogPage(InvocationView):
    """分页对话日志。"""

    @extend_schema(
        operation_id='application_chat_page',
        tags=['对话日志'],
        summary='分页查询会话',
        parameters=[LogQuery, *PAGE_PARAMETERS],
        responses=schema.CHAT_PAGE,
    )
    def get(self, request, application_id, current_page, page_size):
        """统计口径与完整列表一致。"""
        app = application_for(request, application_id, logs=True)
        chats = chat_list(app, validated(LogQuery, request.query_params))
        return serialized_list(chats, ChatSerializer, current_page, page_size)


class LogDetail(ManagementView):
    """对话清理操作。"""

    @extend_schema(tags=['对话日志'], summary='删除会话', responses=ACTION_RESPONSES)
    def delete(self, request, application_id, chat_id):
        """同步清除缓存，避免已删除的会话被下一次消息重新创建。"""
        app = application_for(request, application_id, 'MANAGE')
        with redis_lock(chat_key(chat_id)):
            chat = get_object_or_404(Chat, pk=chat_id, application=app)
            cache.delete(chat_key(chat_id))
            chat.delete()
        return StandardResponse(data=True)


class Records(InvocationView):
    """问答明细。"""

    @extend_schema(tags=['对话日志'], summary='查询问答记录', responses=schema.RECORDS)
    def get(self, request, application_id, chat_id):
        """按生成顺序返回记录。"""
        app = application_for(request, application_id, logs=True)
        return serialized_list(record_list(app, chat_id), RecordSerializer)


class RecordPage(InvocationView):
    """分页问答明细。"""

    @extend_schema(
        operation_id='application_record_page',
        tags=['对话日志'],
        summary='分页查询问答记录',
        parameters=PAGE_PARAMETERS,
        responses=schema.RECORD_PAGE,
    )
    def get(self, request, application_id, chat_id, current_page, page_size):
        """按会话和轮次返回记录。"""
        app = application_for(request, application_id, logs=True)
        return serialized_list(record_list(app, chat_id), RecordSerializer, current_page, page_size)


class Vote(InvocationView):
    """回答反馈。"""

    @extend_schema(tags=['应用会话'], summary='点赞、点踩或撤销', request=VoteInput, responses=ACTION_RESPONSES)
    def put(self, request, application_id, chat_id, chat_record_id):
        """公开访问者只能评价自己发起的对话。"""
        app = application_for(request, application_id)
        visitor = request.auth if isinstance(request.auth, ApplicationAuth) and request.auth.public else None
        status = validated(VoteInput, request.data)['vote_status']
        vote(app, chat_id, chat_record_id, status, visitor.participant if visitor else None)
        return StandardResponse(data=True)


class Improvements(ManagementView):
    """已标注段落集合。"""

    @extend_schema(tags=['对话标注'], summary='查询标注段落', responses=schema.RELATED)
    def get(self, request, application_id, chat_id, chat_record_id):
        """保留当前用户可见的标注段落。"""
        app = application_for(request, application_id)
        record = get_record(app, chat_id, chat_record_id)
        allowed = visible(Dataset.objects.all(), request.user, 'DATASET')
        # 标注详情需要每个段落的问题列表，预取后不再逐段访问数据库。
        paragraphs = record.improvements.filter(dataset__in=allowed).prefetch_related('problems')
        return StandardResponse(data=[paragraph_data(item) for item in paragraphs])


class Improve(ManagementView):
    """将人工答案添加到指定文档。"""

    @extend_schema(tags=['对话标注'], summary='新增回答标注', request=ImproveInput, responses=schema.RECORD)
    def put(self, request, application_id, chat_id, chat_record_id, dataset_id, document_id):
        """需同时具有应用使用权和目标知识库管理权。"""
        app = application_for(request, application_id)
        data = validated(ImproveInput, request.data)
        record = improve(app, chat_id, chat_record_id, dataset_id, document_id, request.user, data)
        return StandardResponse(data=RecordSerializer(record).data)
