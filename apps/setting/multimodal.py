"""图像生成与模型自动选择 MCP 工具。"""

import base64
import json
from urllib.parse import urlsplit

from rest_framework.exceptions import ValidationError

from apps.function_lib import mcp

from . import endpoints
from . import inference
from .capabilities import AZURE
from .capabilities import WENXIN


def hunyuan_images(keys, prompt, params, negative_prompt):
    """混元轻量版一次返回一张图，使用云端 URL 响应避免 SDK 返回大块编码数据。"""
    from tencentcloud.hunyuan.v20230901.models import TextToImageLiteRequest

    payload = TextToImageLiteRequest()
    payload.Prompt = prompt
    payload.NegativePrompt = negative_prompt
    payload.RspImgType = 'url'
    payload.Style = params.get('Style', '201')
    payload.Resolution = params.get('Resolution', '768:768')
    client = inference.hunyuan(keys, 'ap-guangzhou')
    return [{'url': client.TextToImageLite(payload).ResultImage}]


def bailian_images(model, keys, prompt, params, negative_prompt):
    """百炼万相通过 DashScope SDK 等待生成任务，密钥仅传入本次请求。"""
    from dashscope import ImageSynthesis

    result = ImageSynthesis.call(
        api_key=keys['api_key'],
        model=model.model_name,
        prompt=prompt,
        negative_prompt=negative_prompt,
        size=params.get('size', '1024*1024'),
        style=params.get('style', '<auto>'),
        n=params.get('n', 1),
    )
    if result.status_code != 200:
        raise ValueError('图像生成失败')
    return result.output['results']


@inference.protected
def generate_images(model, keys, prompt, params, negative_prompt=None):
    """只接受供应商返回的 HTTP 图片或受限长度的内嵌图片，服务端不回源下载。"""
    if model.model_type != 'TTI' or not prompt.strip():
        raise ValidationError('请选择图像生成模型并填写提示词')
    if model.provider == endpoints.TENCENT:
        rows = hunyuan_images(keys, prompt, params, negative_prompt)
    elif model.provider == endpoints.BAILIAN:
        rows = bailian_images(model, keys, prompt, params, negative_prompt)
    else:
        if negative_prompt:
            prompt += '\n避免出现：' + negative_prompt
        body = {'model': model.model_name, 'prompt': prompt, **params}
        if model.provider == endpoints.SILICON:
            body['image_size'] = body.pop('size', '1024x1024')
            body['batch_size'] = body.pop('n', 1)
        result = inference.request(model, keys, '/images/generations', body)
        rows = result.get('data') or result.get('images') or []
    images = []
    for item in rows:
        url = item.get('url')
        if url and urlsplit(url).scheme in ('https', 'http') and urlsplit(url).hostname:
            images.append(url)
        elif encoded := item.get('b64_json'):
            base64.b64decode(encoded, validate=True)
            images.append('data:image/png;base64,' + encoded)
        else:
            raise ValueError('图片数据格式无效')
    if not 1 <= len(images) <= 4:
        raise ValueError('图片数量异常')
    return images


@inference.protected
def next_message(model, keys, body):
    """工具选择阶段读取一条完整消息，不执行未声明的函数。"""
    reply = inference.request(model, keys, '/chat/completions', body)
    return reply['choices'][0]['message']


def tool_chat(model, keys, messages, values, servers):
    """限制自动工具调用轮次和次数，结果只写入当前会话的上下文副本。"""
    if model.provider not in (AZURE, WENXIN, *endpoints.CLOUD_BASES, *endpoints.SELF_HOSTED):
        raise ValidationError('当前模型不支持 MCP 工具选择')
    choices = {item['name']: item for item in mcp.list_tools(servers)}
    if not choices:
        raise ValidationError('所选服务未提供工具')
    tools = [
        {
            'type': 'function',
            'function': {
                'name': key,
                'description': item['description'],
                'parameters': item['inputSchema'],
            },
        }
        for key, item in choices.items()
    ]
    history = list(messages)
    for turn in range(5):
        body = {'model': model.model_name, 'messages': history, 'tools': tools, **values}
        message = next_message(model, keys, body)
        calls = message.get('tool_calls')
        if not calls:
            if not message.get('content'):
                raise ValidationError('模型未返回有效结果')
            yield message['content']
            return
        if turn == 4 or len(calls) > 4:
            raise ValidationError('模型工具调用次数过多')
        history.append(message)
        for call in calls:
            try:
                name = call['function']['name']
                args = json.loads(call['function']['arguments'])
                server = choices[name]['server']
                key = call['id']
            except (ValueError, TypeError, KeyError):
                raise ValidationError('模型返回了无效的工具调用') from None
            value = mcp.call_tool({server: {}}, name, args)
            history.append({'role': 'tool', 'tool_call_id': key, 'content': value})
