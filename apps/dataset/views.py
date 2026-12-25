"""数据集及下属资源的管理接口。"""

from django.db import transaction
from django.db.models import Count
from django.db.models import F
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from apps.embedding.services import search
from apps.setting.access import require_access
from apps.setting.access import visible
from core.pagination import page
from core.permissions import WorkspacePermission
from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import ACTION_RESPONSES
from core.swagger_schema import PAGE_PARAMETERS

from . import archives
from . import batch
from . import processing
from . import serializers as inputs
from . import services
from . import sheets
from . import tasks
from . import web
from .images import save_image
from .models import Dataset
from .models import Image
from .models import Paragraph
from .models import Type
from .serializers import DETAIL
from .serializers import LIST
from .serializers import PAGE
from .splitting import PATTERNS
from .splitting import split_file

ID_ARRAY = {'application/json': {'type': 'array', 'items': {'type': 'string', 'format': 'uuid'}}}
DATASET_FILTERS = [inputs.DatasetQuery]
DOCUMENT_FILTERS = [inputs.DocumentQuery]
PARAGRAPH_FILTERS = [inputs.ParagraphQuery]


def get_dataset(request, dataset_id, permission=None):
    """读请求需要使用权限，写请求需要管理权限。"""
    dataset = get_object_or_404(Dataset, pk=dataset_id)
    permission = permission or ('USE' if request.method in ('GET', 'HEAD') else 'MANAGE')
    return require_access(dataset, request.user, 'DATASET', permission)


def get_document(request, dataset_id, document_id):
    """每层路径均验证外键，拒绝跨知识库操作。"""
    dataset = get_dataset(request, dataset_id)
    rows = dataset.documents.annotate(source_file_name=F('source_file__file_name'))
    return get_object_or_404(rows, pk=document_id)


def get_paragraph(request, dataset_id, document_id, paragraph_id):
    """问题只能在指定文档的指定段落内操作。"""
    document = get_document(request, dataset_id, document_id)
    return get_object_or_404(Paragraph, pk=paragraph_id, document=document, dataset_id=dataset_id)


def filtered(request, queryset, serializer):
    """文本使用部分匹配，枚举和布尔值精确匹配，False 也应生效。"""
    filters = validated(serializer, request.query_params)
    if 'folder_id' in filters:
        queryset = queryset.filter(folder_id=filters.pop('folder_id'))
    if 'create_user' in filters:
        queryset = queryset.filter(user_id=filters.pop('create_user'))
    if serializer is inputs.DocumentQuery:
        order = filters.pop('order_by', None) or '-create_time'
        queryset = queryset.order_by(
            order.replace('create_time', 'created_at').replace('update_time', 'updated_at'), 'id'
        )
        task = filters.pop('task_type', None)
        if task and filters.get('status'):
            queryset = queryset.filter(**{processing.TASK_FIELDS[task]: filters.pop('status')})
    exact = {'hit_handling_method', 'is_active', 'status'}
    return queryset.filter(
        **{
            key if key in exact else f'{key}__icontains': value
            for key, value in filters.items()
            if value is not None and value != ''
        }
    )


def datasets(request):
    """查询本人和团队共享的知识库及聚合指标。"""
    queryset = visible(services.annotated_datasets(user=request.user), request.user, 'DATASET')
    return filtered(request, queryset, inputs.DatasetQuery).order_by('-created_at', 'id')


def documents(request, dataset_id):
    """按文档名称筛选并一次统计所有段落数量。"""
    dataset = get_dataset(request, dataset_id)
    queryset = dataset.documents.annotate(
        paragraph_count=Count('paragraphs'), source_file_name=F('source_file__file_name')
    )
    return filtered(request, queryset, inputs.DocumentQuery)


def paragraphs(request, dataset_id, document_id):
    """预加载当前段落下的问题，避免逐条查询。"""
    document = get_document(request, dataset_id, document_id)
    return filtered(request, document.paragraphs.prefetch_related('problems'), inputs.ParagraphQuery)


class WorkspaceView(APIView):
    """统一限制工作区角色。"""

    permission_classes = [WorkspacePermission]


