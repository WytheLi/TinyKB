"""知识库读写、关联权限、文档计数与索引的一致性处理。"""

from itertools import batched
from uuid import UUID

from django.db import transaction
from django.db.models import Count
from django.db.models import Exists
from django.db.models import F
from django.db.models import OuterRef
from django.db.models import Q
from django.db.models import Subquery
from django.db.models import Sum
from django.db.models.functions import Length
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError

from apps.application.models import Application
from apps.application.models import ApplicationDatasetMapping
from apps.embedding.models import Embedding
from apps.embedding.services import batch_index
from apps.embedding.services import reindex
from apps.setting import providers
from apps.setting.access import grant_filter
from apps.setting.access import visible
from apps.setting.folders import validate_folder
from apps.setting.models import Model
from apps.setting.models import TeamMemberPermission

from .models import Dataset
from .models import Document
from .models import DocumentSource
from .models import Paragraph
from .models import Problem
from .models import ProblemParagraphMapping
from .models import State
from .models import Status
from .models import Type


def fields(instance, *names):
    """沿用旧版时间字段，业务 UUID 转成字符串，用户编号保留整数类型。"""
    result = {
        'id': str(instance.pk),
        'create_time': instance.created_at,
        'update_time': instance.updated_at,
    }
    for name in names:
        value = getattr(instance, name)
        result[name] = str(value) if isinstance(value, UUID) else value
    return result


def annotated_datasets(queryset=None, user=None):
    """关联应用数量单独聚合，避免多表连接导致文档字数累乘。"""
    links = (
        ApplicationDatasetMapping.objects.filter(dataset_id=OuterRef('pk'))
        .values('dataset_id')
        .annotate(count=Count('pk'))
        .values('count')
    )
    if queryset is None:
        queryset = Dataset.objects.all()
    if user:
        manageable = visible(Dataset.objects.filter(pk=OuterRef('pk')), user, 'DATASET', 'MANAGE')
        queryset = queryset.annotate(can_manage=Exists(manageable))
    return queryset.annotate(
        nick_name=F('user__nick_name'),
        username=F('user__username'),
        char_length=Sum('documents__char_length', default=0),
        document_count=Count('documents'),
        application_mapping_count=Subquery(links),
    )


def dataset_data(dataset, user=None, *, include_documents=False):
    """序列化知识库，详情仅附加操作者有权维护的应用编号。"""
    if not hasattr(dataset, 'document_count'):
        dataset = annotated_datasets(user=user).get(pk=dataset.pk)
    result = fields(
        dataset,
        'folder_id',
        'file_size_limit',
        'file_count_limit',
        'embedding_mode_id',
        'name',
        'desc',
        'user_id',
        'type',
        'meta',
        'char_length',
        'document_count',
    )
    result.update(
        embedding_model_id=result['embedding_mode_id'],
        nick_name=dataset.nick_name,
        username=dataset.username,
        workspace_id='default',
        resource_type='knowledge',
        scope='WORKSPACE',
    )
    if hasattr(dataset, 'can_manage'):
        result['can_manage'] = dataset.can_manage
    result['application_mapping_count'] = dataset.application_mapping_count or 0
    if user:
        linked = available_applications(dataset, user).filter(datasets=dataset)
        result['application_id_list'] = [str(pk) for pk in linked.values_list('pk', flat=True)]
    if include_documents:
        result['document_list'] = [
            document_data(item)
            for item in dataset.documents.annotate(
                paragraph_count=Count('paragraphs'), source_file_name=F('source_file__file_name')
            )
        ]
    return result


def document_data(document):
    """返回文档的导入状态、长度及段落总数。"""
    result = fields(
        document,
        'name',
        'dataset_id',
        'char_length',
        'source_file_id',
        'status',
        'index_state',
        'generate_state',
        'sync_state',
        'is_active',
        'type',
        'meta',
        'hit_handling_method',
        'directly_return_similarity',
    )
    result['source_file_name'] = getattr(document, 'source_file_name', None)
    result['task_status'] = document.sync_state + document.generate_state + document.index_state
    result['knowledge_id'] = result['dataset_id']
    result['paragraph_count'] = (
        document.paragraph_count if hasattr(document, 'paragraph_count') else document.paragraphs.count()
    )
    return result


