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


class Type(models.TextChoices):
    """内容的来源。"""

    BASE = '0', '通用类型'
    WEB = '1', 'Web 站点'


class Dataset(BaseModel):
    """保存知识库的所有者和站点同步设置。"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='datasets')
    name = models.CharField(max_length=150)
    desc = models.CharField(max_length=256, blank=True, default='')
    type = models.CharField(max_length=1, choices=Type.choices, default=Type.BASE)
    meta = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = 'dataset'
        ordering = ('-created_at', 'id')


class Document(BaseModel):
    """保存文件或网页及其正文总字数。"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dataset = models.ForeignKey(Dataset, on_delete=models.CASCADE, related_name='documents')
    name = models.CharField(max_length=150)
    char_length = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=1, choices=Status.choices, default=Status.EMBEDDING)
    is_active = models.BooleanField(default=True)
    type = models.CharField(max_length=1, choices=Type.choices, default=Type.BASE)
    meta = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = 'document'
        ordering = ('-created_at', 'id')


class Source(BaseModel):
    """共享知识库外键、命中计数和用户反馈。"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='%(class)ss')
    dataset = models.ForeignKey(Dataset, on_delete=models.CASCADE, related_name='%(class)ss')
    hit_num = models.PositiveIntegerField(default=0)
    star_num = models.PositiveIntegerField(default=0)
    trample_num = models.PositiveIntegerField(default=0)

    class Meta:
        abstract = True


class Paragraph(Source):
    """段落是检索结果和问答引用的单位。"""

    content = models.CharField(max_length=4096)
    title = models.CharField(max_length=256, default='', blank=True)
    status = models.CharField(max_length=1, choices=Status.choices, default=Status.EMBEDDING)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = 'paragraph'
        ordering = ('created_at', 'id')


class Problem(Source):
    """不同提问方式可以指向同一段落。"""

    paragraph = models.ForeignKey(Paragraph, on_delete=models.CASCADE, related_name='problems')
    content = models.CharField(max_length=256)

    class Meta:
        db_table = 'problem'
        ordering = ('created_at', 'id')
