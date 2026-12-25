"""问答表格、知识库导出和模型相关的批处理接口。"""

from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from apps.setting.access import require_access
from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import ACTION_RESPONSES

from . import files
from . import processing
from . import serializers as inputs
from . import services
from . import sheets
from . import tasks
from . import web
from .models import File
from .models import Type
from .views import WorkspaceView
from .views import get_dataset
from .views import get_document

WORKBOOK = {(200, sheets.EXCEL): OpenApiTypes.BINARY}
TEMPLATE = {**WORKBOOK, (200, 'text/csv'): OpenApiTypes.BINARY}


class UploadFile(WorkspaceView):
    """上传工作流文件。"""

    parser_classes = [MultiPartParser]

    @extend_schema(tags=['文件'], summary='上传文件', request=inputs.FileInput, responses=inputs.ImageResult)
    def post(self, request):
        """以随机编号访问，下载时保留原文件名。"""
        data = validated(inputs.FileInput, request.data)
        return StandardResponse(data=files.save_file(data['file'], request.user))


class ReadFile(APIView):
    """浏览器通过不可预测的资源地址读取附件或语音。"""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        tags=['文件'], summary='下载文件', auth=[], responses={(200, 'application/octet-stream'): OpenApiTypes.BINARY}
    )
    def get(self, request, file_id):
        """对非音视频文件返回强制下载响应。"""
        return files.download(get_object_or_404(File, pk=file_id))


class Template(WorkspaceView):
    """按指定格式生成可直接编辑的导入模板。"""

    qa = True

    @extend_schema(tags=['知识库'], summary='导出导入模板', parameters=[inputs.TemplateQuery], responses=TEMPLATE)
    def get(self, request):
        """问答模式支持标题、内容和多个问题，表格模式首行为列标题。"""
        return sheets.template(self.qa, validated(inputs.TemplateQuery, request.query_params)['type'])


class QADataset(WorkspaceView):
    """直接从问答文件新建知识库。"""

    parser_classes = [MultiPartParser]

    @extend_schema(
        tags=['知识库'], summary='从问答文件创建知识库', request=inputs.QADatasetInput, responses=inputs.DETAIL
    )
    @transaction.atomic
    def post(self, request):
        """模型、文件、插图、问题库和向量必须全部成功后才提交。"""
        data = validated(inputs.QADatasetInput, request.data)
        data['documents'] = sheets.parse_uploads(data.pop('file'), request.user, qa=True)
        dataset = services.create_dataset(data, request.user)
        return StandardResponse(data=services.dataset_data(dataset, request.user, include_documents=True))


class SpreadsheetDocuments(WorkspaceView):
    """从 CSV 或工作簿导入现有知识库。"""

    parser_classes = [MultiPartParser]
    qa = True

    @extend_schema(
        tags=['知识库'], summary='导入问答或普通表格', request=inputs.SpreadsheetInput, responses=inputs.LIST
    )
    @transaction.atomic
    def post(self, request, dataset_id):
        """按工作表建立文档，整批校验通过后一次写入。"""
        dataset = get_dataset(request, dataset_id)
        uploads = validated(inputs.SpreadsheetInput, request.data)['file']
        rows = sheets.parse_uploads(uploads, request.user, qa=self.qa)
        documents = services.create_documents(dataset, rows, request.user)
        return StandardResponse(data=[services.document_data(item) for item in documents])


class Export(WorkspaceView):
    """批量导出知识库或单个文档。"""

    @extend_schema(tags=['知识库'], summary='导出问答工作簿', responses=WORKBOOK)
    def get(self, request, dataset_id, document_id=None):
        """导出完整正文前核对知识库管理权及文档归属。"""
        dataset = require_access(get_dataset(request, dataset_id), request.user, 'DATASET', 'MANAGE')
        documents = dataset.documents.all()
        name = dataset.name
        if document_id:
            documents = documents.filter(pk=document_id)
            name = get_object_or_404(documents).name
        return sheets.export_documents(documents, name)


