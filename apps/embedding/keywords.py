"""中文全文检索。索引与查询共用分词，关键词检索不依赖向量模型。"""

import logging
import re
import unicodedata

import jieba
from django.contrib.postgres.search import SearchQuery
from django.contrib.postgres.search import SearchRank
from django.contrib.postgres.search import SearchVectorField
from django.db import connection
from django.db.models import F
from django.db.models import Func
from django.db.models import Value

# 禁止分词器自行重复打印词典加载进度，保留警告及错误。
jieba.setLogLevel(logging.WARNING)


def tokenize(text):
    """截断异常长的词项，过滤标点与查询运算符，保留汉字、数字和英文。"""
    normalized = unicodedata.normalize('NFKC', text).casefold()
    return [
        word
        for part in re.findall(r'[^\W_]{1,128}', normalized)
        for word in jieba.cut_for_search(part, HMM=False)
        if word.isalnum()
    ]


def terms(content, title=''):
    """在标题与正文间保留边界，避免跨字段组词。"""
    return ' '.join(tokenize(title) + tokenize(content))


class TermsVector(Func):
    """表达式与 PostgreSQL GIN 索引相同，分词后不再应用英文词干转换。"""

    template = 'to_tsvector(\'simple\'::regconfig, %(expressions)s)'
    output_field = SearchVectorField()


def ranked(rows, words, keywords_only):
    """PostgreSQL 全文查询使用覆盖密度排序，混合查询还需保留只命中向量的段落。"""
    if connection.vendor != 'postgresql' or not words:
        return rows
    query = SearchQuery(' OR '.join(words), config='simple', search_type='websearch')
    rows = rows.alias(vector=TermsVector('search_terms'))
    if keywords_only:
        rows = rows.filter(vector=query)
    return rows.annotate(keyword_rank=SearchRank(F('vector'), query, normalization=Value(32), cover_density=True))


def score(item, words):
    """结合词项覆盖率和标题匹配度，避免仅凭通用词重复出现就命中高分。"""
    if not words:
        return 0.0
    tokens = item.search_terms.split()
    overlap = words.intersection(tokens)
    if not overlap:
        return 0.0
    if hasattr(item, 'keyword_rank'):
        density = item.keyword_rank
    else:
        # SQLite 测试和本地存储按相同的饱和曲线近似 PostgreSQL 的归一化词频。
        count = sum(term in words for term in tokens)
        density = count / (count + 10)
    title = item.problem.content if item.problem_id else item.paragraph.title
    normalized_title = unicodedata.normalize('NFKC', title or '').casefold()
    title_matches = sum(word in normalized_title for word in words)
    coverage = len(overlap) / len(words)
    return min(1.0, density * coverage + (1 - density) * title_matches / len(words))
