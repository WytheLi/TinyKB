"""应用配置、访问凭证和对话日志。"""

from secrets import token_urlsafe
from uuid import uuid4

from django.conf import settings
from django.db import models

from core.models import BaseModel


def new_access_token():
    """生成可直接放入公开访问链接的随机标识。"""
    return token_urlsafe(24)


def new_api_key():
    """保留应用密钥的类型前缀，避免与用户登录令牌混用。"""
    return 'application-' + token_urlsafe(32)


def default_dataset_setting():
    """每个应用独立持有检索参数，避免 JSON 字段共享可变对象。"""
    return {
        'top_n': 3,
        'similarity': 0.6,
        'max_paragraph_char_number': 5000,
        'search_mode': 'embedding',
        'no_references_setting': {'status': 'ai_questioning', 'value': '{question}'},
    }


def default_model_setting():
    """提示词只替换明确约定的两个变量，避免破坏用户示例中的 JSON。"""
    return {
        'prompt': '已知信息：\n{data}\n回答要求：\n'
        '请基于资料使用与问题相同的语言回答，不要提及 <data> 标签。'
        '未找到相关信息时请说明并建议咨询技术支持或查阅官方文档。'
        '使用 Markdown 排版，完整保留相关图片、链接和代码。\n问题：\n{question}',
        'reasoning_content_enable': False,
        'reasoning_content_start': '<think>',
        'reasoning_content_end': '</think>',
    }


class ApplicationEntity(BaseModel):
    """应用及其关联记录都使用与用户主键无关的 UUID。"""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)

    class Meta:
        """只向子类提供字段。"""

        abstract = True


class Application(ApplicationEntity):
    """问答应用，可以绑定模型和多个知识库。"""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    folder = models.ForeignKey('setting.Folder', null=True, blank=True, on_delete=models.SET_NULL)
    name = models.CharField(max_length=128)
    desc = models.CharField(max_length=512, default='', blank=True)
    icon = models.CharField(max_length=256, default='', blank=True)
    dataset_setting = models.JSONField(default=default_dataset_setting)
    model_setting = models.JSONField(default=default_model_setting)
    problem_optimization = models.BooleanField(default=False)
    prologue = models.CharField(max_length=40960, default='', blank=True)
    type = models.CharField(max_length=16, choices=[('SIMPLE', '简易'), ('WORK_FLOW', '工作流')], default='SIMPLE')
    # 设计器只编辑草稿。对外调用从最后一次发布的版本中读取流程。
    work_flow = models.JSONField(default=dict, blank=True)
    model_params_setting = models.JSONField(default=dict, blank=True)
    problem_optimization_prompt = models.TextField(default='', blank=True)
    tts_model = models.ForeignKey(
        'setting.Model', on_delete=models.SET_NULL, null=True, blank=True, related_name='tts_apps'
    )
    stt_model = models.ForeignKey(
        'setting.Model', on_delete=models.SET_NULL, null=True, blank=True, related_name='stt_apps'
    )
    tts_model_params_setting = models.JSONField(default=dict, blank=True)
    stt_model_enable = models.BooleanField(default=False)
    tts_model_enable = models.BooleanField(default=False)
    tts_type = models.CharField(max_length=20, default='BROWSER')
    tts_autoplay = models.BooleanField(default=False)
    stt_autosend = models.BooleanField(default=False)
    file_upload_enable = models.BooleanField(default=False)
    file_upload_setting = models.JSONField(default=dict, blank=True)
    clean_time = models.PositiveIntegerField(default=180)
    example = models.JSONField(default=list, blank=True)
    dialogue_number = models.PositiveSmallIntegerField(default=0)
    model = models.ForeignKey('setting.Model', on_delete=models.SET_NULL, null=True, blank=True)
    datasets = models.ManyToManyField(
        'dataset.Dataset', through='ApplicationDatasetMapping', related_name='applications', blank=True
    )

    class Meta:
        """默认按创建时间展示最近应用。"""

        db_table = 'application'
        ordering = ['-created_at', 'id']


class WorkFlowVersion(ApplicationEntity):
    """发布时保存完整节点图及发布人快照，后续只允许更名。"""

    application = models.ForeignKey(Application, on_delete=models.CASCADE, related_name='versions')
    name = models.CharField(max_length=128)
    publish_user_name = models.CharField(max_length=150)
    work_flow = models.JSONField()
    # 原有版本只有画布。新版本另存可恢复的应用参数，不复制 API 密钥及授权信息。
    snapshot = models.JSONField(default=dict, blank=True)

    class Meta:
        """最新发布的快照优先，改名不会改变生效顺序。"""

        db_table = 'application_work_flow_version'
        ordering = ['-created_at', '-id']
        indexes = [models.Index(fields=['application', '-created_at'], name='flow_latest_idx')]


class ApplicationDatasetMapping(ApplicationEntity):
    """同一知识库在单个应用中只关联一次。"""

    application = models.ForeignKey(Application, on_delete=models.CASCADE)
    dataset = models.ForeignKey('dataset.Dataset', on_delete=models.CASCADE)

    class Meta:
        """约束批量更新产生的重复关系。"""

        db_table = 'application_dataset_mapping'
        constraints = [models.UniqueConstraint(fields=['application', 'dataset'], name='unique_app_dataset')]


