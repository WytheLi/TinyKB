"""跨文档操作及问题库维护。所有资源先按父级筛选，整批校验后才写入。"""

from itertools import batched

from django.db import transaction
from django.db.models import F
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.embedding.models import Embedding
from apps.embedding.services import reindex

from .models import Dataset
from .models import Document
from .models import Paragraph
from .models import Problem
from .models import ProblemParagraphMapping
from .models import Type
from .services import normalize_positions
from .services import resolve_problems
from .services import update_document


def selected(queryset, ids, *, lock=True):
    """只要一个编号缺失或跨越边界，取消整个批次。"""
    rows = queryset.filter(pk__in=ids).order_by('pk')
    result = list(rows.select_for_update() if lock else rows)
    if len(result) != len(set(ids)):
        raise ValidationError('选中项已删除或不属于当前资源')
    return result


@transaction.atomic
def delete_rows(queryset, ids):
    """显式删除问题、文档或段落时，由外键清理各自的关系与向量。"""
    selected(queryset, ids)
    queryset.filter(pk__in=ids).delete()


@transaction.atomic
def delete_paragraphs(document, ids, user):
    """只在整个批次删除后重算一次文档字数。"""
    document = get_object_or_404(Document.objects.select_for_update(), pk=document.pk, dataset_id=document.dataset_id)
    delete_rows(document.paragraphs.all(), ids)
    normalize_positions(document)
    update_document(document, user)


@transaction.atomic
def adjust_position(document, data, user):
    """按文档加锁，只移动本篇文档中受影响的区间。"""
    document = get_object_or_404(Document.objects.select_for_update(), pk=document.pk, dataset_id=document.dataset_id)
    rows = document.paragraphs.all()
    item = get_object_or_404(rows, pk=data['paragraph_id'])
    target = data['new_position'] - 1
    if target >= rows.count():
        raise ValidationError('段落位置超出文档范围')
    if target < item.position:
        rows.filter(position__gte=target, position__lt=item.position).update(position=F('position') + 1)
    elif target > item.position:
        rows.filter(position__gt=item.position, position__lte=target).update(position=F('position') - 1)
    rows.filter(pk=item.pk).update(position=target, updated_at=timezone.now(), updated_by=user)


@transaction.atomic
def update_hits(dataset, data, user):
    """只修改命中相关设置，未提交的阈值保持原值。"""
    ids = data.pop('id_list')
    selected(dataset.documents.all(), ids)
    dataset.documents.filter(pk__in=ids).update(**data, updated_at=timezone.now(), updated_by=user)


def move_problems(paragraphs, target, user):
    """迁移时按文本复用目标库问题，原库问题与未选段落不受影响。"""
    # 同名问题的向量值不变，只需重新关联问题编号，无需再次调用向量模型。
    links = ProblemParagraphMapping.objects.filter(paragraph__in=paragraphs).select_related('problem')
    for rows in batched(links.order_by('pk').iterator(chunk_size=200), 200):
        resolved = resolve_problems(target.pk, [row.problem.content for row in rows], user)
        mapping = {}
        for row in rows:
            problem = resolved[row.problem.content]
            mapping[row.paragraph_id, row.problem_id] = problem
            row.problem = problem
        ProblemParagraphMapping.objects.bulk_update(rows, ['problem'])
        vectors = Embedding.objects.filter(
            paragraph_id__in={pair[0] for pair in mapping}, problem_id__in={pair[1] for pair in mapping}
        ).defer('embedding')
        changed = []
        for vector in vectors:
            target_problem = mapping.get((vector.paragraph_id, vector.problem_id))
            if target_problem:
                vector.problem = target_problem
                vector.source_id = target_problem.pk
                changed.append(vector)
        Embedding.objects.bulk_update(changed, ['problem', 'source_id'], batch_size=200)


@transaction.atomic
def move_documents(source, target, ids, user):
    """跨知识库迁移整篇文档，完整保留段落编号及引用。"""
    if source.pk == target.pk:
        raise ValidationError('请选择其他目标知识库')
    locked = {row.pk: row for row in selected(Dataset.objects.all(), [source.pk, target.pk])}
    source, target = locked[source.pk], locked[target.pk]
    if any(row.task_id for row in selected(source.documents.all(), ids)):
        raise ValidationError('请在文档任务完成或取消后再迁移')
    paragraphs = Paragraph.objects.filter(dataset=source, document_id__in=ids)
    move_problems(paragraphs, target, user)
    paragraphs.update(dataset=target, updated_at=timezone.now(), updated_by=user)
    if source.embedding_mode_id != target.embedding_mode_id:
        reindex(target.paragraphs.filter(document_id__in=ids).select_for_update().order_by('pk'))
    changes = {}
    if source.type != target.type:
        changes['type'] = target.type
        changes['meta'] = {} if target.type == Type.BASE else {'source_url': '', 'selector': ''}
    source.documents.filter(pk__in=ids).update(dataset=target, updated_by=user, updated_at=timezone.now(), **changes)


