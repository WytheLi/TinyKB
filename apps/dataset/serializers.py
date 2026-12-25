"""数据集操作参数与 OpenAPI 响应。"""

import soupsieve
from django.conf import settings
from drf_spectacular.utils import inline_serializer
from rest_framework import serializers

from apps.embedding.serializers import SearchInput
from apps.setting.folders import FolderField
from core.serializers import SimilarityField
from core.serializers import validated
from core.swagger_schema import ErrorResponse
from core.swagger_schema import StandardResponseSerializer

from .files import LIFETIMES
from .files import SOURCES
from .models import HitHandlingMethod
from .models import State
from .models import Status
from .splitting import compile_patterns
from .web import site_url


class DatasetQuery(serializers.Serializer):
    """知识库列表与分页共用名称、描述筛选条件。"""

    folder_id = FolderField()
    create_user = serializers.IntegerField(required=False, min_value=1)
    name = serializers.CharField(required=False, allow_blank=True, max_length=64)
    desc = serializers.CharField(required=False, allow_blank=True, max_length=256)


class DocumentQuery(serializers.Serializer):
    """文档列表与分页支持按处理状态、是否启用、文档名称和命中类型筛选。"""

    status = serializers.ChoiceField(choices=[*Status.values, State.IGNORED], required=False, allow_blank=True)
    task_type = serializers.ChoiceField(choices=(1, 2, 3), required=False)
    order_by = serializers.ChoiceField(
        choices=[
            prefix + key
            for key in ('create_time', 'update_time', 'char_length', 'paragraph_count', 'name')
            for prefix in ('', '-')
        ],
        required=False,
        allow_blank=True,
    )
    # GET 查询未携带此参数时不受 HTML 表单隐式 False 的影响。
    is_active = serializers.BooleanField(required=False, allow_null=True)

    hit_handling_method = serializers.ChoiceField(choices=HitHandlingMethod.choices, required=False, allow_blank=True)

    name = serializers.CharField(required=False, allow_blank=True, max_length=150)


class ParagraphQuery(serializers.Serializer):
    """段落按标题与正文筛选，空值表示不限。"""

    title = serializers.CharField(required=False, allow_blank=True, max_length=256)
    content = serializers.CharField(required=False, allow_blank=True, max_length=102400)


class ProblemInput(serializers.Serializer):
    """已有问题携带编号，导入新问题仅需内容。"""

    id = serializers.UUIDField(required=False, allow_null=True)
    content = serializers.CharField(max_length=256)

    def to_internal_value(self, data):
        """兼容简写的问题字符串。"""
        return super().to_internal_value({'content': data} if isinstance(data, str) else data)


class ParagraphInput(serializers.Serializer):
    """导入及更新时复用相同的正文与问题校验。"""

    title = serializers.CharField(max_length=256, required=False, allow_null=True, allow_blank=True)
    content = serializers.CharField(max_length=102400, trim_whitespace=False)
    problem_list = ProblemInput(many=True, required=False)
    is_active = serializers.BooleanField(required=False)

    def validate_content(self, value):
        """保留代码缩进，拒绝纯空白段落。"""
        if not value.strip():
            raise serializers.ValidationError('段落内容不能为空')
        return value


class ParagraphEdit(ParagraphInput):
    """只放宽正文的必填要求，嵌套问题仍须提供内容。"""

    content = serializers.CharField(max_length=102400, trim_whitespace=False, required=False)


class HitSettings(serializers.Serializer):
    """综合得分包含反馈加权，直接回答阈值允许设置到 2。"""

    hit_handling_method = serializers.ChoiceField(choices=HitHandlingMethod.choices, required=False)
    directly_return_similarity = SimilarityField(max_value=2, required=False)


class DocumentInput(HitSettings):
    """创建文档可以同时写入分段预览中的正文。"""

    name = serializers.CharField(max_length=150)
    paragraphs = ParagraphInput(many=True, required=False)
    source_file_id = serializers.UUIDField(required=False, allow_null=True)


class DocumentEdit(HitSettings):
    """编辑名称、启用状态、网页来源和命中方式。"""

    meta = serializers.DictField(required=False)

    def validate_meta(self, value):
        """调整网页来源时沿用站点校验规则。"""
        return validated(WebMeta, value) if self.context.get('is_web') else value

    name = serializers.CharField(max_length=150, required=False)
    is_active = serializers.BooleanField(required=False)


