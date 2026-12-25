"""应用和会话请求的字段约束，以及对外返回的数据结构。"""

import re
from urllib.parse import urlsplit

from rest_framework import serializers

from apps.embedding.models import SearchMode
from apps.embedding.serializers import SearchInput
from apps.setting.folders import FolderField
from apps.setting.serializers import ModelMetaSerializer
from core.serializers import SimilarityField

from .models import Application
from .models import ApplicationAccessToken
from .models import ApplicationApiKey
from .models import Chat
from .models import ChatRecord
from .models import VoteChoices


class ApplicationModelSerializer(ModelMetaSerializer):
    """应用编辑页只需要模型身份、启停状态和安全的下载进度。"""

    meta = serializers.SerializerMethodField()

    def get_meta(self, model) -> dict:
        """不透传模型配置、供应商报错或本地服务路径。"""
        if model.status == 'ERROR':
            return {'message': '模型下载失败，请联系模型所有者重试'}
        if model.status != 'DOWNLOAD':
            return {}
        layers = model.meta.get('down_model_chunk', [])
        return {
            'down_model_chunk': [
                {key: layer[key] for key in ('digest', 'index', 'progress', 'status') if key in layer}
                for layer in layers
                if isinstance(layer, dict)
            ]
        }

    class Meta(ModelMetaSerializer.Meta):
        """模型凭据和用户信息不属于应用模型列表。"""

        fields = (*ModelMetaSerializer.Meta.fields, 'is_active')


class NoReferences(serializers.Serializer):
    """没有检索到分段时，可询问模型或直接返回预设答案。"""

    status = serializers.ChoiceField(choices=['ai_questioning', 'designated_answer'])
    value = serializers.CharField(max_length=4096)


class RetrievalSettings(serializers.Serializer):
    """应用和临时会话共用的检索参数。"""

    top_n = serializers.IntegerField(min_value=1, max_value=100)
    similarity = SimilarityField(max_value=2)
    max_paragraph_char_number = serializers.IntegerField(min_value=500, max_value=102400)
    search_mode = serializers.ChoiceField(choices=SearchMode.choices)
    no_references_setting = NoReferences()

    def validate(self, attrs):
        """混合检索的总分可达 2，其他检索方式最高为 1。"""
        if attrs.get('search_mode') != 'blend' and attrs.get('similarity', 0) > 1:
            raise serializers.ValidationError('当前检索模式的相似度不能超过 1')
        return attrs


class ModelSettings(serializers.Serializer):
    """保留用户提示词中的换行和自定义格式。"""

    prompt = serializers.CharField(max_length=102400)
    system = serializers.CharField(max_length=102400, required=False, allow_blank=True)
    no_references_prompt = serializers.CharField(max_length=102400, required=False, allow_blank=True)

    reasoning_content_enable = serializers.BooleanField(required=False)
    reasoning_content_start = serializers.CharField(required=False, max_length=64)
    reasoning_content_end = serializers.CharField(required=False, max_length=64)


class UploadSettings(serializers.Serializer):
    """校验单轮附件数量、单件体积和受支持的格式。"""

    maxFiles = serializers.IntegerField(min_value=1, max_value=10, default=3)
    fileLimit = serializers.IntegerField(min_value=1, max_value=50, default=50)
    document = serializers.BooleanField(default=True)
    image = serializers.BooleanField(default=False)
    audio = serializers.BooleanField(default=False)
    video = serializers.BooleanField(default=False)
    other = serializers.BooleanField(default=False)
    otherExtensions = serializers.ListField(
        child=serializers.RegexField(r'^\.?[a-zA-Z0-9]{1,16}$'), default=list, max_length=50
    )


