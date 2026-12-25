"""应用关联、对话日志及人工反馈的业务操作。"""

from copy import copy
from datetime import time
from datetime import timedelta

from django.db import transaction
from django.db.models import Count
from django.db.models import Exists
from django.db.models import F
from django.db.models import OuterRef
from django.db.models import Prefetch
from django.db.models import Q
from django.db.models import prefetch_related_objects
from django.db.models.functions import Greatest
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError

from apps.dataset.models import Dataset
from apps.dataset.models import Document
from apps.dataset.models import Paragraph
from apps.dataset.models import Problem
from apps.dataset.services import create_paragraph
from apps.dataset.services import insert_paragraphs
from apps.dataset.services import update_document
from apps.embedding.services import require_compatible
from apps.setting import providers
from apps.setting.access import grant_filter
from apps.setting.access import require_access
from apps.setting.access import visible
from apps.setting.folders import validate_folder
from apps.setting.models import Model
from apps.setting.models import TeamMemberPermission

from .models import Application
from .models import ApplicationAccessToken
from .models import ApplicationDatasetMapping
from .models import Chat
from .models import ChatRecord
from .models import VoteChoices
from .models import WorkFlowVersion


def available_datasets(user, owner):
    """可修改的关联范围必须同时对操作者和应用所有者开放。"""
    result = visible(Dataset.objects.all(), user, 'DATASET')
    if owner != user:
        result = visible(result, owner, 'DATASET')
    return result


def selected_ids(data, allowed):
    """去重并整体校验关联，非法输入不得造成部分保存。"""
    ids = set(data.get('dataset_id_list') or [])
    if ids:
        selected = list(allowed.filter(pk__in=ids).only('pk', 'embedding_mode_id').distinct())
        if len(selected) != len(ids):
            raise ValidationError('知识库不存在或没有使用权限')
        require_compatible(selected)
    return ids


def selected_model(model_id, owner):
    """未配置模型时直接返回知识库原文。"""
    if not model_id:
        return None
    model = get_object_or_404(Model, pk=model_id)
    require_access(model, owner, 'MODEL')
    if model.model_type == 'IMAGE':
        providers.check_model(model, 'IMAGE')
    else:
        providers.check_model(model)
    return model


def dataset_prefetch(user):
    """详情与列表的关联范围必须和可选知识库、保存校验保持一致。"""
    datasets = visible(Dataset.objects.all(), user, 'DATASET')
    # 同一知识库可绑定多个应用，预取时按每条关联的应用所有者分别核对当前授权。
    grants = TeamMemberPermission.objects.filter(
        member__team_id=OuterRef('user_id'),
        member__user_id=OuterRef('applications__user_id'),
        auth_target_type='DATASET',
        target=OuterRef('pk'),
    ).filter(grant_filter())
    allowed = datasets.filter(
        Q(user_id=F('applications__user_id')) | Exists(grants), applications__user__is_active=True
    )
    return Prefetch('datasets', queryset=allowed.only('pk'))


def application_detail(application, user):
    """详情与列表使用相同的关联过滤规则。"""
    prefetch_related_objects([application], dataset_prefetch(user))
    return application


def application_list(user, filters):
    """查询当前用户拥有或获准使用的应用。"""
    # 列表不装载草稿脚本，通过子查询一次获取所有工作流的发布状态。
    apps = (
        Application.objects.defer('work_flow')
        .prefetch_related(dataset_prefetch(user))
        .annotate(has_version=Exists(WorkFlowVersion.objects.filter(application_id=OuterRef('pk'))))
    )
    queryset = visible(apps, user, 'APPLICATION')
    if 'folder_id' in filters:
        queryset = queryset.filter(folder_id=filters['folder_id'])
    if owner_id := filters.get('create_user') or filters.get('user_id'):
        queryset = queryset.filter(user_id=owner_id)
    if filters.get('type'):
        queryset = queryset.filter(type=filters['type'])
    for field in ('name', 'desc'):
        if filters.get(field):
            queryset = queryset.filter(**{f'{field}__icontains': filters[field]})
    return queryset


def published_application(application):
    """正式工作流的画布、语音和上传规则统一取自最新发布版本，草稿只供预览。"""
    if application.type != 'WORK_FLOW':
        return application
    version = application.versions.only('work_flow', 'snapshot').first()
    if not version:
        raise ValidationError('工作流尚未发布')
    app = copy(application)
    app.work_flow = version.work_flow
    # 早期发布记录仅含画布，未写入的字段继续采用当时的应用配置。
    for key in (
        'name',
        'desc',
        'prologue',
        'example',
        'dialogue_number',
        'file_upload_enable',
        'file_upload_setting',
        'tts_model_enable',
        'stt_model_enable',
        'tts_model_id',
        'stt_model_id',
        'tts_type',
        'tts_model_params_setting',
        'tts_autoplay',
        'stt_autosend',
    ):
        if key in version.snapshot:
            setattr(app, key, version.snapshot[key])
    return app


