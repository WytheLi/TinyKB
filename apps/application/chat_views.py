"""正式问答、临时预览及对话日志管理。"""

from django.core.cache import cache
from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.renderers import JSONRenderer

from apps.dataset.models import Dataset
from apps.dataset.services import delete_paragraph
from apps.dataset.services import paragraph_data
from apps.setting.access import require_access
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
from .authentication import participant
from .chat import chat_key
from .chat import open_chat
from .chat import stream_answer
from .models import Chat
from .reports import export_logs
from .reports import statistics
from .serializers import ChatSerializer
from .serializers import ImproveInput
from .serializers import LogQuery
from .serializers import MessageInput
from .serializers import PreviewInput
from .serializers import RecordSerializer
from .serializers import StatisticsQuery
from .serializers import VoteInput
from .services import add_to_dataset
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

    @extend_schema(tags=['应用会话'], summary='打开预览会话', request=PreviewInput, responses=TEXT_RESPONSES)
    def post(self, request):
        """未保存的配置也可以进行对话测试。"""
        return StandardResponse(data=open_chat(request, data=validated(PreviewInput, request.data)))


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
        return stream_answer(request, chat_id, validated(MessageInput, request.data))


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


class HistoryQuery(serializers.Serializer):
    """客户端可从最近的一轮起分页获取历史记录。"""

    order_asc = serializers.BooleanField(default=True)


def history_for(request, app, chat_id):
    """访客历史只展示本人问答，来源、提示词和内部执行详情分别控制。"""
    auth = request.auth
    if isinstance(auth, ApplicationAuth) and auth.public:
        if (
            not auth.link.show_history
            or not Chat.objects.filter(
                application=app, pk=chat_id, is_deleted=False, participant=participant(request)
            ).exists()
        ):
            raise PermissionDenied('无权访问此会话')
    elif not isinstance(auth, ApplicationAuth) and request.user.pk != app.user_id:
        if not Chat.objects.filter(
            application=app, pk=chat_id, is_deleted=False, participant=participant(request)
        ).exists():
            require_access(app, request.user, 'APPLICATION', 'MANAGE')
    params = validated(HistoryQuery, request.query_params)
    records = record_list(app, chat_id)
    return records if params['order_asc'] else records.order_by('-index')


def history_serializer(request):
    """公开响应始终排除调试详情，按分享开关隐藏检索结果。"""
    from functools import partial

    return partial(RecordSerializer, context={'auth': request.auth})


class Records(InvocationView):
    """问答明细。"""

    @extend_schema(tags=['对话日志'], summary='查询问答记录', parameters=[HistoryQuery], responses=schema.RECORDS)
    def get(self, request, application_id, chat_id):
        """按生成顺序返回记录。"""
        app = application_for(request, application_id)
        return serialized_list(history_for(request, app, chat_id), history_serializer(request))


class RecordPage(InvocationView):
    """分页问答明细。"""

    @extend_schema(
        operation_id='application_record_page',
        tags=['对话日志'],
        summary='分页查询问答记录',
        parameters=[HistoryQuery, *PAGE_PARAMETERS],
        responses=schema.RECORD_PAGE,
    )
    def get(self, request, application_id, chat_id, current_page, page_size):
        """按会话和轮次返回记录。"""
        app = application_for(request, application_id)
        return serialized_list(
            history_for(request, app, chat_id), history_serializer(request), current_page, page_size
        )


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


class AddKnowledgeInput(serializers.Serializer):
    """将选中的会话批量标注到同一文档。"""

    chat_ids = serializers.ListField(child=serializers.UUIDField(), allow_empty=False, max_length=1000)
    knowledge_id = serializers.UUIDField()
    document_id = serializers.UUIDField()


class AddKnowledge(ManagementView):
    """批量标注并同步重建新增问答索引。"""

    @extend_schema(
        tags=['对话标注'], summary='批量添加到知识库', request=AddKnowledgeInput, responses={200: OpenApiTypes.OBJECT}
    )
    def post(self, request, application_id):
        """复核应用日志和目标文档的权限。"""
        app = application_for(request, application_id, logs=True)
        return StandardResponse(data=add_to_dataset(app, request.user, validated(AddKnowledgeInput, request.data)))