class Datasets(WorkspaceView):
    """浏览和创建知识库。"""

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_datasets_get',
        summary='列出知识库',
        parameters=DATASET_FILTERS,
        responses=LIST,
    )
    def get(self, request):
        """返回全部可用的知识库。"""
        return StandardResponse(data=[services.dataset_data(item) for item in datasets(request)])

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_datasets_post',
        summary='创建知识库',
        request=inputs.DatasetInput,
        responses=DETAIL,
    )
    def post(self, request):
        """可以同时导入多个文档。"""
        data = validated(inputs.DatasetInput, request.data)
        dataset = services.create_dataset(data, request.user)
        return StandardResponse(data=services.dataset_data(dataset, request.user, include_documents=True))


class DatasetPage(WorkspaceView):
    """知识库分页。"""

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_dataset_page_get',
        summary='分页查询知识库',
        parameters=[*DATASET_FILTERS, *PAGE_PARAMETERS],
        responses=PAGE,
    )
    def get(self, request, current_page, page_size):
        """仅序列化当前页数据。"""
        return StandardResponse(data=page(datasets(request), current_page, page_size, services.dataset_data))


class DatasetDetail(WorkspaceView):
    """单个知识库及其应用关联。"""

    @extend_schema(
        tags=['知识库'], operation_id='dataset_dataset_detail_get', summary='查询知识库详情', responses=DETAIL
    )
    def get(self, request, dataset_id):
        """一并列出可管理的应用关联。"""
        return StandardResponse(data=services.dataset_data(get_dataset(request, dataset_id), request.user))

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_dataset_detail_put',
        summary='编辑知识库',
        request=inputs.DatasetEdit,
        responses=DETAIL,
    )
    def put(self, request, dataset_id):
        """仅保存传入的字段。"""
        dataset = get_dataset(request, dataset_id)
        data = validated(inputs.DatasetEdit, request.data, context={'is_web': dataset.type == Type.WEB})
        dataset = services.edit_dataset(dataset, data, request.user)
        return StandardResponse(data=services.dataset_data(dataset, request.user))

    @extend_schema(
        tags=['知识库'], operation_id='dataset_dataset_detail_delete', summary='删除知识库', responses=ACTION_RESPONSES
    )
    def delete(self, request, dataset_id):
        """清理文档、段落、问题、向量和关联授权。"""
        services.delete_dataset(get_dataset(request, dataset_id))
        return StandardResponse(data=True)


class DatasetApplications(WorkspaceView):
    """维护知识库关联时的应用候选项。"""

    @extend_schema(
        tags=['知识库'], operation_id='dataset_dataset_applications_get', summary='列出可关联应用', responses=LIST
    )
    def get(self, request, dataset_id):
        """同时核对应用管理权限和应用所有者的数据使用权限。"""
        applications = services.available_applications(get_dataset(request, dataset_id), request.user)
        return StandardResponse(data=[services.fields(item, 'name', 'desc', 'user_id') for item in applications])


class DatasetHitTest(WorkspaceView):
    """独立检验知识库的检索效果。"""

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_dataset_hit_test_get',
        summary='知识库命中测试',
        parameters=[inputs.DatasetHitInput],
        responses=LIST,
    )
    def get(self, request, dataset_id):
        """使用与对话相同的检索函数，不产生会话和反馈。"""
        dataset = get_dataset(request, dataset_id, 'USE')
        data = validated(inputs.DatasetHitInput, request.query_params)
        return StandardResponse(data=search([dataset.pk], **data))

    @extend_schema(
        tags=['知识库'], summary='检索知识库', parameters=[inputs.DatasetHitInput], request=None, responses=LIST
    )
    def put(self, request, dataset_id):
        """命中测试兼容工作区 PUT 请求，参数仍从查询串读取。"""
        return self.get(request, dataset_id)


class WebJob(WorkspaceView):
    """异步采集进度与结果。"""

    @extend_schema(tags=['知识库'], summary='查询文档任务', responses=DETAIL)
    def get(self, request, task_id):
        """只返回当前用户提交且尚未过期的任务。"""
        return StandardResponse(data=tasks.job_status(request.user, task_id))


class WebDataset(WorkspaceView):
    """从公开网页创建知识库。"""

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_web_dataset_post',
        summary='创建站点知识库',
        request=inputs.WebInput,
        responses=DETAIL,
    )
    def post(self, request):
        """首批网页与知识库一起保存。"""
        data = validated(inputs.WebInput, request.data)
        if data.pop('async'):
            return StandardResponse(data=tasks.enqueue(request.user, 'create', data))
        dataset = web.create_web(data, request.user)
        return StandardResponse(data=services.dataset_data(dataset, request.user, include_documents=True))