def set_voice_models(application, data, user):
    """编辑时重新校验变化的语音模型及其使用权限。"""
    for attr, kind in [('tts_model_id', 'TTS'), ('stt_model_id', 'STT')]:
        if attr in data and data[attr] != getattr(application, attr):
            if data[attr]:
                speech = get_object_or_404(Model, pk=data[attr], model_type=kind)
                require_access(speech, user, 'MODEL')
                require_access(speech, application.user, 'MODEL')
                providers.check_model(speech, kind)
            setattr(application, attr, data[attr])
    if application.stt_model_enable and not application.stt_model_id:
        raise ValidationError('请选择语音识别模型')
    if application.tts_model_enable and application.tts_type == 'TTS' and not application.tts_model_id:
        raise ValidationError('请选择语音合成模型')


@transaction.atomic
def save_application(user, data, application=None):
    """在同一事务内写入基本信息、公开链接及显式指定的知识库关联。"""
    creating = application is None
    if creating:
        application = Application(user=user, created_by=user)
    else:
        # 保存时需要重新读取当前所有者，仅锁定正在修改的应用。
        application = Application.objects.select_related('user').select_for_update(of=('self',)).get(pk=application.pk)
    if 'folder_id' in data:
        if application.user_id != user.pk:
            raise PermissionDenied('只有所有者可以移动应用')
        validate_folder(user, 'application', data['folder_id'])
        application.folder_id = data['folder_id']
    if 'model_id' in data and data['model_id'] != application.model_id:
        # 被授权的管理员不能借编辑操作关联其他人的私有模型。
        model = selected_model(data['model_id'], user)
        if model and application.user_id != user.pk:
            require_access(model, application.user, 'MODEL')
        application.model = model
    if not creating and data.get('type', application.type) != application.type:
        raise ValidationError('应用类型创建后不能修改')
    if 'work_flow' in data:
        from .flow.graph import validate_structure

        validate_structure(data['work_flow'], draft=True)
    for field in (
        'dataset_setting',
        'model_setting',
        'problem_optimization',
        'work_flow',
        'model_params_setting',
        'problem_optimization_prompt',
        'type',
        'clean_time',
        'icon',
        'tts_model_enable',
        'stt_model_enable',
        'tts_type',
        'tts_model_params_setting',
        'tts_autoplay',
        'stt_autosend',
        'file_upload_enable',
        'file_upload_setting',
    ):
        if field in data:
            setattr(application, field, data[field])
    for field in ('name', 'desc', 'prologue', 'example'):
        if field in data:
            setattr(application, field, data[field] or ([] if field == 'example' else ''))
    if 'multiple_rounds_dialogue' in data:
        application.dialogue_number = 3 if data['multiple_rounds_dialogue'] else 0
    if 'dialogue_number' in data:
        application.dialogue_number = data['dialogue_number']
    set_voice_models(application, data, user)
    if (
        application.model_id
        and application.model_params_setting
        and ('model_id' in data or 'model_params_setting' in data)
    ):
        providers.model_parameters(application.model, application.model_params_setting)
    application.updated_by = user
    application.save()
    if creating:
        ApplicationAccessToken.objects.create(application=application, created_by=user)
    if 'dataset_id_list' in data:
        allowed = available_datasets(user, application.user)
        ids = selected_ids(data, allowed)
        # 只更改当前管理员可管理的关联，保留对方不可见的知识库。
        mappings = ApplicationDatasetMapping.objects.filter(application=application, dataset__in=allowed)
        mappings.exclude(dataset_id__in=ids).delete()
        existing = set(mappings.values_list('dataset_id', flat=True))
        ApplicationDatasetMapping.objects.bulk_create(
            [
                ApplicationDatasetMapping(application=application, dataset_id=pk, created_by=user)
                for pk in ids - existing
            ]
        )
    return application


@transaction.atomic
def delete_application(application):
    """清理团队中以资源 UUID 保存的授权，应用相关外键由数据库级联删除。"""
    TeamMemberPermission.objects.filter(auth_target_type='APPLICATION', target=application.pk).delete()
    application.delete()


def chat_list(application, filters):
    """按最近天数和摘要筛选，对每个会话统计轮数、投票和标注数。"""
    chats = Chat.objects.filter(application=application)
    if filters.get('start_time'):
        end = filters['end_time']
        if timezone.localtime(end).time() == time.min:
            end = end + timedelta(days=1) - timedelta(microseconds=1)
        chats = chats.filter(created_at__range=(filters['start_time'], end))
    elif filters.get('history_day'):
        chats = chats.filter(created_at__gte=timezone.now() - timedelta(days=filters['history_day']))
    if filters.get('select_ids'):
        chats = chats.filter(pk__in=filters['select_ids'])
    if filters.get('abstract'):
        chats = chats.filter(abstract__icontains=filters['abstract'])
    # 同一个回答可有多条标注，轮数及投票统计需避免关联行重复计数。
    chats = chats.annotate(
        chat_record_count=Count('records', distinct=True),
        star_num=Count('records', filter=Q(records__vote_status=VoteChoices.STAR), distinct=True),
        trample_num=Count('records', filter=Q(records__vote_status=VoteChoices.TRAMPLE), distinct=True),
        mark_sum=Count('records__improvements'),
    ).order_by('-created_at', 'id')
    conditions = Q()
    for parameter, field in [('min_star', 'star_num'), ('min_trample', 'trample_num')]:
        if parameter in filters:
            test = Q(**{field + '__gte': filters[parameter]})
            conditions = conditions | test if filters.get('comparer') == 'or' else conditions & test
    return chats.filter(conditions)


