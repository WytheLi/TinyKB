"""保存可在 PostgreSQL 和 SQLite 上复用的稀疏向量。"""

import uuid

from django.db import models

from apps.dataset.models import Paragraph
from apps.dataset.models import Problem
from core.models import BaseModel


class SourceType(models.TextChoices):
    """区分命中的问题与正文。"""

    PROBLEM = '0', '问题'
    PARAGRAPH = '1', '段落'


class Embedding(BaseModel):
    """每个来源一个索引，删除正文或关联问题时自动清理。"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source_id = models.UUIDField()
    source_type = models.CharField(max_length=1, choices=SourceType.choices)
    paragraph = models.ForeignKey(Paragraph, on_delete=models.CASCADE, related_name='embeddings')
    problem = models.OneToOneField(Problem, on_delete=models.CASCADE, null=True, blank=True, related_name='embedding')
    embedding = models.JSONField(default=dict)

    class Meta:
        db_table = 'embedding'
        constraints = [
            models.UniqueConstraint(fields=('source_type', 'source_id'), name='embedding_source_unique'),
        ]