def document_progress(records):
    """对当前页一次性聚合每种分段状态，避免逐篇读取正文和分段。"""
    indexed = {row['id']: row for row in records}
    for row in records:
        row['status_meta'] = {'aggs': []}
    groups = (
        Paragraph.objects.filter(document_id__in=indexed)
        .values('document_id', 'sync_state', 'generate_state', 'index_state')
        .annotate(count=Count('pk'))
        .order_by()
    )
    for group in groups:
        status = group['sync_state'] + group['generate_state'] + group['index_state']
        row = indexed[str(group['document_id'])]
        row['status_meta']['aggs'].append({'status': status, 'count': group['count']})
    return records


def problem_data(problem, paragraph=None):
    """问题库返回关联数量，段落内查询兼容原来的文档和段落编号。"""
    data = fields(problem, 'dataset_id', 'content', 'hit_num', 'star_num', 'trample_num')
    data['knowledge_id'] = data['dataset_id']
    if paragraph:
        data.update(document_id=str(paragraph.document_id), paragraph_id=str(paragraph.pk))
    if hasattr(problem, 'paragraph_count'):
        data['paragraph_count'] = problem.paragraph_count
    return data


def paragraph_data(paragraph):
    """输出当前段落及其问题列表。"""
    return {
        **fields(
            paragraph,
            'dataset_id',
            'document_id',
            'title',
            'content',
            'status',
            'index_state',
            'generate_state',
            'sync_state',
            'is_active',
            'hit_num',
            'star_num',
            'trample_num',
        ),
        'position': paragraph.position + 1,
        'task_status': paragraph.sync_state + paragraph.generate_state + paragraph.index_state,
        'knowledge_id': str(paragraph.dataset_id),
        'problem_list': [problem_data(problem, paragraph) for problem in paragraph.problems.all()],
    }


def available_applications(dataset, user):
    """只有能管理应用且应用所有者可使用该知识库时，才允许从知识库关联。"""
    apps = visible(Application.objects.all(), user, 'APPLICATION', 'MANAGE')
    owners = (
        TeamMemberPermission.objects.filter(
            target=dataset.pk, auth_target_type='DATASET', member__team_id=dataset.user_id
        )
        .filter(grant_filter())
        .values('member__user_id')
    )
    return apps.filter(Q(user_id=dataset.user_id) | Q(user_id__in=owners))


def available_models(user, model_type):
    """限制为当前用户可使用且已就绪的指定类型模型。"""
    return visible(
        Model.objects.filter(is_active=True, status=Model.Status.SUCCESS, model_type=model_type), user, 'MODEL'
    ).order_by('name', 'pk')


def checked_model(user, model_id, model_type='EMBEDDING'):
    """用户输入的模型编号只在授权范围内解析，空向量模型继续使用内置方案。"""
    if model_id is None and model_type == 'EMBEDDING':
        return None
    model = available_models(user, model_type).filter(pk=model_id).first()
    if not model:
        raise ValidationError('指定模型不可用或无权访问')
    providers.check_model(model, model_type)
    return model


def dataset_options(data, owner):
    """所有创建入口及后台任务均核对目录和上传限制。"""
    if 'folder_id' in data:
        validate_folder(owner, 'knowledge', data['folder_id'])
    return {key: data[key] for key in ('file_size_limit', 'file_count_limit', 'folder_id') if key in data}


@transaction.atomic
def create_dataset(data, user):
    """一次性导入知识库及所有文档。"""
    dataset = Dataset.objects.create(
        name=data['name'],
        desc=data.get('desc', ''),
        user=user,
        created_by=user,
        updated_by=user,
        embedding_mode=checked_model(user, data.get('embedding_mode_id')),
        **dataset_options(data, user),
    )
    create_documents(dataset, data.get('documents', []), user)
    return dataset


