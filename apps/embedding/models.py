"""保存可在 PostgreSQL 和 SQLite 上复用的稀疏向量。"""

import uuid

from django.db import models

from apps.dataset.models import Paragraph
from apps.dataset.models import Problem
from core.models import BaseModel


class SearchMode(models.TextChoices):
    """命中测试与应用问答共用的检索方式。"""

    EMBEDDING = 'embedding', '向量检索'
    KEYWORDS = 'keywords', '全文检索'
    BLEND = 'blend', '混合检索'


class SourceType(models.TextChoices):
    """区分命中的问题与正文。"""

    PROBLEM = '0', '问题'
    PARAGRAPH = '1', '段落'


class Embedding(BaseModel):
    """每个段落按来源建立独立索引，同一问题可关联多个段落。"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source_id = models.UUIDField()
    source_type = models.CharField(max_length=1, choices=SourceType.choices)
    paragraph = models.ForeignKey(Paragraph, on_delete=models.CASCADE, related_name='embeddings')
    problem = models.ForeignKey(Problem, on_delete=models.CASCADE, null=True, blank=True, related_name='embeddings')
    embedding = models.JSONField(default=dict)
    search_terms = models.TextField(default='', editable=False)

    class Meta:
        """同一问题可关联多个段落，每个来源与段落组合只建一份索引。"""

        db_table = 'embedding'
        constraints = [
            models.UniqueConstraint(fields=('source_type', 'source_id', 'paragraph'), name='embedding_source_unique'),
        ]