class SyncWeb(WorkspaceView):
    """按站点设置更新已导入文档。"""

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_sync_web_put',
        summary='同步站点',
        parameters=[inputs.SyncInput],
        request=None,
        responses=ACTION_RESPONSES,
    )
    def put(self, request, dataset_id):
        """支持替换已有页面或完整重建。"""
        dataset = get_dataset(request, dataset_id)
        data = validated(inputs.SyncInput, request.query_params)
        if data.pop('async'):
            return StandardResponse(data=tasks.enqueue(request.user, 'sync', data, dataset.pk))
        return StandardResponse(data=web.sync_web(dataset, data['sync_type'], request.user))


class SplitPatterns(WorkspaceView):
    """列出可选的分段正则表达式。"""

    @extend_schema(tags=['知识库'], operation_id='dataset_split_patterns_get', summary='分段规则', responses=LIST)
    def get(self, request, dataset_id=None):
        """显示名称与实际正则一一对应。"""
        if dataset_id:
            get_dataset(request, dataset_id)
        return StandardResponse(data=PATTERNS)


class SplitDocuments(WorkspaceView):
    """上传一批文本文件并预览分段。"""

    parser_classes = [MultiPartParser]

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_split_documents_post',
        summary='预览文档分段',
        request=inputs.SplitInput,
        responses=LIST,
    )
    @transaction.atomic
    def post(self, request, dataset_id=None):
        """上传原件和预览插图同事务保存，工作表和 ZIP 可展开为多篇文档。"""
        dataset = get_dataset(request, dataset_id) if dataset_id else None
        data = validated(inputs.SplitInput, request.data, context={'dataset': dataset})
        files = data.pop('file')

        def parse(file):
            """表格按行分段，其余格式共用现有分段规则。"""
            if file.name.lower().endswith(archives.SHEETS):
                return [
                    {'name': row['name'], 'content': row['paragraphs']}
                    for row in sheets.parse_sheets([file], request.user, qa=False)
                ]
            return [split_file(file, user=request.user, **data)]

        result = []
        for upload in files:
            items = archives.unpack(upload, request.user, parse)
            source = archives.store_source(upload, request.user)
            for item in items:
                item['source_file_id'] = source
            result.extend(items)
        return StandardResponse(data=result)


class Documents(WorkspaceView):
    """导入文件和列出已导入文档。"""

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_documents_get',
        summary='文档列表',
        parameters=DOCUMENT_FILTERS,
        responses=LIST,
    )
    def get(self, request, dataset_id):
        """文档按导入时间倒序。"""
        records = [services.document_data(item) for item in documents(request, dataset_id)]
        return StandardResponse(data=services.document_progress(records))

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_documents_post',
        summary='创建文档',
        request=inputs.DocumentInput,
        responses=DETAIL,
    )
    def post(self, request, dataset_id):
        """只接受客户端可维护的文档属性。"""
        dataset = get_dataset(request, dataset_id)
        data = validated(inputs.DocumentInput, request.data)
        document = services.create_document(dataset, data, request.user)
        return StandardResponse(data=services.document_data(document))


class DocumentPage(WorkspaceView):
    """按页浏览文档。"""

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_document_page_get',
        summary='文档分页',
        parameters=[*DOCUMENT_FILTERS, *PAGE_PARAMETERS],
        responses=PAGE,
    )
    def get(self, request, dataset_id, current_page, page_size):
        """分页与列表共享筛选逻辑。"""
        queryset = documents(request, dataset_id)
        result = page(queryset, current_page, page_size, services.document_data)
        services.document_progress(result['records'])
        return StandardResponse(data=result)


