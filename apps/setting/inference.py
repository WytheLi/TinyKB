"""非对话推理及云 SDK 适配。凭据仅在实际调用时传递，日志和响应不包含上游错误。"""

import base64
import json
import math
from functools import lru_cache
from functools import wraps
from http.client import HTTPConnection
from http.client import HTTPSConnection
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from rest_framework.exceptions import ValidationError

from core.exceptions import AppApiException

from . import endpoints as ep
from . import speech
from .capabilities import AZURE
from .capabilities import WENXIN

SPEECH_URLS = speech.URLS
MAX_RESPONSE = 32 * 1024 * 1024


def protected(function):
    """隐藏网络、SDK、路径和凭据信息，只保留本地生成的业务错误。"""

    @wraps(function)
    def call(*args, **kwargs):
        """将供应商异常转换为标准响应。"""
        try:
            return function(*args, **kwargs)
        except (AppApiException, ValidationError):
            raise
        except Exception:
            raise AppApiException(502, '模型调用失败，请检查模型配置和输入格式', 502) from None

    return call


def request(model, credentials, path, body, *, content_type='application/json', binary=False):
    """仅连接部署者指定的固定根地址，不跟随重定向，限制推理响应的大小。"""
    headers = {'Content-Type': content_type, **ep.bearer(credentials.get('api_key'))}
    if model.provider == AZURE:
        from urllib.parse import quote
        from urllib.parse import urlencode

        from .providers import azure_host

        host, plain = azure_host(credentials['api_base']), False
        prefix = '/openai/deployments/' + quote(credentials['deployment_name'], safe='')
        path += '?' + urlencode({'api-version': credentials.get('api_version', settings.AZURE_OPENAI_API_VERSION)})
        headers = {'Content-Type': content_type, 'api-key': credentials['api_key']}
    elif model.provider == WENXIN:
        host, prefix, plain = 'qianfan.baidubce.com', '/v2', False
    else:
        url = ep.service_url(model.provider, credentials.get('api_base'))
        host, prefix, plain = url.netloc, url.path, url.scheme == 'http'
        if model.provider in ep.SELF_HOSTED:
            prefix += '/v1'
    connection = (HTTPConnection if plain else HTTPSConnection)(host, timeout=90)
    try:
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        connection.request('POST', prefix + path, raw, headers)
        response = connection.getresponse()
        data = response.read(MAX_RESPONSE + 1)
        if not 200 <= response.status < 300 or not data or len(data) > MAX_RESPONSE:
            raise ValueError('模型服务响应异常')
        return data if binary else json.loads(data)
    finally:
        connection.close()


def local_path(name):
    """只能加载服务端已登记的本地目录，禁止把模型名当成路径或远程仓库。"""
    path = settings.MODEL_LOCAL_PATHS.get(name)
    if not isinstance(path, str) or not Path(path).is_absolute() or not Path(path).is_dir():
        raise ValidationError('请联系管理员配置本地模型目录')
    return path


@lru_cache(maxsize=3)
def local_model(path, kind):
    """进程内复用已加载的推理权重，禁止运行模型目录内的自定义代码或联网下载。"""
    from sentence_transformers import CrossEncoder
    from sentence_transformers import SentenceTransformer

    cls = SentenceTransformer if kind == 'EMBEDDING' else CrossEncoder
    return cls(path, local_files_only=True, trust_remote_code=False, device=settings.EMBEDDING_DEVICE)


def bedrock(keys):
    """使用账号显式提供的区域和密钥，不回退到宿主机默认身份。"""
    import boto3

    return boto3.client(
        'bedrock-runtime',
        aws_access_key_id=keys['access_key_id'],
        aws_secret_access_key=keys['secret_access_key'],
        region_name=keys['region_name'],
    )


def hunyuan(keys, region=''):
    """构造当前用户独享的混元调用客户端。"""
    from tencentcloud.common.credential import Credential
    from tencentcloud.hunyuan.v20230901.hunyuan_client import HunyuanClient

    return HunyuanClient(Credential(keys['hunyuan_secret_id'], keys['hunyuan_secret_key']), region)