def record_list(application, chat_id):
    """校验会话与应用归属后按轮次预取标注关系。"""
    chat = get_object_or_404(Chat, application=application, pk=chat_id)
    # 列表只返回标注编号，正文和问题由标注详情接口按需读取。
    return chat.records.prefetch_related(Prefetch('improvements', queryset=Paragraph.objects.only('pk')))


def update_sources(hits, field, change):
    """同一问题可能命中多个段落，每轮按类型批量更新去重后的来源。"""
    for kind, source in [('0', Problem), ('1', Paragraph)]:
        ids = {hit['source_id'] for hit in hits if str(hit.get('source_type')) == kind and hit.get('source_id')}
        if ids:
            source.objects.filter(pk__in=ids).update(**{field: Greatest(F(field) + change, 0)})


def get_record(application, chat_id, record_id, *, lock=False):
    """写入投票或标注前锁定目标行，并校验全部路径参数。"""
    # 访客投票需核对会话归属，复用查询中的会话关联。
    queryset = ChatRecord.objects.select_related('chat')
    if lock:
        queryset = queryset.select_for_update(of=('self',))
    return get_object_or_404(queryset, chat__application=application, chat_id=chat_id, pk=record_id)


@transaction.atomic
def vote(application, chat_id, record_id, status, guest=None):
    """只能先取消再改投，按修改前的状态撤回计数。"""
    record = get_record(application, chat_id, record_id, lock=True)
    if guest and (record.chat.participant != guest or record.chat.is_deleted):
        raise PermissionDenied()
    previous = record.vote_status
    if previous != VoteChoices.UN_VOTE and status != VoteChoices.UN_VOTE:
        raise ValidationError('已经投票，请先取消再投票')
    if previous != status:
        undo = status == VoteChoices.UN_VOTE
        field = 'star_num' if (previous if undo else status) == VoteChoices.STAR else 'trample_num'
        hits = record.details.get('search_step', {}).get('paragraph_list', [])
        # 旧记录只存有单一来源字段。
        update_sources(
            hits or [{'source_id': record.source_id, 'source_type': record.source_type}], field, -1 if undo else 1
        )
        record.vote_status = status
        record.save(update_fields=['vote_status', 'updated_at'])


@transaction.atomic
def add_to_dataset(app, user, data):
    """整批校验会话归属，再一次写入目标文档并建立问题与标注关系。"""
    document = get_object_or_404(
        Document.objects.select_for_update(of=('self',)).select_related('dataset'),
        pk=data['document_id'],
        dataset_id=data['knowledge_id'],
    )
    require_access(document.dataset, user, 'DATASET', 'MANAGE')
    ids = set(data['chat_ids'])
    rows = list(
        ChatRecord.objects.filter(chat__application=app, chat_id__in=ids)
        .select_for_update(of=('self',))
        .only('pk', 'chat_id', 'problem_text', 'answer_text')
        .order_by('chat_id', 'index')[:1001]
    )
    if len(rows) > 1000:
        raise ValidationError('一次最多添加 1000 条问答')
    if {row.chat_id for row in rows} != ids:
        raise ValidationError('选择的会话无效或没有问答')
    if any(not row.answer_text.strip() or len(row.answer_text) > 102400 for row in rows):
        raise ValidationError('请排除空回答或超过 102400 字的回答')
    limit = Problem._meta.get_field('content').max_length
    items = [
        (
            document,
            {'title': row.problem_text[:256], 'content': row.answer_text, 'problem_list': [row.problem_text[:limit]]},
        )
        for row in rows
    ]
    paragraphs = insert_paragraphs(items, user, start=document.paragraphs.count())
    relation = ChatRecord.improvements.through
    relation.objects.bulk_create(
        [relation(chatrecord=row, paragraph=paragraph) for row, paragraph in zip(rows, paragraphs)]
    )
    update_document(document, user)
    return len(paragraphs)


@transaction.atomic
def improve(application, chat_id, record_id, dataset_id, document_id, user, data):
    """将人工答案和原始提问写入同一文档，复用知识库的索引更新流程。"""
    document = get_object_or_404(Document.objects.select_related('dataset'), pk=document_id, dataset_id=dataset_id)
    require_access(document.dataset, user, 'DATASET', 'MANAGE')
    record = get_record(application, chat_id, record_id, lock=True)
    # 知识库的关联问题长度受模型限制，完整原问题始终保存在对话日志。
    limit = Problem._meta.get_field('content').max_length
    problem = data.pop('problem_text', record.problem_text)
    paragraph = create_paragraph(document, {**data, 'problem_list': [problem[:limit]]}, user)
    record.improvements.add(paragraph)
    record.updated_by = user
    record.save(update_fields=['updated_by', 'updated_at'])
    return record
