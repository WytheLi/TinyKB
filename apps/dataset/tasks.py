"""网页采集任务。Redis 只保存任务进度和资源编号，正文留在数据库中。"""

import logging
from datetime import timedelta
from uuid import uuid4

from celery import shared_task
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db.models import Count
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError

from apps.setting.access import visible
from core.exceptions import AppApiException
from core.permissions import can_use_workspace

from . import files
from . import processing
from . import services
from . import web
from .models import Dataset
from .models import Document
from .models import DocumentSource
from .processing import JOB_TTL

logger = logging.getLogger(__name__)


def job_key(user_id, task_id):
    """只有提交任务的账户能查询进度。"""
    return f'dataset:job:{user_id}:{task_id}'


def enqueue(user, operation, data, dataset_id=None):
    """请求校验通过后入队，消息未送达时清理等待标记。"""
    task_id = str(uuid4())
    key = job_key(user.pk, task_id)
    if operation in processing.OPERATIONS:
        processing.claim(managed_dataset(user, dataset_id), operation, data, task_id)
    try:
        cache.set(key, {'status': 'queued'}, JOB_TTL)
        run_web_job.apply_async(
            args=(task_id, str(user.pk), operation, data, str(dataset_id) if dataset_id else None),
            task_id=task_id,
            expires=300,
            retry=False,
        )
    except Exception as exc:
        processing.fail(operation, task_id)
        cache.delete(key)
        logger.exception('站点任务入队失败 task_id=%s', task_id)
        raise AppApiException(503, '暂时无法提交任务，请检查任务队列', 503) from exc
    return {'task_id': task_id}


def managed_dataset(user, dataset_id):
    """任务执行和返回结果时重新检查团队授权，避免权限撤销后仍能访问。"""
    return get_object_or_404(visible(Dataset.objects.all(), user, 'DATASET', 'MANAGE'), pk=dataset_id)


def execute_job(user, operation, data, dataset_id, task_id):
    """复用同步接口的采集和事务逻辑，将结果缩减为资源编号。"""
    if operation == 'create':
        dataset = web.create_web(data, user)
        return {'dataset_id': str(dataset.pk)}
    dataset = managed_dataset(user, dataset_id)
    if operation == 'import':
        rows = web.import_urls(dataset, data, user)
        return {'dataset_id': dataset_id, 'documents': [str(row.pk) for row in rows]}
    if operation in processing.OPERATIONS:
        processing.run(dataset, operation, data, user, task_id)
    elif operation == 'sync':
        web.sync_web(dataset, data['sync_type'], user)
    else:
        raise ValidationError('不支持此操作')
    return {}


@shared_task(ignore_result=True)
def run_web_job(task_id, user_id, operation, data, dataset_id):
    """拒绝已失效或重复投递的任务，不向浏览器返回内部异常。"""
    key = job_key(user_id, task_id)
    if cache.get(key) != {'status': 'queued'} or not cache.add(key + ':started', True, JOB_TTL):
        return
    cache.set(key, {'status': 'running'}, JOB_TTL)
    try:
        user = get_user_model().objects.filter(pk=user_id).first()
        if not user or not can_use_workspace(user):
            raise PermissionDenied()
        result = execute_job(user, operation, data, dataset_id, task_id)
        state = {'status': 'success', **result}
    except ValidationError as exc:
        detail = exc.detail
        state = {
            'status': 'failed',
            'message': str(detail[0]) if isinstance(detail, list) and detail else '导入数据有误',
        }
    except Exception:
        logger.exception('文档任务失败 task_id=%s operation=%s', task_id, operation)
        state = {'status': 'failed', 'message': '文档处理失败，请检查资源及操作权限'}
    if state['status'] == 'failed':
        processing.fail(operation, task_id)
    cache.set(key, state, JOB_TTL)


@shared_task(ignore_result=True)
def cleanup_sources():
    """清理失效的排队任务、到期附件及超过两小时仍没有文档引用的原件。"""
    processing.expire_queued(Document.objects.filter(task_id__isnull=False))
    files.cleanup()
    expired = timezone.now() - timedelta(hours=2)
    DocumentSource.objects.filter(documents=None, created_at__lt=expired).defer('content').delete()


def job_status(user, task_id):
    """恢复原有同步响应结构，批量汇总文档的段落数。"""
    state = cache.get(job_key(user.pk, task_id))
    if not state:
        raise NotFound('任务不存在或已过期')
    if state['status'] != 'success':
        return state
    result = True
    if 'dataset_id' in state:
        dataset = managed_dataset(user, state['dataset_id'])
        if 'documents' in state:
            rows = dataset.documents.filter(pk__in=state['documents']).annotate(paragraph_count=Count('paragraphs'))
            indexed = {str(item.pk): services.document_data(item) for item in rows}
            result = [indexed[pk] for pk in state['documents'] if pk in indexed]
        else:
            result = services.dataset_data(dataset, user, include_documents=True)
    return {'status': 'success', 'result': result}
