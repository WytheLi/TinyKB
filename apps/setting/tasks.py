"""由 Celery Beat 调度供应商模型同步。"""

import logging

from celery import shared_task
from redis.exceptions import LockError

from core.locks import redis_lock

from . import model_catalog
from . import providers
from .catalog_sync import refresh_catalog

logger = logging.getLogger(__name__)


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
