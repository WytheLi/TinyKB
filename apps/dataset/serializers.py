"""数据集操作参数与 OpenAPI 响应。"""

import soupsieve
from drf_spectacular.utils import inline_serializer
from rest_framework import serializers

from core.serializers import SimilarityField
from core.serializers import validated
from core.swagger_schema import ErrorResponse
from core.swagger_schema import StandardResponseSerializer

from .splitting import compile_patterns
from .web import site_url


class DatasetQuery(serializers.Serializer):
    """知识库列表与分页共用名称、描述筛选条件。"""

    name = serializers.CharField(required=False, allow_blank=True, max_length=20)
    desc = serializers.CharField(required=False, allow_blank=True, max_length=256)


class DocumentQuery(serializers.Serializer):
    """文档列表与分页的名称条件。"""

    name = serializers.CharField(required=False, allow_blank=True, max_length=150)


class ParagraphQuery(serializers.Serializer):
    """段落按标题与正文筛选，空值表示不限。"""

    title = serializers.CharField(required=False, allow_blank=True, max_length=256)
    content = serializers.CharField(required=False, allow_blank=True, max_length=4096)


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
    content = serializers.CharField(max_length=4096, trim_whitespace=False)
    problem_list = ProblemInput(many=True, required=False)
    is_active = serializers.BooleanField(required=False)

    def validate_content(self, value):
        """保留代码缩进，拒绝纯空白段落。"""
        if not value.strip():
            raise serializers.ValidationError('段落内容不能为空')
        return value


class ParagraphEdit(ParagraphInput):
    """只放宽正文的必填要求，嵌套问题仍须提供内容。"""

    content = serializers.CharField(max_length=4096, trim_whitespace=False, required=False)


class DocumentInput(serializers.Serializer):
    """创建文档可以同时写入分段预览中的正文。"""

    name = serializers.CharField(max_length=150)
    paragraphs = ParagraphInput(many=True, required=False)


class DocumentEdit(serializers.Serializer):
    """编辑文档仅修改名称及启用状态。"""

    name = serializers.CharField(max_length=150, required=False)
    is_active = serializers.BooleanField(required=False)


class DatasetInfo(serializers.Serializer):
    """两类知识库共用的基础信息。"""

    name = serializers.CharField(max_length=20)
    desc = serializers.CharField(max_length=256, required=False, allow_blank=True, default='')


class DatasetInput(DatasetInfo):
    """允许初始化空知识库，或一次导入多个文档。"""

    documents = DocumentInput(many=True, required=False)


class DatasetEdit(serializers.Serializer):
    """管理者可以更新描述、站点参数与应用关联。"""

    name = serializers.CharField(max_length=20, required=False)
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


class WebInput(DatasetInfo):
    """站点入口由抓取器统一校验网络可达范围。"""

    url = serializers.CharField(max_length=2048, validators=[site_url])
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


class SyncInput(serializers.Serializer):
    """支持覆盖同步及全量同步。"""

    sync_type = serializers.ChoiceField(choices=('replace', 'complete'))


class DatasetHitInput(serializers.Serializer):
    """限定命中测试的候选数量和最低分。"""

    query_text = serializers.CharField(max_length=4096)
    top_number = serializers.IntegerField(min_value=1, max_value=10)
    similarity = SimilarityField()


class SplitInput(serializers.Serializer):
    """从 multipart 接受重复的文件和分段规则字段。"""

    file = serializers.ListField(child=serializers.FileField(allow_empty_file=True), allow_empty=False)
    patterns = serializers.ListField(
        child=serializers.CharField(max_length=512, trim_whitespace=False), max_length=30, required=False
    )
    with_filter = serializers.BooleanField(required=False, default=False)
    limit = serializers.IntegerField(required=False, default=4096, min_value=50, max_value=4096)

    def validate_file(self, uploads):
        """先核验整批文件，超限时不读取任何文件内容。"""
        if any(upload.size > 10 * 1024 * 1024 for upload in uploads):
            raise serializers.ValidationError('单个文件不得超过 10 MB')
        return uploads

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
