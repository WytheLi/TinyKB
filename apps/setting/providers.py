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
from . import inference
from . import model_catalog
from . import parameters
from . import spark
from .capabilities import ADAPTER_FIELDS
from .capabilities import AZURE
from .capabilities import MODEL_TYPES
from .capabilities import OPTIONAL_FIELDS
from .capabilities import SECRET_SUFFIXES
from .capabilities import WENXIN
from .models import Model
from .models import ModelProvider

# 工作流、知识库与表单端点共用同一组参数约束。
model_parameters = parameters.model_parameters
model_params_form = parameters.model_params_form

MASK = '********'
QIANFAN_HOST = 'qianfan.baidubce.com'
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


def check_model(model, model_type='LLM'):
    """在开始流式响应前检查模型状态，让客户端能区分配置失效与网络中断。"""
    if not model.is_active:
        raise ValidationError('模型已停用')
    if model.status != Model.Status.SUCCESS:
        raise ValidationError('模型未下载完成，请检查下载状态')
    if model.model_type != model_type or model_type not in ADAPTER_FIELDS.get(model.provider, {}):
        raise ValidationError('模型类型与当前用途不匹配')
    if not model_catalog.can_invoke(model.provider, model.model_name, model_type):
        raise ValidationError('供应商或基础模型已停用，请联系应用管理员更换模型')


def model_fields(provider, model_type='LLM'):
    """表单与保存校验共用字段定义，密钥字段只显示占位符。"""
    return [
        {
            'field': field,
            'label': label,
            'input_type': 'PasswordInput' if field.endswith(SECRET_SUFFIXES) else 'TextInput',
            'required': (provider, field) not in OPTIONAL_FIELDS,
            'default_value': (
                settings.AZURE_OPENAI_API_VERSION
                if field == 'api_version'
                else inference.SPEECH_URLS.get((provider, model_type), '') if field.endswith('_url') else ''
            ),
            'attrs': {},
            'props_info': {},
        }
        for field, label in ADAPTER_FIELDS[provider][model_type].items()
    ]


def catalog(provider, method, model_type='LLM'):
    """按序列化器确认的操作返回公开元数据，不通过方法名反射调用。"""
    source = active_providers().filter(pk=provider).first()
    if not source:
        raise ValidationError('供应商未启用')
    if method == 'model_type_list':
        return [{'key': MODEL_TYPES[kind], 'value': kind} for kind in ADAPTER_FIELDS[provider]]
    if model_type not in ADAPTER_FIELDS[provider]:
        raise ValidationError('供应商不支持该模型类型')
    if method == 'model_list':
        return [
            {'name': name, 'model_type': model_type, 'desc': label}
            for name, label in model_catalog.choices(source, model_type).items()
        ]
    if method == 'model_form':
        return model_fields(provider, model_type)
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


class ChatDelta(str):
    """保持纯文本调用约定，允许对话界面单独消费思考片段。"""

    def __new__(cls, content, reasoning_content):
        """拼接正文时不会把思考过程混入下一轮的上下文。"""
        value = super().__new__(cls, content)
        value.reasoning_content = reasoning_content
        return value


def generate(provider, name, credentials, messages, params=None, *, reasoning=False):
    """将各家供应商的流式返回统一转换为增量文本。"""
    headers = {}
    body = {'messages': messages, 'stream': True, **(params or {})}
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
        yield from spark.generate(name, credentials, messages, params)
        return
    elif provider == endpoints.TENCENT and credentials.get('api_key'):
        # 混元视觉模型接受 OpenAI 格式的文本和图片数组，与使用 Secret ID 的 SDK 分开。
        host = 'api.hunyuan.cloud.tencent.com'
        path = '/v1/chat/completions'
        headers = endpoints.bearer(credentials['api_key'])
        body['model'] = name
    elif provider in (endpoints.BEDROCK, endpoints.TENCENT):
        yield from inference.cloud_chat(provider, name, credentials, messages, params or {})
        return
    elif provider in endpoints.CLOUD_BASES or provider in endpoints.SELF_HOSTED:
        url = endpoints.service_url(provider, credentials.get('api_base'))
        host = url.netloc
        local_http = url.scheme == 'http'
        path = url.path + ('/v1' if provider in endpoints.SELF_HOSTED else '') + '/chat/completions'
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
            delta = choice.get('delta') or {}
            piece = delta.get('content') or ''
            thought = delta.get('reasoning_content') or delta.get('reasoning')
            if piece:
                emitted = True
            if reasoning and thought:
                yield ChatDelta(piece, thought)
            elif piece:
                yield piece
        if not emitted:
            raise AppApiException(502, '供应商未返回有效回答，请检查模型配置', 502)
        if not completed:
            raise AppApiException(502, '供应商响应中断，请重试', 502)


def chat(model, messages, params=None, *, mcp_servers=None):
    """每轮对话已由 selected_model 校验模型状态，发送时才解密凭据。"""
    values = model_parameters(model, params)
    credentials = decrypt(model.credential)
    if mcp_servers:
        from .multimodal import tool_chat

        yield from tool_chat(model, credentials, messages, values, mcp_servers)
    else:
        yield from generate(model.provider, model.model_name, credentials, messages, values, reasoning=True)


def generate_image(model, prompt, params=None, *, negative_prompt=None):
    """由模型配置决定生成张数和尺寸，返回可嵌入答案的图片列表。"""
    from .multimodal import generate_images

    return generate_images(model, decrypt(model.credential), prompt, model_parameters(model, params), negative_prompt)


def complete(model, messages, params=None):
    """非流式调用复用流式供应商协议与错误处理。"""
    return ''.join(chat(model, messages, params))


def embed(model, texts):
    """批量计算文本向量，返回结果与输入顺序一一对应。"""
    return inference.embed(model, decrypt(model.credential), texts)


def embed_query(model, text):
    """将搜索问题编码到知识库使用的向量空间。"""
    return inference.embed(model, decrypt(model.credential), [text], query=True)[0]


def rerank(model, query, documents, top_n=None):
    """带原始元数据返回按相关度重排的文档。"""
    return inference.rerank(model, decrypt(model.credential), query, documents, top_n)


def speech_to_text(model, audio, filename='audio.mp3'):
    """将客户端录音转为纯文本。"""
    return inference.transcribe(model, decrypt(model.credential), audio, filename)


def text_to_speech(model, text, params=None):
    """合成音频并返回 MP3 字节。"""
    return inference.synthesize(model, decrypt(model.credential), text, model_parameters(model, params))