@transaction.atomic
def edit_dataset(dataset, data, user):
    """更新知识库和可管理的关联，保留提交人不可见的关联。"""
    dataset = Dataset.objects.select_for_update().get(pk=dataset.pk)
    if dataset.type == Type.WEB and 'meta' in data and not data['meta'].get('source_url'):
        raise ValidationError('Web 站点需要指定来源地址')
    changed = 'embedding_mode_id' in data and data['embedding_mode_id'] != dataset.embedding_mode_id
    if changed:
        dataset.embedding_mode = checked_model(user, data['embedding_mode_id'])
    if 'folder_id' in data and user.pk != dataset.user_id:
        raise PermissionDenied('仅知识库所有者可更改目录')
    for key, value in dataset_options(data, user).items():
        setattr(dataset, key, value)
    for key in ('name', 'desc', 'meta'):
        if key in data:
            setattr(dataset, key, data[key])
    dataset.updated_by = user
    dataset.save()
    if 'application_id_list' in data:
        requested = set(data['application_id_list'])
        allowed = available_applications(dataset, user)
        if allowed.filter(pk__in=requested).count() != len(requested):
            raise ValidationError('应用不存在或无权建立关联')
        links = ApplicationDatasetMapping.objects.filter(dataset=dataset, application__in=allowed)
        links.exclude(application_id__in=requested).delete()
        existing = set(links.values_list('application_id', flat=True))
        ApplicationDatasetMapping.objects.bulk_create(
            [
                ApplicationDatasetMapping(dataset=dataset, application_id=pk, created_by=user, updated_by=user)
                for pk in requested - existing
            ]
        )
    if changed or 'application_id_list' in data:
        # 双向维护关联时执行相同约束，避免同一应用使用互不兼容的向量。
        others = Dataset.objects.filter(applications__in=dataset.applications.all()).exclude(pk=dataset.pk)
        if others.exclude(embedding_mode_id=dataset.embedding_mode_id).exists():
            raise ValidationError('同一应用关联的知识库需要使用相同的向量模型')
    if changed:
        reindex(dataset.paragraphs.select_for_update().order_by('pk'))
    return dataset


@transaction.atomic
def delete_dataset(dataset):
    """删除知识库时同步清理按资源编号保存的共享权限。"""
    TeamMemberPermission.objects.filter(target=dataset.pk, auth_target_type='DATASET').delete()
    dataset.delete()


def question_text(item):
    """统一校验标注中的问题字符串和导入中的问题对象。"""
    value = (item if isinstance(item, str) else item['content']).strip()
    if not 1 <= len(value) <= 256:
        raise ValidationError('关联问题应包含 1 到 256 个字符')
    return value


def resolve_problems(dataset_id, items, user):
    """同库同名问题只写入一次；冲突时重新查询已提交的编号，避免生成悬空的关系。"""
    names = dict.fromkeys(question_text(item) for item in items)
    if not names:
        return {}
    Problem.objects.bulk_create(
        [Problem(dataset_id=dataset_id, content=name, created_by=user, updated_by=user) for name in names],
        ignore_conflicts=True,
        batch_size=200,
    )
    return {
        item.content: item
        for batch in batched(names, 500)
        for item in Problem.objects.filter(dataset_id=dataset_id, content__in=batch)
    }


def link_rows(paragraphs, user):
    """同一批次共用问题查询，按段落去重，保留每个问题独立的命中来源。"""
    if not paragraphs:
        return
    dataset_id = paragraphs[0][0].dataset_id
    problems = resolve_problems(dataset_id, (item for _, items in paragraphs for item in items), user)
    links = []
    sources = []
    for paragraph, items in paragraphs:
        related = {}
        for item in items:
            problem = problems[question_text(item)]
            if isinstance(item, dict) and item.get('id') and item['id'] != problem.pk:
                raise ValidationError('问题编号与当前知识库中的内容不匹配')
            related[problem.pk] = problem
        links.extend(
            ProblemParagraphMapping(paragraph=paragraph, problem=problem, created_by=user, updated_by=user)
            for problem in related.values()
        )
        sources.append((paragraph, related.values()))
    ProblemParagraphMapping.objects.bulk_create(links, batch_size=200)
    Embedding.objects.bulk_create(batch_index(sources), batch_size=100)


def insert_paragraphs(document_rows, user, *, start=0):
    """跨文档按批写入正文、问题和索引，限制同时驻留内存的向量数量。"""
    paragraphs = []
    previous = None
    position = start
    for batch in batched(document_rows, 100):
        current = []
        for document, row in batch:
            position = position + 1 if document.pk == previous else start
            previous = document.pk
            paragraph = Paragraph(
                position=position,
                sync_state=State.SUCCESS if document.type == Type.WEB else State.IGNORED,
                dataset_id=document.dataset_id,
                document=document,
                title=row.get('title') or '',
                content=row['content'],
                is_active=row.get('is_active', True),
                status=Status.SUCCESS,
                created_by=user,
                updated_by=user,
            )
            current.append((paragraph, row.get('problem_list', [])))
        created = Paragraph.objects.bulk_create([p for p, _ in current])
        link_rows(current, user)
        paragraphs.extend(created)
    return paragraphs


