"""从供应商接口获取并校验完整的公共对话模型列表，再交给目录服务落库。"""

import json
import time
from datetime import datetime
from http.client import HTTPConnection
from http.client import HTTPSConnection
from urllib.parse import urlencode

from django.conf import settings
from django.utils import timezone

from . import endpoints
from . import model_catalog
from . import providers
from .model_catalog import CatalogError

MAX_RESPONSE_BYTES = 4 * 1024 * 1024


def request_models(host, path, headers, *, local_http=False, field='data'):
    """不跟随重定向，限制等待时间和响应大小，只有部署者配置的 Ollama 可使用 HTTP。"""
    connection = (HTTPConnection if local_http else HTTPSConnection)(host, timeout=15)
    try:
        connection.request('GET', path, headers={'Accept': 'application/json', **headers})
        response = connection.getresponse()
        if response.status != 200:
            raise CatalogError(f'模型列表请求失败 HTTP {response.status}')
        raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise CatalogError('模型列表响应过大')
        payload = json.loads(raw)
    finally:
        connection.close()
    # 不用残缺的分页结果覆盖旧目录。
    if not isinstance(payload, dict) or payload.get('error') or payload.get('nextLink') or payload.get('has_more'):
        raise CatalogError('模型列表响应不完整')
    rows = payload.get(field)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise CatalogError('无效的模型列表')
    return rows


def qianfan_chat(row):
    """根据千帆模型类型、接入点和输入输出模态筛选可用于文字对话的模型。"""
    if row.get('type') not in (None, 'chat') or row.get('status') not in (None, 'active', 'new', 'soon_offline'):
        return False
    endpoints = row.get('endpoints')
    if isinstance(endpoints, str):
        endpoints = [item.strip() for item in endpoints.split(',')]
    # type 和 endpoints 都是可选字段，至少一项需要明确表示支持对话。
    if endpoints is None and not row.get('type'):
        return False
    if endpoints is not None and '/v2/chat/completions' not in endpoints:
        return False
    architecture = row.get('architecture') or {}
    for field in ('input_modalities', 'output_modalities'):
        if field in architecture and 'text' not in architecture[field]:
            return False
    # 某些版本只返回类似 text+image->text 的简写。
    modality = architecture.get('modality')
    return not modality or all('text' in side.split('+') for side in modality.split('->'))


def azure_chat(row):
    """Azure 资源返回的专属微调模型不能加入所有用户共享的基础模型列表。"""
    capabilities = row.get('capabilities') or {}
    return (
        not row.get('fine_tune')
        and not row.get('model')
        and row.get('status') in (None, 'succeeded')
        and capabilities.get('chat_completion') is True
        and capabilities.get('inference') is not False
    )


def compatible_chat(row):
    """兼容接口常混合列出图像、语音、向量等端点，剔除非对话和私有微调模型。"""
    name = row.get('id')
    if not isinstance(name, str):
        raise CatalogError('无效的模型标识')
    if name.startswith(('ft:', 'dall-e', 'sora-', 'whisper-', 'tts-', 'davinci-', 'babbage-', 'codex-')):
        return False
    excluded = ('embed', 'rerank', 'moderation', 'realtime', 'audio', 'transcribe', 'image', 'tts-', 'asr-')
    return not any(part in name.lower() for part in excluded)


def public_models(provider, rows):
    """限制共享数据为调用 ID、展示名称和退役时间，排除账号额度及不支持的模型。"""
    eligible = {providers.WENXIN: qianfan_chat, providers.AZURE: azure_chat}.get(provider, compatible_chat)
    models = {}
    now = time.time()
    for row in rows:
        if not eligible(row):
            continue
        name = row.get('id')
        if not isinstance(name, str) or not 0 < len(name) <= 128 or not name.isprintable() or name.strip() != name:
            raise CatalogError('无效的模型标识')
        if provider == providers.WENXIN:
            label = row.get('model_name') or name
            if not isinstance(label, str):
                raise CatalogError('无效的模型名称')
            expires = row.get('shutdown_time')
        else:
            label = name
            expires = (row.get('deprecation') or {}).get('inference') if provider == providers.AZURE else None
        retired_at = None
        if expires is not None:
            # 兼容秒、毫秒时间戳，在两次同步之间也按已公布的时间停止展示。
            if expires >= 10**12:
                expires /= 1000
            if expires <= now:
                continue
            retired_at = datetime.fromtimestamp(expires, tz=timezone.get_default_timezone())
        elif provider == providers.WENXIN and row.get('status') == 'soon_offline':
            label = f'{label}（即将下线）'
        if len(label) > 256:
            raise CatalogError('无效的模型名称')
        models[name] = {'label': label, 'retired_at': retired_at}
    return models


def installed_models(key):
    """Ollama 目录与个人配置使用相同服务地址，查询凭据分别由管理员和当前用户提供。"""
    url = endpoints.service_url(endpoints.OLLAMA)
    rows = request_models(
        url.netloc, url.path + '/api/tags', endpoints.bearer(key), local_http=url.scheme == 'http', field='models'
    )
    names = [row.get('name') or row.get('model') for row in rows]
    if not all(isinstance(name, str) and name for name in names):
        raise CatalogError('无效的本地模型列表')
    return names


def compatible_models(provider):
    """无查询接口时使用部署者提供的对话模型 ID，Ollama 同时列出已安装模型。"""
    configured = settings.MODEL_CATALOG_MODELS.get(provider, [])
    if not isinstance(configured, list):
        raise CatalogError('模型 ID 配置必须为列表')
    key = settings.MODEL_CATALOG_API_KEYS.get(provider)
    if provider == endpoints.OLLAMA:
        if not settings.MODEL_PROVIDER_ENDPOINTS.get(provider):
            return []
        configured = [*configured, *installed_models(key)]
    elif not configured and key and provider != endpoints.SPARK:
        url = endpoints.service_url(provider)
        return request_models(url.netloc, url.path + '/models', endpoints.bearer(key))
    return [{'id': name} for name in configured]


def refresh_catalog(provider):
    """目录凭据只在 Worker 中读取，不进入任务消息、缓存或日志。未配置时跳过。"""
    if provider == providers.WENXIN:
        key = settings.QIANFAN_CATALOG_API_KEY
        if not key:
            return 0
        rows = request_models(providers.QIANFAN_HOST, '/v2/models', {'Authorization': 'Bearer ' + key})
    elif provider == providers.AZURE:
        key = settings.AZURE_OPENAI_CATALOG_API_KEY
        endpoint = settings.AZURE_OPENAI_CATALOG_ENDPOINT
        if not key or not endpoint:
            return 0
        host = providers.azure_host(endpoint)
        query = urlencode({'api-version': settings.AZURE_OPENAI_API_VERSION})
        rows = request_models(host, '/openai/models?' + query, {'api-key': key})
    elif provider in providers.ADAPTER_FIELDS:
        rows = compatible_models(provider)
        if not rows:
            return 0
    else:
        raise CatalogError('无效的模型供应商')

    # 完整响应先在事务外解析，失败时保留上次成功的结果。
    return model_catalog.publish(provider, public_models(provider, rows))