def cloud_chat(provider, name, keys, messages, params):
    """将 AWS 与腾讯云的流式 SDK 事件统一为增量文本。"""
    try:
        if provider == ep.BEDROCK:
            system = [{'text': m['content']} for m in messages if m['role'] == 'system']
            history = [
                {'role': m['role'], 'content': [{'text': m['content']}]} for m in messages if m['role'] != 'system'
            ]
            mapping = {'max_tokens': 'maxTokens', 'temperature': 'temperature', 'top_p': 'topP'}
            config = {mapping[k]: v for k, v in params.items() if k in mapping}
            result = bedrock(keys).converse_stream(
                modelId=name, messages=history, inferenceConfig=config, **({'system': system} if system else {})
            )
            stream = result['stream']
            try:
                for event in stream:
                    if 'messageStop' in event:
                        return
                    piece = event.get('contentBlockDelta', {}).get('delta', {}).get('text')
                    if piece:
                        yield piece
            finally:
                stream.close()
        else:
            from tencentcloud.hunyuan.v20230901.models import ChatCompletionsRequest

            payload = ChatCompletionsRequest()
            mapping = {'temperature': 'Temperature', 'top_p': 'TopP', 'max_tokens': 'MaxTokens'}
            arguments = {mapping[k]: v for k, v in params.items() if k in mapping}
            arguments.update(
                Model=name, Stream=True, Messages=[{'Role': m['role'], 'Content': m['content']} for m in messages]
            )
            payload.from_json_string(json.dumps(arguments))
            for event in hunyuan(keys).ChatCompletions(payload):
                if event['data'] == '[DONE]':
                    return
                choices = json.loads(event['data'])['Choices']
                for choice in choices:
                    piece = choice.get('Delta', {}).get('Content')
                    if piece:
                        yield piece
                    if choice.get('FinishReason') == 'stop':
                        return
        raise ValueError('响应中断')
    except Exception:
        raise AppApiException(502, '模型服务连接失败或响应中断', 502) from None


def sdk_vectors(model, keys, texts, query):
    """将各个云端向量服务不同的批量格式转换为原始向量列表。"""
    name = model.model_name
    if model.provider == ep.SPARK:
        return [speech.spark_vector(keys, text, query) for text in texts]
    if model.provider == ep.BEDROCK:
        client = bedrock(keys)
        if name.startswith('cohere.'):
            body = json.dumps({'texts': texts, 'input_type': 'search_query' if query else 'search_document'})
            return json.loads(client.invoke_model(modelId=name, body=body)['body'].read())['embeddings']
        return [
            json.loads(client.invoke_model(modelId=name, body=json.dumps({'inputText': text}))['body'].read())[
                'embedding'
            ]
            for text in texts
        ]
    if model.provider == ep.TENCENT:
        from tencentcloud.hunyuan.v20230901.models import GetEmbeddingRequest

        payload = GetEmbeddingRequest()
        payload.InputList = texts
        return [row.Embedding for row in hunyuan(keys).GetEmbedding(payload).Data]
    if model.provider == ep.BAILIAN:
        from dashscope import TextEmbedding

        result = TextEmbedding.call(model=name, input=texts, api_key=keys['dashscope_api_key'])
        ordered = sorted(result.output['embeddings'], key=lambda row: row['text_index'])
        return [row['embedding'] for row in ordered]
    if model.provider == ep.GEMINI:
        # Gemini 原生目录的资源名带 models/ 前缀，兼容协议只接收模型 ID。
        name = name.removeprefix('models/')
    body = {'model': name, 'input': texts}
    rows = request(model, keys, '/embeddings', body)['data']
    if all('index' in row for row in rows):
        rows.sort(key=lambda row: row['index'])
        if [row['index'] for row in rows] != list(range(len(texts))):
            raise ValueError('向量顺序不完整')
    return [row['embedding'] for row in rows]


@protected
def embed(model, keys, texts, *, query=False):
    """仅允许向量模型直接用于知识库索引和查询。"""
    if model.model_type != 'EMBEDDING':
        raise ValidationError('请选择向量模型')
    return _vectors(model, keys, texts, query)


def _vectors(model, keys, texts, query=False):
    """分批请求，拒绝维数、数量或数值异常的向量，防止破坏索引或重排顺序。"""
    if not texts:
        return []
    if model.provider == ep.LOCAL:
        encoder = local_model(local_path(model.model_name), 'EMBEDDING')
        vectors = encoder.encode(texts, normalize_embeddings=True).tolist()
    else:
        size = 10 if model.provider in (ep.BAILIAN, ep.TENCENT) else 16
        vectors = []
        for start in range(0, len(texts), size):
            batch = texts[start : start + size]
            items = sdk_vectors(model, keys, batch, query)
            if len(items) != len(batch):
                raise ValueError('缺失向量')
            vectors.extend(items)
    vectors = [[float(value) for value in row] for row in vectors]
    dimensions = len(vectors[0])
    if (
        not dimensions
        or len(vectors) != len(texts)
        or any(len(row) != dimensions or not all(math.isfinite(value) for value in row) for row in vectors)
    ):
        raise ValueError('向量格式无效')
    return vectors