class DatasetOptions(serializers.Serializer):
    """工作区目录、模型与上传上限，兼容旧版 embedding_mode_id。"""

    folder_id = FolderField()
    file_size_limit = serializers.IntegerField(min_value=1, max_value=1000, required=False)
    file_count_limit = serializers.IntegerField(min_value=1, max_value=1000, required=False)
    embedding_model_id = serializers.UUIDField(required=False, allow_null=True)

    def validate(self, attrs):
        """统一新旧参数，拒绝有歧义的模型选择。"""
        if 'embedding_model_id' in attrs:
            value = attrs.pop('embedding_model_id')
            if attrs.setdefault('embedding_mode_id', value) != value:
                raise serializers.ValidationError('向量模型参数不一致')
        return attrs


class DatasetInfo(DatasetOptions):
    """两类知识库共用的基础信息。"""

    embedding_mode_id = serializers.UUIDField(required=False, allow_null=True)

    name = serializers.CharField(max_length=64)
    desc = serializers.CharField(max_length=256, required=False, allow_blank=True, default='')


class DatasetInput(DatasetInfo):
    """允许初始化空知识库，或一次导入多个文档。"""

    documents = DocumentInput(many=True, required=False)


class DatasetEdit(DatasetOptions):
    """管理者可以更新描述、站点参数与应用关联。"""

    embedding_mode_id = serializers.UUIDField(required=False, allow_null=True)

    name = serializers.CharField(max_length=64, required=False)
    desc = serializers.CharField(max_length=256, required=False, allow_blank=True)
    meta = serializers.DictField(required=False)
    application_id_list = serializers.ListField(child=serializers.UUIDField(), required=False)

    def validate_meta(self, value):
        """只有网页知识库需要校验站点配置。"""
        if self.context.get('is_web'):
            return validated(WebMeta, value)
        return value


def validate_selector(value):
    """在下载网页或保存同步配置之前检查 CSS 选择器语法。"""
    try:
        soupsieve.compile(value)
    except (soupsieve.SelectorSyntaxError, NotImplementedError, ValueError, RecursionError):
        raise serializers.ValidationError('正文选择器无效，请输入有效的 CSS 选择器') from None


class JobOptions(serializers.Serializer):
    """保留默认同步模式，浏览器通过 async 显式选择后台处理。"""

    def get_fields(self):
        """通过字段字典声明与 Python 关键字同名的接口参数。"""
        return {**super().get_fields(), 'async': serializers.BooleanField(default=False)}


class RefreshOptions(JobOptions):
    """兼容原网页刷新，显式要求仅重建索引时禁止覆盖文档内容。"""

    reindex_only = serializers.BooleanField(default=False)


class WebInput(DatasetInfo, JobOptions):
    """站点入口由抓取器统一校验网络可达范围。"""

    url = serializers.CharField(max_length=2048, validators=[site_url], required=False)
    source_url = serializers.CharField(max_length=2048, validators=[site_url], required=False)

    def validate(self, attrs):
        """兼容两个版本的站点入口参数。"""
        attrs = super().validate(attrs)
        if not attrs.setdefault('url', attrs.pop('source_url', None)):
            raise serializers.ValidationError('请输入网页地址')
        return attrs

    selector = serializers.CharField(
        max_length=256, required=False, allow_blank=True, allow_null=True, validators=[validate_selector]
    )


class WebMeta(serializers.Serializer):
    """已保存的来源地址与可选选择器。"""

    source_url = serializers.CharField(max_length=2048)
    selector = serializers.CharField(
        max_length=256, required=False, allow_blank=True, allow_null=True, validators=[validate_selector]
    )

    def validate(self, attrs):
        """与创建网站时保持相同的地址和选择器格式。"""
        attrs['source_url'] = site_url(attrs['source_url'])
        attrs['selector'] = attrs.get('selector') or ''
        return attrs