class Improve(ManagementView):
    """将人工答案添加到指定文档。"""

    @extend_schema(tags=['对话标注'], summary='新增回答标注', request=ImproveInput, responses=schema.RECORD)
    def put(self, request, application_id, chat_id, chat_record_id, dataset_id, document_id):
        """需同时具有应用日志和目标知识库管理权。"""
        app = application_for(request, application_id, logs=True)
        data = validated(ImproveInput, request.data)
        record = improve(app, chat_id, chat_record_id, dataset_id, document_id, request.user, data)
        return StandardResponse(data=RecordSerializer(record).data)


class DeleteImprovement(ManagementView):
    """撤销标注并同步删除写入知识库的段落。"""

    @extend_schema(tags=['对话标注'], summary='删除回答标注', responses=ACTION_RESPONSES)
    @transaction.atomic
    def delete(self, request, application_id, chat_id, chat_record_id, dataset_id, document_id, paragraph_id):
        """必须同时匹配该回答的标注、文档、知识库以及当前管理权限。"""
        app = application_for(request, application_id)
        record = get_record(app, chat_id, chat_record_id, lock=True)
        paragraph = get_object_or_404(
            record.improvements.select_related('dataset', 'document'),
            pk=paragraph_id,
            dataset_id=dataset_id,
            document_id=document_id,
        )
        require_access(paragraph.dataset, request.user, 'DATASET', 'MANAGE')
        delete_paragraph(paragraph, request.user)
        return StandardResponse(data=True)


class RecordDetail(InvocationView):
    """查询单轮详情，访客只在应用允许时可读取自己的引用来源。"""

    @extend_schema(
        operation_id='application_record_detail',
        tags=['对话日志'],
        summary='获取回答和知识来源',
        responses=schema.RECORD,
    )
    def get(self, request, application_id, chat_id, chat_record_id):
        """当前链接开关优先于会话创建时的设置。"""
        app = application_for(request, application_id)
        record = get_record(app, chat_id, chat_record_id)
        auth = request.auth
        if isinstance(auth, ApplicationAuth) and auth.public:
            if (
                not (auth.link.show_source or auth.link.show_exec)
                or auth.participant != record.chat.participant
                or record.chat.is_deleted
            ):
                raise PermissionDenied('无权查看知识来源')
        elif not isinstance(auth, ApplicationAuth) and participant(request) != record.chat.participant:
            require_access(app, request.user, 'APPLICATION', 'MANAGE')
        return StandardResponse(data=history_serializer(request)(record).data)


class Export(ManagementView):
    """按当前筛选条件导出日志。"""

    @extend_schema(
        tags=['对话日志'], summary='导出对话日志', parameters=[LogQuery], responses={200: OpenApiTypes.BINARY}
    )
    def get(self, request, application_id):
        """仅工作区用户可以批量导出。"""
        app = application_for(request, application_id, logs=True)
        return export_logs(app, validated(LogQuery, request.query_params))

    @extend_schema(
        tags=['对话日志'], summary='按筛选条件或会话编号导出', request=LogQuery, responses={200: OpenApiTypes.BINARY}
    )
    def post(self, request, application_id):
        """旧客户端继续支持 GET，新客户端可选择部分会话。"""
        app = application_for(request, application_id, logs=True)
        data = {**request.query_params.dict(), **request.data} if isinstance(request.data, dict) else request.data
        return export_logs(app, validated(LogQuery, data))


class Statistics(ManagementView):
    """访客新增、用户活跃、回答和用量统计。"""

    trend = False
    customers_only = False

    @extend_schema(
        tags=['应用统计'], summary='查询应用统计', parameters=[StatisticsQuery], responses={200: OpenApiTypes.OBJECT}
    )
    def get(self, request, application_id):
        """指标类型由明确注册的路由决定，不接受任意数据库字段。"""
        app = application_for(request, application_id)
        dates = validated(StatisticsQuery, request.query_params)
        return StandardResponse(data=statistics(app, dates, trend=self.trend, customers_only=self.customers_only))