def update_document(document, user):
    """根据实际存储的正文重算字数，覆盖编辑、删除和空文档场景。"""
    document.char_length = document.paragraphs.aggregate(total=Sum(Length('content'), default=0))['total']
    document.status = Status.SUCCESS
    document.updated_by = user
    document.save(update_fields=['char_length', 'status', 'updated_at', 'updated_by'])
    return document


@transaction.atomic
def create_documents(dataset, items, user=None, *, existing=None):
    """统一导入多篇文档，网页替换时复用调用方在当前知识库内锁定的文档。"""
    existing = existing or {}
    items = list(items)
    # 同一表格可生成多篇文档。仅允许引用当前用户刚上传的原件，不能以编号转存他人文件。
    sources = {item['source_file_id'] for item in items if item.get('source_file_id')}
    if sources:
        allowed = DocumentSource.objects.select_for_update().filter(
            pk__in=sources, created_by=user, size__lte=dataset.file_size_limit * 1024 * 1024
        )
        if len(sources) > dataset.file_count_limit or set(allowed.values_list('pk', flat=True)) != sources:
            raise ValidationError('原文件不存在、超出上传限制或无权访问')
    documents = []
    created = []
    changed = []
    now = timezone.now()
    for data in items:
        rows = data.get('paragraphs', [])
        meta = data.get('meta') or {}
        document = existing.get(meta.get('source_url'))
        if document is None:
            document = Document(
                dataset=dataset, name=data['name'], type=data.get('type') or Type.BASE, created_by=user
            )
            document.source_file_id = data.get('source_file_id')
            for key in ('hit_handling_method', 'directly_return_similarity'):
                if key in data:
                    setattr(document, key, data[key])
            created.append(document)
        else:
            # 保留人工修改的名称、启用状态及文档编号。
            document.updated_at = now
            changed.append(document)
        if document.type == Type.WEB:
            document.sync_state = State.SUCCESS
        document.meta = meta
        document.updated_by = user
        document.status = Status.SUCCESS
        document.char_length = sum(len(row['content']) for row in rows)
        document.paragraph_count = len(rows)
        documents.append((document, rows))
    if changed:
        Paragraph.objects.filter(document__in=changed).delete()
        Document.objects.bulk_update(
            changed, ['meta', 'char_length', 'status', 'sync_state', 'updated_at', 'updated_by']
        )
    Document.objects.bulk_create(created, batch_size=100)
    insert_paragraphs(((document, row) for document, rows in documents for row in rows), user)
    return [document for document, _ in documents]


def create_document(dataset, data, user=None):
    """单篇导入沿用批量写入流程和事务边界。"""
    return create_documents(dataset, [data], user)[0]


@transaction.atomic
def replace_paragraphs(document, paragraphs, user=None):
    """网页重新同步时保留文档标识，在一个事务内替换旧正文。"""
    current = Document.objects.select_for_update().filter(pk=document.pk, dataset_id=document.dataset_id).first()
    # 单篇下载期间可能已执行站点同步，不能再用旧选择器的结果覆盖新正文。
    if current is None or current.meta != document.meta:
        raise ValidationError('文档或同步配置已变更，请重新执行刷新')
    current.paragraphs.all().delete()
    insert_paragraphs(((current, row) for row in paragraphs), user)
    return update_document(current, user)


@transaction.atomic
def refresh_document(document, user):
    """手动重建文档全部索引，包括以往未完成索引的段落。"""
    document = Document.objects.select_for_update().get(pk=document.pk)
    # 和批量重建使用同样的加锁顺序，防止刷新期间并发新增关联问题。
    reindex(document.paragraphs.select_for_update().order_by('pk'))
    update_document(document, user)
    return True


@transaction.atomic
def create_paragraph(document, data, user=None):
    """追加段落及关联问题，按文档加锁防止并发覆盖字数。"""
    document = Document.objects.select_for_update().get(pk=document.pk)
    position = document.paragraphs.count()
    paragraph = insert_paragraphs([(document, data)], user, start=position)[0]
    update_document(document, user)
    return paragraph


