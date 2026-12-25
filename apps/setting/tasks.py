"""由 Celery Beat 调度供应商模型同步。"""

import logging

from celery import shared_task
from django.utils import timezone
from redis.exceptions import LockError

from core.locks import redis_lock

from . import downloads
from . import endpoints
from . import model_catalog
from . import providers
from .catalog_sync import refresh_catalog
from .models import Model

logger = logging.getLogger(__name__)


def pending_download(model_id, revision):
    """旧队列消息不能覆盖新版本进度，也不能重新创建已删除的模型。"""
    return Model.objects.filter(
        pk=model_id, updated_at=revision, provider=endpoints.OLLAMA, status=Model.Status.DOWNLOAD
    )


def download_failed(model_id, revision, error):
    """下载失败允许重新提交，不记录第三方响应、个人凭据或服务地址。"""
    logger.error('模型下载失败 model_id=%s type=%s', model_id, type(error).__name__)
    pending_download(model_id, revision).update(
        status=Model.Status.ERROR, meta={'message': '模型下载失败，请检查服务配置后重试'}, updated_at=timezone.now()
    )


def schedule_download(model_id, revision):
    """入队失败时也要结束等待状态，避免前端一直轮询。"""
    try:
        download_model.delay(model_id, revision)
    except Exception as exc:
        download_failed(model_id, revision, exc)


@shared_task
def download_model(model_id, revision):
    """任务仅传递主键与版本号，提交之后由 Worker 读取已加密的个人配置。"""
    current = pending_download(model_id, revision)
    model = current.first()
    if model is None:
        return
    try:
        if not model_catalog.can_invoke(model.provider, model.model_name, model.model_type):
            raise ValueError('供应商或模型已停用')
        if downloads.needs_download(model.model_name, providers.decrypt(model.credential), model.model_type):
            downloads.pull(model, current)
        current.update(status=Model.Status.SUCCESS, meta={}, updated_at=timezone.now())
    except Exception as exc:
        download_failed(model_id, revision, exc)


@shared_task
def refresh_provider_models():
    """按供应商独立加锁、更新和记录结果，一家异常不影响其他供应商。"""
    for provider in providers.active_providers().values_list('code', flat=True):
        try:
            with redis_lock(model_catalog.catalog_key(provider), timeout=120, blocking_timeout=0):
                count = refresh_catalog(provider)
            if count:
                logger.info('供应商模型目录已更新 provider=%s count=%d', provider, count)
            else:
                logger.info('未配置目录查询凭据，跳过同步 provider=%s', provider)
        except LockError:
            logger.info('供应商模型目录正在同步 provider=%s', provider)
        except model_catalog.CatalogError as exc:
            logger.error('供应商模型目录同步失败 provider=%s reason=%s', provider, exc)
        except Exception as exc:
            # HTTP 客户端异常可能包含请求头，只记录异常类型。
            logger.error('供应商模型目录同步失败 provider=%s type=%s', provider, type(exc).__name__)
