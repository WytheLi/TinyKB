"""应用配置、分享授权、检索流程和管理报表的接口回归测试。"""

from datetime import timedelta
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.utils import timezone
from openpyxl import load_workbook
from PIL import Image
from rest_framework.test import APITestCase

from apps.application.models import Application
from apps.application.models import ApplicationAccessToken
from apps.application.models import ApplicationPublicAccessClient
from apps.application.models import ChatRecord
from apps.application.models import default_dataset_setting
from apps.application.tests.test_application import ROOT
from apps.application.tests.test_application import client_for
from apps.dataset.models import Dataset
from apps.dataset.models import Document
from apps.dataset.models import Paragraph
from apps.setting import providers
from apps.setting.models import Model
from apps.setting.models import Team
from apps.setting.models import TeamMember
from apps.setting.models import TeamMemberPermission
from apps.users.tests.fixtures import make_existing_user
from core.authentication import issue_token


class ConfigurationTests(APITestCase):
    """使用真实 Redis、路由、数据库和图片服务，仅替换模型调用及指定检索结果。"""

    @classmethod
    def setUpTestData(cls):
        """生成可查询和可标注的文档，供不同用户身份访问。"""
        call_command('init_model_providers', verbosity=0)
        cls.owner = make_existing_user('configuser', 'configuser@example.com', 'test-password')
        cls.model = Model.objects.create(
            name='聊天模型', user=cls.owner, provider=providers.AZURE, model_name='gpt-4-0613', credential=''
        )
        cls.dataset = Dataset.objects.create(user=cls.owner, name='资料')
        cls.document = Document.objects.create(dataset=cls.dataset, name='指南')
        cls.paragraphs = [
            Paragraph.objects.create(dataset=cls.dataset, document=cls.document, content=content)
            for content in ['第一段', '第二段']
        ]
        cls.app = Application.objects.create(name='客服', user=cls.owner)
        cls.app.datasets.add(cls.dataset)
        cls.url = f'{ROOT}/{cls.app.pk}'
        cls.link = ApplicationAccessToken.objects.create(application=cls.app, access_num=1)

    def setUp(self):
        """每条用例通过实际用户认证进入应用。"""
        self.client = client_for(issue_token(self.owner))

    def guest(self, previous=None):
        """模拟浏览器首次打开或刷新公开链接。"""
        result = (previous or self.client).post(
            ROOT + '/authentication', {'access_token': self.link.access_token}, format='json'
        )
        return client_for(result.json()['data'])

    def hits(self):
        """返回与文档和来源编号一致的引用结果。"""
        return [
            {
                'content': item.content,
                'source_type': '1',
                'source_id': str(item.pk),
                'paragraph_id': str(item.pk),
                'dataset_id': str(self.dataset.pk),
                'dataset_name': self.dataset.name,
                'document_id': str(self.document.pk),
                'document_name': self.document.name,
                'similarity': 0.95,
                'create_time': item.created_at,
            }
            for item in self.paragraphs
        ]

    def send(self, client, chat_id, message='问题', **kwargs):
        """阻塞回答使用标准响应体，便于核对失败状态和持久化结果。"""
        return client.post(
            f'{ROOT}/chat_message/{chat_id}', {'message': message, 'stream': False, **kwargs}, format='json'
        )

    def test_settings_validation_and_icon(self):
        """配置拒绝无效范围与不完整嵌套数据，图标上传走公共图片服务。"""
        for invalid in [
            {'similarity': 1.2},
            {'search_mode': 'other'},
            {'max_paragraph_char_number': 499},
            {'top_n': 101},
            {'no_references_setting': {'status': 'ai_questioning'}},
        ]:
            payload = {'dataset_setting': {**default_dataset_setting(), **invalid}}
            self.assertEqual(self.client.put(self.url, payload, format='json').status_code, 400)
        self.assertEqual(self.client.put(self.url, {'model_setting': {}}, format='json').status_code, 400)
        options = self.client.get(self.url + '/model').json()['data']
        self.assertEqual(options[0]['id'], str(self.model.pk))
        self.assertNotIn('credential', options[0])
        image = BytesIO()
        Image.new('RGB', (2, 2)).save(image, 'PNG')
        upload = SimpleUploadedFile('icon.png', image.getvalue(), content_type='image/png')
        result = self.client.put(self.url + '/edit_icon', {'file': upload}, format='multipart')
        self.assertTrue(result.json()['data']['icon'].startswith('/api/image/'))

    def test_model_metadata_and_manager_scope(self):
        """可诊断已绑定模型状态，授权管理员不能浏览其他模型或获取服务私有字段。"""
        self.model.status = 'DOWNLOAD'
        self.model.meta = {'api_key': 'hidden', 'down_model_chunk': [{'progress': 32, 'url': 'private'}]}
        self.model.save()
        self.app.model = self.model
        self.app.save()
        Model.objects.create(name='其他模型', user=self.owner, model_name='other', provider=providers.AZURE)
        member = make_existing_user('operator', 'operator@example.com', 'test-password')
        team, _ = Team.objects.get_or_create(user=self.owner, defaults={'name': '应用团队'})
        TeamMemberPermission.objects.create(
            member=TeamMember.objects.create(team=team, user=member),
            auth_target_type='APPLICATION',
            target=self.app.pk,
            manage=True,
        )
        manager = client_for(issue_token(member))
        rows = manager.get(self.url + '/model').json()['data']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['status'], 'DOWNLOAD')
        self.assertEqual(rows[0]['meta'], {'down_model_chunk': [{'progress': 32}]})
        self.assertNotIn('credential', rows[0])
        self.assertEqual(len(self.client.get(self.url + '/model').json()['data']), 2)

    @patch('apps.application.chat.providers.chat')
    @patch('apps.application.chat.search')
    def test_optimized_retrieval_and_direct_answer(self, search, chat):
        """检索和回答均使用优化后问题，重新生成排除旧引用并优先采用直接回答。"""
        settings = {**default_dataset_setting(), 'search_mode': 'blend', 'similarity': 1.1, 'top_n': 2}
        payload = {
            'model_id': str(self.model.pk),
            'dataset_setting': settings,
            'problem_optimization': True,
            'model_setting': {'prompt': '资料 {data} 问题 {question} {"x":1}'},
            'multiple_rounds_dialogue': True,
        }
        self.assertEqual(self.client.put(self.url, payload, format='json').status_code, 200)
        chat_id = self.client.get(self.url + '/chat/open').json()['data']
        search.return_value = self.hits()
        chat.side_effect = [['<data>完整问题</data>'], ['模型', '答案']]
        result = self.send(self.client, chat_id, re_chat=False).json()['data']
        self.assertEqual(result['content'], '模型答案')
        search.assert_called_once_with([self.dataset.pk], '完整问题', 2, 1.1, [], search_mode='blend')
        prompt = chat.call_args.args[1][-1]['content']
        self.assertIn('<data>第一段</data>\n<data>第二段</data>', prompt)
        self.assertIn('问题 完整问题 {"x":1}', prompt)
        record = self.client.get(f'{self.url}/chat/{chat_id}/chat_record/' + result['id']).json()['data']
        self.assertEqual(record['padding_problem_text'], '完整问题')
        self.assertEqual(len(record['paragraph_list']), 2)
        self.assertEqual(len(record['dataset_list']), 1)
        self.assertEqual(Paragraph.objects.filter(hit_num=1).count(), 2)
        self.client.put(self.url, {'problem_optimization': False}, format='json')
        search.return_value[1].update(hit_handling_method='directly_return', directly_return_similarity=0.9)
        self.assertEqual(self.send(self.client, chat_id, re_chat=True).json()['data']['content'], '第二段')
        self.assertEqual(search.call_args.args[4], [str(p.pk) for p in self.paragraphs])
        self.assertEqual(chat.call_count, 2)
        self.assertGreater(ChatRecord.objects.first().run_time, 0)

    @patch('apps.application.chat.providers.chat')
    def test_no_reference_preview(self, chat):
        """未命中指定回答在预览和正式会话中都可直接使用，预览不写日志。"""
        config = default_dataset_setting()
        config['no_references_setting'] = {'status': 'designated_answer', 'value': '暂无资料'}
        payload = {'model_id': str(self.model.pk), 'dataset_setting': config}
        chat_id = self.client.post(ROOT + '/chat/open', payload, format='json').json()['data']
        self.assertEqual(self.send(self.client, chat_id).json()['data']['content'], '暂无资料')
        chat.assert_not_called()
        self.assertFalse(ChatRecord.objects.exists())

    @patch('apps.application.chat.search')
    def test_guest_limits_and_sources(self, search):
        """刷新后额度仍然生效，查看来源同时要求应用启用和同一访问者。"""
        search.return_value = self.hits()
        visitor = self.guest()
        chat_id = visitor.get(self.url + '/chat/open').json()['data']
        record_id = self.send(visitor, chat_id).json()['data']['id']
        path = f'{self.url}/chat/{chat_id}/chat_record/{record_id}'
        self.assertEqual(visitor.get(path).status_code, 403)
        self.assertEqual(visitor.get(self.url + '/hit_test', {'query_text': '问题'}).status_code, 403)
        self.client.put(self.url + '/access_token', {'show_source': True}, format='json')
        self.assertEqual(len(visitor.get(path).json()['data']['paragraph_list']), 2)
        self.assertEqual(self.guest().get(path).status_code, 403)
        refreshed = self.guest(visitor)
        self.assertEqual(self.send(refreshed, chat_id).status_code, 429)
        ApplicationPublicAccessClient.objects.update(access_day=timezone.localdate() - timedelta(days=1))
        self.assertEqual(self.send(refreshed, chat_id).status_code, 200)
        client = ApplicationPublicAccessClient.objects.get()
        self.assertEqual((client.access_num, client.intraday_access_num), (2, 1))

    def test_share_and_key_policies(self):
        """嵌入与 API 密钥的来源配置相互独立，预检成功不代表实际请求已授权。"""
        settings = self.url + '/access_token'
        bad = {'white_list': ['https://example.org/invalid']}
        self.assertEqual(self.client.put(settings, bad, format='json').status_code, 400)
        allowed = 'https://example.org'
        self.client.put(settings, {'white_active': True, 'white_list': [allowed]}, format='json')
        token = self.link.access_token
        result = self.client.get(ROOT + '/embed', {'token': token})
        self.assertContains(result, 'document.currentScript')
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'index.html').write_text('TinyKB', encoding='utf-8')
            with self.settings(STATIC_ROOT=root, WEBUI_DIST=root):
                for path in ['/chat/', '/ui/chat/']:
                    result = self.client.get(path + token)
                    self.assertEqual(result['Content-Security-Policy'], 'frame-ancestors ' + allowed)
                    # 完整消费流，由 Django 测试客户端关闭文件，保留事务中的 PostgreSQL 连接。
                    self.assertEqual(b''.join(result.streaming_content), b'TinyKB')
        key = self.client.post(self.url + '/api_key').json()['data']
        app = client_for(key['secret_key'], 'Bearer')
        profile = ROOT + '/profile'
        self.assertEqual(app.get(profile, HTTP_ORIGIN=allowed).status_code, 403)
        policy = {'allow_cross_domain': True, 'cross_domain_list': [allowed]}
        self.client.put(self.url + '/api_key/' + key['id'], policy, format='json')
        response = self.client.options(profile, HTTP_ORIGIN=allowed)
        self.assertIn('Authorization', response['Access-Control-Allow-Headers'])
        self.assertEqual(app.get(profile, HTTP_ORIGIN=allowed)['Access-Control-Allow-Origin'], allowed)
        self.assertEqual(app.get(profile, HTTP_ORIGIN='https://other.org').status_code, 403)

    def test_report_filter_export_and_remove_improvement(self):
        """统计、筛选和工作簿使用真实日志，撤销标注只删除当前回答关联的段落。"""
        visitor = self.guest()
        chat_id = visitor.get(self.url + '/chat/open').json()['data']
        row = self.send(visitor, chat_id, '=1+2').json()['data']
        base = f'{self.url}/chat/{chat_id}/chat_record/' + row['id']
        self.assertEqual(visitor.put(base + '/vote', {'vote_status': '0'}).status_code, 200)
        mark = f'{base}/dataset/{self.dataset.pk}/document_id/{self.document.pk}/improve'
        data = self.client.put(mark, {'content': '补充内容'}, format='json').json()['data']
        mark_id = data['improve_paragraph_id_list'][0]
        dates = {'start_time': timezone.localdate() - timedelta(days=1), 'end_time': timezone.localdate()}
        url = self.url + '/statistics/chat_record_aggregate'
        totals = self.client.get(url, dates).json()['data']
        self.assertEqual((totals['star_num'], totals['customer_num'], totals['customer_added_count']), (1, 1, 1))
        series = self.client.get(url + '_trend', dates).json()['data']
        self.assertEqual([day['chat_record_count'] for day in series], [0, 1])
        filters = {'min_star': 1, 'min_trample': 1}
        self.assertEqual(self.client.get(self.url + '/chat', filters).json()['data'], [])
        result = self.client.get(self.url + '/chat/export', {**filters, 'comparer': 'or'})
        data = BytesIO(b''.join(result.streaming_content))
        sheet = load_workbook(data).active
        self.assertEqual(sheet['C2'].value, '=1+2')
        self.assertEqual(sheet['C2'].data_type, 's')
        self.assertIn('补充内容', sheet['I2'].value)
        self.assertEqual(self.client.delete(mark + '/' + str(self.paragraphs[0].pk)).status_code, 404)
        self.assertEqual(self.client.delete(mark + '/' + mark_id).status_code, 200)
        self.assertFalse(Paragraph.objects.filter(pk=mark_id).exists())