def ollama_scores(model, keys, query, texts):
    """Ollama 使用同一向量模型批量编码问题和文档，按余弦相似度重排。"""
    question, *documents = _vectors(model, keys, [query, *texts])
    norm = math.hypot(*question)
    for vector in documents:
        # 零向量没有方向，按相关性为零处理。
        scale = norm * math.hypot(*vector)
        yield sum(a * b for a, b in zip(question, vector)) / scale if scale else 0.0


@protected
def rerank(model, keys, query, documents, top_n):
    """只发送文档正文，按返回序号回填本地元数据并防止索引错位。"""
    if model.model_type != 'RERANKER':
        raise ValidationError('请选择重排模型')
    if not documents:
        return []
    texts = [doc['page_content'] for doc in documents]
    count = min(top_n or len(documents), len(documents))
    if model.provider == ep.LOCAL:
        encoder = local_model(local_path(model.model_name), 'RERANKER')
        scores = encoder.predict([(query, item) for item in texts])
        rows = [{'index': index, 'relevance_score': float(value)} for index, value in enumerate(scores)]
    elif model.provider == ep.OLLAMA:
        scores = ollama_scores(model, keys, query, texts)
        rows = [{'index': index, 'relevance_score': value} for index, value in enumerate(scores)]
    elif model.provider == ep.BAILIAN:
        from dashscope import TextReRank

        result = TextReRank.call(
            model=model.model_name, query=query, documents=texts, top_n=count, api_key=keys['dashscope_api_key']
        )
        rows = result.output['results']
    else:
        body = {'model': model.model_name, 'query': query, 'documents': texts, 'top_n': count}
        rows = request(model, keys, '/rerank', body)['results']
    results = []
    seen = set()
    for row in rows:
        index = row['index']
        score = float(row['relevance_score'])
        if index in seen or not 0 <= index < len(documents) or not math.isfinite(score):
            raise ValueError('重排结果无效')
        seen.add(index)
        metadata = {**documents[index].get('metadata', {}), 'relevance_score': score}
        results.append({'page_content': texts[index], 'metadata': metadata})
    return sorted(results, key=lambda doc: doc['metadata']['relevance_score'], reverse=True)[:count]


@protected
def transcribe(model, keys, audio, filename):
    """录音只存在于当前请求的内存中，不落盘。"""
    if model.model_type != 'STT' or not audio or len(audio) > MAX_RESPONSE:
        raise ValidationError('请检查语音模型与录音大小')
    suffix = Path(filename).suffix.lower().strip('.')
    if suffix not in ('wav', 'mp3', 'ogg', 'mp4', 'm4a', 'webm', 'flac'):
        raise ValidationError('不支持的录音格式')
    if model.provider in (ep.SPARK, ep.VOLC, ep.BAILIAN):
        return speech.transcribe(model, keys, audio, suffix)
    if model.provider == ep.GEMINI:
        # Gemini 使用多模态对话转录，不向语音文件上传接口发送请求。
        data = base64.b64encode(audio).decode('ascii')
        content = [
            {'type': 'text', 'text': '请按原语言逐字转录音频，仅输出原文。'},
            {'type': 'input_audio', 'input_audio': {'data': data, 'format': suffix}},
        ]
        body = {'model': model.model_name.removeprefix('models/'), 'messages': [{'role': 'user', 'content': content}]}
        return request(model, keys, '/chat/completions', body)['choices'][0]['message']['content']
    boundary = uuid4().hex
    header = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\n{model.model_name}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio.{suffix}"\r\n'
        f'Content-Type: audio/{suffix}\r\n\r\n'
    ).encode()
    body = header + audio + f'\r\n--{boundary}--\r\n'.encode()
    return request(
        model, keys, '/audio/transcriptions', body, content_type='multipart/form-data; boundary=' + boundary
    )['text']


@protected
def synthesize(model, keys, text, params):
    """按供应商协议合成 MP3，禁止在并发请求间共享 SDK 的全局密钥。"""
    if model.model_type != 'TTS' or not text.strip():
        raise ValidationError('请检查语音模型和待合成文本')
    if model.provider in (ep.SPARK, ep.VOLC, ep.BAILIAN):
        audio = speech.synthesize(model, keys, text, params)
    else:
        body = {'model': model.model_name, 'input': text, 'response_format': 'mp3', **params}
        audio = request(model, keys, '/audio/speech', body, binary=True)
    if not isinstance(audio, bytes) or not 0 < len(audio) <= MAX_RESPONSE:
        raise ValueError('语音合成失败')
    return audio
