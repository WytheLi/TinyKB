"""模型目录与流式对话适配。供应商连接由后端建立，客户端只接收脱敏凭据。"""

import base64
import json
import re
from contextlib import contextmanager
from http.client import HTTPConnection
from http.client import HTTPException
from http.client import HTTPSConnection
from urllib.parse import quote
from urllib.parse import urlencode
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from cryptography.fernet import InvalidToken
from django.conf import settings
from django.utils.crypto import salted_hmac
from rest_framework.exceptions import ValidationError

from core.exceptions import AppApiException

from . import endpoints
from . import model_catalog
from . import spark
from .models import Model
from .models import ModelProvider

AZURE = 'model_azure_provider'
WENXIN = 'model_wenxin_provider'
MASK = '********'
QIANFAN_HOST = 'qianfan.baidubce.com'
# 代码仅登记已实现的调用协议和凭据字段，供应商名称、启用状态和模型清单由数据库管理。
ADAPTER_FIELDS = {
    AZURE: {'api_base': 'API 域名', 'api_key': 'API Key', 'deployment_name': '部署名', 'api_version': 'API 版本'},
    WENXIN: {'api_key': 'API Key'},
    **{code: {'api_key': 'API Key'} for code in (endpoints.DEEPSEEK, endpoints.QWEN, endpoints.GLM)},
    **{
        code: {'api_base': 'API 域名', 'api_key': 'API Key'}
        for code in (endpoints.OPENAI, endpoints.KIMI, endpoints.OLLAMA)
    },
    endpoints.SPARK: {
        'spark_api_url': 'WebSocket 地址',
        'spark_app_id': 'APP ID',
        'spark_api_key': 'API Key',
        'spark_api_secret': 'API Secret',
    },
}
OPTIONAL_FIELDS = {
    (AZURE, 'api_version'),
    (endpoints.OPENAI, 'api_base'),
    (endpoints.KIMI, 'api_base'),
    (endpoints.OLLAMA, 'api_base'),
    (endpoints.OLLAMA, 'api_key'),
}
SECRET_SUFFIXES = ('_key', '_secret')
# 联动表单沿用历史方法名，统一映射到三个只读的目录操作。
CATALOG_METHODS = {
    'model_type_list': 'model_type_list',
    'model_list': 'model_list',
    'model_form': 'model_form',
    'get_model_type_list': 'model_type_list',
    'get_model_list': 'model_list',
    'get_model_credential': 'model_form',
}


def active_providers():
    """目录和定时任务只开放已启用且具备调用适配器的供应商。"""
    return ModelProvider.objects.filter(is_active=True, code__in=ADAPTER_FIELDS)


def check_model(model):
    """在开始流式响应前检查模型状态，让客户端能区分配置失效与网络中断。"""
    if not model.is_active:
        raise ValidationError('模型已停用')
    if model.status != Model.Status.SUCCESS:
        raise ValidationError('模型未下载完成，请检查下载状态')
    if model.provider not in ADAPTER_FIELDS or not model_catalog.can_invoke(model.provider, model.model_name):
        raise ValidationError('供应商或基础模型已停用，请联系应用管理员更换模型')


def model_fields(provider):
    """表单与保存校验共用字段定义，密钥字段只显示占位符。"""
    return [
        {
            'field': field,
            'label': label,
            'input_type': 'PasswordInput' if field.endswith(SECRET_SUFFIXES) else 'TextInput',
            'required': (provider, field) not in OPTIONAL_FIELDS,
            'default_value': settings.AZURE_OPENAI_API_VERSION if field == 'api_version' else '',
            'attrs': {},
            'props_info': {},
        }
        for field, label in ADAPTER_FIELDS[provider].items()
    ]


def catalog(provider, method):
    """按序列化器确认的操作返回公开元数据，不通过方法名反射调用。"""
    source = active_providers().filter(pk=provider).first()
    if not source:
        raise ValidationError('供应商未启用')
    if method == 'model_type_list':
        return [{'key': '大语言模型', 'value': 'LLM'}]
    if method == 'model_list':
        return [
            {'name': name, 'model_type': 'LLM', 'desc': label} for name, label in model_catalog.choices(source).items()
        ]
    if method == 'model_form':
        return model_fields(provider)
    raise ValidationError('不支持的供应商操作')


def cipher():
    """使用与登录令牌分离的派生密钥，对配置进行认证加密。"""
    key = salted_hmac('tinykb.model', 'credential:v1', secret=settings.MODEL_ENCRYPTION_KEY, algorithm='sha256')
    return Fernet(base64.urlsafe_b64encode(key.digest()))