class SourceInput(serializers.Serializer):
    """临时会话与持久应用共用的数据源配置。"""

    model_id = serializers.UUIDField(required=False, allow_null=True)
    file_upload_enable = serializers.BooleanField(required=False)
    file_upload_setting = UploadSettings(required=False)
    dataset_id_list = serializers.ListField(child=serializers.UUIDField(), required=False, allow_null=True)
    multiple_rounds_dialogue = serializers.BooleanField(default=False)
    problem_optimization = serializers.BooleanField(default=False)
    dataset_setting = RetrievalSettings(required=False)
    model_setting = ModelSettings(required=False)
    model_params_setting = serializers.DictField(required=False)
    problem_optimization_prompt = serializers.CharField(max_length=102400, required=False, allow_blank=True)
    dialogue_number = serializers.IntegerField(min_value=0, max_value=100, required=False)

    def to_internal_value(self, data):
        """兼容工作区知识库字段，统一使用原检索参数和关联校验。"""
        if isinstance(data, dict):
            aliases = {'knowledge_setting': 'dataset_setting', 'knowledge_id_list': 'dataset_id_list'}
            mapped = {key: data[alias] for alias, key in aliases.items() if alias in data and key not in data}
            if mapped:
                data = {**data, **mapped}
        return super().to_internal_value(data)

    def validate(self, attrs):
        """局部更新只允许省略整项配置，避免写入缺少必要键的 JSON。"""
        for field, serializer in [
            ('dataset_setting', RetrievalSettings),
            ('model_setting', ModelSettings),
            ('file_upload_setting', UploadSettings),
        ]:
            if self.partial and field in attrs:
                config = serializer(data=attrs[field])
                config.is_valid(raise_exception=True)
                attrs[field] = config.validated_data
        return attrs


class PreviewInput(SourceInput):
    """团队管理员调试已有应用时传入应用编号以校验模型归属。"""

    id = serializers.UUIDField(required=False, allow_null=True)


class ApplicationInput(SourceInput):
    """创建或编辑应用时的字段白名单。"""

    name = serializers.CharField(max_length=128)
    desc = serializers.CharField(max_length=512, required=False, allow_blank=True, allow_null=True)
    folder_id = FolderField()
    prologue = serializers.CharField(max_length=40960, required=False, allow_blank=True, allow_null=True)
    type = serializers.ChoiceField(choices=['SIMPLE', 'WORK_FLOW'], required=False)
    work_flow = serializers.DictField(required=False)
    icon = serializers.CharField(max_length=256, required=False, allow_blank=True)
    tts_model_id = serializers.UUIDField(required=False, allow_null=True)
    stt_model_id = serializers.UUIDField(required=False, allow_null=True)
    tts_model_enable = serializers.BooleanField(required=False)
    stt_model_enable = serializers.BooleanField(required=False)
    tts_autoplay = serializers.BooleanField(required=False)
    stt_autosend = serializers.BooleanField(required=False)
    tts_type = serializers.ChoiceField(choices=['BROWSER', 'TTS'], required=False)
    tts_model_params_setting = serializers.DictField(required=False)
    clean_time = serializers.IntegerField(min_value=0, max_value=36500, required=False)
    example = serializers.ListField(
        child=serializers.CharField(max_length=256, allow_blank=True), required=False, allow_null=True
    )


class ApplicationQuery(serializers.Serializer):
    """应用名称、描述均支持部分匹配。"""

    folder_id = FolderField()
    user_id = serializers.IntegerField(min_value=1, required=False)
    create_user = serializers.IntegerField(min_value=1, required=False)
    name = serializers.CharField(max_length=128, required=False, allow_blank=True)
    desc = serializers.CharField(max_length=128, required=False, allow_blank=True)
    type = serializers.ChoiceField(choices=['SIMPLE', 'WORK_FLOW'], required=False)


class HitInput(SearchInput):
    """命中测试与知识库问答共用检索服务。"""

    top_number = serializers.IntegerField(min_value=1, max_value=100, default=3)
    similarity = SimilarityField(max_value=2, default=0)


class OriginField(serializers.CharField):
    """只允许带协议的 HTTP 源地址，不允许路径、用户信息和响应头分隔符。"""

    def to_internal_value(self, data):
        """按浏览器 Origin 的格式保存协议、主机和非默认端口。"""
        origin = super().to_internal_value(data)
        if not re.fullmatch(r'https?://(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])(?::\d{1,5})?/?', origin):
            raise serializers.ValidationError('请填写完整的源地址，如 https://example.com')
        try:
            url = urlsplit(origin)
            port = url.port
        except ValueError as exc:
            raise serializers.ValidationError('源地址无效') from exc
        host = url.hostname
        if ':' in host:
            host = f'[{host}]'
        if port is not None and port != {'http': 80, 'https': 443}[url.scheme]:
            host += f':{port}'
        return f'{url.scheme}://{host}'


class EmbedQuery(serializers.Serializer):
    """兼容已有嵌入代码的域名与协议参数，实际地址取自脚本来源。"""

    token = serializers.RegexField(r'^[a-zA-Z0-9_-]+$', max_length=128)
    protocol = serializers.ChoiceField(choices=['http', 'https'], required=False)
    host = serializers.CharField(max_length=256, required=False)


class IconInput(serializers.Serializer):
    """图片内容和大小由公共图片保存服务统一校验。"""

    file = serializers.FileField()