class BatchDocuments(WorkspaceView):
    """一次提交多个文档。"""

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_batch_documents_post',
        summary='批量创建文档',
        request=inputs.DocumentInput(many=True),
        responses=LIST,
    )
    def post(self, request, dataset_id):
        """先整体校验，再通过同一事务导入全部数据。"""
        dataset = get_dataset(request, dataset_id)
        items = validated(inputs.DocumentInput, request.data, many=True)
        imported = services.create_documents(dataset, items, request.user)
        return StandardResponse(data=[services.document_data(item) for item in imported])

    @extend_schema(
        tags=['知识库'],
        summary='批量刷新文档',
        parameters=[inputs.JobOptions],
        request=inputs.BatchInput,
        responses=ACTION_RESPONSES,
    )
    def put(self, request, dataset_id):
        """网页重抓正文，普通文档重建索引。"""
        dataset = get_dataset(request, dataset_id)
        ids = validated(inputs.BatchInput, request.data)['id_list']
        if validated(inputs.JobOptions, request.query_params)['async']:
            return StandardResponse(
                data=tasks.enqueue(request.user, 'refresh', {'id_list': list(map(str, ids))}, dataset.pk)
            )
        return StandardResponse(data=web.refresh_many(dataset, ids, request.user))

    @extend_schema(tags=['知识库'], summary='批量删除文档', request=inputs.BatchInput, responses=ACTION_RESPONSES)
    def delete(self, request, dataset_id):
        """删除指定知识库的文档、正文、问题关联与索引。"""
        dataset = get_dataset(request, dataset_id)
        batch.delete_rows(dataset.documents.all(), validated(inputs.BatchInput, request.data)['id_list'])
        return StandardResponse(data=True)


class WebDocuments(WorkspaceView):
    """按网址列表导入单页文档。"""

    @extend_schema(
        tags=['知识库'],
        summary='添加网页文档',
        parameters=[inputs.JobOptions],
        request=inputs.WebDocumentsInput,
        responses=LIST,
    )
    def post(self, request, dataset_id):
        """仅采集指定页面，保留已有同地址文档的编号。"""
        dataset = get_dataset(request, dataset_id)
        data = validated(inputs.WebDocumentsInput, request.data)
        if validated(inputs.JobOptions, request.query_params)['async']:
            return StandardResponse(data=tasks.enqueue(request.user, 'import', data, dataset.pk))
        rows = web.import_urls(dataset, data, request.user)
        return StandardResponse(data=[services.document_data(row) for row in rows])


class BatchHitHandling(WorkspaceView):
    """批量维护文档的命中处理方式及直接回答阈值。"""

    @extend_schema(
        tags=['知识库'], summary='设置命中处理方式', request=inputs.BatchHitInput, responses=ACTION_RESPONSES
    )
    def put(self, request, dataset_id):
        """整批校验后再统一修改。"""
        dataset = get_dataset(request, dataset_id)
        batch.update_hits(dataset, validated(inputs.BatchHitInput, request.data), request.user)
        return StandardResponse(data=True)


class MoveDocuments(WorkspaceView):
    """整篇文档跨知识库迁移。"""

    @extend_schema(tags=['知识库'], summary='批量迁移文档', request=ID_ARRAY, responses=ACTION_RESPONSES)
    def put(self, request, dataset_id, target_dataset_id):
        """迁移前分别检查两个知识库的管理权限。"""
        source = get_dataset(request, dataset_id)
        target = get_dataset(request, target_dataset_id)
        batch.move_documents(source, target, validated(inputs.BatchInput, request.data)['id_list'], request.user)
        return StandardResponse(data=True)


class BatchParagraphs(WorkspaceView):
    """批量维护段落。"""

    @extend_schema(tags=['知识库'], summary='批量删除段落', request=inputs.BatchInput, responses=ACTION_RESPONSES)
    def delete(self, request, dataset_id, document_id):
        """仅删除当前文档下选中的分段。"""
        document = get_document(request, dataset_id, document_id)
        batch.delete_paragraphs(document, validated(inputs.BatchInput, request.data)['id_list'], request.user)
        return StandardResponse(data=True)


class MoveParagraphs(WorkspaceView):
    """选择同一知识库或其他知识库的目标文档。"""

    @extend_schema(tags=['知识库'], summary='批量迁移段落', request=ID_ARRAY, responses=ACTION_RESPONSES)
    def put(self, request, dataset_id, document_id, target_dataset_id, target_document_id):
        """核对两端文档所属知识库和权限。"""
        source = get_document(request, dataset_id, document_id)
        target = get_document(request, target_dataset_id, target_document_id)
        batch.move_paragraphs(source, target, validated(inputs.BatchInput, request.data)['id_list'], request.user)
        return StandardResponse(data=True)


