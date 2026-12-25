"""使用模拟响应检查兼容协议对接，不访问真实模型或账号。"""

import json
from io import BytesIO
from unittest.mock import patch

from django.test import SimpleTestCase
from django.test import override_settings
from rest_framework.exceptions import ValidationError

from apps.setting import endpoints as ep
from apps.setting import providers
from apps.setting.models import Model
from core.exceptions import AppApiException


@override_settings(MODEL_PROVIDER_ENDPOINTS={ep.VLLM: 'https://vllm.example.org'})
class CompatibleProviderTests(SimpleTestCase):
    """模型登记、请求目标、响应解码和失败分支均在本地验证。"""

    def model(self, provider, kind, name):
        """按个人模型保存格式构造加密凭据。"""
        keys = {'api_key': 'example'}
        if provider == providers.AZURE:
            keys.update(api_base='https://example.openai.azure.com', deployment_name='test', api_version='2025-01-01')
        fields = {item['field'] for item in providers.model_fields(provider, kind)}
        self.assertTrue(fields.issuperset(keys))
        return Model(provider=provider, model_type=kind, model_name=name, credential=providers.encrypt(keys))

    @patch('apps.setting.providers.post')
    def test_bailian_chat(self, post):
        """百炼使用管理员指定的兼容接口和个人 API Key。"""
        model = self.model(ep.BAILIAN, 'LLM', 'qwen3-8b')
        post.return_value.__enter__.return_value = BytesIO(
            b'data: {"choices":[{"delta":{"content":"answer"}}]}\ndata: [DONE]\n'
        )
        self.assertEqual(providers.complete(model, [{'role': 'user', 'content': 'test'}]), 'answer')
        host, path, body, headers = post.call_args.args
        self.assertEqual((host, path), ('dashscope.aliyuncs.com', '/compatible-mode/v1/chat/completions'))
        self.assertEqual((headers['Authorization'], body['model']), ('Bearer example', 'qwen3-8b'))

    @patch('apps.setting.inference.HTTPSConnection')
    def test_embeddings(self, connection):
        """云端和本地服务共用批量向量协议，按输入序号归位。"""
        client = connection.return_value
        response = client.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"data":[{"index":1,"embedding":[3]},{"index":0,"embedding":[2]}]}'
        for provider, name, path in (
            (providers.AZURE, 'text-embedding-3-small', '/openai/deployments/test/embeddings?api-version=2025-01-01'),
            (ep.VLLM, 'embed', '/v1/embeddings'),
            (ep.GEMINI, 'models/embedding-001', '/v1beta/openai/embeddings'),
        ):
            with self.subTest(provider=provider):
                model = self.model(provider, 'EMBEDDING', name)
                self.assertEqual(providers.embed(model, ['甲', '乙']), [[2.0], [3.0]])
                _, target, payload, _ = client.request.call_args.args
                self.assertEqual(target, path)
                self.assertEqual(json.loads(payload)['model'], name.removeprefix('models/'))

    @patch('apps.setting.inference.HTTPSConnection')
    def test_azure_speech(self, connection):
        """识别和合成共用 Azure 部署鉴权，按服务要求分别编码音频和语音参数。"""
        client = connection.return_value
        response = client.getresponse.return_value
        response.status = 200
        response.read.side_effect = [b'{"text":"record"}', b'mp3']
        recognition = self.model(providers.AZURE, 'STT', 'whisper')
        self.assertEqual(providers.speech_to_text(recognition, b'voice'), 'record')
        _, path, body, headers = client.request.call_args.args
        self.assertEqual(path, '/openai/deployments/test/audio/transcriptions?api-version=2025-01-01')
        self.assertEqual(headers['api-key'], 'example')
        self.assertIn(b'voice', body)
        synthesis = self.model(providers.AZURE, 'TTS', 'tts')
        self.assertEqual(providers.text_to_speech(synthesis, '文字'), b'mp3')
        _, path, body, _ = client.request.call_args.args
        self.assertEqual(path, '/openai/deployments/test/audio/speech?api-version=2025-01-01')
        self.assertEqual(json.loads(body)['voice'], 'alloy')

    @patch('apps.setting.inference.request')
    def test_gemini_audio(self, request):
        """Gemini 转录走多模态对话，保留音频格式和二进制内容。"""
        model = self.model(ep.GEMINI, 'STT', 'gemini-flash')
        request.return_value = {'choices': [{'message': {'content': '录音'}}]}
        self.assertEqual(providers.speech_to_text(model, b'wav', 'audio.wav'), '录音')
        _, _, path, body = request.call_args.args
        self.assertEqual(path, '/chat/completions')
        self.assertEqual(body['messages'][0]['content'][1]['input_audio'], {'format': 'wav', 'data': 'd2F2'})

    @patch('apps.setting.inference.request')
    def test_ollama_rerank(self, request):
        """重排按余弦值截取前两项，保留文档元数据，拒绝错位及非等长向量。"""
        model = self.model(ep.OLLAMA, 'RERANKER', 'embedding')
        request.return_value = {'data': [{'embedding': row} for row in ([0, 2], [0, 0], [3, 4], [0, -5])]}
        docs = [{'page_content': key, 'metadata': {'id': key}} for key in ('a', 'b', 'c')]
        rows = providers.rerank(model, 'q', docs, 2)
        self.assertEqual([row['page_content'] for row in rows], ['b', 'a'])
        self.assertEqual(rows[0]['metadata'], {'id': 'b', 'relevance_score': 0.8})
        self.assertEqual(rows[1]['metadata']['relevance_score'], 0)
        request.assert_called_once()
        self.assertEqual(request.call_args.args[2], '/embeddings')
        self.assertEqual(request.call_args.args[3]['input'], ['q', 'a', 'b', 'c'])
        request.return_value['data'][1]['embedding'] = [1]
        with self.assertRaises(AppApiException):
            providers.rerank(model, 'q', docs)
        with self.assertRaises(ValidationError):
            providers.embed(model, ['q'])
