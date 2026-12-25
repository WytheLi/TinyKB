"""管理公共模型目录的持久化、可用性和 Redis 缓存。"""

from datetime import datetime
from functools import partial

from django.core.cache import cache
from django.db import transaction
from django.db.models import Exists
from django.db.models import OuterRef
from django.db.models import Q
from django.utils import timezone
from redis.exceptions import RedisError

from .models import ModelProvider
from .models import ProviderModel


class CatalogError(Exception):
    """只包含本地生成的目录错误说明，允许记录到 Worker 日志。"""


def catalog_key(provider, model_type='LLM'):
    """供应商目录和对应的同步锁共用供应商标识。"""
    return f'model-catalog:{provider}:{model_type}'


def listed_models(model_type='LLM'):
    """下拉列表、表单校验和保存只使用已上架的对话模型。"""
    rows = ProviderModel.objects.filter(is_listed=True)
    return rows.filter(model_type=model_type) if model_type else rows


def selectable(provider, name, model_type='LLM'):
    """写入个人配置前以数据库为准，防止旧页面提交已下架或过期的选项。"""
    return (
        listed_models(model_type)
        .filter(provider_id=provider, provider__is_active=True, model_name=name)
        .filter(Q(retired_at__isnull=True) | Q(retired_at__gt=timezone.now()))
        .exists()
    )


def can_invoke(provider, name, model_type='LLM'):
    """个人部署可继续调用已移出公共列表的模型，明确退役或被禁用的服务除外。"""
    retired = ProviderModel.objects.filter(
        provider_id=OuterRef('pk'), model_type=model_type, model_name=name, retired_at__lte=timezone.now()
    )
    return ModelProvider.objects.filter(pk=provider, is_active=True).filter(~Exists(retired)).exists()


def choices(provider, model_type='LLM'):
    """缓存目录和原始退役时间，每次读取按当前时间过滤已退役模型。"""
    key = catalog_key(provider.pk, model_type)
    revision = provider.updated_at.isoformat()
    try:
        snapshot = cache.get(key)
    except RedisError:
        snapshot = None
    # 版本随同步事务一起更新，即使旧请求稍后才回填缓存，也不能覆盖当前目录。
    if snapshot is None or snapshot['revision'] != revision:
        rows = (
            listed_models(model_type).filter(provider=provider).values_list('model_name', 'display_name', 'retired_at')
        )
        snapshot = {
            'revision': revision,
            'models': [(name, label, end.timestamp() if end else None) for name, label, end in rows],
        }
        transaction.on_commit(partial(cache.set, key, snapshot, timeout=1800), robust=True)

    now = timezone.now().timestamp()
    result = {}
    for name, label, expires in snapshot['models']:
        if expires is not None:
            if expires <= now:
                continue
            end = datetime.fromtimestamp(expires, tz=timezone.get_default_timezone())
            label = f'{label}（{end.date()} 退役）'
        result[name] = label
    return result


@transaction.atomic
def publish(provider, models, model_type='LLM'):
    """锁定单个供应商，批量更新公共目录。上游请求在事务外完成。"""
    # 在唯一的写入入口拒绝空列表，避免把已有模型全部下架。
    if not models:
        raise CatalogError('供应商未返回可用的对话模型')
    source = ModelProvider.objects.select_for_update().get(pk=provider, is_active=True)
    existing = ProviderModel.objects.filter(provider=source, model_type=model_type)
    now = timezone.now()
    rows = [
        ProviderModel(
            provider=source,
            model_type=model_type,
            model_name=name,
            display_name=item['label'],
            sort_order=index,
            retired_at=item['retired_at'],
        )
        for index, (name, item) in enumerate(models.items())
    ]

    # 保留原有主键和创建记录，模型重新上架时恢复同一行。
    ProviderModel.objects.bulk_create(
        rows,
        batch_size=500,
        update_conflicts=True,
        unique_fields=('provider', 'model_type', 'model_name'),
        update_fields=('display_name', 'sort_order', 'retired_at', 'is_listed', 'updated_at'),
    )
    existing.filter(is_listed=True).exclude(model_name__in=models).update(is_listed=False, updated_at=now)
    source.last_synced_at = now
    source.save(update_fields=('last_synced_at', 'updated_at'))
    transaction.on_commit(partial(cache.delete, catalog_key(provider, model_type)), robust=True)
    return len(rows)
