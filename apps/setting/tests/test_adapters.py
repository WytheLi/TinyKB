"""验证供应商目录、凭据、对话及本地下载。所有外部服务均使用模拟响应。"""

import json
from io import BytesIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import override_settings
from rest_framework.exceptions import ValidationError

from apps.setting import catalog_sync
from apps.setting import endpoints
from apps.setting import providers
from apps.setting import spark
from apps.setting.models import Model
from apps.setting.models import ProviderModel
from apps.setting.tasks import download_model

from .test_settings import SettingsCase


@override_settings(
    MODEL_VERIFY_ON_SAVE=False,
    MODEL_PROVIDER_ENDPOINTS={endpoints.OLLAMA: 'http://localhost:11434'},
    MODEL_CATALOG_API_KEYS={endpoints.DEEPSEEK: 'directory'},
    MODEL_CATALOG_MODELS={endpoints.OLLAMA: ['local:small'], endpoints.SPARK: ['generalv3.5']},
)
class AdapterTests(SettingsCase):
    """目录凭据与个人对话凭据独立，任何调用地址均需经过后端校验。"""

    @classmethod
    def setUpTestData(cls):
        """预登记所有适配器，模拟本地服务上架一个可下载的基础模型。"""
        super().setUpTestData()
        call_command('init_model_providers', verbosity=0)
        ProviderModel.objects.create(provider_id=endpoints.OLLAMA, model_name='local:small', display_name='测试模型')
        cls.local = {
            'name': '本地助手',
            'provider': endpoints.OLLAMA,
            'model_type': 'LLM',
            'model_name': 'local:small',
            'credential': {'api_key': ''},
        }

    def test_catalog_and_chat(self):
        """同步结果只保留对话模型，创建、更新、对话使用个人密钥。"""
        with patch.object(catalog_sync, 'request_models') as request:
            request.return_value = [{'id': 'chat-test'}, {'id': 'embedding-test'}, {'id': 'ft:private'}]
            self.assertEqual(catalog_sync.refresh_catalog(endpoints.DEEPSEEK), 1)
            request.assert_called_once_with(
                'api.deepseek.com', '/models', {'Authorization': 'Bearer directory'}, local_http=False
            )
        payload = {
            'name': '客服',
            'provider': endpoints.DEEPSEEK,
            'model_name': 'chat-test',
            'model_type': 'LLM',
            'credential': {'api_key': 'personal-key'},
            'status': 'DOWNLOAD',
            'meta': {'message': 'invalid'},
        }
        created = self.client.post('/api/model', payload, format='json')
        self.assertEqual(created.status_code, 200, created.content)
        self.assertNotIn(b'personal-key', created.content)
        model = Model.objects.get()
        self.assertEqual(model.status, 'SUCCESS')
        self.assertEqual(model.meta, {})
        with patch.object(providers, 'post') as post:
            for code, url in endpoints.CLOUD_BASES.items():
                model.provider = code
                post.return_value.__enter__.return_value = BytesIO(
                    b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n'
                )
                self.assertEqual(list(providers.chat(model, [])), ['ok'])
                host, path, body, headers = post.call_args.args
                self.assertEqual('https://' + host + path, url + '/chat/completions')
                self.assertEqual(headers, {'Authorization': 'Bearer personal-key'})
                self.assertEqual(body['model'], 'chat-test')

    def test_forbidden_redirect(self):
        """不把前端 api_base、未经信任的 WebSocket 主机或明文云地址交给传输层。"""
        payload = {**self.local, 'credential': {'api_base': 'http://untrusted.invalid'}}
        with patch.object(catalog_sync, 'installed_models') as lookup:
            self.assertEqual(self.client.post('/api/model', payload, format='json').status_code, 400)
            lookup.assert_not_called()
        with self.assertRaises(ValidationError):
            spark.chat_path('wss://spark-api.xf-yun.com.evil.invalid/v3.5/chat')
        with self.settings(MODEL_PROVIDER_ENDPOINTS={endpoints.OPENAI: 'http://untrusted.invalid'}):
            with self.assertRaises(ValidationError):
                endpoints.service_url(endpoints.OPENAI)

    def test_spark_masks_both_secrets(self):
        """星火使用签名连接，密钥和签名密钥均脱敏且不在查询链接中明文出现。"""
        self.assertEqual(catalog_sync.refresh_catalog(endpoints.SPARK), 1)
        payload = {
            'name': '星火',
            'provider': endpoints.SPARK,
            'model_name': 'generalv3.5',
            'model_type': 'LLM',
            'credential': {
                'spark_api_url': 'wss://spark-api.xf-yun.com/v3.5/chat',
                'spark_app_id': 'my-id',
                'spark_api_key': 'my-key',
                'spark_api_secret': 'my-secret',
            },
        }
        response = self.client.post('/api/model', payload, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotIn(b'my-key', response.content)
        self.assertNotIn(b'my-secret', response.content)
        with patch.object(spark, 'create_connection') as connect:
            socket = connect.return_value
            socket.getstatus.return_value = 101
            socket.recv.return_value = json.dumps(
                {'header': {'code': 0}, 'payload': {'choices': {'text': [{'content': '你好'}], 'status': 2}}}
            )
            self.assertEqual(list(providers.chat(Model.objects.get(), [])), ['你好'])
            self.assertNotIn('my-secret', connect.call_args.args[0])
            self.assertIn('authorization=', connect.call_args.args[0])
            self.assertEqual(json.loads(socket.send.call_args.args[0])['parameter']['chat']['domain'], 'generalv3.5')
            socket.close.assert_called_once()

    def test_installed_and_approved_models(self):
        """目录包含既有镜像和管理员许可列表，已安装模型直接可用，清单移除后禁止触发下载。"""
        with patch.object(catalog_sync, 'HTTPConnection') as connection:
            response = BytesIO(b'{"models":[{"name":"local:existing"}]}')
            response.status = 200
            connection.return_value.getresponse.return_value = response
            self.assertEqual(catalog_sync.refresh_catalog(endpoints.OLLAMA), 2)
            connection.return_value.request.assert_called_once_with(
                'GET', '/api/tags', headers={'Accept': 'application/json'}
            )
        with patch.object(catalog_sync, 'installed_models', return_value=['local:existing']):
            existing = {**self.local, 'model_name': 'local:existing', 'name': '现有模型'}
            response = self.client.post('/api/model', existing, format='json')
            self.assertEqual(response.json()['data']['status'], 'SUCCESS')
            with self.settings(MODEL_CATALOG_MODELS={}):
                response = self.client.put('/api/model', self.local, format='json')
                self.assertEqual(response.status_code, 400)
        self.assertEqual(Model.objects.count(), 1)

    @patch('apps.setting.catalog_sync.installed_models', return_value=[])
    def test_download_worker_and_meta(self, installed):
        """下载只能在提交后入队，未完成前无法对话，状态接口不加载凭据且仅服务所有者。"""
        with patch.object(download_model, 'delay') as delay:
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.put('/api/model', self.local, format='json')
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(response.json()['data']['status'], 'DOWNLOAD')
                delay.assert_not_called()
            model = Model.objects.get()
            args = (str(model.pk), model.updated_at.isoformat())
            delay.assert_called_once_with(*args)
        with self.assertRaises(ValidationError):
            providers.check_model(model)
        url = f'/api/model/{model.pk}/meta'
        self.client.force_authenticate(self.reader)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_authenticate(self.owner)

        def stream():
            """读取第二帧前轮询，验证第一帧的分层进度和脱敏。"""
            layer = {'digest': 'sha256:' + 'c' * 64, 'total': 20, 'completed': 5, 'status': 'private'}
            yield json.dumps(layer).encode()
            with patch.object(providers, 'decrypt', side_effect=AssertionError):
                meta = self.client.get(url).json()['data']
            self.assertNotIn('credential', meta)
            self.assertEqual(meta['meta']['down_model_chunk'][0]['progress'], 25)
            self.assertNotIn('private', str(meta))
            yield b'{"status":"success"}'

        with patch.object(providers, 'post') as post:
            post.return_value.__enter__.return_value = stream()
            download_model.run(*args)
            self.assertEqual(post.call_args.args[:2], ('localhost:11434', '/api/pull'))
            self.assertEqual(post.call_args.args[2], {'model': 'local:small', 'stream': True})
            self.assertTrue(post.call_args.kwargs['local_http'])
        model.refresh_from_db()
        self.assertEqual(model.status, Model.Status.SUCCESS)
        providers.check_model(model)

    @patch('apps.setting.catalog_sync.installed_models', return_value=[])
    def test_failure_and_retry(self, installed):
        """任务失败没有上游敏感信息，重新提交后旧版本消息不能覆盖新任务。"""
        with patch.object(providers, 'post') as post, self.assertLogs('apps.setting.tasks', level='ERROR') as logs:
            post.return_value.__enter__.return_value = BytesIO(b'{"error":"private message"}')
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post('/api/model', self.local, format='json')
                model = Model.objects.get()
                old_revision = model.updated_at.isoformat()
        model.refresh_from_db()
        self.assertEqual(model.status, Model.Status.ERROR)
        self.assertNotIn('private message', str(logs.output) + str(model.meta))
        with patch.object(download_model, 'delay'), self.captureOnCommitCallbacks(execute=True):
            response = self.client.put(f'/api/model/{model.pk}', {}, format='json')
            self.assertEqual(response.json()['data']['status'], 'DOWNLOAD')
        installed.reset_mock()
        download_model.run(str(model.pk), old_revision)
        installed.assert_not_called()
