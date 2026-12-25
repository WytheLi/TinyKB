"""知识库、文档、段落和关联问题的持久化模型。"""

import uuid

from django.conf import settings
from django.db import models

from core.models import BaseModel


class Status(models.TextChoices):
    """文档与段落的索引状态。"""

    EMBEDDING = '0', '导入中'
    SUCCESS = '1', '已完成'
    ERROR = '2', '导入失败'
    QUEUED = '3', '排队中'
    GENERATING = '4', '生成问题中'
    CANCELLED = '5', '已取消'


class State(models.TextChoices):
    """独立记录三类任务的执行结果，保留 status 供旧客户端显示最近一次操作。"""

    PENDING = '0', '排队中'
    RUNNING = '1', '执行中'
    SUCCESS = '2', '成功'
    FAILED = '3', '失败'
    CANCELLED = '5', '已取消'
    IGNORED = 'n', '未执行'


class TaskState(models.Model):
    """文档和段落共用的状态，用于按失败、取消等条件选择重试范围。"""

    index_state = models.CharField(max_length=1, choices=State.choices, default=State.SUCCESS)
    generate_state = models.CharField(max_length=1, choices=State.choices, default=State.IGNORED)
    sync_state = models.CharField(max_length=1, choices=State.choices, default=State.IGNORED)

    class Meta:
        """仅将字段合并到业务表。"""

        abstract = True


class Type(models.TextChoices):
    """内容的来源。"""

    BASE = '0', '通用类型'
    WEB = '1', 'Web 站点'


class HitHandlingMethod(models.TextChoices):
    """命中段落后交给模型优化或直接返回原文。"""

    OPTIMIZATION = 'optimization', '模型优化'
    DIRECT = 'directly_return', '直接返回'


class Dataset(BaseModel):
    """保存知识库的所有者和站点同步设置。"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='datasets')
    # 历史知识库继续使用内置向量化方案，配置供应商后由外键保护模型不被误删。
    embedding_mode = models.ForeignKey(
        'setting.Model', on_delete=models.PROTECT, null=True, blank=True, related_name='embedding_datasets'
    )
    folder = models.ForeignKey('setting.Folder', null=True, blank=True, on_delete=models.SET_NULL)
    file_size_limit = models.PositiveSmallIntegerField(default=100)
    file_count_limit = models.PositiveSmallIntegerField(default=50)
    name = models.CharField(max_length=150)
    desc = models.CharField(max_length=256, blank=True, default='')
    type = models.CharField(max_length=1, choices=Type.choices, default=Type.BASE)
    meta = models.JSONField(default=dict, blank=True)

    class Meta:
        """知识库列表优先展示最近创建的记录。"""

        db_table = 'dataset'
        ordering = ('-created_at', 'id')


class DocumentSource(BaseModel):
    """保存导入时的私有原件，表格的多个工作表共享原件，不通过公共附件接口提供下载。"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    file_name = models.CharField(max_length=256)
    size = models.PositiveBigIntegerField()
    content = models.BinaryField()


class Document(BaseModel, TaskState):
    """保存文件或网页及其正文总字数。"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dataset = models.ForeignKey(Dataset, on_delete=models.CASCADE, related_name='documents')
    name = models.CharField(max_length=150)
    source_file = models.ForeignKey(DocumentSource, on_delete=models.PROTECT, null=True, related_name='documents')
    task_id = models.UUIDField(null=True, editable=False)
    hit_handling_method = models.CharField(
        max_length=20, choices=HitHandlingMethod.choices, default=HitHandlingMethod.OPTIMIZATION
    )
    directly_return_similarity = models.FloatField(default=0.9)
    char_length = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=1, choices=Status.choices, default=Status.QUEUED)
    is_active = models.BooleanField(default=True)
    type = models.CharField(max_length=1, choices=Type.choices, default=Type.BASE)
    meta = models.JSONField(default=dict, blank=True)

    class Meta:
        """文档分页以主键区分同一时间导入的文档。"""

        db_table = 'document'
        ordering = ('-created_at', 'id')


class Source(BaseModel):
    """共享知识库外键、命中计数和用户反馈。"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dataset = models.ForeignKey(Dataset, on_delete=models.CASCADE, related_name='%(class)ss')
    hit_num = models.PositiveIntegerField(default=0)
    star_num = models.PositiveIntegerField(default=0)
    trample_num = models.PositiveIntegerField(default=0)

    class Meta:
        """命中和反馈计数由具体来源表存储。"""

        abstract = True


class Paragraph(Source, TaskState):
    """段落是检索结果和问答引用的单位。"""

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='%(class)ss')
    problems = models.ManyToManyField('Problem', through='ProblemParagraphMapping', related_name='paragraphs')
    # 批量导入的多行可能有相同创建时间，保留原始顺序便于预览和再次导出。
    position = models.PositiveIntegerField(default=0)
    content = models.CharField(max_length=102400)
    title = models.CharField(max_length=256, default='', blank=True)
    status = models.CharField(max_length=1, choices=Status.choices, default=Status.EMBEDDING)
    is_active = models.BooleanField(default=True)

    class Meta:
        """按导入顺序展示文档分段。"""

        db_table = 'paragraph'
        ordering = ('position', 'created_at', 'id')
        indexes = [models.Index(fields=['document', 'position'], name='paragraph_doc_position_idx')]


class Problem(Source):
    """问题按知识库去重，可以暂不关联任何段落。"""

    content = models.CharField(max_length=256)

    class Meta:
        """同一知识库中相同内容的问题只保留一条。"""

        db_table = 'problem'
        ordering = ('created_at', 'id')
        constraints = [models.UniqueConstraint(fields=('dataset', 'content'), name='dataset_problem_unique')]


class ProblemParagraphMapping(BaseModel):
    """段落与问题的多对多关系，所属文档和知识库直接从段落读取。"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    paragraph = models.ForeignKey(Paragraph, on_delete=models.CASCADE)
    problem = models.ForeignKey(Problem, on_delete=models.CASCADE)

    class Meta:
        """防止同一段落重复关联问题。"""

        db_table = 'problem_paragraph_mapping'
        constraints = [models.UniqueConstraint(fields=('paragraph', 'problem'), name='paragraph_problem_unique')]


class Image(BaseModel):
    """保存可由阅读页面直接引用的图片及校验后的媒体类型。"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    image = models.BinaryField()
    image_name = models.CharField(max_length=256)
    content_type = models.CharField(max_length=32)

    class Meta:
        """图片与文档正文分别存储。"""

        db_table = 'dataset_image'


class File(BaseModel):
    """存储工作流上传的附件及语音，使用跨数据库兼容的二进制列。"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    file_name = models.CharField(max_length=256)
    # 旧版上传没有来源，保留原有访问期限。新附件可按资源生命周期或时长清理。
    source_type = models.CharField(max_length=32, blank=True, default='')
    source_id = models.UUIDField(null=True, blank=True)
    content = models.BinaryField()

    class Meta:
        """与知识库文档和插图使用独立的数据表。"""

        db_table = 'dataset_file'

    def get_byte(self):
        """统一 PostgreSQL 的 memoryview 和 SQLite 的 bytes 返回值。"""
        return bytes(self.content)