class DocumentDetail(WorkspaceView):
    """操作单篇文档。"""

    @extend_schema(tags=['知识库'], operation_id='dataset_document_detail_get', summary='文档详情', responses=DETAIL)
    def get(self, request, dataset_id, document_id):
        """返回当前数据集下的文档信息。"""
        item = services.document_data(get_document(request, dataset_id, document_id))
        item['can_manage'] = (
            visible(Dataset.objects.all(), request.user, 'DATASET', 'MANAGE').filter(pk=dataset_id).exists()
        )
        services.document_progress([item])
        return StandardResponse(data=item)

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_document_detail_put',
        summary='编辑文档',
        request=inputs.DocumentEdit,
        responses=DETAIL,
    )
    def put(self, request, dataset_id, document_id):
        """检索直接读取启用状态，无需重建全部向量。"""
        document = get_document(request, dataset_id, document_id)
        data = validated(inputs.DocumentEdit, request.data, context={'is_web': document.type == Type.WEB})
        for key, value in data.items():
            setattr(document, key, value)
        document.updated_by = request.user
        document.save(update_fields=[*data, 'updated_by', 'updated_at'])
        return StandardResponse(data=services.document_data(document))

    @extend_schema(
        tags=['知识库'], operation_id='dataset_document_detail_delete', summary='删除文档', responses=ACTION_RESPONSES
    )
    def delete(self, request, dataset_id, document_id):
        """级联删除正文和向量。"""
        get_document(request, dataset_id, document_id).delete()
        return StandardResponse(data=True)


class DocumentRefresh(WorkspaceView):
    """单文档刷新。"""

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_document_refresh_put',
        summary='刷新文档',
        parameters=[inputs.RefreshOptions],
        request=inputs.TaskSelection,
        responses=ACTION_RESPONSES,
    )
    def put(self, request, dataset_id, document_id):
        """网页默认重新下载；普通文件和仅重建模式都保留现有正文及人工标注。"""
        document = get_document(request, dataset_id, document_id)
        options = validated(inputs.RefreshOptions, request.query_params)
        data = validated(inputs.TaskSelection, request.data)
        if data or options['reindex_only'] or (options['async'] and document.type == Type.BASE):
            data['document_id_list'] = [str(document.pk)]
            if options['async']:
                return StandardResponse(data=tasks.enqueue(request.user, 'reindex', data, dataset_id))
            return StandardResponse(data=processing.run(document.dataset, 'reindex', data, request.user))
        if options['async']:
            return StandardResponse(
                data=tasks.enqueue(request.user, 'refresh', {'id_list': [str(document.pk)]}, dataset_id)
            )
        refresh = web.refresh_web if document.type == Type.WEB else services.refresh_document
        return StandardResponse(data=refresh(document, request.user))


class Paragraphs(WorkspaceView):
    """文档下的正文段落。"""

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_paragraphs_get',
        summary='段落列表',
        parameters=PARAGRAPH_FILTERS,
        responses=LIST,
    )
    def get(self, request, dataset_id, document_id):
        """按导入顺序列出段落。"""
        items = paragraphs(request, dataset_id, document_id)
        return StandardResponse(data=[services.paragraph_data(item) for item in items])

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_paragraphs_post',
        summary='创建段落',
        request=inputs.ParagraphInput,
        responses=DETAIL,
    )
    def post(self, request, dataset_id, document_id):
        """新段落立即参与检索。"""
        document = get_document(request, dataset_id, document_id)
        data = validated(inputs.ParagraphInput, request.data)
        return StandardResponse(data=services.paragraph_data(services.create_paragraph(document, data, request.user)))


class ParagraphPage(WorkspaceView):
    """按页浏览段落。"""

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_paragraph_page_get',
        summary='段落分页',
        parameters=[*PARAGRAPH_FILTERS, *PAGE_PARAMETERS],
        responses=PAGE,
    )
    def get(self, request, dataset_id, document_id, current_page, page_size):
        """数据库分页后再加载关联问题。"""
        queryset = paragraphs(request, dataset_id, document_id)
        return StandardResponse(data=page(queryset, current_page, page_size, services.paragraph_data))


class ParagraphDetail(WorkspaceView):
    """增量修改、查看和删除单个段落。"""

    @extend_schema(tags=['知识库'], operation_id='dataset_paragraph_detail_get', summary='段落详情', responses=DETAIL)
    def get(self, request, **kwargs):
        """包含已关联的问题。"""
        return StandardResponse(data=services.paragraph_data(get_paragraph(request, **kwargs)))

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_paragraph_detail_put',
        summary='编辑段落',
        request=inputs.ParagraphEdit,
        responses=DETAIL,
    )
    def put(self, request, **kwargs):
        """同时支持单独切换启用状态和替换问题列表。"""
        paragraph = get_paragraph(request, **kwargs)
        data = validated(inputs.ParagraphEdit, request.data)
        paragraph = services.edit_paragraph(paragraph, data, request.user)
        return StandardResponse(data=services.paragraph_data(paragraph))

    @extend_schema(
        tags=['知识库'], operation_id='dataset_paragraph_detail_delete', summary='删除段落', responses=ACTION_RESPONSES
    )
    def delete(self, request, **kwargs):
        """删除后更新父文档的字数。"""
        services.delete_paragraph(get_paragraph(request, **kwargs), request.user)
        return StandardResponse(data=True)


