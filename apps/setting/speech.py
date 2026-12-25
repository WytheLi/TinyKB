"""星火与火山的语音流式协议，固定连接官方服务并校验返回帧。"""

import base64
import gzip
import json
import struct
from contextlib import contextmanager
from http.client import HTTPSConnection
from io import BytesIO
from urllib.parse import urlsplit
from uuid import uuid4

from websocket import create_connection

from . import endpoints as ep
from . import spark

URLS = {
    (ep.SPARK, 'TTS'): 'wss://tts-api.xfyun.cn/v2/tts',
    (ep.SPARK, 'STT'): 'wss://iat-api.xfyun.cn/v2/iat',
    (ep.VOLC, 'TTS'): 'wss://openspeech.bytedance.com/api/v1/tts/ws_binary',
    (ep.VOLC, 'STT'): 'wss://openspeech.bytedance.com/api/v2/asr',
}

LIMIT = 32 * 1024 * 1024


def encode(data):
    """语音帧和向量请求的内容均按标准 Base64 传输。"""
    return base64.b64encode(data).decode()


def spark_vector(keys, text, query=False):
    """星火文档和查询分别使用配对的编码器，按小端浮点数解码响应。"""
    host = 'cn-huabei-1.xf-yun.com'
    path = '/v1/private/s50d55a16' if query else '/v1/private/sa8a05c27'
    params = spark.signed_query(keys, host, path, 'POST')
    raw = json.dumps({'messages': [{'content': text, 'role': 'user'}]}).encode()
    body = {
        'header': {'app_id': keys['spark_app_id'], 'uid': uuid4().hex, 'status': 3},
        'parameter': {'emb': {'feature': {'encoding': 'utf8'}}},
        'payload': {'messages': {'text': encode(raw)}},
    }
    connection = HTTPSConnection(host, timeout=45)
    try:
        connection.request(
            'POST', path + '?' + params, json.dumps(body).encode(), {'Content-Type': 'application/json'}
        )
        response = connection.getresponse()
        result = json.loads(response.read(1024 * 1024))
        if response.status != 200 or result['header']['code'] != 0:
            raise ValueError('星火编码失败')
        vector = base64.b64decode(result['payload']['feature']['text'])
        return [value[0] for value in struct.iter_unpack('<f', vector)]
    finally:
        connection.close()


@contextmanager
def connection(model, keys):
    """每个请求独占签名和连接，禁止供应商重定向到其他域名。"""
    headers = {}
    if model.provider == ep.BAILIAN:
        url = 'wss://dashscope.aliyuncs.com/api-ws/v1/inference'
        headers['Authorization'] = 'Bearer ' + keys['api_key']
    else:
        url = URLS[(model.provider, model.model_type)]
        if model.provider == ep.SPARK:
            parsed = urlsplit(url)
            url += '?' + spark.signed_query(keys, parsed.hostname, parsed.path)
        else:
            headers['Authorization'] = 'Bearer; ' + keys['volcanic_token']
    socket = create_connection(url, header=headers, timeout=60, redirect_limit=0)
    try:
        if socket.getstatus() != 101:
            raise ValueError('语音服务连接失败')
        yield socket
    finally:
        socket.close()


def spark_response(socket, audio=False):
    """读取星火分片，识别取每个词的最高分候选，合成拼接音频流。"""
    output = bytearray()
    while len(output) <= LIMIT:
        event = json.loads(socket.recv())
        if event['code']:
            raise ValueError('星火语音服务异常')
        data = event['data']
        if audio:
            output.extend(base64.b64decode(data['audio']))
        else:
            for word in data.get('result', {}).get('ws', []):
                output.extend(word['cw'][0]['w'].encode())
        if data['status'] == 2:
            return bytes(output) if audio else output.decode()
    raise ValueError('语音响应过大')


def volc_packet(payload, kind=0x10):
    """火山语音协议使用四字节帧头和大端无符号压缩长度。"""
    encoded = gzip.compress(payload)
    return bytes([0x11, kind, 0x11, 0]) + struct.pack('>I', len(encoded)) + encoded


def volc_result(socket):
    """校验二进制帧长度及错误码，限制解压后的结果大小。"""
    raw = socket.recv()
    packet_type = raw[1] >> 4
    if packet_type == 15:
        raise ValueError('火山语音服务异常')
    data = raw[(raw[0] & 15) * 4 :]
    sequence = 0
    if packet_type == 11:
        if not (raw[1] & 15):
            return 0, b''
        sequence = struct.unpack('>i', data[:4])[0]
        data = data[4:]
    size = struct.unpack('>I', data[:4])[0]
    if size != len(data) - 4 or size > LIMIT:
        raise ValueError('不完整的语音响应')
    content = data[4:]
    if raw[2] & 15 == 1:
        with gzip.GzipFile(fileobj=BytesIO(content)) as stream:
            content = stream.read(LIMIT + 1)
        if len(content) > LIMIT:
            raise ValueError('语音响应过大')
    if raw[2] >> 4 == 1:
        content = json.loads(content)
        if content.get('code') not in (0, 1000, 3000):
            raise ValueError('语音识别失败')
    return sequence, content