def normalize_positions(document):
    """删除或移动后清除序号空洞，调用方必须先锁定文档。"""
    rows = document.paragraphs.only('pk', 'position')
    changed = []
    for index, row in enumerate(rows):
        if row.position != index:
            row.position = index
            changed.append(row)
    Paragraph.objects.bulk_update(changed, ['position'], batch_size=500)


@transaction.atomic
def delete_paragraph(paragraph, user):
    """删除一段及其问题关联和向量，并更新文档长度。"""
    document = Document.objects.select_for_update().get(pk=paragraph.document_id)
    paragraph.delete()
    normalize_positions(document)
    update_document(document, user)


def replace_problems(paragraph, items, user):
    """保留原问题编号及计数，编辑共享问题时同步重建所有关联段落的索引。"""
    current = {problem.pk: problem for problem in paragraph.problems.select_for_update()}
    changed = []
    now = timezone.now()
    names = set()
    for item in items:
        content = question_text(item)
        if content in names:
            raise ValidationError('同一段落不能重复关联相同问题')
        names.add(content)
        if isinstance(item, dict) and item.get('id'):
            existing = current.pop(item['id'], None)
            if existing is None:
                raise ValidationError('问题编号重复或不属于当前段落')
            if existing.content != content:
                existing.content = content
                existing.updated_by = user
                existing.updated_at = now
                changed.append(existing)

    if changed:
        # 段落编辑时改为库中已有的提问，直接关联原问题，不覆盖或合并其他段落的反馈。
        existing = set(
            Problem.objects.filter(
                dataset_id=paragraph.dataset_id, content__in=[p.content for p in changed]
            ).values_list('content', flat=True)
        )
        changed = [item for item in changed if item.content not in existing]
        Problem.objects.bulk_update(changed, ['content', 'updated_by', 'updated_at'], batch_size=100)
    problems = resolve_problems(paragraph.dataset_id, items, user)
    links = ProblemParagraphMapping.objects.filter(paragraph=paragraph)
    links.exclude(problem__in=problems.values()).delete()
    ProblemParagraphMapping.objects.bulk_create(
        [
            ProblemParagraphMapping(paragraph=paragraph, problem=item, created_by=user, updated_by=user)
            for item in problems.values()
        ],
        ignore_conflicts=True,
        batch_size=200,
    )
    if current:
        # 保留旧编辑接口清理孤立项的语义；独立的解除关联接口始终保留问题库条目。
        Problem.objects.filter(pk__in=current, paragraphs=None).delete()
    return [item.pk for item in changed]


@transaction.atomic
def edit_paragraph(paragraph, data, user):
    """只有显式传入问题列表才替换关联，单独停用段落时保留问题。"""
    document = Document.objects.select_for_update().get(pk=paragraph.document_id)
    paragraph = document.paragraphs.select_for_update().get(pk=paragraph.pk)
    for field in ('title', 'content', 'is_active'):
        if field in data:
            setattr(paragraph, field, data[field] if data[field] is not None else '')
    paragraph.updated_by = user
    paragraph.save(update_fields=['title', 'content', 'is_active', 'updated_by', 'updated_at'])
    if 'problem_list' in data:
        changed = replace_problems(paragraph, data['problem_list'], user)
        related = ProblemParagraphMapping.objects.filter(problem_id__in=changed).values('paragraph_id')
        reindex(Paragraph.objects.filter(Q(pk=paragraph.pk) | Q(pk__in=related)))
    elif {'content', 'title'} & data.keys():
        reindex([paragraph])
    update_document(document, user)
    return paragraph


@transaction.atomic
def create_problem(paragraph, data, user):
    """新增问题后同步更新段落检索索引。"""
    paragraph = Paragraph.objects.select_for_update().get(pk=paragraph.pk)
    problem = resolve_problems(paragraph.dataset_id, [data], user)[question_text(data)]
    if data.get('id') and data['id'] != problem.pk:
        raise ValidationError('问题不存在或与当前知识库中的内容不匹配')
    paragraph.problems.add(problem, through_defaults={'created_by': user, 'updated_by': user})
    reindex([paragraph])
    return problem