class KeyInput(serializers.Serializer):
    """每个密钥拥有独立的跨域策略。"""

    is_active = serializers.BooleanField(required=False)
    allow_cross_domain = serializers.BooleanField(required=False)
    cross_domain_list = serializers.ListField(child=OriginField(max_length=256), max_length=100, required=False)


class AccessPassword(serializers.Serializer):
    """兼容原接口的嵌套密码格式。"""

    type = serializers.ChoiceField(choices=['password'], default='password')
    value = serializers.CharField(max_length=128, write_only=True, trim_whitespace=False)


class LinkInput(serializers.Serializer):
    """独立控制公开链接的启停和重置。"""

    is_active = serializers.BooleanField(required=False)
    access_token_reset = serializers.BooleanField(default=False)
    access_num = serializers.IntegerField(min_value=0, max_value=10000, required=False)
    white_active = serializers.BooleanField(required=False)
    white_list = serializers.ListField(child=OriginField(max_length=256), max_length=100, required=False)
    show_source = serializers.BooleanField(required=False)
    show_history = serializers.BooleanField(required=False)
    show_exec = serializers.BooleanField(required=False)
    language = serializers.RegexField(r'^[a-zA-Z]{2,3}([-_][a-zA-Z]{2,8})?$', required=False, allow_blank=True)
    authentication = serializers.BooleanField(required=False)
    password = serializers.CharField(
        min_length=4, max_length=128, required=False, write_only=True, trim_whitespace=False
    )
    authentication_value = serializers.CharField(
        min_length=4, max_length=128, required=False, write_only=True, trim_whitespace=False, source='password'
    )


class LinkQuery(serializers.Serializer):
    """公开访问的链接标识。"""

    access_token = serializers.CharField(max_length=128)


class ExchangeInput(LinkQuery):
    """口令与验证码仅通过请求体发送。"""

    password = serializers.CharField(
        max_length=128, required=False, allow_blank=True, trim_whitespace=False, write_only=True
    )
    authentication_value = AccessPassword(required=False, allow_null=True, write_only=True)
    captcha = serializers.CharField(required=False, write_only=True, max_length=8)
    captcha_id = serializers.UUIDField(required=False, write_only=True)


class LogQuery(serializers.Serializer):
    """按摘要和最近天数查找日志。"""

    abstract = serializers.CharField(max_length=256, required=False, allow_blank=True)
    history_day = serializers.IntegerField(min_value=1, max_value=36500, default=7)
    start_time = serializers.DateTimeField(required=False)
    end_time = serializers.DateTimeField(required=False)
    select_ids = serializers.ListField(child=serializers.UUIDField(), required=False, max_length=10000)
    min_star = serializers.IntegerField(min_value=0, required=False)
    min_trample = serializers.IntegerField(min_value=0, required=False)
    comparer = serializers.ChoiceField(choices=['and', 'or'], default='and')

    def validate(self, attrs):
        """自定义时间范围需要完整的起点、终点。"""
        start, end = attrs.get('start_time'), attrs.get('end_time')
        if bool(start) != bool(end) or (start and start > end):
            raise serializers.ValidationError('请按顺序填写开始与结束时间')
        return attrs


class StatisticsQuery(serializers.Serializer):
    """按当前时区的自然日查询指标，限制单次趋势数据的长度。"""

    start_time = serializers.DateField()
    end_time = serializers.DateField()

    def validate(self, attrs):
        """校验日期顺序，防止按日补全产生超长响应。"""
        if not 0 <= (attrs['end_time'] - attrs['start_time']).days <= 3660:
            raise serializers.ValidationError('请按顺序选择十年以内的日期区间')
        return attrs


class FileReference(serializers.Serializer):
    """聊天输入仅采信服务端签发的附件编号。"""

    id = serializers.UUIDField()


class MessageInput(serializers.Serializer):
    """每轮会话只接受本次提出的问题。"""

    message = serializers.CharField(max_length=102400)
    form_data = serializers.DictField(required=False, default=dict)
    stream = serializers.BooleanField(default=True)
    re_chat = serializers.BooleanField(required=False)
    chat_record_id = serializers.UUIDField(required=False, allow_null=True)
    node_id = serializers.CharField(max_length=128, required=False, allow_blank=True, allow_null=True)
    runtime_node_id = serializers.CharField(max_length=128, required=False, allow_blank=True, allow_null=True)
    node_data = serializers.DictField(required=False, allow_null=True)
    image_list = FileReference(many=True, max_length=10, required=False)
    document_list = FileReference(many=True, max_length=10, required=False)
    audio_list = FileReference(many=True, max_length=10, required=False)
    video_list = FileReference(many=True, max_length=10, required=False)
    other_list = FileReference(many=True, max_length=10, required=False)


