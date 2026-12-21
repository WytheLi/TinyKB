"""本地稀疏向量索引和按段落去重的余弦相似度检索。"""

import math
import re
import unicodedata
from collections import Counter
from heapq import nlargest

from django.conf import settings
from django.db import transaction
from django.db.models import prefetch_related_objects

from apps.dataset.models import Paragraph
from apps.dataset.models import Status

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


def index_rows(paragraph, problems):
    """正文和每条关联问题分别生成索引，保留实际命中来源。"""
    yield Embedding(
        source_id=paragraph.pk,
        source_type=SourceType.PARAGRAPH,
        paragraph=paragraph,
        embedding=vectorize(f'{paragraph.title} {paragraph.content}'),
        search_terms=keywords.terms(paragraph.content, paragraph.title),
    )
    for problem in problems:
        yield Embedding(
            source_id=problem.pk,
            source_type=SourceType.PROBLEM,
            paragraph=paragraph,
            problem=problem,
            embedding=vectorize(problem.content),
            search_terms=keywords.terms(problem.content),
        )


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
    rows = (entry for paragraph in paragraphs for entry in index_rows(paragraph, paragraph.problems.all()))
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
    query = vectorize(query_text) if mode != SearchMode.KEYWORDS else {}
    words = set(list(dict.fromkeys(keywords.tokenize(query_text)))[:64]) if mode != SearchMode.EMBEDDING else set()
    if not query and not words:
        return []
    candidates = Embedding.objects.filter(
        paragraph__dataset_id__in=dataset_ids, paragraph__is_active=True, paragraph__document__is_active=True
    ).select_related('problem', 'paragraph__document', 'paragraph__dataset')
    if exclude_paragraph_ids:
        candidates = candidates.exclude(paragraph_id__in=exclude_paragraph_ids)

    if words:
        candidates = keywords.ranked(candidates, words, mode == SearchMode.KEYWORDS)
    if mode == SearchMode.EMBEDDING:
        candidates = semantic.matching_vectors(candidates, query, similarity)
    # 数据库按批读取索引，避免所有文档向量同时驻留内存。
    best = {}
    for item in candidates.order_by('source_type', 'id').iterator(chunk_size=100):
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
