"""覆盖多用途目录、跨用户可见性、推理参数与暂停下载。"""

import json
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.test import override_settings
from rest_framework.exceptions import ValidationError

from apps.setting import catalog_sync
from apps.setting import endpoints as ep
from apps.setting import inference
from apps.setting import model_catalog
from apps.setting import providers
from apps.setting import speech
from apps.setting.models import Model
from apps.setting.models import ProviderModel
from apps.setting.tasks import download_model
from core.exceptions import AppApiException

from .test_settings import SettingsCase


@override_settings(
    MODEL_PROVIDER_ENDPOINTS={ep.OLLAMA: 'http://localhost:11434', ep.XINFERENCE: 'http://localhost:9997'},
    MODEL_CATALOG_API_KEYS={},
    MODEL_CATALOG_MODELS={
        ep.OPENAI: {'LLM': ['test-chat'], 'EMBEDDING': ['test-vector'], 'STT': ['test-stt'], 'TTS': ['test-tts']},
        ep.OLLAMA: {'EMBEDDING': ['test-local']},
        ep.XINFERENCE: {'RERANKER': ['test-rank']},
    },
)
class ModelTypesTests(SettingsCase):
    """全部供应商使用本地模拟响应，数据库与缓存使用测试环境。"""

    @classmethod
    def setUpTestData(cls):
        """测试目录模拟同一家服务提供多种模型。"""
        super().setUpTestData()
        call_command('init_model_providers', verbosity=0)
        catalog_sync.refresh_catalog(ep.OPENAI)
        catalog_sync.refresh_catalog(ep.XINFERENCE)

    def add_model(self, kind='LLM', name='test-chat', code=ep.OPENAI, permission='PRIVATE'):
        """通过真实 API 创建一条个人模型。"""
        body = {
            'name': name,
            'model_name': name,
            'provider': code,
            'model_type': kind,
            'permission_type': permission,
            'credential': {'api_key': 'secret-test'},
        }
        result = self.client.post('/api/model', body, format='json')
        self.assertEqual(result.status_code, 200, result.content)
        return Model.objects.get(pk=result.json()['data']['id'])

    def test_typed_catalog(self):
        """同一供应商的各类目录和缓存互不覆盖，所选类型必须与基础模型匹配。"""
        self.assertEqual(len(providers.ADAPTER_FIELDS), 17)
        for kind, name in [
            ('LLM', 'test-chat'),
            ('EMBEDDING', 'test-vector'),
            ('TTS', 'test-tts'),
            ('STT', 'test-stt'),
        ]:
            with self.subTest(kind=kind), self.captureOnCommitCallbacks(execute=True):
                data = self.client.get('/api/provider/model_list', {'provider': ep.OPENAI, 'model_type': kind}).json()[
                    'data'
                ]
                self.assertEqual(data, [{'name': name, 'desc': name, 'model_type': kind}])
                self.assertTrue(model_catalog.selectable(ep.OPENAI, name, kind))
        url = '/api/provider/model_form'
        self.assertEqual(
            self.client.get(
                url, {'provider': ep.OPENAI, 'model_type': 'LLM', 'model_name': 'test-vector'}
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.get('/api/provider/model_list', {'provider': ep.OPENAI, 'model_type': 'RERANKER'}).status_code,
            400,
        )
        with self.settings(MODEL_CATALOG_MODELS={ep.OPENAI: {'TTS': ['next-tts']}}):
            self.assertEqual(catalog_sync.refresh_catalog(ep.OPENAI), 1)
        self.assertTrue(model_catalog.selectable(ep.OPENAI, 'test-vector', 'EMBEDDING'))
        self.assertFalse(model_catalog.selectable(ep.OPENAI, 'test-tts', 'TTS'))

    def test_private_and_public(self):
        """可使用不等于可修改，公开模型列表不解密他人凭据。"""
        private = self.add_model()
        public = self.add_model('EMBEDDING', 'test-vector', permission='PUBLIC')
        self.client.force_authenticate(self.reader)
        with patch.object(providers, 'decrypt', side_effect=AssertionError):
            result = self.client.get('/api/model', {'create_user': self.owner.pk, 'permission_type': 'PUBLIC'}).json()[
                'data'
            ]
        self.assertEqual([item['id'] for item in result], [str(public.pk)])
        self.assertNotIn('credential', result[0])
        self.assertEqual(result[0]['username'], self.owner.username)
        self.assertEqual(self.client.get(f'/api/model/{private.pk}/model_params_form').status_code, 404)
        base = f'/api/model/{public.pk}'
        self.assertEqual(self.client.get(base + '/model_params_form').status_code, 200)
        self.assertEqual(self.client.put(base + '/model_params_form', [], format='json').status_code, 404)
        self.assertEqual(self.client.put(base, {'name': '越权'}, format='json').status_code, 404)
        self.assertEqual(self.client.delete(base).status_code, 404)
        self.assertEqual(self.client.get(base).status_code, 404)
        self.assertEqual(self.client.get('/api/model', {'model_type': 'EMBEDDING'}).json()['data'], result)
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.put(base, {'permission_type': 'PRIVATE'}, format='json').status_code, 200)
        self.client.force_authenticate(self.reader)
        self.assertEqual(self.client.get('/api/model').json()['data'], [])

    def test_parameter_form(self):
        """动态参数校验上下界，保留推荐值，拒绝覆盖供应商消息和密钥。"""
        model = self.add_model()
        url = f'/api/model/{model.pk}/model_params_form'
        fields = self.client.get(url).json()['data']
        self.assertEqual([row['field'] for row in fields], ['temperature', 'max_tokens'])
        fields[0]['default_value'] = 0.45
        self.assertEqual(self.client.put(url, fields, format='json').status_code, 200)
        model.refresh_from_db()
        self.assertEqual(
            providers.model_parameters(model, {'max_tokens': 80}), {'temperature': 0.45, 'max_tokens': 80}
        )
        with self.assertRaises(ValidationError):
            providers.model_parameters(model, {'temperature': 9})
        for invalid in (
            [{**fields[0], 'field': 'messages'}],
            [fields[0], fields[0]],
            [{**fields[0], 'default_value': 4}],
        ):
            self.assertEqual(self.client.put(url, invalid, format='json').status_code, 400)
        with patch.object(providers, 'post') as post:
            post.return_value.__enter__.return_value = BytesIO(
                b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n'
            )
            self.assertEqual(providers.complete(model, [], {'max_tokens': 88}), 'ok')
            self.assertEqual(post.call_args.args[2]['max_tokens'], 88)
            self.assertEqual(post.call_args.args[2]['temperature'], 0.45)
        self.assertEqual(self.client.put(url, [], format='json').status_code, 200)
        self.assertEqual(self.client.get(url).json()['data'][0]['default_value'], 0.7)

    def test_local_model_registration(self):
        """本地模型使用服务器路径，不允许把上传的路径作为下载或加载目标。"""
        ProviderModel.objects.create(
            provider_id=ep.LOCAL, model_name='rank-local', model_type='RERANKER', display_name='本地重排'
        )
        body = {
            'name': '本地模型',
            'model_type': 'RERANKER',
            'model_name': 'rank-local',
            'provider': ep.LOCAL,
            'credential': {'cache_dir': 'untrusted'},
        }
        with self.settings(MODEL_LOCAL_PATHS={}):
            self.assertEqual(self.client.post('/api/model', body, format='json').status_code, 400)
        path = str(Path(__file__).resolve().parent)
        with self.settings(MODEL_LOCAL_PATHS={'rank-local': path}):
            saved = self.client.post('/api/model', body, format='json')
            self.assertEqual(saved.status_code, 200, saved.content)
            self.assertEqual(saved.json()['data']['credential'], {})
            with patch.object(inference, 'local_model') as loader:
                loader.return_value.predict.return_value = [0.3, 0.9]
                results = providers.rerank(
                    Model.objects.get(), '问题', [{'page_content': '甲'}, {'page_content': '乙'}]
                )
                self.assertEqual(results[0]['page_content'], '乙')
                loader.assert_called_once_with(path, 'RERANKER')

    @patch('apps.setting.inference.bedrock')
    def test_bedrock_conversation(self, sdk):
        """Bedrock 转换系统提示词和推理参数，遇到终止事件关闭上游句柄。"""
        stream = sdk.return_value.converse_stream.return_value.__getitem__.return_value
        stream.__iter__.return_value = [
            {'contentBlockDelta': {'delta': {'text': '答案'}}},
            {'messageStop': {'stopReason': 'end_turn'}},
        ]
        messages = [{'role': 'system', 'content': '要求'}, {'role': 'user', 'content': '问题'}]
        model = Model(provider=ep.BEDROCK, model_name='chat', credential=providers.encrypt({}))
        self.assertEqual(providers.complete(model, messages), '答案')
        params = sdk.return_value.converse_stream.call_args.kwargs
        self.assertEqual(params['system'], [{'text': '要求'}])
        self.assertEqual(params['inferenceConfig']['maxTokens'], 800)
        stream.close.assert_called_once()

    @patch('apps.setting.inference.request')
    def test_vector_order_and_scope(self, request):
        """向量服务批量返回乱序结果时恢复输入顺序，拒绝异常向量以及跨类型请求。"""
        model = self.add_model('EMBEDDING', 'test-vector', permission='PUBLIC')
        self.client.force_authenticate(self.reader)
        request.return_value = {'data': [{'index': 1, 'embedding': [0, 1]}, {'index': 0, 'embedding': [1, 0]}]}
        url = f'/api/model/{model.pk}/'
        response = self.client.post(url + 'embed_documents', {'texts': ['a', 'b']}, format='json')
        self.assertEqual(response.json()['data'], [[1, 0], [0, 1]])
        request.assert_called_once()
        self.assertEqual(self.client.post(url + 'embed_documents', {'texts': []}, format='json').status_code, 400)
        self.assertEqual(self.client.post(url + 'embed_query', {'text': 'a'}, format='json').status_code, 502)
        request.return_value = {'data': [{'embedding': [1, 0]}]}
        self.assertEqual(self.client.post(url + 'embed_query', {'text': 'a'}, format='json').json()['data'], [1, 0])
        with self.assertRaises(ValidationError):
            providers.check_model(model)
        request.return_value = {'data': [{'embedding': [float('nan')]}]}
        with self.assertRaises(AppApiException):
            providers.embed_query(model, 'test')

    @patch('apps.setting.inference.request')
    def test_rerank(self, request):
        """候选段落的元数据留在本地，按索引回填评分和顺序。"""
        model = self.add_model('RERANKER', 'test-rank', ep.XINFERENCE)
        request.return_value = {
            'results': [{'index': 1, 'relevance_score': 0.8}, {'index': 0, 'relevance_score': 0.5}]
        }
        rows = [{'page_content': 'a'}, {'page_content': 'b', 'metadata': {'id': 3}}]
        result = self.client.post(
            f'/api/model/{model.pk}/compress_documents', {'query': 'b', 'documents': rows, 'top_n': 1}, format='json'
        )
        self.assertEqual(result.json()['data'], [{'page_content': 'b', 'metadata': {'id': 3, 'relevance_score': 0.8}}])
        self.assertEqual(request.call_args.args[3]['documents'], ['a', 'b'])

    @patch('apps.setting.inference.request')
    def test_voice(self, request):
        """录音经 multipart 上传，合成返回音频字节并支持单次覆盖音色。"""
        stt = self.add_model('STT', 'test-stt')
        tts = self.add_model('TTS', 'test-tts')
        request.return_value = {'text': '问题'}
        self.assertEqual(providers.speech_to_text(stt, b'voice-data'), '问题')
        self.assertIn(b'voice-data', request.call_args.args[3])
        request.return_value = b'encoded'
        self.assertEqual(providers.text_to_speech(tts, '答案', {'voice': 'nova'}), b'encoded')
        self.assertEqual(request.call_args.args[3]['voice'], 'nova')
        with self.assertRaises(ValidationError):
            providers.text_to_speech(tts, '其他', {'voice': 'bad'})
        with patch.object(speech, 'create_connection') as connect:
            socket = connect.return_value
            socket.getstatus.return_value = 101
            socket.recv.side_effect = [json.dumps({'code': 0, 'data': {'status': 2, 'audio': 'YWJj'}})]
            tts.provider = ep.SPARK
            self.assertEqual(
                inference.synthesize(
                    tts,
                    {'spark_app_id': 'a', 'spark_api_key': 'b', 'spark_api_secret': 'c'},
                    '答案',
                    {'vcn': 'xiaoyan'},
                ),
                b'abc',
            )
            self.assertTrue(connect.call_args.args[0].startswith('wss://tts-api.xfyun.cn/v2/tts?'))
            socket.close.assert_called_once()

    @patch('apps.setting.catalog_sync.installed_models', return_value=[])
    def test_pause_and_resume(self, lookup):
        """暂停使旧消息失效，恢复时使用新版本重新下载向量模型。"""
        ProviderModel.objects.create(
            provider_id=ep.OLLAMA, model_type='EMBEDDING', model_name='test-local', display_name='本地'
        )
        with patch.object(download_model, 'delay') as delay, self.captureOnCommitCallbacks(execute=True):
            model = self.add_model('EMBEDDING', 'test-local', ep.OLLAMA)
        old = delay.call_args.args
        self.assertEqual(model.status, 'DOWNLOAD')
        url = f'/api/model/{model.pk}'
        self.assertEqual(self.client.put(url + '/pause_download').status_code, 200)
        lookup.reset_mock()
        download_model.run(*old)
        lookup.assert_not_called()
        model.refresh_from_db()
        self.assertEqual(model.status, 'PAUSE_DOWNLOAD')
        with patch.object(download_model, 'delay') as retry, self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.put(url, {}, format='json').status_code, 200)
        self.assertNotEqual(old, retry.call_args.args)