class VoteInput(serializers.Serializer):
    """投票使用兼容历史客户端的字符串值。"""

    vote_status = serializers.ChoiceField(choices=VoteChoices.choices)


class ImproveInput(serializers.Serializer):
    """将人工修订内容添加到已有的知识库文档。"""

    title = serializers.CharField(required=False, allow_blank=True, default='', max_length=256)
    content = serializers.CharField(max_length=102400)
    problem_text = serializers.CharField(max_length=102400, required=False)


class TimestampFields(serializers.Serializer):
    """沿用应用前端的时间字段，内部统一使用公共模型。"""

    create_time = serializers.DateTimeField(source='created_at')
    update_time = serializers.DateTimeField(source='updated_at')


class ProfileSerializer(serializers.ModelSerializer):
    """公开访问只提供聊天界面需要的应用字段。"""

    multiple_rounds_dialogue = serializers.SerializerMethodField()

    def get_multiple_rounds_dialogue(self, obj) -> bool:
        """按实际保留的对话轮次显示开关。"""
        return obj.dialogue_number > 0

    class Meta:
        """不返回模型配置或密钥。"""

        model = Application
        fields = (
            'id',
            'name',
            'desc',
            'prologue',
            'example',
            'multiple_rounds_dialogue',
            'icon',
            'type',
            'tts_model_enable',
            'stt_model_enable',
            'tts_type',
            'tts_autoplay',
            'stt_autosend',
            'file_upload_enable',
            'file_upload_setting',
        )


class ApplicationSerializer(ProfileSerializer, TimestampFields):
    """管理页的应用详情及关联知识库。"""

    dataset_id_list = serializers.PrimaryKeyRelatedField(many=True, read_only=True, source='datasets')
    user_id = serializers.IntegerField(read_only=True)
    model_id = serializers.UUIDField(read_only=True, allow_null=True)
    tts_model_id = serializers.UUIDField(read_only=True, allow_null=True)
    stt_model_id = serializers.UUIDField(read_only=True, allow_null=True)
    is_publish = serializers.SerializerMethodField()
    folder_id = serializers.UUIDField(read_only=True, allow_null=True)

    def to_representation(self, instance):
        """知识库别名直接复用已经过授权过滤和预取的结果。"""
        result = super().to_representation(instance)
        result['knowledge_id_list'] = result['dataset_id_list']
        result['knowledge_setting'] = result['dataset_setting']
        return result

    def get_is_publish(self, obj) -> bool:
        """简易应用保存即可用，工作流以有无已发布版本为准。"""
        if obj.type == 'SIMPLE':
            return True
        return obj.has_version if hasattr(obj, 'has_version') else obj.versions.exists()

    class Meta(ProfileSerializer.Meta):
        """保留应用列表与历史详情接口的字段名。"""

        fields = ProfileSerializer.Meta.fields + (
            'user_id',
            'model_id',
            'user',
            'model',
            'dataset_id_list',
            'folder_id',
            'model_setting',
            'dataset_setting',
            'problem_optimization',
            'dialogue_number',
            'work_flow',
            'model_params_setting',
            'problem_optimization_prompt',
            'tts_model_id',
            'stt_model_id',
            'tts_model_params_setting',
            'clean_time',
            'is_publish',
            'create_time',
            'update_time',
        )


class ApplicationListSerializer(ApplicationSerializer):
    """列表只提供配置摘要，完整画布按需查询详情。"""

    class Meta(ApplicationSerializer.Meta):
        """避免应用列表加载内联脚本和整张画布。"""

        fields = tuple(field for field in ApplicationSerializer.Meta.fields if field != 'work_flow')


class KeySerializer(TimestampFields, serializers.ModelSerializer):
    """密钥管理接口仅列出调用者本人创建的密钥。"""

    application_id = serializers.UUIDField(read_only=True)
    user_id = serializers.IntegerField(read_only=True)

    class Meta:
        """兼容旧客户端的 application 和 user 字段。"""

        model = ApplicationApiKey
        fields = (
            'id',
            'application_id',
            'user_id',
            'application',
            'user',
            'secret_key',
            'allow_cross_domain',
            'cross_domain_list',
            'is_active',
            'create_time',
            'update_time',
        )


