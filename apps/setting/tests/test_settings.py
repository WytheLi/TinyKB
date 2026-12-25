"""验证实际 API 边界、数据库授权和供应商返回值。"""

from datetime import datetime
from io import BytesIO
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APITestCase

from apps.application.models import Application
from apps.dataset.models import Dataset
from apps.setting import providers
from apps.setting.access import visible
from apps.setting.models import Model
from apps.setting.models import ProviderModel
from apps.setting.models import TeamMember
from apps.setting.team import team_for
from apps.users.tests.fixtures import make_existing_user
from core.exceptions import AppApiException


class SettingsCase(APITestCase):
    """团队和模型接口共用两个相互独立的用户身份。"""

    @classmethod
    def setUpTestData(cls):
        """只创建测试用户，第三名用户用于校验批量操作。"""
        cls.owner = make_existing_user('owner', 'owner@example.org', 'example-owner-42')
        cls.reader = make_existing_user('reader', 'reader@example.org', 'example-reader-42')
        cls.third = make_existing_user('third', 'third@example.org', 'example-third-42')

    def setUp(self):
        """认证及角色授权仍由真实视图执行。"""
        self.client.force_authenticate(self.owner)


class MembersTests(SettingsCase):
    """团队列表和授权的跨用户回归测试。"""

    def test_directory_and_batch(self):
        """精确匹配激活账户，重复邀请不产生部分数据。"""
        response = self.client.get('/api/user/list', {'email_or_username': 'READER@example.org'})
        self.assertEqual([item['id'] for item in response.json()['data']], [self.reader.pk])
        self.assertEqual(self.client.get('/api/user/list').status_code, 400)
        self.assertEqual(self.client.get('/api/user/list', {'email_or_username': 'read'}).json()['data'], [])
        url = '/api/team/member'
        self.assertEqual(self.client.get(url).json()['data'][0]['id'], 'root')
        self.assertEqual(self.client.post(url, {'username_or_email': 'reader'}, format='json').status_code, 200)
        for ids in ([self.owner.pk], [self.reader.pk, self.third.pk], [self.third.pk, self.third.pk], []):
            self.assertEqual(self.client.post(url + '/_batch', ids, format='json').status_code, 400)
        self.assertEqual(TeamMember.objects.count(), 1)
        self.assertEqual(self.client.delete(url + '/root').status_code, 403)

    def test_session_account_denied(self):
        """无业务角色及会话组账户不能使用管理 API。"""
        self.reader.groups.set([Group.objects.get(name='SESSION')])
        self.client.force_authenticate(self.reader)
        for endpoint in ('team/member', 'model', 'provider', 'user/list'):
            self.assertEqual(self.client.get('/api/' + endpoint).status_code, 403)

    def test_scope_and_revocation(self):
        """同一团队的应用和数据集权限独立，成员移除后立即收回授权。"""
        mine = Dataset.objects.create(user=self.owner, name='mine')
        unrelated = Dataset.objects.create(user=self.third, name='different')
        application = Application.objects.create(user=self.owner, name='app')
        result = self.client.post('/api/team/member/_batch', [self.reader.pk, self.third.pk], format='json')
        self.assertEqual(result.status_code, 200, result.content)
        member = TeamMember.objects.get(user=self.reader)
        endpoint = f'/api/team/member/{member.pk}'
        matrix = self.client.get(endpoint).json()['data']
        self.assertEqual(len(matrix['DATASET']), 1)
        self.assertEqual(matrix['APPLICATION'][0]['id'], str(application.pk))
        first = {'target_id': str(mine.pk), 'type': 'DATASET', 'operate': {'USE': True, 'MANAGE': False}}
        second = {'target_id': str(application.pk), 'type': 'APPLICATION', 'operate': {'USE': False, 'MANAGE': True}}
        foreign = {**first, 'target_id': str(unrelated.pk)}
        rejected = self.client.put(endpoint, {'team_member_permission_list': [first, foreign]}, format='json')
        self.assertEqual(rejected.status_code, 400)
        self.assertFalse(member.permissions.exists())
        granted = self.client.put(endpoint, {'team_member_permission_list': [first, second]}, format='json')
        self.assertEqual(granted.status_code, 200, granted.content)
        self.assertTrue(granted.json()['data']['APPLICATION'][0]['operate']['USE'])
        self.assertEqual(list(visible(Dataset.objects.all(), self.reader, 'DATASET')), [mine])
        self.assertFalse(visible(Dataset.objects.all(), self.reader, 'DATASET', 'MANAGE').exists())
        self.assertTrue(visible(Application.objects.all(), self.reader, 'APPLICATION', 'MANAGE').exists())
        self.client.force_authenticate(self.third)
        self.assertEqual(self.client.delete(endpoint).status_code, 404)
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.delete(endpoint).status_code, 200)
        self.assertFalse(visible(Dataset.objects.all(), self.reader, 'DATASET').exists())
        self.assertFalse(visible(Application.objects.all(), self.reader, 'APPLICATION').exists())

    def test_member_path_and_grant_validation(self):
        """虚拟所有者不可写，非法成员路径和重复资源不改变授权。"""
        root = '/api/team/member/root'
        resource = Dataset.objects.create(user=self.owner, name='文档')
        self.assertTrue(self.client.get(root).json()['data']['DATASET'][0]['operate']['MANAGE'])
        self.assertEqual(self.client.put(root, {}, format='json').status_code, 403)
        self.assertEqual(self.client.get('/api/team/member/invalid').status_code, 404)
        member = TeamMember.objects.create(team=team_for(self.owner), user=self.reader)
        endpoint = f'/api/team/member/{member.pk}'
        grant = {'target_id': str(resource.pk), 'type': 'DATASET', 'operate': {'USE': True, 'MANAGE': False}}
        for invalid in (grant, {**grant, 'type': 'MODEL'}, {**grant, 'operate': {'USE': True}}):
            payload = {'team_member_permission_list': [grant, invalid]}
            self.assertEqual(self.client.put(endpoint, payload, format='json').status_code, 400)
        self.assertFalse(member.permissions.exists())

    def test_team_queries_and_matrix_refresh(self):
        """批量邀请、读取和写入不逐条查库，保存后立即返回更新的矩阵。"""
        team_for(self.owner)
        url = '/api/team/member'
        # 一次角色校验、事务边界、团队锁、成员及用户校验、批量写入、成员列表。
        with self.assertNumQueries(8):
            response = self.client.post(url + '/_batch', [self.reader.pk, self.third.pk], format='json')
        self.assertEqual(response.status_code, 200, response.content)
        with self.assertNumQueries(2):
            self.assertEqual(len(self.client.get(url).json()['data']), 3)
        member = TeamMember.objects.get(user=self.reader)
        endpoint = f'{url}/{member.pk}'
        resources = Dataset.objects.bulk_create([Dataset(user=self.owner, name=f'文档{i}') for i in range(5)])
        Application.objects.bulk_create([Application(user=self.owner, name=f'助手{i}') for i in range(5)])
        grants = [
            {'target_id': str(item.pk), 'type': 'DATASET', 'operate': {'USE': True, 'MANAGE': False}}
            for item in resources
        ]
        # 角色、成员、四类资源联合查询、授权各读一次，另有事务边界和一次批量插入。
        with self.assertNumQueries(7):
            response = self.client.put(endpoint, {'team_member_permission_list': grants}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        with self.assertNumQueries(4):
            matrix = self.client.get(endpoint).json()['data']
        self.assertEqual(response.json()['data'], matrix)
        self.assertEqual(len(matrix['APPLICATION']), 5)
        self.assertTrue(all(item['operate']['USE'] for item in matrix['DATASET']))
        grants[0]['operate']['USE'] = False
        grants[1]['operate']['MANAGE'] = True
        updated = self.client.put(endpoint, {'team_member_permission_list': grants[:2]}, format='json').json()['data']
        self.assertEqual(updated, self.client.get(endpoint).json()['data'])
        self.assertFalse(updated['DATASET'][0]['operate']['USE'])
        self.assertTrue(updated['DATASET'][1]['operate']['MANAGE'])
        self.assertEqual(member.permissions.count(), 4)


@override_settings(MODEL_VERIFY_ON_SAVE=False)
class ModelTests(SettingsCase):
    """供应商选择、密钥保存、权限边界和模型调用。"""

    @classmethod
    def setUpTestData(cls):
        """在测试库模拟同步返回的两种供应商模型。"""
        super().setUpTestData()
        call_command('init_model_providers', verbosity=0)
        ProviderModel.objects.bulk_create(
            [
                ProviderModel(provider_id=providers.AZURE, model_name='gpt-4-0613', display_name='GPT-4'),
                ProviderModel(provider_id=providers.WENXIN, model_name='ernie-5.1', display_name='ERNIE 5.1'),
            ]
        )

    def setUp(self):
        """只连接模拟供应商。"""
        super().setUp()
        self.payload = {
            'provider': providers.AZURE,
            'model_type': 'LLM',
            'model_name': 'gpt-4-0613',
            'name': 'test',
            'credential': {
                'api_base': 'https://example.openai.azure.com',
                'api_key': 'dummy-example-token',
                'deployment_name': 'chat',
            },
        }

    def test_model_lifecycle(self):
        """脱敏值可回传编辑，新配置不会覆盖其他账户的模型。"""
        response = self.client.post('/api/model', self.payload, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()['data']
        model = Model.objects.get()
        self.assertNotIn('dummy-example-token', model.credential)
        self.assertNotIn(b'dummy-example-token', response.content)
        self.assertEqual(data['credential']['api_key'], providers.MASK)
        url = f'/api/model/{model.pk}'
        self.assertEqual(self.client.post('/api/model', self.payload, format='json').status_code, 400)
        self.assertEqual(self.client.put(url, {**data, 'name': 'renamed'}, format='json').status_code, 200)
        model.refresh_from_db()
        self.assertEqual(providers.decrypt(model.credential), self.payload['credential'])
        self.client.force_authenticate(self.reader)
        self.assertEqual(self.client.get('/api/model').json()['data'], [])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.assertFalse(Model.objects.exists())

    def test_update_during_connection_check(self):
        """较慢的模型校验完成后，保留其他请求刚写入的停用或删除结果。"""
        self.client.post('/api/model', self.payload, format='json')
        model = Model.objects.get()
        url = f'/api/model/{model.pk}'
        pending = {'credential': {'deployment_name': 'another'}}

        def verify(*args):
            """模拟等待供应商回复时，另一个请求先完成模型修改。"""
            if model.is_active:
                model.is_active = False
                model.save()
            else:
                Model.objects.filter(pk=model.pk).delete()
            yield 'ok'

        with self.settings(MODEL_VERIFY_ON_SAVE=True), patch.object(providers, 'generate', verify):
            self.assertEqual(self.client.put(url, pending, format='json').status_code, 409)
            model.refresh_from_db()
            self.assertFalse(model.is_active)
            self.assertEqual(providers.decrypt(model.credential), self.payload['credential'])
            self.assertEqual(self.client.put(url, pending, format='json').status_code, 409)
            self.assertFalse(Model.objects.filter(pk=model.pk).exists())

    def test_delete_model_in_use(self):
        """已绑定应用的模型不可直接删除，更换绑定后可删除。"""
        self.client.post('/api/model', self.payload, format='json')
        model = Model.objects.get()
        application = Application.objects.create(user=self.owner, model=model, name='客服')
        url = f'/api/model/{model.pk}'
        self.assertEqual(self.client.delete(url).status_code, 400)
        application.refresh_from_db()
        self.assertEqual(application.model_id, model.pk)
        application.model = None
        application.save(update_fields=['model'])
        self.assertEqual(self.client.delete(url).status_code, 200)

    def test_provider_forms_and_validation(self):
        """表单字段与供应商一致，未登记的操作、错误域名不能提交。"""
        params = {'provider': providers.WENXIN, 'model_type': 'LLM', 'model_name': 'ernie-5.1'}
        form = self.client.get('/api/provider/model_form', params).json()['data']
        self.assertEqual([item['field'] for item in form], ['api_key'])
        response = self.client.post('/api/provider/model_wenxin_provider/unknown', params, format='json')
        self.assertEqual(response.status_code, 400)
        self.payload['credential']['api_base'] = 'https://invalid.example.org'
        self.assertEqual(self.client.post('/api/model', self.payload, format='json').status_code, 400)
        self.assertFalse(Model.objects.exists())

    def test_catalog_query_and_action(self):
        """GET 和联动 POST 共享模型归属及各阶段必填项校验。"""
        base = '/api/provider/'
        path = base + providers.AZURE + '/'
        selected = {'model_type': 'LLM', 'model_name': 'gpt-4-0613'}
        for method, alias, params in (
            ('model_type_list', 'get_model_type_list', {}),
            ('model_list', 'get_model_list', {'model_type': 'LLM'}),
            ('model_form', 'get_model_credential', selected),
        ):
            expected = self.client.get(base + method, {'provider': providers.AZURE, **params})
            self.assertEqual(expected.status_code, 200, expected.content)
            result = self.client.post(path + alias, params, format='json')
            self.assertEqual(result.status_code, 200, result.content)
            self.assertEqual(result.json()['data'], expected.json()['data'])
        for invalid in ({}, {'model_type': 'LLM'}, {**selected, 'model_name': 'ernie-5.1'}):
            query = {'provider': providers.AZURE, **invalid}
            self.assertEqual(self.client.get(base + 'model_form', query).status_code, 400)
            self.assertEqual(self.client.post(path + 'model_form', invalid, format='json').status_code, 400)
        self.assertEqual(self.client.get(base + 'model_type_list').status_code, 400)
        self.assertEqual(self.client.post(path + 'model_type_list', [], format='json').status_code, 400)
        self.assertEqual(self.client.post(base + 'bad/model_form', selected, format='json').status_code, 400)

    def test_model_filters(self):
        """按合法目录选项和名称过滤模型，避免非法或跨供应商的筛选值进入 ORM。"""
        endpoint = '/api/model'
        for name in ('产品助手', '售后助手', '测试'):
            response = self.client.post(endpoint, {**self.payload, 'name': name}, format='json')
            self.assertEqual(response.status_code, 200, response.content)
        query = {'name': '助手', 'provider': providers.AZURE, 'model_type': 'LLM', 'model_name': 'gpt-4-0613'}
        # 角色校验、一次目录归属校验、个人配置列表，不随结果数量增加查询。
        with self.assertNumQueries(3):
            rows = self.client.get(endpoint, query).json()['data']
        self.assertEqual({row['name'] for row in rows}, {'产品助手', '售后助手'})
        for field, invalid in (
            ('name', 'a' * 129),
            ('provider', 'unknown'),
            ('model_type', 'other'),
            ('model_name', 'ernie-5.1'),
        ):
            self.assertEqual(self.client.get(endpoint, {**query, field: invalid}).status_code, 400)

    def test_qianfan_retirement(self):
        """到期的模型从新建目录移除，已有配置仍能查询并切换到可用模型。"""
        params = {'provider': providers.WENXIN, 'model_type': 'LLM'}
        payload = {**params, 'name': '旧版千问', 'model_name': 'qwen3.5-27b', 'credential': {'api_key': 'test-key'}}
        zone = ZoneInfo('Asia/Shanghai')
        ProviderModel.objects.create(
            provider_id=providers.WENXIN,
            model_name=payload['model_name'],
            display_name='千问',
            retired_at=datetime(2026, 12, 31, tzinfo=zone),
        )
        with patch.object(timezone, 'now', return_value=datetime(2026, 12, 30, tzinfo=zone)):
            saved = self.client.post('/api/model', payload, format='json').json()['data']
        with patch.object(timezone, 'now', return_value=datetime(2026, 12, 31, tzinfo=zone)):
            rows = self.client.get('/api/provider/model_list', params).json()['data']
            self.assertFalse(any(row['name'].startswith('qwen3.5-') for row in rows))
            self.assertEqual(
                self.client.post('/api/model', {**payload, 'name': '新建'}, format='json').status_code, 400
            )
            self.assertEqual(
                self.client.get('/api/model', {'model_name': payload['model_name']}).json()['data'], [saved]
            )
            with self.assertRaises(ValidationError):
                providers.check_model(Model.objects.get())
            updated = self.client.put('/api/model/' + saved['id'], {'model_name': 'ernie-5.1'}, format='json')
            self.assertEqual(updated.status_code, 200, updated.content)
            self.assertEqual(providers.decrypt(Model.objects.get().credential), payload['credential'])

    def test_streaming_provider_adapters(self):
        """两种供应商共用流式格式，千帆传入系统消息和模型 ID，仅提取正文。"""
        messages = [{'role': 'system', 'content': 'instructions'}, {'role': 'user', 'content': 'question'}]
        with patch.object(providers, 'post') as post:
            post.return_value.__enter__.return_value = BytesIO(
                b'data: {"choices":[{"delta":{"reasoning_content":"thought"}}]}\n'
                b'data: {"choices":[{"delta":{"content":"ok"}}]}\n'
                b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n'
            )
            stream = providers.generate(providers.WENXIN, 'glm-5.4', {'api_key': 'test-key'}, messages)
            self.assertEqual(list(stream), ['ok'])
            post.assert_called_once_with(
                'qianfan.baidubce.com',
                '/v2/chat/completions',
                {'messages': messages, 'stream': True, 'model': 'glm-5.4'},
                {'Authorization': 'Bearer test-key'},
                local_http=False,
            )
            post.return_value.__enter__.return_value = BytesIO(
                b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n'
            )
            stream = providers.generate(providers.AZURE, 'gpt-4-0613', self.payload['credential'], messages)
            self.assertEqual(list(stream), ['ok'])
            self.assertEqual(post.call_args.args[3], {'api-key': self.payload['credential']['api_key']})

    def test_interrupted_provider_response(self):
        """供应商只返回部分内容就断开时，不能将半截回答作为成功结果入库。"""
        chunk = b'data: {"choices":[{"delta":{"content":"part"}}]}\n'
        for provider, model in ((providers.AZURE, 'gpt-4-0613'), (providers.WENXIN, 'ernie-5.1')):
            with self.subTest(provider=provider), patch.object(providers, 'post') as post:
                post.return_value.__enter__.return_value = BytesIO(chunk)
                stream = providers.generate(provider, model, self.payload['credential'], [])
                self.assertEqual(next(stream), 'part')
                with self.assertRaises(AppApiException) as caught:
                    next(stream)
                self.assertEqual(caught.exception.status_code, 502)
