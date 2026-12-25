"""问答表格、知识库导出和模型相关的批处理接口。"""

from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import ACTION_RESPONSES

from . import batch
from . import files
from . import processing
from . import serializers as inputs
from . import services
from . import sheets
from . import tasks
from . import views
from . import web
from .models import DocumentSource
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
        if request.path.endswith('/oss/file'):
            data.setdefault('source_type', 'TEMPORARY_120_MINUTE')
        return StandardResponse(data=files.save_file(data.pop('file'), request.user, **data))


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
        uploads = validated(inputs.SpreadsheetInput, request.data, context={'dataset': dataset})['file']
        rows = sheets.parse_uploads(uploads, request.user, qa=self.qa)
        documents = services.create_documents(dataset, rows, request.user)
        return StandardResponse(data=[services.document_data(item) for item in documents])


class Export(WorkspaceView):
    """批量导出知识库或单个文档。"""

    @extend_schema(tags=['知识库'], summary='导出问答工作簿', responses=WORKBOOK)
    def get(self, request, dataset_id, document_id=None):
        """按文档范围生成工作簿。"""
        return self.export(request, dataset_id, document_id, zipped=False)

    def export(self, request, dataset_id, document_id, *, zipped):
        """导出完整正文前核对知识库管理权及文档归属。"""
        dataset = get_dataset(request, dataset_id, 'MANAGE')
        documents = dataset.documents.all()
        name = dataset.name
        if document_id:
            documents = documents.filter(pk=document_id)
            name = get_object_or_404(documents).name
        return sheets.export_documents(documents, name, zipped=zipped)


class ExportZip(Export):
    """将问答工作簿和正文插图导出至同一个 ZIP。"""

    @extend_schema(
        tags=['知识库'], summary='导出知识库压缩包', responses={(200, 'application/zip'): OpenApiTypes.BINARY}
    )
    def get(self, request, dataset_id, document_id=None):
        """整库和单篇导出共用授权范围。"""
        return self.export(request, dataset_id, document_id, zipped=True)


class DownloadSource(WorkspaceView):
    """按文档权限提供原件，临时预览标识不能直接用于下载。"""

    @extend_schema(
        tags=['知识库'], summary='下载文档原件', responses={(200, 'application/octet-stream'): OpenApiTypes.BINARY}
    )
    def get(self, request, dataset_id, document_id):
        """只读访问段落不自动授予原始上传文件的下载权限。"""
        dataset = get_dataset(request, dataset_id, 'MANAGE')
        item = get_object_or_404(DocumentSource, documents__dataset=dataset, documents__pk=document_id)
        return sheets.attachment(bytes(item.content), item.file_name, 'application/octet-stream')


class Models(WorkspaceView):
    """按知识库用途查询可用的向量模型或大语言模型。"""

    model_type = 'LLM'

    @extend_schema(tags=['知识库'], summary='列出知识库可用模型', responses=inputs.LIST)
    def get(self, request, dataset_id=None):
        """只返回展示字段与标识，避免输出凭据信息。"""
        if dataset_id:
            get_dataset(request, dataset_id, 'MANAGE')
        rows = services.available_models(request.user, self.model_type)
        return StandardResponse(
            data=[
                services.fields(item, 'name', 'model_type', 'provider', 'model_name', 'status', 'is_active')
                for item in rows
            ]
        )


class GenerationModels(Models):
    """保留指定知识库下的对话模型查询路径。"""

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_generation_models',
        summary='列出可生成问题的模型',
        responses=inputs.LIST,
    )
    def get(self, request, dataset_id):
        """只允许知识库管理者为当前知识库发起生成。"""
        return super().get(request, dataset_id)


def submit(request, dataset, operation, data):
    """同步和 Celery 执行相同的资源校验，异步任务只发送标识、提示词及操作类型。"""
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
        request=inputs.BatchRefresh,
        responses=ACTION_RESPONSES,
    )
    def put(self, request, dataset_id):
        """重建时保留手工编辑的内容，不触发网页抓取。"""
        dataset = get_dataset(request, dataset_id)
        data = validated(inputs.BatchRefresh, request.data)
        return submit(request, dataset, 'reindex', data)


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


class GenerateDataset(WorkspaceView):
    """按指定分段状态生成整库关联问题。"""

    @extend_schema(
        tags=['知识库'],
        summary='生成全库关联问题',
        parameters=[inputs.JobOptions],
        request=inputs.GenerateDataset,
        responses=ACTION_RESPONSES,
    )
    def put(self, request, dataset_id):
        """未指定状态时保留既有问题并对全部分段追加新问题。"""
        dataset = get_dataset(request, dataset_id)
        return submit(request, dataset, 'generate', validated(inputs.GenerateDataset, request.data))


class CancelTask(WorkspaceView):
    """撤销单篇文档中尚未完成的任务。"""

    @extend_schema(tags=['知识库'], summary='取消文档任务', request=inputs.CancelTask, responses=ACTION_RESPONSES)
    def put(self, request, dataset_id, document_id):
        """同一文档可以重复取消。"""
        data = validated(inputs.CancelTask, request.data)
        processing.cancel(get_dataset(request, dataset_id), [document_id], data['type'])
        return StandardResponse(data=True)


class BatchCancel(WorkspaceView):
    """批量撤销同一知识库内指定类型的任务。"""

    @extend_schema(tags=['知识库'], summary='批量取消文档任务', request=inputs.BatchCancel, responses=ACTION_RESPONSES)
    def put(self, request, dataset_id):
        """全量核实文档归属后再写入取消状态。"""
        data = validated(inputs.BatchCancel, request.data)
        processing.cancel(get_dataset(request, dataset_id), data['id_list'], data['type'])
        return StandardResponse(data=True)


class AdjustPosition(WorkspaceView):
    """按目标序号调整段落顺序。"""

    @extend_schema(
        tags=['知识库'],
        summary='调整段落顺序',
        parameters=[inputs.PositionInput],
        request=None,
        responses=ACTION_RESPONSES,
    )
    def put(self, request, dataset_id, document_id):
        """更新前检查知识库、文档和段落三者的归属。"""
        data = validated(inputs.PositionInput, request.query_params)
        batch.adjust_position(get_document(request, dataset_id, document_id), data, request.user)
        return StandardResponse(data=True)


class LinkProblem(WorkspaceView):
    """工作区路径以查询参数传递问题与段落编号。"""

    remove = False

    @extend_schema(
        tags=['知识库'],
        summary='关联或解除已有问题',
        parameters=[inputs.LinkInput],
        request=None,
        responses=ACTION_RESPONSES,
    )
    def put(self, request, dataset_id, document_id):
        """解除关联时保留知识库内的原问题。"""
        data = validated(inputs.LinkInput, request.query_params)
        paragraph = views.get_paragraph(request, dataset_id, document_id, data['paragraph_id'])
        batch.association(paragraph, data['problem_id'], request.user, remove=self.remove)
        return StandardResponse(data=True)


class CreateDocuments(WorkspaceView):
    """新版批量创建通过 PUT 复用原有的请求校验和导入事务。"""

    put = views.BatchDocuments.post


class DeleteDocuments(WorkspaceView):
    """新版批量删除文档。"""

    put = views.BatchDocuments.delete


class DeleteParagraphs(WorkspaceView):
    """新版批量删除段落。"""

    put = views.BatchParagraphs.delete


class AssociateQuestions(WorkspaceView):
    """新版批量关联问题。"""

    put = views.BatchQuestions.post


class DeleteQuestions(WorkspaceView):
    """新版批量删除问题。"""

    put = views.BatchQuestions.delete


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