class LinkSerializer(serializers.ModelSerializer):
    """公开访问设置。"""

    application_id = serializers.UUIDField(read_only=True)

    class Meta:
        """不返回审计或账户字段。"""

        model = ApplicationAccessToken
        fields = (
            'application_id',
            'access_token',
            'is_active',
            'access_num',
            'white_list',
            'white_active',
            'show_source',
            'show_history',
            'show_exec',
            'language',
            'authentication',
        )


class ChatSerializer(TimestampFields, serializers.ModelSerializer):
    """对话列表和汇总数据。"""

    application_id = serializers.UUIDField(read_only=True)
    chat_record_count = serializers.IntegerField()
    star_num = serializers.IntegerField()
    trample_num = serializers.IntegerField()
    mark_sum = serializers.IntegerField()

    class Meta:
        """不包含用户或临时会话凭证。"""

        model = Chat
        fields = (
            'id',
            'application_id',
            'abstract',
            'chat_record_count',
            'star_num',
            'trample_num',
            'mark_sum',
            'create_time',
            'update_time',
        )


def public_execution(details):
    """公开执行详情只含节点标签、耗时与用量，绝不公开脚本参数、模型提示或来源内容。"""
    fields = ('type', 'name', 'step_name', 'run_time', 'message_tokens', 'answer_tokens')
    return {
        key: {name: step[name] for name in fields if name in step}
        for key, step in details.items()
        if isinstance(step, dict)
    }


class RecordSerializer(TimestampFields, serializers.ModelSerializer):
    """按轮次输出问答、来源、投票及标注信息。"""

    chat_id = serializers.UUIDField(read_only=True)
    dataset_id = serializers.UUIDField(read_only=True, allow_null=True)
    paragraph_id = serializers.UUIDField(read_only=True, allow_null=True)
    improve_paragraph_id_list = serializers.PrimaryKeyRelatedField(source='improvements', many=True, read_only=True)
    paragraph_list = serializers.ListField(source='details.search_step.paragraph_list', default=list)
    padding_problem_text = serializers.CharField(source='details.problem_padding.padding_problem_text', default=None)
    dataset_list = serializers.SerializerMethodField()
    execution_details = serializers.SerializerMethodField()
    form_data = serializers.SerializerMethodField()

    def get_execution_details(self, obj) -> dict:
        """访问者仅查看公开的步骤元数据。"""
        if getattr(self.context.get('auth'), 'public', False):
            return public_execution(obj.details)
        return obj.details

    def get_form_data(self, obj) -> dict:
        """从原始会话的开始节点还原表单，避免按后来发布的版本解释旧参数。"""
        for step in obj.details.values():
            if isinstance(step, dict) and step.get('type') == 'start-node':
                return step.get('form_data', {})
        return {}

    def get_fields(self):
        """访客只能取得公开展示所需字段，不能查看提示词、全局变量或调试输出。"""
        fields = super().get_fields()
        auth = self.context.get('auth')
        if getattr(auth, 'public', False):
            if not auth.link.show_exec:
                fields.pop('execution_details', None)
            for key in ['padding_problem_text', 'improve_paragraph_id_list']:
                fields.pop(key, None)
            if not auth.link.show_source:
                for key in [
                    'paragraph_list',
                    'dataset_list',
                    'paragraph_id',
                    'dataset_id',
                    'paragraph',
                    'dataset',
                    'source_id',
                    'source_type',
                ]:
                    fields.pop(key, None)
        return fields

    def get_dataset_list(self, obj) -> list[dict]:
        """聚合引用的知识库，返回当时的名称，即使原段落已经删除。"""
        names = {
            item['dataset_id']: item.get('dataset_name', '')
            for item in obj.details.get('search_step', {}).get('paragraph_list', [])
        }
        return [{'id': key, 'name': value} for key, value in names.items()]

    class Meta:
        """提供原始外键和明确的 ID 字段。"""

        model = ChatRecord
        fields = (
            'id',
            'chat',
            'chat_id',
            'index',
            'vote_status',
            'dataset',
            'dataset_id',
            'paragraph',
            'paragraph_id',
            'source_id',
            'source_type',
            'message_tokens',
            'answer_tokens',
            'const',
            'run_time',
            'padding_problem_text',
            'dataset_list',
            'paragraph_list',
            'problem_text',
            'answer_text',
            'attachments',
            'pending_form',
            'reasoning_content',
            'improve_paragraph_id_list',
            'form_data',
            'execution_details',
            'create_time',
            'update_time',
        )
