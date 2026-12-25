"""文档向量化、批量问题关联和自动生成。"""

from datetime import timedelta
from itertools import batched
from uuid import uuid4

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.embedding.services import reindex
from apps.setting import providers

from .batch import selected
from .models import Document
from .models import Paragraph
from .models import ProblemParagraphMapping
from .models import State
from .models import Status
from .services import checked_model
from .services import resolve_problems

TASK_FIELDS = {1: 'index_state', 2: 'generate_state', 3: 'sync_state'}
OPERATIONS = {'reindex': 'index_state', 'generate': 'generate_state', 'refresh': 'sync_state'}
ACTIVE = (State.PENDING, State.RUNNING)
JOB_TTL = 900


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
    elif 'document_id_list' in data or 'id_list' in data:
        ids = set(data.get('document_id_list') or data['id_list'])
        documents = documents.filter(pk__in=ids)
        if documents.count() != len(ids):
            raise ValidationError('文档已移除或不属于指定知识库')
        paragraphs = paragraphs.filter(document_id__in=ids)
    return documents, paragraphs


@transaction.atomic
def save_generated(paragraphs, source, generated, user):
    """大模型请求结束后才开启事务，重读并锁定分段，防止过期答案关联到新内容。"""
    # 模型请求期间可能取消部分文档，仅保存仍归属于本次任务的分段。
    records = list(paragraphs.select_for_update().filter(pk__in=generated).order_by('pk'))
    if not records:
        return
    generated = {row.pk: generated[row.pk] for row in records}
    expected = {row.pk: (row.document_id, row.content) for row in source}
    if any(expected[row.pk] != (row.document_id, row.content) for row in records):
        raise ValidationError('分段内容已变更，请重新生成')
    problems = resolve_problems(records[0].dataset_id, (q for items in generated.values() for q in items), user)
    create_links(((pk, problems[text].pk) for pk, values in generated.items() for text in values), user)
    reindex(records)
    paragraphs.filter(pk__in=generated).update(generate_state=State.SUCCESS, status=Status.SUCCESS)


def generate(paragraphs, data, model, user):
    """每个分段按指定提示词调用一次大模型，分批保存去重后的问题。"""
    rows = paragraphs.order_by('pk').iterator(chunk_size=10)
    for group in batched(rows, 10):
        generated = {}
        active = set(paragraphs.filter(pk__in=[p.pk for p in group]).values_list('pk', flat=True))
        for row in group:
            if row.pk not in active:
                continue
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
            paragraphs.filter(pk__in=[p.pk for p in rows]).update(index_state=State.SUCCESS, status=Status.SUCCESS)
            cursor = rows[-1].pk


@transaction.atomic
def claim(dataset, operation, data, task_id):
    """先写排队状态再发消息，任务编号同时用于排除已被取消和重新提交的文档。"""
    field = OPERATIONS[operation]
    documents, paragraphs = targets(dataset, data)
    if data.get('state_list'):
        paragraphs = paragraphs.filter(**{field + '__in': data['state_list']})
        documents = documents.filter(pk__in=paragraphs.values('document_id'))
    # 同一文档不能并发覆写，其他文档仍可独立提交。
    busy = documents.filter(task_id__isnull=False)
    if busy.exists():
        expire_queued(busy)
        if busy.exists():
            raise ValidationError('文档已有任务，请等待完成或先取消')
    count = documents.count()
    queued = documents.filter(task_id=None).update(
        task_id=task_id, status=Status.QUEUED, updated_at=timezone.now(), **{field: State.PENDING}
    )
    if queued != count:
        raise ValidationError('文档状态已变化，请重新提交')
    paragraphs.filter(document_id__in=Document.objects.filter(task_id=task_id)).update(
        status=Status.QUEUED, **{field: State.PENDING}
    )


@transaction.atomic
def transition(documents, field, state, status):
    """先锁定文档再更新尚未完成的分段，重试或取消不覆盖已成功批次。"""
    ids = list(documents.select_for_update().order_by('pk').values_list('pk', flat=True))
    if not ids:
        return False
    data = {field: state, 'status': status}
    Paragraph.objects.filter(document_id__in=ids, **{field + '__in': ACTIVE}).update(**data)
    if state not in ACTIVE:
        data['task_id'] = None
    Document.objects.filter(pk__in=ids).update(updated_at=timezone.now(), **data)
    return True


def expire_queued(documents):
    """消息在队列中到期时没有 Worker 回调，仅释放超过缓存有效期且一直未开始的任务。"""
    stale = documents.filter(status=Status.QUEUED, updated_at__lt=timezone.now() - timedelta(seconds=JOB_TTL))
    for field in OPERATIONS.values():
        transition(stale.filter(**{field: State.PENDING}), field, State.FAILED, Status.ERROR)


@transaction.atomic
def cancel(dataset, ids, task_type):
    """先核实整批文档的归属，撤销对应类型的排队或执行中任务。"""
    selected(dataset.documents.all(), ids)
    field = TASK_FIELDS[task_type]
    rows = dataset.documents.filter(pk__in=ids, **{field + '__in': ACTIVE})
    transition(rows, field, State.CANCELLED, Status.CANCELLED)


def fail(operation, task_id):
    """派发失败、权限撤销或 Worker 异常时，释放本次任务占用的文档。"""
    if operation in OPERATIONS:
        transition(Document.objects.filter(task_id=task_id), OPERATIONS[operation], State.FAILED, Status.ERROR)


def run(dataset, operation, data, user, task_id=None):
    """同步与后台执行共享状态流转，任务没有剩余目标时不再调用外部服务。"""
    from .web import refresh_many

    if not task_id:
        task_id = uuid4()
        claim(dataset, operation, data, task_id)
    field = OPERATIONS[operation]
    documents = dataset.documents.filter(task_id=task_id)
    try:
        status = Status.GENERATING if operation == 'generate' else Status.EMBEDDING
        # 锁定仍在排队的目标后认领任务。重复的消息不再执行，不同文档无需争用知识库级锁。
        if not transition(documents.filter(**{field: State.PENDING}), field, State.RUNNING, status):
            return False
        paragraphs = dataset.paragraphs.filter(document_id__in=documents.values('pk'), **{field: State.RUNNING})
        if operation == 'generate':
            generate(paragraphs, data, checked_model(user, data['model_id'], 'LLM'), user)
        elif operation == 'refresh':
            refresh_many(dataset, list(documents.values_list('pk', flat=True)), user, task_id=task_id)
        else:
            rebuild(paragraphs)
        transition(documents, field, State.SUCCESS, Status.SUCCESS)
    except Exception:
        fail(operation, task_id)
        raise
    return True