def encrypt(data):
    """凭据整体加密后再交由 ORM 保存。"""
    return cipher().encrypt(json.dumps(data).encode()).decode()


def decrypt(value):
    """密钥配置不匹配时返回固定提示。"""
    try:
        return json.loads(cipher().decrypt(value.encode()))
    except (InvalidToken, ValueError) as exc:
        raise AppApiException(503, '无法读取模型配置，请检查模型加密密钥', 503) from exc


def azure_host(endpoint):
    """限定 HTTPS 的 Azure 资源域名，拒绝用户信息、额外路径和非标准端口。"""
    try:
        parsed = urlsplit(endpoint)
        hostname = parsed.hostname or ''
        valid = parsed.scheme == 'https' and parsed.netloc.lower() in (hostname, hostname + ':443')
    except ValueError:
        valid = False
    if (
        not valid
        or parsed.path not in ('', '/')
        or parsed.query
        or parsed.fragment
        or not re.fullmatch(r'[a-z0-9-]+\.openai\.azure\.(com|cn|us)', hostname)
    ):
        raise ValidationError('请填写 Azure OpenAI 资源的 HTTPS 域名')
    return hostname


@contextmanager
def post(host, path, data, headers, *, local_http=False):
    """仅连接指定供应商，不跟随重定向或将原始服务错误返回浏览器。"""
    conn = (HTTPConnection if local_http else HTTPSConnection)(host, timeout=45)
    body = json.dumps(data).encode()
    try:
        conn.request('POST', path, body, {'Content-Type': 'application/json', **headers})
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            raise AppApiException(502, '供应商拒绝请求，请检查模型配置和额度', 502)
        yield response
    except (OSError, HTTPException, ValueError, KeyError, TypeError, IndexError, AttributeError):
        raise AppApiException(502, '供应商连接失败或返回数据异常', 502) from None
    finally:
        conn.close()


def generate(provider, name, credentials, messages):
    """将各家供应商的流式返回统一转换为增量文本。"""
    headers = {}
    body = {'messages': messages, 'stream': True}
    local_http = False
    if provider == AZURE:
        host = azure_host(credentials['api_base'])
        deployment = quote(credentials['deployment_name'], safe='')
        version = credentials.get('api_version', settings.AZURE_OPENAI_API_VERSION)
        query = urlencode({'api-version': version})
        path = f'/openai/deployments/{deployment}/chat/completions?{query}'
        headers['api-key'] = credentials['api_key']
    elif provider == WENXIN:
        # V2 用 Bearer 凭据和请求体中的模型 ID，保留知识库提示词的 system 角色。
        host = QIANFAN_HOST
        path = '/v2/chat/completions'
        headers['Authorization'] = 'Bearer ' + credentials['api_key']
        body['model'] = name
    elif provider == endpoints.SPARK:
        yield from spark.generate(name, credentials, messages)
        return
    elif provider in endpoints.CLOUD_BASES or provider == endpoints.OLLAMA:
        url = endpoints.service_url(provider)
        host = url.netloc
        local_http = url.scheme == 'http'
        path = url.path + ('/v1' if provider == endpoints.OLLAMA else '') + '/chat/completions'
        headers = endpoints.bearer(credentials.get('api_key'))
        body['model'] = name
    else:
        raise ValidationError('不支持的供应商或基础模型')
    with post(host, path, body, headers, local_http=local_http) as response:
        emitted = False
        completed = False
        for line in response:
            if not line.startswith(b'data:'):
                continue
            event = line[5:].strip()
            if event == b'[DONE]':
                completed = True
                break
            payload = json.loads(event)
            if payload.get('error') or payload.get('error_code'):
                raise AppApiException(502, '供应商未能完成本次对话', 502)
            choices = payload.get('choices')
            if not choices:
                continue
            choice = choices[0]
            completed = completed or bool(choice.get('finish_reason'))
            # 深度思考模型的 reasoning_content 不属于最终回答，不能写入对话历史。
            piece = (choice.get('delta') or {}).get('content')
            if piece:
                emitted = True
                yield piece
        if not emitted:
            raise AppApiException(502, '供应商未返回有效回答，请检查模型配置', 502)
        if not completed:
            raise AppApiException(502, '供应商响应中断，请重试', 502)


def chat(model, messages):
    """每轮对话已由 selected_model 校验模型状态，发送时才解密凭据。"""
    yield from generate(model.provider, model.model_name, decrypt(model.credential), messages)