class WebDocumentsInput(serializers.Serializer):
    """Web 文档只采集显式指定的地址。"""

    source_url_list = serializers.ListField(
        child=serializers.CharField(max_length=2048), allow_empty=False, max_length=100
    )
    selector = serializers.CharField(
        max_length=256, required=False, allow_blank=True, allow_null=True, validators=[validate_selector]
    )

    def validate_source_url_list(self, urls):
        """去掉锚点并执行规范化去重，沿用站点采集上限。"""
        normalized = list(dict.fromkeys(site_url(url) for url in urls))
        if len(normalized) > settings.WEB_SYNC_MAX_PAGES:
            raise serializers.ValidationError(f'每次最多导入 {settings.WEB_SYNC_MAX_PAGES} 个网页')
        return normalized


class ProblemQuery(serializers.Serializer):
    """问题库内容筛选。"""

    content = serializers.CharField(required=False, allow_blank=True, max_length=256)


class BatchInput(serializers.Serializer):
    """兼容文档、段落删除使用的对象和迁移、问题管理使用的编号数组。"""

    id_list = serializers.ListField(child=serializers.UUIDField(), allow_empty=False, max_length=500)

    def to_internal_value(self, data):
        """路径内的资源仍需在事务中检查归属。"""
        return super().to_internal_value({'id_list': data} if isinstance(data, list) else data)


class BatchHitInput(BatchInput, HitSettings):
    """批量设置必须明确指定处理方式。"""

    hit_handling_method = serializers.ChoiceField(choices=HitHandlingMethod.choices)


class ImageInput(serializers.Serializer):
    """图片上传后还会核对实际格式与尺寸。"""

    file = serializers.FileField()


class ImageResult(StandardResponseSerializer):
    """上传成功后返回可引用的图片地址。"""

    data = serializers.CharField()


class SyncInput(JobOptions):
    """支持覆盖同步及全量同步。"""

    sync_type = serializers.ChoiceField(choices=('replace', 'complete'))


class DatasetHitInput(SearchInput):
    """限定命中测试的候选数量和最低分。"""


class UploadLimits(serializers.Serializer):
    """未指定知识库时沿用默认上传上限，分段预览与表格导入复用校验。"""

    def validate_file(self, uploads):
        """在读取文件前检查整批数量和单个大小。"""
        dataset = self.context.get('dataset')
        count = dataset.file_count_limit if dataset else 50
        size = dataset.file_size_limit if dataset else 100
        if len(uploads) > count:
            raise serializers.ValidationError(f'每次最多上传 {count} 个文件')
        if any(upload.size > size * 1024 * 1024 for upload in uploads):
            raise serializers.ValidationError(f'单个文件不得超过 {size} MB')
        return uploads


class SplitInput(UploadLimits):
    """从 multipart 接受重复的文件和分段规则字段。"""

    file = serializers.ListField(
        child=serializers.FileField(allow_empty_file=True), allow_empty=False, max_length=1000
    )
    patterns = serializers.ListField(
        child=serializers.CharField(max_length=512, trim_whitespace=False), max_length=30, required=False
    )
    with_filter = serializers.BooleanField(required=False, default=False)
    limit = serializers.IntegerField(required=False, default=4096, min_value=50, max_value=100000)

    def validate_patterns(self, patterns):
        """在读取文件前检查规则语法，编译结果在本批上传中复用。"""
        return compile_patterns(patterns)


class DatasetResult(StandardResponseSerializer):
    """数据集及其下属实体详情。"""

    data = serializers.DictField()


class DatasetListResult(StandardResponseSerializer):
    """数据集相关列表和预览结果。"""

    data = serializers.ListField(child=serializers.DictField())


class DatasetPageResult(StandardResponseSerializer):
    """各级分页使用同一响应字段。"""

    data = inline_serializer(
        name='DatasetPageData',
        fields={
            'total': serializers.IntegerField(),
            'current': serializers.IntegerField(),
            'size': serializers.IntegerField(),
            'records': serializers.ListField(child=serializers.DictField()),
        },
    )


DETAIL = {200: DatasetResult, 'default': ErrorResponse}
LIST = {200: DatasetListResult, 'default': ErrorResponse}
PAGE = {200: DatasetPageResult, 'default': ErrorResponse}


class SpreadsheetInput(UploadLimits):
    """问答模板和普通表格采用相同的多文件上传约定。"""

    file = serializers.ListField(child=serializers.FileField(), allow_empty=False, max_length=1000)

    def validate_file(self, items):
        """只解析支持的表格格式。"""
        for item in super().validate_file(items):
            if not item.name.lower().endswith(('.csv', '.xls', '.xlsx', '.zip')):
                raise serializers.ValidationError('仅支持 CSV、XLS、XLSX 文件和问答 ZIP 包')
        return items


