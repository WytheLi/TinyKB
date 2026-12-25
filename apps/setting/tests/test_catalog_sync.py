"""覆盖 Celery 调度、供应商返回值、Redis 发布和工作区的模型选择。"""

import json
from datetime import datetime
from io import BytesIO
from unittest.mock import patch
from zoneinfo import ZoneInfo

from celery.beat import Scheduler
from celery.beat import Service
from celery.signals import beat_init
from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from apps.setting import model_catalog
from apps.setting import providers
from apps.setting.models import ModelProvider
from apps.setting.models import ProviderModel
from apps.setting.tasks import refresh_provider_models
from core.locks import redis_lock
from tinykb import celery_app

from .test_settings import SettingsCase


def response(rows, status=200):
    """模拟供应商 HTTP 响应，不发起外部请求。"""
    result = BytesIO(json.dumps({'object': 'list', 'data': rows}).encode())
    result.status = status
    return result


@override_settings(
    QIANFAN_CATALOG_API_KEY='catalog-qf-key',
    AZURE_OPENAI_CATALOG_ENDPOINT='https://example.openai.azure.com',
    AZURE_OPENAI_CATALOG_API_KEY='catalog-azure-key',
    AZURE_OPENAI_API_VERSION='2024-10-21',
    MODEL_VERIFY_ON_SAVE=False,
    MODEL_PROVIDER_ENDPOINTS={},
    MODEL_CATALOG_MODELS={},
    MODEL_CATALOG_API_KEYS={},
)
class CatalogSyncTests(SettingsCase):
    """每项测试使用真实的测试 Redis 命名空间，仅模拟外部供应商。"""

    def setUp(self):
        """按目录键清理缓存，避免干扰同库中的其他登录及业务测试。"""
        super().setUp()
        call_command('init_model_providers', verbosity=0)
        self.keys = [model_catalog.catalog_key(key) for key in providers.ADAPTER_FIELDS]
        cache.delete_many(self.keys)
        self.addCleanup(cache.delete_many, self.keys)
        self.connection = self.enterContext(patch('apps.setting.catalog_sync.HTTPSConnection'))
        self.http = self.connection.return_value
        self.azure = {'id': 'chat-azure', 'capabilities': {'chat_completion': True, 'inference': True}}
        self.qianfan = {'id': 'chat-qf', 'type': 'chat', 'model_name': '千帆对话', 'status': 'active'}
        self.query = {'provider': providers.WENXIN, 'model_type': 'LLM'}

    def choices(self, code):
        """通过实际的供应商目录查询读取模型，执行测试事务内的提交回调。"""
        with self.captureOnCommitCallbacks(execute=True):
            return model_catalog.choices(ModelProvider.objects.get(pk=code))

    def test_beat_schedule(self):
        """实际注册的任务在每个整点和半点到期，过期消息不积压。"""
        entry = settings.CELERY_BEAT_SCHEDULE['refresh-provider-models']
        self.assertIs(celery_app.tasks[entry['task']], refresh_provider_models._get_current_object())
        self.assertEqual(entry['options']['expires'], 1800)
        zone = ZoneInfo('Asia/Shanghai')
        last = datetime(2026, 12, 18, 10, 0, tzinfo=zone)
        for minute, due in ((1, False), (29, False), (30, True)):
            with patch.object(entry['schedule'], 'now', return_value=last.replace(minute=minute)):
                self.assertEqual(entry['schedule'].is_due(last).is_due, due)
        with patch.object(entry['schedule'], 'now', return_value=last.replace(hour=11)):
            self.assertTrue(entry['schedule'].is_due(last.replace(minute=30)).is_due)

    def test_beat_start_runs_once_before_next_tick(self):
        """启动复用原周期任务，即使上一次已到期，紧接的轮询也不应重复投递。"""
        service = Service(app=celery_app, scheduler_cls=Scheduler)
        scheduler = service.scheduler
        self.addCleanup(scheduler.close)
        entry = scheduler.schedule['refresh-provider-models']
        fixed = datetime(2026, 12, 18, 10, 5, tzinfo=ZoneInfo('Asia/Shanghai'))
        entry.last_run_at = fixed.replace(hour=9)
        self.http.getresponse.side_effect = [response([self.azure]), response([self.qianfan])]
        with patch.object(entry.schedule, 'now', return_value=fixed):
            self.assertTrue(entry.is_due().is_due)
            beat_init.send(sender=service)
            scheduler.tick()
            self.assertEqual(self.http.request.call_count, 2)
            self.assertEqual(ProviderModel.objects.count(), 2)
            self.assertFalse(scheduler.schedule[entry.name].is_due().is_due)
        with patch.object(entry.schedule, 'now', return_value=fixed.replace(minute=30)):
            self.assertTrue(scheduler.schedule[entry.name].is_due().is_due)

    def test_public_chat_models_only(self):
        """动态目录过滤非对话模型、个人微调项和已退役版本，且不缓存原始凭据和额度。"""
        azure = [
            self.azure,
            {**self.azure, 'id': 'private-model', 'fine_tune': 'job'},
            {**self.azure, 'id': 'expired', 'deprecation': {'inference': 1}},
            {**self.azure, 'id': 'disabled', 'capabilities': {'chat_completion': True, 'inference': False}},
            {'id': 'embed', 'capabilities': {'embeddings': True}},
        ]
        qianfan = [
            {**self.qianfan, 'endpoints': ['/v2/chat/completions'], 'rpm': 123},
            {**self.qianfan, 'id': 'soon', 'status': 'soon_offline', 'shutdown_time': 4102444800000},
            {**self.qianfan, 'id': 'offline', 'status': 'offline'},
            {**self.qianfan, 'id': 'expired', 'shutdown_time': 1},
            {**self.qianfan, 'id': 'other', 'endpoints': '/v2/responses'},
            {**self.qianfan, 'id': 'images', 'architecture': {'modality': 'text->image'}},
            {**self.qianfan, 'id': 'audio', 'architecture': {'input_modalities': ['audio']}},
            {'id': 'embed', 'type': 'embeddings'},
        ]
        self.http.getresponse.side_effect = [response(azure), response(qianfan)]
        with self.captureOnCommitCallbacks(execute=True):
            refresh_provider_models.run()
        self.assertEqual(
            [call.args[0] for call in self.connection.call_args_list],
            ['example.openai.azure.com', 'qianfan.baidubce.com'],
        )
        azure_call, qianfan_call = self.http.request.call_args_list
        self.assertEqual(azure_call.args, ('GET', '/openai/models?api-version=2024-10-21'))
        self.assertEqual(azure_call.kwargs['headers']['api-key'], 'catalog-azure-key')
        self.assertEqual(qianfan_call.args, ('GET', '/v2/models'))
        self.assertEqual(qianfan_call.kwargs['headers']['Authorization'], 'Bearer catalog-qf-key')
        self.assertEqual(list(self.choices(providers.AZURE)), ['chat-azure'])
        with self.captureOnCommitCallbacks(execute=True):
            models = self.client.get('/api/provider/model_list', self.query).json()['data']
        self.assertEqual([item['name'] for item in models], ['chat-qf', 'soon'])
        self.assertIn('2100-01-01', models[1]['desc'])
        saved = json.dumps(cache.get_many(self.keys))
        self.assertIn('chat-qf', saved)
        self.assertEqual(ModelProvider.objects.filter(last_synced_at__isnull=False).count(), 2)
        self.assertEqual(ProviderModel.objects.filter(is_listed=True).count(), 3)
        for private in ('catalog-qf-key', 'catalog-azure-key', 'rpm', 'private-model'):
            self.assertNotIn(private, saved)
        self.assertEqual(self.http.close.call_count, 2)

    @override_settings(AZURE_OPENAI_CATALOG_API_KEY='')
    def test_catalog_replacement_and_saved_models(self):
        """两套目录接口及保存校验使用同一份数据，已移除的名称仅对原所有者兼容。"""
        self.http.getresponse.side_effect = [response([self.qianfan]), response([{**self.qianfan, 'id': 'next'}])]
        refresh_provider_models.run()
        path = '/api/provider/model_wenxin_provider/'
        rows = self.client.post(path + 'get_model_list', self.query, format='json').json()['data']
        self.assertEqual(rows, [{'name': 'chat-qf', 'desc': '千帆对话', 'model_type': 'LLM'}])
        selected = {**self.query, 'model_name': 'chat-qf'}
        form = self.client.post(path + 'get_model_credential', selected, format='json').json()['data']
        self.assertEqual([field['field'] for field in form], ['api_key'])
        data = {**selected, 'name': '测试', 'credential': {'api_key': 'personal-key'}}
        saved = self.client.post('/api/model', data, format='json').json()['data']
        refresh_provider_models.run()
        self.assertEqual(list(self.choices(providers.WENXIN)), ['next'])
        self.assertEqual(self.client.post('/api/model', {**data, 'name': '旧模型'}, format='json').status_code, 400)
        self.assertEqual(self.client.get('/api/provider/model_form', selected).status_code, 200)
        self.assertEqual(self.client.get('/api/model', selected).json()['data'], [saved])
        url = '/api/model/' + saved['id']
        self.assertEqual(self.client.put(url, {'name': '重命名'}, format='json').status_code, 200)
        rotated = self.client.put(url, {'credential': {'api_key': 'rotated-key'}}, format='json')
        self.assertEqual(rotated.status_code, 200)
        self.assertEqual(rotated.json()['data']['model_name'], 'chat-qf')
        self.client.force_authenticate(self.reader)
        self.assertEqual(self.client.get('/api/provider/model_form', selected).status_code, 400)
        self.assertEqual(self.http.request.call_count, 2)

    def test_failure_isolation_and_lock(self):
        """非 200、无效数据、锁竞争和连接超时不清空最近成功的结果，也不阻塞其他供应商。"""
        self.http.getresponse.side_effect = [response([self.azure]), response([self.qianfan])]
        refresh_provider_models.run()
        for code in providers.ADAPTER_FIELDS:
            self.choices(code)
        old = cache.get_many(self.keys)
        previous = list(ModelProvider.objects.values_list('code', 'last_synced_at'))
        self.http.getresponse.side_effect = [
            response([], 401),
            response([]),
            response('invalid'),
            TimeoutError('catalog-qf-key'),
        ]
        with self.assertLogs('apps.setting.tasks', level='ERROR') as logs:
            refresh_provider_models.run()
            refresh_provider_models.run()
        self.assertEqual(len(logs.output), 4)
        self.assertIn('HTTP 401', str(logs.output))
        self.assertNotIn('catalog-qf-key', str(logs.output))
        self.assertEqual(cache.get_many(self.keys), old)
        self.assertEqual(list(ModelProvider.objects.values_list('code', 'last_synced_at')), previous)
        self.http.getresponse.side_effect = [response([{**self.qianfan, 'id': 'updated'}])]
        with redis_lock(model_catalog.catalog_key(providers.AZURE)):
            refresh_provider_models.run()
        self.assertEqual(list(self.choices(providers.WENXIN)), ['updated'])
        self.assertEqual(self.http.request.call_count, 7)

    @override_settings(QIANFAN_CATALOG_API_KEY='', AZURE_OPENAI_CATALOG_ENDPOINT='')
    def test_unconfigured_keeps_empty_catalog(self):
        """缺少查询凭据时不发外部请求，也不生成虚构的基础模型。"""
        refresh_provider_models.run()
        self.connection.assert_not_called()
        self.assertFalse(ProviderModel.objects.exists())
        self.assertEqual(self.client.get('/api/provider/model_list', self.query).json()['data'], [])

    def test_provider_database_controls_availability(self):
        """规划中的服务没有调用适配器，停用现有服务会同时关闭列表、保存和同步。"""
        ModelProvider.objects.filter(pk=providers.AZURE).update(name='我的 Azure')
        ModelProvider.objects.exclude(pk=providers.AZURE).update(is_active=False)
        ModelProvider.objects.create(code='model_future_provider', name='未适配', is_active=True)
        listed = self.client.get('/api/provider').json()['data']
        self.assertEqual(listed, [{'provider': providers.AZURE, 'name': '我的 Azure', 'icon': ''}])
        for code in (providers.WENXIN, 'model_future_provider'):
            query = {**self.query, 'provider': code}
            self.assertEqual(self.client.get('/api/provider/model_list', query).status_code, 400)
            payload = {**query, 'name': '拒绝创建', 'model_name': 'ernie-5.1', 'credential': {'api_key': 'test'}}
            self.assertEqual(self.client.post('/api/model', payload, format='json').status_code, 400)
        self.http.getresponse.return_value = response([self.azure])
        refresh_provider_models.run()
        self.connection.assert_called_once_with('example.openai.azure.com', timeout=15)

    @override_settings(AZURE_OPENAI_CATALOG_API_KEY='')
    def test_refresh_survives_cache_loss_and_relisting(self):
        """冷缓存从库中恢复，旧缓存版本不回滚新目录，重新上架保留初始主键。"""
        code = providers.WENXIN
        key = model_catalog.catalog_key(code)
        self.http.getresponse.return_value = response([{**self.qianfan, 'id': 'ernie-5.1'}])
        refresh_provider_models.run()
        self.choices(code)
        first = cache.get(key)
        original = ProviderModel.objects.get(provider_id=code, model_name='ernie-5.1')
        self.http.getresponse.side_effect = [
            response([self.qianfan]),
            response([{**self.qianfan, 'id': original.model_name, 'model_name': '新版名称'}]),
        ]
        with self.captureOnCommitCallbacks(execute=True):
            refresh_provider_models.run()
        self.assertIsNone(cache.get(key))
        original.refresh_from_db()
        self.assertFalse(original.is_listed)
        cache.set(key, first)
        self.assertEqual(self.choices(code), {'chat-qf': '千帆对话'})
        cache.delete(key)
        self.assertEqual(self.choices(code), {'chat-qf': '千帆对话'})
        with self.captureOnCommitCallbacks(execute=True):
            refresh_provider_models.run()
        original.refresh_from_db()
        self.assertTrue(original.is_listed)
        self.assertEqual(original.display_name, '新版名称')
        self.assertEqual(self.choices(code), {'ernie-5.1': '新版名称'})

    def test_rollback_and_batched_writes(self):
        """按批次更新而非每模型读写；事务最后一步失败时目录和旧缓存都不变。"""
        code = providers.WENXIN
        baseline = self.choices(code)
        key = model_catalog.catalog_key(code)
        before = cache.get(key)
        single = {'one': {'label': '模型一', 'retired_at': None}}
        with patch.object(ModelProvider, 'save', side_effect=RuntimeError('模拟写入失败')):
            with self.assertRaises(RuntimeError), self.captureOnCommitCallbacks(execute=True):
                model_catalog.publish(code, single)
        self.assertEqual(cache.get(key), before)
        self.assertFalse(ProviderModel.objects.filter(provider_id=code, model_name='one').exists())
        self.assertFalse(ProviderModel.objects.filter(provider_id=code).exists())
        with CaptureQueriesContext(connection) as queries:
            model_catalog.publish(code, single)
        many = {f'model-{i}': {'label': f'模型{i}', 'retired_at': None} for i in range(20)}
        with self.assertNumQueries(len(queries)):
            model_catalog.publish(code, many)
        self.assertNotEqual(self.choices(code), baseline)
        self.assertEqual(len(self.choices(code)), 20)