class Models(WorkspaceView):
    """生成关联问题可选的大语言模型。"""

    @extend_schema(tags=['知识库'], summary='列出可生成问题的模型', responses=inputs.LIST)
    def get(self, request, dataset_id):
        """只返回展示字段与标识，避免输出凭据信息。"""
        require_access(get_dataset(request, dataset_id), request.user, 'DATASET', 'MANAGE')
        rows = services.available_models(request.user, 'LLM')
        return StandardResponse(
            data=[
                services.fields(item, 'name', 'model_type', 'provider', 'model_name', 'status', 'is_active')
                for item in rows
            ]
        )


def submit(request, dataset, operation, data):
    """同步和 Celery 执行相同的资源校验，异步任务只发送标识、提示词及操作类型。"""
    processing.targets(dataset, data)
    if validated(inputs.JobOptions, request.query_params)['async']:
        if operation == 'generate':
            services.checked_model(request.user, data['model_id'], 'LLM')
        return StandardResponse(data=tasks.enqueue(request.user, operation, data, dataset.pk))
    return StandardResponse(data=processing.run(dataset, operation, data, request.user))


class Rebuild(WorkspaceView):
    """知识库重新向量化。"""

    @extend_schema(
        tags=['知识库'],
        summary='重新向量化知识库',
        parameters=[inputs.JobOptions],
        request=None,
        responses=ACTION_RESPONSES,
    )
    def put(self, request, dataset_id):
        """按当前绑定模型替换全部段落和问题向量。"""
        return submit(request, get_dataset(request, dataset_id), 'reindex', {})


class RebuildDocuments(WorkspaceView):
    """按文档批量重建已有内容的向量。"""

    @extend_schema(
        tags=['知识库'],
        summary='重新向量化文档',
        parameters=[inputs.JobOptions],
        request=inputs.BatchInput,
        responses=ACTION_RESPONSES,
    )
    def put(self, request, dataset_id):
        """重建时保留手工编辑的内容，不触发网页抓取。"""
        dataset = get_dataset(request, dataset_id)
        data = validated(inputs.BatchInput, request.data)
        return submit(request, dataset, 'reindex', {'document_id_list': data['id_list']})


class SyncDocument(WorkspaceView):
    """从文档配置的来源网页重新同步。"""

    @extend_schema(
        tags=['知识库'],
        summary='同步单个网页文档',
        parameters=[inputs.JobOptions],
        request=None,
        responses=ACTION_RESPONSES,
    )
    def put(self, request, dataset_id, document_id):
        """同步入口仅接收有来源地址的 Web 文档。"""
        document = get_document(request, dataset_id, document_id)
        if document.type != Type.WEB or not document.meta.get('source_url'):
            raise ValidationError('请先设置网页文档地址')
        if validated(inputs.JobOptions, request.query_params)['async']:
            return StandardResponse(
                data=tasks.enqueue(request.user, 'refresh', {'id_list': [str(document.pk)]}, dataset_id)
            )
        return StandardResponse(data=web.refresh_web(document, request.user))


class GenerateDocuments(WorkspaceView):
    """按文档批量生成关联问题。"""

    @extend_schema(
        tags=['知识库'],
        summary='按文档生成关联问题',
        parameters=[inputs.JobOptions],
        request=inputs.GenerateDocuments,
        responses=ACTION_RESPONSES,
    )
    def put(self, request, dataset_id):
        """对选中文档的所有段落执行提示词。"""
        dataset = get_dataset(request, dataset_id)
        return submit(request, dataset, 'generate', validated(inputs.GenerateDocuments, request.data))


class GenerateParagraphs(WorkspaceView):
    """按所选分段生成关联问题。"""

    @extend_schema(
        tags=['知识库'],
        summary='按分段生成关联问题',
        parameters=[inputs.JobOptions],
        request=inputs.GenerateParagraphs,
        responses=ACTION_RESPONSES,
    )
    def put(self, request, dataset_id, document_id):
        """仅处理路径文档中选中的段落。"""
        dataset = get_dataset(request, dataset_id)
        data = validated(inputs.GenerateParagraphs, request.data)
        data['document_id'] = document_id
        return submit(request, dataset, 'generate', data)
