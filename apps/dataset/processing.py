"""文档向量化、批量问题关联和自动生成。"""

from itertools import batched

from django.db import transaction
from rest_framework.exceptions import ValidationError

from apps.embedding.services import reindex
from apps.setting import providers
from core.locks import redis_lock

from .batch import selected
from .models import ProblemParagraphMapping
from .models import Status
from .services import checked_model
from .services import resolve_problems


def create_links(pairs, user):
    """只新增不存在的关联，保持原有问题、正文与反馈计数。"""
    ProblemParagraphMapping.objects.bulk_create(
        [
            ProblemParagraphMapping(paragraph_id=paragraph_id, problem_id=problem_id, created_by=user, updated_by=user)
            for paragraph_id, problem_id in pairs
        ],
        batch_size=200,
        ignore_conflicts=True,
    )


@transaction.atomic
def associate_many(dataset, data, user):
    """核实整批问题和文档归属，原子地关联并更新索引。"""
    expected = {item['paragraph_id']: item['document_id'] for item in data['paragraph_list']}
    paragraphs = selected(dataset.paragraphs.all(), expected)
    if any(row.document_id != expected[row.pk] for row in paragraphs) or any(
        item['document_id'] != expected[item['paragraph_id']] for item in data['paragraph_list']
    ):
        raise ValidationError('所选分段不属于指定文档')
    problems = selected(dataset.problems.all(), data['problem_id_list'])
    create_links(((row.pk, problem.pk) for row in paragraphs for problem in problems), user)
    reindex(paragraphs)


def targets(dataset, data):
    """任务提交和工作进程执行时均核实资源归属，避免迁移后在其他知识库继续写入。"""
    documents = dataset.documents.all()
    paragraphs = dataset.paragraphs.all()
    if 'paragraph_id_list' in data:
        documents = documents.filter(pk=data['document_id'])
        paragraphs = paragraphs.filter(document_id=data['document_id'], pk__in=data['paragraph_id_list'])
        if paragraphs.count() != len(set(data['paragraph_id_list'])):
            raise ValidationError('分段已移除或不属于指定文档')
    elif 'document_id_list' in data:
        ids = set(data['document_id_list'])
        documents = documents.filter(pk__in=ids)
        if documents.count() != len(ids):
            raise ValidationError('文档已移除或不属于指定知识库')
        paragraphs = paragraphs.filter(document_id__in=ids)
    return documents, paragraphs


@transaction.atomic
def save_generated(paragraphs, source, generated, user):
    """大模型请求结束后才开启事务，重读并锁定分段，防止过期答案关联到新内容。"""
    records = selected(paragraphs, [row.pk for row in source])
    expected = {row.pk: (row.document_id, row.content) for row in source}
    if any(expected[row.pk] != (row.document_id, row.content) for row in records):
        raise ValidationError('分段内容已变更，请重新生成')
    problems = resolve_problems(records[0].dataset_id, (q for items in generated.values() for q in items), user)
    create_links(((pk, problems[text].pk) for pk, values in generated.items() for text in values), user)
    reindex(records)


def generate(paragraphs, data, model, user):
    """每个分段按指定提示词调用一次大模型，分批保存去重后的问题。"""
    rows = paragraphs.order_by('pk').iterator(chunk_size=10)
    for group in batched(rows, 10):
        generated = {}
        for row in group:
            text = data['prompt'].replace('{data}', row.content)
            reply = providers.complete(model, [{'role': 'user', 'content': text}]) or ''
            questions = dict.fromkeys(line.strip()[:256] for line in reply.splitlines() if line.strip())
            generated[row.pk] = list(questions)[:100]
        save_generated(paragraphs, group, generated, user)


def rebuild(paragraphs):
    """每次只锁定并重建一批最新段落，大知识库不需要一次性加载所有向量。"""
    cursor = None
    while True:
        with transaction.atomic():
            chunk = paragraphs.filter(pk__gt=cursor) if cursor else paragraphs
            rows = list(chunk.select_for_update().order_by('pk')[:100])
            if not rows:
                return
            reindex(rows)
            cursor = rows[-1].pk


def run(dataset, operation, data, user):
    """同库同一时间只允许一个长任务，异常时释放锁并标记失败，允许重新执行。"""
    with redis_lock(f'dataset:process:{dataset.pk}', blocking_timeout=0):
        documents, paragraphs = targets(dataset, data)
        model = checked_model(user, data['model_id'], 'LLM') if operation == 'generate' else None
        status = Status.GENERATING if model else Status.EMBEDDING
        documents.update(status=status)
        paragraphs.update(status=status)
        try:
            if model:
                generate(paragraphs, data, model, user)
            else:
                rebuild(paragraphs)
        except Exception:
            documents.filter(status=status).update(status=Status.ERROR)
            paragraphs.filter(status=status).update(status=Status.ERROR)
            raise
        documents.filter(status=status).update(status=Status.SUCCESS)
        paragraphs.filter(status=status).update(status=Status.SUCCESS)
    return True