class ApplicationApiKey(ApplicationEntity):
    """每位应用管理员可为集成调用创建独立的密钥。"""

    application = models.ForeignKey(Application, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    secret_key = models.CharField(max_length=128, default=new_api_key, unique=True)
    is_active = models.BooleanField(default=True)
    allow_cross_domain = models.BooleanField(default=False)
    cross_domain_list = models.JSONField(default=list, blank=True)

    class Meta:
        """列表中最近创建的密钥排在最前。"""

        db_table = 'application_api_key'
        ordering = ['-created_at']


class ApplicationAccessToken(BaseModel):
    """公开访问链接凭证；重置时保留应用关系并更换凭证。"""

    application = models.OneToOneField(Application, primary_key=True, on_delete=models.CASCADE)
    access_token = models.CharField(max_length=128, default=new_access_token, unique=True)
    is_active = models.BooleanField(default=True)
    access_num = models.PositiveIntegerField(default=100)
    white_active = models.BooleanField(default=False)
    white_list = models.JSONField(default=list, blank=True)
    show_source = models.BooleanField(default=False)
    show_history = models.BooleanField(default=True)
    show_exec = models.BooleanField(default=False)
    language = models.CharField(max_length=16, blank=True, default='')
    authentication = models.BooleanField(default=False)
    password_hash = models.CharField(max_length=256, blank=True, default='')

    class Meta:
        """每个应用仅有一条公开访问配置。"""

        db_table = 'application_access_token'


class ApplicationPublicAccessClient(ApplicationEntity):
    """公开访问者独立计费，首次使用日期用于统计新增用户。"""

    application = models.ForeignKey(Application, on_delete=models.CASCADE)
    access_num = models.PositiveIntegerField(default=0)
    intraday_access_num = models.PositiveIntegerField(default=0)
    access_day = models.DateField(null=True)

    class Meta:
        """按应用和创建日期查询访问趋势。"""

        db_table = 'application_public_access_client'
        indexes = [models.Index(fields=['application', 'created_at'], name='app_client_time_idx')]


class Chat(ApplicationEntity):
    """首次回答完成后持久化会话，未使用的会话只占用 Redis。"""

    application = models.ForeignKey(Application, on_delete=models.CASCADE)
    abstract = models.CharField(max_length=1024)
    client_id = models.UUIDField(null=True)
    participant = models.CharField(max_length=96)
    is_deleted = models.BooleanField(default=False)

    class Meta:
        """查询日志时按应用和创建日期筛选。"""

        db_table = 'application_chat'
        ordering = ['-created_at', 'id']
        indexes = [models.Index(fields=['application', 'created_at'], name='chat_app_time_idx')]


class VoteChoices(models.TextChoices):
    """与客户端约定的投票状态。"""

    UN_VOTE = '-1', '未投票'
    STAR = '0', '赞同'
    TRAMPLE = '1', '反对'


class ChatRecord(ApplicationEntity):
    """记录每轮问答、检索来源、反馈与标注，不截断长回答。"""

    chat = models.ForeignKey(Chat, on_delete=models.CASCADE, related_name='records')
    index = models.PositiveIntegerField()
    problem_text = models.TextField(max_length=102400)
    answer_text = models.TextField()
    reasoning_content = models.TextField(default='', blank=True)
    attachments = models.JSONField(default=list, blank=True)
    pending_form = models.JSONField(null=True, blank=True)
    message_tokens = models.PositiveIntegerField(default=0)
    answer_tokens = models.PositiveIntegerField(default=0)
    details = models.JSONField(default=dict, blank=True)
    run_time = models.FloatField(default=0)
    const = models.PositiveIntegerField(default=0)
    vote_status = models.CharField(max_length=2, choices=VoteChoices.choices, default=VoteChoices.UN_VOTE)
    dataset = models.ForeignKey('dataset.Dataset', on_delete=models.SET_NULL, null=True)
    paragraph = models.ForeignKey('dataset.Paragraph', on_delete=models.SET_NULL, null=True)
    source_id = models.UUIDField(null=True)
    source_type = models.CharField(max_length=2, null=True)
    # 用关联表替代数组，段落被删除时自动移除已失效的标注关系。
    improvements = models.ManyToManyField('dataset.Paragraph', related_name='improved_records', blank=True)

    class Meta:
        """会话内部按轮次唯一排序。"""

        db_table = 'application_chat_record'
        ordering = ['index']
        constraints = [models.UniqueConstraint(fields=['chat', 'index'], name='unique_chat_round')]


class ChatFile(ApplicationEntity):
    """附件先绑定签发的会话与参与者，回答成功后再关联持久记录。"""

    chat_id = models.UUIDField(db_index=True)
    participant = models.CharField(max_length=96)
    record = models.ForeignKey(ChatRecord, on_delete=models.CASCADE, null=True, related_name='files')
    name = models.CharField(max_length=255)
    kind = models.CharField(max_length=12)
    content_type = models.CharField(max_length=128)
    size = models.PositiveIntegerField()
    content = models.BinaryField()
    text = models.TextField(blank=True)

    class Meta:
        """正文与二进制仅在发送附件或下载时查询。"""

        db_table = 'application_chat_file'