def volcano(keys):
    """生成每次请求独立的标识。"""
    return {
        'app': {
            'appid': keys['volcanic_app_id'],
            'cluster': keys['volcanic_cluster'],
            'token': keys['volcanic_token'],
        },
        'user': {'uid': uuid4().hex},
        'request': {'reqid': str(uuid4())},
    }


def bailian(socket, name, options, *, speech=None, text=None):
    """直接使用百炼双工协议，避免并发请求读写语音 SDK 的进程级密钥。"""
    header = {'task_id': uuid4().hex, 'streaming': 'duplex'}
    payload = {
        'task_group': 'audio',
        'task': 'asr' if speech else 'tts',
        'function': 'recognition' if speech else 'SpeechSynthesizer',
        'model': name,
        'parameters': options,
        'input': {},
    }
    socket.send(json.dumps({'header': {**header, 'action': 'run-task'}, 'payload': payload}))
    if json.loads(socket.recv())['header']['event'] != 'task-started':
        raise ValueError('百炼任务启动失败')
    if speech:
        for start in range(0, len(speech), 8192):
            socket.send_binary(speech[start : start + 8192])
    else:
        socket.send(
            json.dumps({'header': {**header, 'action': 'continue-task'}, 'payload': {'input': {'text': text}}})
        )
    socket.send(json.dumps({'header': {**header, 'action': 'finish-task'}, 'payload': {'input': {}}}))
    output = bytearray()
    while len(output) <= LIMIT:
        frame = socket.recv()
        if isinstance(frame, bytes):
            output.extend(frame)
            continue
        event = json.loads(frame)
        kind = event['header']['event']
        if kind == 'task-failed':
            raise ValueError('百炼任务失败')
        if kind == 'task-finished':
            return output.decode() if speech else bytes(output)
        if speech and kind == 'result-generated':
            sentence = event['payload']['output']['sentence']
            if sentence.get('end_time') is not None:
                output.extend(sentence['text'].encode())
    raise ValueError('语音响应过大')


def transcribe(model, keys, audio, suffix):
    """发送录音，按各家识别协议等待最终文字结果。"""
    with connection(model, keys) as socket:
        if model.provider == ep.BAILIAN:
            return bailian(socket, model.model_name, {'format': suffix, 'sample_rate': 16000}, speech=audio)
        if model.provider == ep.SPARK:
            for start in range(0, len(audio), 8000):
                frame = {
                    'status': 1 if start else 0,
                    'format': 'audio/L16;rate=16000',
                    'encoding': 'lame' if suffix == 'mp3' else 'raw',
                    'audio': encode(audio[start : start + 8000]),
                }
                payload = {'data': frame}
                if not start:
                    payload['common'] = {'app_id': keys['spark_app_id']}
                    payload['business'] = {'domain': 'iat', 'language': 'zh_cn', 'accent': 'mandarin'}
                socket.send(json.dumps(payload))
            socket.send(json.dumps({'data': {**frame, 'status': 2, 'audio': ''}}))
            return spark_response(socket)
        body = volcano(keys)
        body['request'].update(sequence=1, nbest=1, result_type='full')
        body['audio'] = {'format': suffix, 'rate': 16000, 'bits': 16, 'channel': 1}
        socket.send_binary(volc_packet(json.dumps(body).encode()))
        volc_result(socket)
        for start in range(0, len(audio), 32000):
            last = start + 32000 >= len(audio)
            socket.send_binary(volc_packet(audio[start : start + 32000], 0x22 if last else 0x20))
            _, result = volc_result(socket)
        return ''.join(item['text'] for item in result['result'])


def synthesize(model, keys, text, params):
    """发送文本和音色参数，直到供应商明确标记合成完成。"""
    with connection(model, keys) as socket:
        if model.provider == ep.BAILIAN:
            options = {'text_type': 'PlainText', 'format': 'mp3', 'sample_rate': 22050, **params}
            return bailian(socket, model.model_name, options, text=text)
        if model.provider == ep.SPARK:
            payload = {
                'common': {'app_id': keys['spark_app_id']},
                'business': {'aue': 'lame', 'sfl': 1, 'auf': 'audio/L16;rate=16000', 'tte': 'utf8', **params},
                'data': {'status': 2, 'text': encode(text.encode())},
            }
            socket.send(json.dumps(payload))
            return spark_response(socket, audio=True)
        body = volcano(keys)
        body['audio'] = {'encoding': 'mp3', **params}
        body['request'].update(text=text, text_type='plain', operation='submit')
        socket.send_binary(volc_packet(json.dumps(body).encode()))
        output = bytearray()
        while len(output) <= LIMIT:
            sequence, data = volc_result(socket)
            output.extend(data)
            if sequence < 0:
                return bytes(output)
        raise ValueError('语音响应过大')