class QADatasetInput(SpreadsheetInput, DatasetInfo):
    """从问答模板创建知识库时同时校验基础信息。"""


class TemplateQuery(serializers.Serializer):
    """模板下载格式。"""

    type = serializers.ChoiceField(choices=('csv', 'excel'))


class FileInput(serializers.Serializer):
    """工作流附件或音频。"""

    file = serializers.FileField()
    source_type = serializers.ChoiceField(choices=[*SOURCES, *LIFETIMES], required=False)
    source_id = serializers.CharField(max_length=64, required=False, allow_null=True)

    def validate(self, attrs):
        """临时附件忽略占位来源编号，持久附件要求有效的资源主键。"""
        kind = attrs.get('source_type')
        identifier = attrs.pop('source_id', None)
        if kind in SOURCES:
            attrs['source_id'] = serializers.UUIDField().run_validation(identifier)
        elif not kind and identifier:
            raise serializers.ValidationError('请指定附件来源类型')
        return attrs

    def validate_file(self, upload):
        """限制单个附件大小，避免意外写入超大二进制内容。"""
        if upload.size > 100 * 1024 * 1024:
            raise serializers.ValidationError('单个附件不能超过 100 MB')
        return upload


class TaskSelection(serializers.Serializer):
    """只重试选中状态的分段，缺省处理全部。"""

    state_list = serializers.ListField(
        # 旧版在撤销中使用 4，当前实现直接写入 5，兼容旧客户端传来的完整状态集合。
        child=serializers.ChoiceField(choices=[*State.values, '4']),
        required=False,
        allow_empty=False,
    )


class BatchRefresh(BatchInput, TaskSelection):
    """批量重建指定文档内符合状态的分段。"""


class CancelTask(serializers.Serializer):
    """取消指定类型的任务，1 为向量化，2 为生成问题，3 为同步。"""

    type = serializers.IntegerField(min_value=1, max_value=3)


class BatchCancel(BatchInput, CancelTask):
    """整批撤销同种任务。"""


class PositionInput(serializers.Serializer):
    """段落位置从 1 开始。"""

    paragraph_id = serializers.UUIDField()
    new_position = serializers.IntegerField(min_value=1)


class LinkInput(serializers.Serializer):
    """按问题与段落编号建立或解除关联。"""

    paragraph_id = serializers.UUIDField()
    problem_id = serializers.UUIDField()


class GenerateDocuments(TaskSelection):
    """选择对话模型，并将分段正文代入提示词。"""

    document_id_list = serializers.ListField(child=serializers.UUIDField(), allow_empty=False, max_length=500)
    model_id = serializers.UUIDField()
    prompt = serializers.CharField(max_length=65536)

    def validate_prompt(self, prompt):
        """每次生成都应包含当前分段的正文。"""
        if '{data}' not in prompt:
            raise serializers.ValidationError('请在提示词中添加分段内容占位符 {data}')
        return prompt


class GenerateDataset(GenerateDocuments):
    """按任务状态选择全库分段。"""

    document_id_list = None


class GenerateParagraphs(GenerateDocuments):
    """局部生成仅处理指定文档下的选中分段。"""

    document_id_list = None
    paragraph_id_list = serializers.ListField(child=serializers.UUIDField(), allow_empty=False, max_length=500)


class AssociationTarget(serializers.Serializer):
    """批量关联时明确传入每个段落对应的文档。"""

    document_id = serializers.UUIDField()
    paragraph_id = serializers.UUIDField()


class BatchAssociation(serializers.Serializer):
    """多个问题与多个分段建立笛卡尔积，重复的关联保留原编号。"""

    problem_id_list = serializers.ListField(child=serializers.UUIDField(), allow_empty=False, max_length=500)
    paragraph_list = AssociationTarget(many=True, allow_empty=False, max_length=500)

    def validate(self, attrs):
        """限制一次写入的关系数，避免两个大列表造成资源耗尽。"""
        if len(attrs['problem_id_list']) * len(attrs['paragraph_list']) > 10000:
            raise serializers.ValidationError('每次最多添加 10000 条关联，请分批操作')
        return attrs