@transaction.atomic
def move_paragraphs(source, target, ids, user):
    """锁定两端文档后移动指定段落，同库移动可直接保留问题和索引。"""
    if source.pk == target.pk:
        raise ValidationError('请选择其他目标文档')
    expected = {source.pk: source.dataset_id, target.pk: target.dataset_id}
    docs = selected(Document.objects.all(), expected)
    if any(doc.task_id for doc in docs):
        raise ValidationError('请在文档任务完成或取消后再迁移')
    if any(doc.dataset_id != expected[doc.pk] for doc in docs):
        raise ValidationError('文档已迁移，请刷新后重试')
    selected(source.paragraphs.all(), ids)
    paragraphs = source.paragraphs.filter(pk__in=ids)
    if source.dataset_id != target.dataset_id:
        move_problems(paragraphs, target.dataset, user)
    # 迁入段落按原有顺序置顶，原文档和目标文档各自保持连续序号。
    ordered_ids = list(paragraphs.values_list('pk', flat=True))
    target.paragraphs.update(position=F('position') + len(ordered_ids))
    paragraphs.update(dataset_id=target.dataset_id, document=target, updated_at=timezone.now(), updated_by=user)
    Paragraph.objects.bulk_update(
        [Paragraph(pk=pk, position=index) for index, pk in enumerate(ordered_ids)], ['position'], batch_size=500
    )
    normalize_positions(source)
    if source.dataset_id != target.dataset_id and source.dataset.embedding_mode_id != target.dataset.embedding_mode_id:
        reindex(target.paragraphs.filter(pk__in=ids).select_for_update().order_by('pk'))
    for doc in docs:
        update_document(doc, user)


@transaction.atomic
def create_questions(dataset, data, user):
    """同一次导入和已有数据均按内容去重，只返回本次新增的问题。"""
    Dataset.objects.select_for_update().get(pk=dataset.pk)
    names = dict.fromkeys(item['content'] for item in data)
    existing = set(dataset.problems.filter(content__in=names).values_list('content', flat=True))
    items = [
        Problem(dataset=dataset, content=name, created_by=user, updated_by=user)
        for name in names
        if name not in existing
    ]
    Problem.objects.bulk_create(items, batch_size=200, ignore_conflicts=True)
    return dataset.problems.filter(pk__in=[item.pk for item in items])


@transaction.atomic
def edit_question(dataset, problem_id, data, user):
    """修改一个共享问题，更新所有关联段落上的问题向量。"""
    problem = get_object_or_404(dataset.problems.select_for_update(), pk=problem_id)
    content = data['content']
    if problem.content == content:
        return problem
    if dataset.problems.filter(content=content).exists():
        raise ValidationError('知识库中已存在同名问题')
    problem.content = content
    problem.updated_by = user
    problem.save(update_fields=['content', 'updated_at', 'updated_by'])
    reindex(problem.paragraphs.select_for_update().order_by('pk'))
    return problem


@transaction.atomic
def association(paragraph, problem_id, user, *, remove=False, cleanup=False):
    """同库内关联或解除问题，操作幂等，解绑只清理当前段落对应的向量。"""
    paragraph = get_object_or_404(
        Paragraph.objects.select_for_update(),
        pk=paragraph.pk,
        dataset_id=paragraph.dataset_id,
        document_id=paragraph.document_id,
    )
    problem = get_object_or_404(Problem.objects.select_for_update(), dataset_id=paragraph.dataset_id, pk=problem_id)
    if remove:
        if cleanup:
            get_object_or_404(paragraph.problems, pk=problem_id)
        paragraph.problems.remove(problem)
        Embedding.objects.filter(paragraph=paragraph, problem=problem).delete()
        if cleanup and not problem.paragraphs.exists():
            problem.delete()
    elif not paragraph.problems.filter(pk=problem_id).exists():
        paragraph.problems.add(problem, through_defaults={'created_by': user, 'updated_by': user})
        reindex([paragraph])