class Problems(WorkspaceView):
    """段落关联问题。"""

    @extend_schema(tags=['知识库'], operation_id='dataset_problems_get', summary='关联问题列表', responses=LIST)
    def get(self, request, **kwargs):
        """只列出当前段落的问题。"""
        paragraph = get_paragraph(request, **kwargs)
        return StandardResponse(data=[services.problem_data(item, paragraph) for item in paragraph.problems.all()])

    @extend_schema(
        tags=['知识库'],
        operation_id='dataset_problems_post',
        summary='添加问题',
        request=inputs.ProblemInput,
        responses=DETAIL,
    )
    def post(self, request, **kwargs):
        """为新问题建立独立索引。"""
        paragraph = get_paragraph(request, **kwargs)
        data = validated(inputs.ProblemInput, request.data)
        problem = services.create_problem(paragraph, data, request.user)
        return StandardResponse(data=services.problem_data(problem, paragraph))


class ProblemDetail(WorkspaceView):
    """按编号删除问题。"""

    @extend_schema(
        tags=['知识库'], operation_id='dataset_problem_detail_delete', summary='删除问题', responses=ACTION_RESPONSES
    )
    def delete(self, request, problem_id, **kwargs):
        """问题删除后不再命中，保留其他问题和原段落。"""
        paragraph = get_paragraph(request, **kwargs)
        batch.association(paragraph, problem_id, request.user, remove=True, cleanup=True)
        return StandardResponse(data=True)


class Associate(WorkspaceView):
    """将已有问题关联到段落。"""

    @extend_schema(tags=['问题库'], summary='关联问题', request=None, responses=ACTION_RESPONSES)
    def put(self, request, problem_id, **kwargs):
        """重复提交不会产生重复索引。"""
        batch.association(get_paragraph(request, **kwargs), problem_id, request.user)
        return StandardResponse(data=True)


class Disassociate(WorkspaceView):
    """解除问题与段落的关联。"""

    @extend_schema(tags=['问题库'], summary='解除问题关联', request=None, responses=ACTION_RESPONSES)
    def put(self, request, problem_id, **kwargs):
        """保留独立的问题库记录。"""
        batch.association(get_paragraph(request, **kwargs), problem_id, request.user, remove=True)
        return StandardResponse(data=True)


def questions(request, dataset_id):
    """列表和分页一次查询每个问题的关联数。"""
    dataset = get_dataset(request, dataset_id)
    rows = dataset.problems.annotate(paragraph_count=Count('paragraphs')).order_by('-created_at', 'pk')
    return filtered(request, rows, inputs.ProblemQuery)


class QuestionLibrary(WorkspaceView):
    """知识库独立维护的问题。"""

    @extend_schema(
        tags=['问题库'],
        operation_id='dataset_questions_list',
        summary='列出问题',
        parameters=[inputs.ProblemQuery],
        responses=LIST,
    )
    def get(self, request, dataset_id):
        """按内容过滤，可用于段落编辑器已有问题选择。"""
        return StandardResponse(data=[services.problem_data(item) for item in questions(request, dataset_id)])

    @extend_schema(
        tags=['问题库'],
        summary='添加问题',
        request={'application/json': {'type': 'array', 'items': {'type': 'string', 'maxLength': 256}}},
        responses=LIST,
    )
    def post(self, request, dataset_id):
        """问题可批量创建，暂不关联任何文档与段落。"""
        dataset = get_dataset(request, dataset_id)
        payload = request.data.get('problem_list') if isinstance(request.data, dict) else request.data
        items = validated(inputs.ProblemInput, payload, many=True, allow_empty=False, max_length=500)
        created = batch.create_questions(dataset, items, request.user)
        return StandardResponse(data=[services.problem_data(item) for item in created])


