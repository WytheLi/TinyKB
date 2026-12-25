"""应用接口通过用户 JWT、集成密钥和公开凭证访问同一套真实路由。"""

from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from rest_framework.test import APIClient
from rest_framework.test import APITestCase

from apps.application.models import Application
from apps.application.models import ApplicationAccessToken
from apps.dataset.models import Dataset
from apps.setting.models import Team
from apps.setting.models import TeamMember
from apps.setting.models import TeamMemberPermission
from apps.users.tests.fixtures import make_existing_user
from core.authentication import issue_token

ROOT = '/api/application'


def client_for(token, prefix=settings.JWT_AUTH_HEADER_PREFIX):
    """使用独立客户端保留每位访问者的登录身份。"""
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'{prefix} {token}'.strip())
    return client


class ApplicationTests(APITestCase):
    """管理、资源授权和访问凭证的集成测试。"""

    @classmethod
    def setUpTestData(cls):
        """团队共享只授予应用权限，知识库权限单独配置。"""
        cls.owner = make_existing_user('appowner', 'appowner@example.com', 'test-password')
        cls.member = make_existing_user('appmember', 'appmember@example.com', 'test-password')
        cls.dataset = Dataset.objects.create(user=cls.owner, name='支持手册')
        cls.app = Application.objects.create(name='支持助手', user=cls.owner)
        cls.app.datasets.add(cls.dataset)
        cls.url = f'{ROOT}/{cls.app.pk}'

    def setUp(self):
        """使用 TinyKB 真实的签名和 Redis 会话访问管理接口。"""
        self.client = client_for(issue_token(self.owner))

    def test_application_lifecycle(self):
        """从空配置开始创建、过滤、分页、更新和删除应用。"""
        data = {
            'name': '资料助手',
            'desc': '支持知识库',
            'multiple_rounds_dialogue': True,
            'dataset_id_list': [str(self.dataset.pk)] * 2,
            'example': ['使用说明'],
        }
        self.assertIs(self.client.post(ROOT, data, format='json').json()['data'], True)
        result = self.client.get(ROOT + '/1/5', {'name': '资料', 'desc': '支持'}).json()['data']
        self.assertEqual((result['current'], result['size'], result['total']), (1, 5, 1))
        app = result['records'][0]
        self.assertEqual(app['dataset_id_list'], [str(self.dataset.pk)])
        self.assertTrue(app['multiple_rounds_dialogue'])
        app_id = app['id']
        url = f'{ROOT}/{app_id}'
        self.assertTrue(ApplicationAccessToken.objects.filter(application_id=app_id).exists())
        self.assertEqual(len(self.client.get(url + '/list_dataset').json()['data']), 1)
        self.assertEqual(self.client.get(url).json()['data'], {**app, 'work_flow': {}})
        response = self.client.put(url, {'dataset_id_list': [], 'name': '修订'}, format='json')
        self.assertEqual(response.json()['data']['dataset_id_list'], [])
        self.assertEqual(response.json()['data']['example'], data['example'])
        self.assertIs(self.client.delete(url).json()['data'], True)
        self.assertFalse(ApplicationAccessToken.objects.filter(application_id=app_id).exists())

    def test_invalid_dataset_rolls_back(self):
        """批量关联中存在无效目标时不能保留部分更新或未完成的应用。"""
        invalid = {'name': '更名', 'dataset_id_list': [str(self.dataset.pk), str(uuid4())]}
        self.assertEqual(self.client.post(ROOT, invalid, format='json').status_code, 400)
        self.assertEqual(self.client.put(self.url, invalid, format='json').status_code, 400)
        self.assertEqual(list(Application.objects.values_list('name', flat=True)), [self.app.name])
        self.assertEqual(list(self.app.datasets.all()), [self.dataset])

    @patch('apps.application.views.search')
    def test_invalid_application_inputs(self, search):
        """列表、详情及调试共用输入约束，不允许非法参数进入检索或写入操作。"""
        hit = self.url + '/hit_test'
        for method, url, payload in [
            ('get', ROOT, {'name': '名' * 129}),
            ('get', ROOT + '/1/5', {'desc': '文' * 129}),
            ('get', hit, {'query_text': '   '}),
            ('get', hit, {'query_text': '问' * 4097}),
            ('get', hit, {'query_text': '问', 'similarity': 'NaN'}),
            ('get', hit, {'query_text': '问', 'similarity': 1.1}),
            ('get', hit, {'query_text': '问', 'top_number': 101}),
            ('post', ROOT, {'name': '助手', 'dataset_id_list': ['无效编号']}),
            ('post', ROOT + '/chat/open', {'model_id': '无效编号'}),
            ('post', ROOT + '/authentication', {'access_token': '  '}),
            ('put', self.url, {'example': ['问' * 257]}),
            ('put', self.url + '/access_token', {'is_active': '无效状态'}),
        ]:
            with self.subTest(method=method, url=url, fields=list(payload)):
                result = getattr(self.client, method)(url, payload, format='json')
                self.assertEqual(result.status_code, 400)
        search.assert_not_called()
        self.assertEqual(Application.objects.count(), 1)
        self.assertFalse(ApplicationAccessToken.objects.exists())

    def test_team_use_manage_and_revoke(self):
        """应用管理员无法编辑未授权的知识库关联，撤销共享后旧会话失效。"""
        shared = client_for(issue_token(self.member))
        self.assertEqual(shared.get(ROOT).json()['data'], [])
        team, _ = Team.objects.get_or_create(user=self.owner, defaults={'name': '开发团队'})
        member = TeamMember.objects.create(team=team, user=self.member)
        grant = TeamMemberPermission.objects.create(
            member=member, auth_target_type='APPLICATION', target=self.app.pk, use=True
        )
        self.assertEqual(shared.get(self.url).json()['data']['dataset_id_list'], [])
        chat_id = shared.get(self.url + '/chat/open').json()['data']
        data = {'name': '共享应用', 'dataset_id_list': []}
        self.assertEqual(shared.put(self.url, data, format='json').status_code, 403)
        grant.manage = True
        grant.save()
        self.assertEqual(shared.put(self.url, data, format='json').json()['data']['name'], '共享应用')
        self.assertTrue(self.app.datasets.filter(pk=self.dataset.pk).exists())
        grant.delete()
        self.assertEqual(shared.get(self.url).status_code, 403)
        self.assertEqual(shared.post(f'{ROOT}/chat_message/{chat_id}', {'message': '你好'}).status_code, 403)

    def test_revoked_dataset_not_returned_for_shared_application(self):
        """同一知识库关联不同所有者的应用时，撤回共享只影响失去使用权的应用。"""
        app = Application.objects.create(user=self.member, name='协作助手')
        team, _ = Team.objects.get_or_create(user=self.member, defaults={'name': '应用团队'})
        editor = TeamMember.objects.create(team=team, user=self.owner)
        TeamMemberPermission.objects.create(member=editor, auth_target_type='APPLICATION', target=app.pk, manage=True)
        docs, _ = Team.objects.get_or_create(user=self.owner, defaults={'name': '资料团队'})
        reader = TeamMember.objects.create(team=docs, user=self.member)
        grant = TeamMemberPermission.objects.create(
            member=reader, auth_target_type='DATASET', target=self.dataset.pk, use=True
        )
        app.datasets.add(self.dataset)
        url = f'{ROOT}/{app.pk}'
        self.assertEqual(self.client.get(url).json()['data']['dataset_id_list'], [str(self.dataset.pk)])
        grant.delete()
        self.assertEqual(self.client.get(url + '/list_dataset').json()['data'], [])
        detail = self.client.get(url).json()['data']
        self.assertEqual(detail['dataset_id_list'], [])
        items = {row['id']: row['dataset_id_list'] for row in self.client.get(ROOT).json()['data']}
        self.assertEqual(items, {str(app.pk): [], str(self.app.pk): [str(self.dataset.pk)]})
        # 编辑页会把详情中的关联编号原样提交，不能阻断与知识库无关的修改。
        payload = {'name': '新版助手', 'dataset_id_list': detail['dataset_id_list']}
        self.assertEqual(self.client.put(url, payload, format='json').status_code, 200)

    def test_public_link_reset_and_disable(self):
        """同一公开链接的访客会话互相独立，关闭和重置链接即时生效。"""
        setting = self.url + '/access_token'
        exchange = ROOT + '/authentication'
        payload = self.client.get(setting).json()['data']
        guest = client_for(self.client.post(exchange, payload, format='json').json()['data'])
        other = client_for(self.client.post(exchange, payload, format='json').json()['data'])
        # 兑换后的请求只需联查一次公开链接、应用、所有者，不能二次加载同一应用。
        with self.assertNumQueries(1):
            profile = guest.get(ROOT + '/profile').json()['data']
        self.assertEqual(profile['id'], str(self.app.pk))
        self.assertNotIn('model_id', profile)
        session = guest.get(self.url + '/chat/open').json()['data']
        self.assertEqual(other.post(f'{ROOT}/chat_message/{session}', {'message': '你好'}).status_code, 403)
        self.assertEqual(guest.get(self.url + '/chat').status_code, 403)
        self.assertEqual(guest.get(self.url + '/api_key').status_code, 401)
        self.client.put(setting, {'is_active': False}, format='json')
        self.assertEqual(guest.get(ROOT + '/profile').status_code, 401)
        self.assertEqual(self.client.post(exchange, payload, format='json').status_code, 404)
        self.client.put(setting, {'access_token_reset': True, 'is_active': True}, format='json')
        self.assertEqual(guest.get(ROOT + '/profile').status_code, 401)
        self.assertEqual(self.client.post(exchange, payload, format='json').status_code, 404)

    def test_key_scoped_to_application(self):
        """密钥仅能调用签发时的应用，停用、删除后不再可用。"""
        url = self.url + '/api_key'
        key = self.client.post(url).json()['data']
        self.assertEqual(self.client.get(url).json()['data'], [key])
        integration = client_for(key['secret_key'], 'Bearer')
        self.assertEqual(integration.get(self.url + '/chat/open').status_code, 200)
        self.assertEqual(integration.get(f'{ROOT}/{uuid4()}/chat/open').status_code, 403)
        self.assertEqual(integration.delete(self.url).status_code, 403)
        detail = url + '/' + key['id']
        self.assertEqual(self.client.put(detail, {'is_active': '无效状态'}, format='json').status_code, 400)
        self.client.put(detail, {'is_active': False}, format='json')
        self.assertEqual(integration.get(ROOT + '/profile').status_code, 401)
        self.client.put(detail, {'is_active': True}, format='json')
        self.assertEqual(integration.get(ROOT + '/profile').status_code, 200)
        self.assertEqual(self.client.delete(detail).status_code, 200)
        self.assertEqual(integration.get(ROOT + '/profile').status_code, 401)

    @patch('apps.application.views.search', return_value=[{'title': '支持手册'}])
    def test_hit_test(self, search):
        """传递知识库范围及前端提供的命中阈值。"""
        params = {'query_text': '支持', 'top_number': 2, 'similarity': 0.3}
        response = self.client.get(self.url + '/hit_test', params)
        self.assertEqual(response.json()['data'], search.return_value)
        search.assert_called_once_with(
            [self.dataset.pk], query_text='支持', top_number=2, similarity=0.3, search_mode='embedding'
        )
