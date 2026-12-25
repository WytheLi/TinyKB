"""本地稀疏向量索引和按段落去重的余弦相似度检索。"""

import math
import re
import unicodedata
from collections import Counter
from collections import defaultdict
from heapq import nlargest
from itertools import batched

from django.conf import settings
from django.db import connection
from django.db import transaction
from django.db.models import prefetch_related_objects
from rest_framework.exceptions import ValidationError

from apps.dataset.models import Dataset
from apps.dataset.models import Paragraph
from apps.dataset.models import Status
from apps.setting import providers
from core.exceptions import AppApiException

from . import keywords
from . import semantic
from .models import Embedding
from .models import SearchMode
from .models import SourceType


def vectorize(text):
    """用汉字及相邻字对、英文单词构造单位向量，无需模型下载。"""
    if settings.EMBEDDING_MODEL_NAME:
        return semantic.encode(text)
    words = Counter()
    normalized = unicodedata.normalize('NFKC', text).casefold()
    for token in re.findall(r'[\u3400-\u9fff]+|[^\W_\u3400-\u9fff]+', normalized):
        if '\u3400' <= token[0] <= '\u9fff':
            words.update(token)
            words.update(token[i : i + 2] for i in range(len(token) - 1))
        else:
            words[token] += 1
    # 对高频词采用次线性权重，防止重复词主导整段得分。
    weights = {term: 1 + math.log(count) for term, count in words.items()}
    norm = math.sqrt(sum(value * value for value in weights.values()))
    return {term: round(value / norm, 10) for term, value in weights.items()}


def dense_vector(model, vector):
    """校验并归一化供应商向量。模型标识随向量保存，防止不同模型的空间混用。"""
    try:
        values = [float(x) for x in vector]
        norm = math.hypot(*values)
        if not norm or not math.isfinite(norm):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise AppApiException(502, '向量模型返回了无效向量', 502) from None
    return {'$model': f'{model.pk}:{model.model_name}', '$dense': [value / norm for value in values]}


def batch_index(rows):
    """按知识库绑定的模型分批生成索引，相同问题跨段落共用一次推理。"""
    rows = list(rows)
    datasets = Dataset.objects.filter(pk__in={p.dataset_id for p, _ in rows}).select_related('embedding_mode')
    models = {item.pk: item.embedding_mode for item in datasets}
    grouped = defaultdict(list)
    for paragraph, problems in rows:
        model = models[paragraph.dataset_id]
        entries = grouped[model]
        text = f'{paragraph.title} {paragraph.content}'.strip()
        entries.append(
            (
                text,
                Embedding(
                    source_id=paragraph.pk,
                    source_type=SourceType.PARAGRAPH,
                    paragraph=paragraph,
                    search_terms=keywords.terms(paragraph.content, paragraph.title),
                ),
            )
        )
        for problem in problems:
            entries.append(
                (
                    problem.content,
                    Embedding(
                        source_id=problem.pk,
                        source_type=SourceType.PROBLEM,
                        paragraph=paragraph,
                        problem=problem,
                        search_terms=keywords.terms(problem.content),
                    ),
                )
            )
    for model, entries in grouped.items():
        texts = dict.fromkeys(text for text, _ in entries)
        if model is None:
            encoded = {text: vectorize(text) for text in texts}
        else:
            providers.check_model(model, 'EMBEDDING')
            encoded = {}
            for batch in batched(texts, 32):
                values = providers.embed(model, list(batch))
                if len(values) != len(batch):
                    raise AppApiException(502, '向量模型返回数量与输入不一致', 502)
                for text, vector in zip(batch, values, strict=True):
                    encoded[text] = dense_vector(model, vector)
        for text, entry in entries:
            entry.embedding = encoded[text]
            yield entry


def index_rows(paragraph, problems):
    """兼容单个分段写入入口。"""
    yield from batch_index([(paragraph, problems)])


def query_vector(model, text):
    """仅在实际需要向量检索时调用相应的查询向量接口。"""
    if model is None:
        return vectorize(text)
    providers.check_model(model, 'EMBEDDING')
    return dense_vector(model, providers.embed_query(model, text))


def require_compatible(datasets):
    """同一检索请求只能比较同一向量模型生成的分数。"""
    if hasattr(datasets, 'values_list'):
        ids = datasets.order_by().values_list('embedding_mode_id', flat=True).distinct()[:2]
    else:
        ids = {dataset.embedding_mode_id for dataset in datasets}
    if len(ids) > 1:
        raise ValidationError('关联的知识库需要使用相同的向量模型')


