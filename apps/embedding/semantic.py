"""使用本地 Sentence Transformers 模型生成单位向量，禁止在请求中自动下载权重。"""

import json
from functools import lru_cache

from django.conf import settings
from django.db import connection
from django.db.models import F
from django.db.models import FloatField
from django.db.models import Func
from django.db.models import Value
from django.db.models.fields.json import KeyTextTransform

from core.exceptions import AppApiException


@lru_cache(maxsize=1)
def encoder(name, directory, device):
    """同一进程只加载一次模型，保留源项目的模型目录和设备配置。"""
    try:
        from sentence_transformers import SentenceTransformer

        return SentenceTransformer(name, cache_folder=directory or None, device=device, local_files_only=True)
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        raise AppApiException(503, '无法加载语义模型，请检查本地权重与 semantic 可选依赖', 503) from exc


def encode(text):
    """向量和模型标识一起持久化，切换模型后不会混用不同的向量空间。"""
    name = settings.EMBEDDING_MODEL_NAME
    model = encoder(name, settings.EMBEDDING_MODEL_PATH, settings.EMBEDDING_DEVICE)
    values = model.encode(text, normalize_embeddings=True, show_progress_bar=False)
    return {'$model': name, '$dense': values.tolist()}


class VectorCosine(Func):
    """在已安装 pgvector 的数据库上将 JSON 向量参数化转换为 vector。"""

    template = '(1 - (%(expressions)s))'
    arg_joiner = '::vector <=> '
    output_field = FloatField()


def matching_vectors(rows, query, threshold):
    """选择相同模型的索引，可按部署配置将余弦计算交给 PostgreSQL。"""
    if '$dense' not in query:
        return rows
    rows = rows.filter(**{'embedding__$model': query['$model']})
    if connection.vendor == 'postgresql' and settings.VECTOR_STORE_NAME == 'pg_vector':
        # 向量值通过参数传递，不拼接用户输入。
        vector = KeyTextTransform('$dense', F('embedding'))
        value = Func(Value(json.dumps(query['$dense'])), template='%(expressions)s::vector')
        return rows.annotate(cosine=VectorCosine(vector, value)).filter(cosine__gt=threshold)
    return rows


def cosine(item, query):
    """本地计算与数据库计算都使用单位向量。"""
    if hasattr(item, 'cosine'):
        return item.cosine
    data = item.embedding
    if '$dense' in query:
        if data.get('$model') != query['$model'] or len(data['$dense']) != len(query['$dense']):
            return 0
        return sum(a * b for a, b in zip(query['$dense'], data['$dense']))
    return sum(weight * data.get(term, 0) for term, weight in query.items())