class QuestionPage(WorkspaceView):
    """问题库分页。"""

    @extend_schema(
        tags=['问题库'],
        operation_id='dataset_questions_page',
        summary='分页查询问题',
        parameters=[inputs.ProblemQuery, *PAGE_PARAMETERS],
        responses=PAGE,
    )
    def get(self, request, dataset_id, current_page, page_size):
        """仅序列化当前页。"""
        return StandardResponse(
            data=page(questions(request, dataset_id), current_page, page_size, services.problem_data)
        )


class BatchQuestions(WorkspaceView):
    """问题库批量删除与关联。"""

    @extend_schema(
        tags=['问题库'], summary='批量关联分段', request=inputs.BatchAssociation, responses=ACTION_RESPONSES
    )
    def post(self, request, dataset_id):
        """复用所选问题，关联到每个已校验的分段。"""
        dataset = get_dataset(request, dataset_id)
        processing.associate_many(dataset, validated(inputs.BatchAssociation, request.data), request.user)
        return StandardResponse(data=True)

    @extend_schema(tags=['问题库'], summary='批量删除问题', request=ID_ARRAY, responses=ACTION_RESPONSES)
    def delete(self, request, dataset_id):
        """同时清理问题关联和对应向量。"""
        dataset = get_dataset(request, dataset_id)
        payload = request.data.get('problem_id_list', request.data) if isinstance(request.data, dict) else request.data
        batch.delete_rows(dataset.problems.all(), validated(inputs.BatchInput, payload)['id_list'])
        return StandardResponse(data=True)


class QuestionDetail(WorkspaceView):
    """单个问题管理。"""

    @extend_schema(tags=['问题库'], operation_id='dataset_question_detail', summary='问题详情', responses=DETAIL)
    def get(self, request, dataset_id, problem_id):
        """返回当前问题及其关联数量。"""
        item = get_object_or_404(questions(request, dataset_id), pk=problem_id)
        return StandardResponse(data=services.problem_data(item))

    @extend_schema(tags=['问题库'], summary='编辑问题', request=inputs.ProblemInput, responses=DETAIL)
    def put(self, request, dataset_id, problem_id):
        """修改对所有关联段落生效。"""
        dataset = get_dataset(request, dataset_id)
        data = validated(inputs.ProblemInput, request.data)
        return StandardResponse(
            data=services.problem_data(batch.edit_question(dataset, problem_id, data, request.user))
        )

    @extend_schema(tags=['问题库'], summary='删除问题', responses=ACTION_RESPONSES)
    def delete(self, request, dataset_id, problem_id):
        """保留关联的段落及其正文索引。"""
        dataset = get_dataset(request, dataset_id)
        get_object_or_404(dataset.problems, pk=problem_id).delete()
        return StandardResponse(data=True)


class QuestionParagraphs(WorkspaceView):
    """问题关联的段落列表。"""

    @extend_schema(tags=['问题库'], summary='列出问题关联的段落', responses=LIST)
    def get(self, request, dataset_id, problem_id):
        """预加载文档及问题，避免每个段落重复查询。"""
        dataset = get_dataset(request, dataset_id)
        problem = get_object_or_404(dataset.problems, pk=problem_id)
        rows = problem.paragraphs.filter(dataset=dataset).select_related('document').prefetch_related('problems')
        return StandardResponse(
            data=[
                {**services.paragraph_data(item), 'document_name': item.document.name, 'dataset_name': dataset.name}
                for item in rows
            ]
        )


class UploadImage(WorkspaceView):
    """管理端上传正文插图或应用图标。"""

    parser_classes = [MultiPartParser]

    @extend_schema(tags=['图片'], summary='上传图片', request=inputs.ImageInput, responses=inputs.ImageResult)
    def post(self, request):
        """返回可以直接插入 Markdown 的相对地址。"""
        upload = validated(inputs.ImageInput, request.data)['file']
        return StandardResponse(data=save_image(upload, request.user))


class ReadImage(APIView):
    """允许公开聊天页、浏览器图片元素读取经校验的图片。"""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(tags=['图片'], summary='读取图片', auth=[], responses={(200, 'image/*'): OpenApiTypes.BINARY})
    def get(self, request, image_id):
        """只提供已通过格式校验的二进制内容。"""
        image = get_object_or_404(Image, pk=image_id)
        return HttpResponse(
            bytes(image.image), content_type=image.content_type, headers={'X-Content-Type-Options': 'nosniff'}
        )
