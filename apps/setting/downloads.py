"""按部署者许可拉取 Ollama 模型，保存可公开的分层进度。"""

import json
import re
from http.client import HTTPException
from time import monotonic

from django.conf import settings
from rest_framework.exceptions import ValidationError

from core.exceptions import AppApiException

from . import catalog_sync
from . import endpoints
from . import model_catalog
from . import providers


def needs_download(name, credentials):
    """只触发管理员显式列出的模型下载，禁止任意远程仓库和大文件占用服务磁盘。"""
    try:
        installed = catalog_sync.installed_models(credentials.get('api_key'))
    except (OSError, HTTPException, ValueError, model_catalog.CatalogError):
        raise AppApiException(502, '获取本地模型列表失败，请检查 Ollama 配置', 502) from None
    if name in installed or name + ':latest' in installed:
        return False
    permitted = settings.MODEL_CATALOG_MODELS.get(endpoints.OLLAMA, [])
    if not isinstance(permitted, list) or name not in permitted:
        raise ValidationError('本机未安装该模型，请联系管理员更新可下载的模型清单')
    return True


def pull(model, current):
    """流式读取每个分层的最新进度，最多每秒写库一次，模型被删除时及时关闭连接。"""
    url = endpoints.service_url(endpoints.OLLAMA)
    credentials = providers.decrypt(model.credential)
    headers = endpoints.bearer(credentials.get('api_key'))
    body = {'model': model.model_name, 'stream': True}
    layers = {}
    last_write = None
    with providers.post(
        url.netloc, url.path + '/api/pull', body, headers, local_http=url.scheme == 'http'
    ) as response:
        for line in response:
            item = json.loads(line)
            if item.get('error'):
                raise ValueError('下载失败')
            if item.get('status') == 'success':
                return
            digest = item.get('digest')
            # 状态文本和错误消息都可能包含服务端路径，只提取摘要和字节数。
            if digest and re.fullmatch(r'(?:sha256:)?[0-9a-f]{64}', digest):
                layer = layers.setdefault(digest, {'digest': digest, 'index': len(layers)})
                total = max(0, int(item.get('total', 0)))
                completed = max(0, int(item.get('completed', 0)))
                progress = min(100, completed * 100 // total) if total else 0
                layer.update(
                    progress=progress,
                    status='success' if progress == 100 else 'pulling',
                    details=f'{completed}/{total}',
                )
            now = monotonic()
            if last_write is None or now - last_write >= 1:
                if not current.update(meta={'down_model_chunk': list(layers.values())}):
                    return
                last_write = now
    # HTTP 成功仅表示连接建立，流中缺失 success 帧时不能把未完成的模型交给对话。
    raise ValueError('下载中断')