@transaction.atomic
def reindex(paragraphs):
    """在同一事务替换索引并返回实际重建数，跳过选取批次后已删除的段落。"""
    paragraphs = list(paragraphs)
    ids = [paragraph.pk for paragraph in paragraphs]
    if not ids:
        return 0
    # 统一在索引入口预取，既兼容普通段落列表，也不会重复查询已预取的数据。
    prefetch_related_objects(paragraphs, 'problems')
    Embedding.objects.filter(paragraph_id__in=ids).delete()
    for group in batched(paragraphs, 100):
        rows = batch_index((paragraph, paragraph.problems.all()) for paragraph in group)
        Embedding.objects.bulk_create(rows, batch_size=100)
    Paragraph.objects.filter(pk__in=ids).update(status=Status.SUCCESS)
    for paragraph in paragraphs:
        paragraph.status = Status.SUCCESS
    return len(paragraphs)


def hit_data(item, similarity, score):
    """返回段落正文、原始命中来源和排名所需的两种分值。"""
    paragraph = item.paragraph
    return {
        'id': str(paragraph.pk),
        'paragraph_id': str(paragraph.pk),
        'dataset_id': str(paragraph.dataset_id),
        'knowledge_id': str(paragraph.dataset_id),
        'knowledge_name': paragraph.dataset.name,
        'position': paragraph.position + 1,
        'document_id': str(paragraph.document_id),
        'document_name': paragraph.document.name,
        'hit_handling_method': paragraph.document.hit_handling_method,
        'directly_return_similarity': paragraph.document.directly_return_similarity,
        'dataset_name': paragraph.dataset.name,
        'source_id': str(item.source_id),
        'source_type': item.source_type,
        'title': paragraph.title,
        'content': paragraph.content,
        'is_active': paragraph.is_active,
        'status': paragraph.status,
        'hit_num': paragraph.hit_num,
        'star_num': paragraph.star_num,
        'trample_num': paragraph.trample_num,
        'create_time': paragraph.created_at,
        'update_time': paragraph.updated_at,
        'similarity': similarity,
        'comprehensive_score': score,
    }


def search(
    dataset_ids, query_text, top_number=3, similarity=0.0, exclude_paragraph_ids=None, search_mode=SearchMode.EMBEDDING
):
    """在授权范围内对同一来源融合向量与全文得分，然后按段落去重。"""
    mode = SearchMode(search_mode)
    if not dataset_ids or not query_text.strip():
        return []
    query = {} if mode == SearchMode.KEYWORDS else None
    datasets = Dataset.objects.filter(pk__in=dataset_ids)
    if len(dataset_ids) > 1 and mode != SearchMode.KEYWORDS:
        require_compatible(datasets)
    words = set(list(dict.fromkeys(keywords.tokenize(query_text)))[:64]) if mode != SearchMode.EMBEDDING else set()
    if mode == SearchMode.KEYWORDS and not words:
        return []
    candidates = Embedding.objects.filter(
        paragraph__dataset_id__in=dataset_ids, paragraph__is_active=True, paragraph__document__is_active=True
    ).select_related('problem', 'paragraph__document', 'paragraph__dataset__embedding_mode')
    if exclude_paragraph_ids:
        candidates = candidates.exclude(paragraph_id__in=exclude_paragraph_ids)

    if words:
        candidates = keywords.ranked(candidates, words, mode == SearchMode.KEYWORDS)
    if (
        mode == SearchMode.EMBEDDING
        and connection.vendor == 'postgresql'
        and settings.VECTOR_STORE_NAME == 'pg_vector'
    ):
        dataset = datasets.select_related('embedding_mode').first()
        if not dataset:
            return []
        query = query_vector(dataset.embedding_mode, query_text)
        candidates = semantic.matching_vectors(candidates, query, similarity)
    # 数据库按批读取索引，避免所有文档向量同时驻留内存。
    best = {}
    for item in candidates.order_by('source_type', 'id').iterator(chunk_size=100):
        # 非原生向量检索随第一条候选一次加载模型，不对空库发出推理请求。
        if query is None:
            query = query_vector(item.paragraph.dataset.embedding_mode, query_text)
        # 混合模式先相加再判断阈值，避免单路分数较低的相关段落被过早过滤。
        distance = max(0, min(1.0, semantic.cosine(item, query))) if query else 0
        relevance = round(distance + keywords.score(item, words), 10)
        if relevance <= similarity or relevance <= 0:
            continue
        source = item.problem or item.paragraph
        votes = source.star_num - source.trample_num
        score = relevance + votes / (1 + abs(votes))
        previous = best.get(item.paragraph_id)
        if previous is None or score > previous['comprehensive_score']:
            best[item.paragraph_id] = hit_data(item, relevance, score)
    return nlargest(top_number, best.values(), key=lambda row: row['comprehensive_score'])
