"""向量、重排和资源容量接口，内部模型服务同样执行访问校验。"""

from django.apps import apps
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import ACTION_RESPONSES
from core.swagger_schema import StandardResponseSerializer

from . import providers
from .access import visible
from .models import Model
from .views import LIST
from .views import WorkspaceView


class DocumentBatch(serializers.Serializer):
    """批量向量化只接受非空文本数组。"""

    texts = serializers.ListField(child=serializers.CharField(max_length=65536), allow_empty=False, max_length=128)


class QueryInput(serializers.Serializer):
    """单条查询文本。"""

    text = serializers.CharField(max_length=65536)


class RerankDocumentInput(serializers.Serializer):
    """重排只把正文发送给推理服务，元数据保留在当前服务中。"""

    page_content = serializers.CharField(max_length=65536)
    metadata = serializers.DictField(required=False, default=dict)


class RerankInput(serializers.Serializer):
    """待排序查询和候选文档。"""

    documents = RerankDocumentInput(many=True, allow_empty=False, max_length=128)
    query = serializers.CharField(max_length=8192)
    top_n = serializers.IntegerField(required=False, min_value=1, max_value=128)


class VectorResponse(StandardResponseSerializer):
    """单个向量的标准响应。"""

    data = serializers.ListField(child=serializers.FloatField())


class VectorsResponse(StandardResponseSerializer):
    """批量向量的标准响应。"""

    data = serializers.ListField(child=serializers.ListField(child=serializers.FloatField()))


def selected_model(user, model_id, kind='EMBEDDING'):
    """只允许使用当前成员可见且已就绪的指定用途模型。"""
    model = get_object_or_404(visible(Model.objects.all(), user, 'MODEL'), pk=model_id)
    providers.check_model(model, kind)
    return model


class EmbedDocuments(WorkspaceView):
    """批量编码文档。"""

    @extend_schema(tags=['模型'], summary='文档向量化', request=DocumentBatch, responses=VectorsResponse)
    def post(self, request, model_id):
        """按输入顺序返回向量。"""
        data = validated(DocumentBatch, request.data)
        return StandardResponse(data=providers.embed(selected_model(request.user, model_id), data['texts']))


class EmbedQuery(WorkspaceView):
    """编码单条搜索文本。"""

    @extend_schema(tags=['模型'], summary='查询向量化', request=QueryInput, responses=VectorResponse)
    def post(self, request, model_id):
        """查询与文档使用相同的编码器。"""
        data = validated(QueryInput, request.data)
        return StandardResponse(data=providers.embed_query(selected_model(request.user, model_id), data['text']))


class CompressDocuments(WorkspaceView):
    """重排知识库召回的候选内容。"""

    @extend_schema(tags=['模型'], summary='文档重排', request=RerankInput, responses=LIST)
    def post(self, request, model_id):
        """返回按相关性排序的文档和相似度。"""
        data = validated(RerankInput, request.data)
        return StandardResponse(data=providers.rerank(selected_model(request.user, model_id, 'RERANKER'), **data))


class CapacityPath(serializers.Serializer):
    """兼容历史客户端的资源容量预检。"""

    resources = {
        'dataset': ('dataset.Dataset', 50),
        'application': ('application.Application', 5),
        'user': ('users.User', 2),
    }
    valid_type = serializers.ChoiceField(choices=list(resources))
    valid_count = serializers.IntegerField(min_value=1)


class Capacity(WorkspaceView):
    """保留预检接口，创建接口仍由对应业务模块校验权限。"""

    @extend_schema(tags=['设置'], summary='检查资源容量', responses=ACTION_RESPONSES)
    def get(self, request, valid_type, valid_count):
        """旧客户端携带约定的最大数量，忽略未授权的替代阈值。"""
        path = validated(CapacityPath, {'valid_type': valid_type, 'valid_count': valid_count})
        label, maximum = CapacityPath.resources[path['valid_type']]
        if maximum != path['valid_count'] or apps.get_model(label).objects.count() >= maximum:
            raise ValidationError('已达到当前资源的数量限制')
        return StandardResponse(data=True)
