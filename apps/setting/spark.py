"""讯飞星火签名及增量响应，WebSocket 仅允许连接指定官方域名。"""

import base64
import hmac
import json
import re
from email.utils import formatdate
from urllib.parse import urlencode

from rest_framework.exceptions import ValidationError
from websocket import WebSocketException
from websocket import create_connection

from core.exceptions import AppApiException

HOST = 'spark-api.xf-yun.com'


def chat_path(url):
    """只接受版本化的星火对话路径，禁止将签名和用户输入发往第三方。"""
    match = re.fullmatch(r'wss://spark-api\.xf-yun\.com(/v\d+\.\d+/chat)', url)
    if not match:
        raise ValidationError('请输入星火官方的 WebSocket 对话地址')
    return match.group(1)


def signed_url(credentials):
    """按星火鉴权格式对主机、日期和请求行签名，不记录带签名的完整地址。"""
    path = chat_path(credentials['spark_api_url'])
    return f'wss://{HOST}{path}?' + signed_query(credentials, HOST, path)


def signed_query(credentials, host, path, method='GET'):
    """对话、语音和向量接口共用签名规则，请求地址由各适配器固定。"""
    date = formatdate(usegmt=True)
    message = f'host: {host}\ndate: {date}\n{method} {path} HTTP/1.1'
    digest = hmac.digest(credentials['spark_api_secret'].encode(), message.encode(), 'sha256')
    key = credentials['spark_api_key']
    signature = base64.b64encode(digest).decode()
    auth = f'api_key="{key}", algorithm="hmac-sha256", headers="host date request-line", signature="{signature}"'
    return urlencode({'authorization': base64.b64encode(auth.encode()).decode(), 'date': date, 'host': host})


def generate(name, credentials, messages, params=None):
    """一次对话使用一个连接，收到结束帧前断开时按流中断处理。"""
    url = signed_url(credentials)
    body = {
        'header': {'app_id': credentials['spark_app_id']},
        'parameter': {'chat': {'domain': name, **(params or {})}},
        'payload': {'message': {'text': messages}},
    }
    try:
        socket = create_connection(url, timeout=45, redirect_limit=0)
        try:
            if socket.getstatus() != 101:
                raise AppApiException(502, '星火服务连接失败', 502)
            socket.send(json.dumps(body))
            emitted = False
            while True:
                event = json.loads(socket.recv())
                if event['header']['code'] != 0:
                    raise AppApiException(502, '星火服务拒绝请求，请检查模型配置和额度', 502)
                choices = event['payload']['choices']
                for piece in choices['text']:
                    if piece.get('content'):
                        emitted = True
                        yield piece['content']
                if choices['status'] == 2:
                    if not emitted:
                        raise AppApiException(502, '星火服务未返回有效回答', 502)
                    return
        finally:
            socket.close()
    except (WebSocketException, OSError, ValueError, KeyError, TypeError, AttributeError):
        raise AppApiException(502, '星火服务连接失败或返回数据异常', 502) from None
