"""对真实列表响应比较单条和多条记录的 SQL 数量，防止序列化逐行查询。"""

from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APITestCase

from apps.application.models import Application
from apps.application.models import ApplicationApiKey
from apps.application.models import Chat
from apps.application.models import ChatRecord
from apps.dataset.models import Dataset
from apps.dataset.models import Document
from apps.dataset.models import Paragraph
from apps.dataset.models import Problem
from apps.users.tests.fixtures import make_existing_user


class ListQueryTests(APITestCase):
    """比较相同接口在关联记录增加前后的查询次数，包含权限过滤和响应序列化。"""

    def setUp(self):
        """使用固定的工作区成员，排除用户登录及 Redis 会话开销。"""
        self.owner = make_existing_user('queryowner', 'queryowner@example.com', 'test-password')
        self.client.force_authenticate(self.owner)
        self.app = Application.objects.create(user=self.owner, name='主应用')
        self.chat = Chat.objects.create(application=self.app, abstract='主会话', participant='owner')

    def add_row(self, index):
        """同时扩充列表和嵌套关联，第一轮问答拥有全部段落标注。"""
        app = self.app
        if index:
            app = Application.objects.create(user=self.owner, name=f'应用{index}')
            Chat.objects.create(application=self.app, abstract=f'会话{index}', participant='owner')
        dataset = Dataset.objects.create(user=self.owner, name=f'知识库{index}')
        document = Document.objects.create(dataset=dataset, name='说明', char_length=12)
        paragraph = Paragraph.objects.create(dataset=dataset, document=document, content=f'分段{index}')
        Problem.objects.create(dataset=dataset, document=document, paragraph=paragraph, content=f'问题{index}')
        app.datasets.add(dataset)
        ApplicationApiKey.objects.create(application=self.app, user=self.owner)
        record = ChatRecord.objects.create(
            chat=self.chat, index=index, problem_text='如何使用？', answer_text='请参考说明', paragraph=paragraph
        )
        if not index:
            self.first_record = record
        self.first_record.improvements.add(paragraph)

    def fetch(self, url):
        """消费完整 JSON 响应，分页和非分页接口统一提取记录列表。"""
        result = self.client.get(url)
        self.assertEqual(result.status_code, 200)
        data = result.json()['data']
        return data['records'] if isinstance(data, dict) else data

    def test_query_counts_do_not_grow(self):
        """每组接口都应使用固定次数的查询，统计和关联信息仍需完整。"""
        self.add_row(0)
        app = f'/api/application/{self.app.pk}'
        records = f'{app}/chat/{self.chat.pk}/chat_record'
        urls = {
            'apps': '/api/application/1/20',
            'datasets': app + '/list_dataset',
            'keys': app + '/api_key',
            'chats': app + '/chat/1/20',
            'records': records + '/1/20',
            'improvements': f'{records}/{self.first_record.pk}/improve',
        }
        counts = {}
        for url in urls.values():
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(len(self.fetch(url)), 1)
            counts[url] = len(captured)

        for index in range(1, 5):
            self.add_row(index)
        results = {}
        for name, url in urls.items():
            with self.subTest(url=url), self.assertNumQueries(counts[url]):
                results[name] = self.fetch(url)
                self.assertEqual(len(results[name]), 5)
        self.assertTrue(all(len(row['dataset_id_list']) == 1 for row in results['apps']))
        for row in results['datasets']:
            self.assertEqual((row['document_count'], row['char_length'], row['application_mapping_count']), (1, 12, 1))
        summary = next(row for row in results['chats'] if row['id'] == str(self.chat.pk))
        self.assertEqual((summary['chat_record_count'], summary['mark_sum']), (5, 5))
        self.assertEqual(len(results['records'][0]['improve_paragraph_id_list']), 5)
        questions = {row['problem_list'][0]['content'] for row in results['improvements']}
        self.assertEqual(questions, {f'问题{i}' for i in range(5)})
