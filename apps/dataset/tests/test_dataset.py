"""通过知识库公开路由验证导入、权限、索引与关联更新。"""

from unittest.mock import patch
from uuid import uuid4

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient
from rest_framework.test import APITestCase

from apps.application.models import Application
from apps.dataset.models import Dataset
from apps.dataset.models import Document
from apps.dataset.models import Paragraph
from apps.dataset.models import Problem
from apps.dataset.models import Type
from apps.dataset.serializers import SplitInput
from apps.dataset.services import annotated_datasets
from apps.dataset.services import create_document
from apps.dataset.services import dataset_data
from apps.dataset.services import edit_paragraph
from apps.dataset.splitting import split_text
from apps.dataset.web import store_pages
from apps.embedding.models import Embedding
from apps.embedding.services import reindex
from apps.embedding.services import search
from apps.setting.models import Team
from apps.setting.models import TeamMember
from apps.setting.models import TeamMemberPermission
from apps.users.tests.fixtures import make_existing_user

ROOT = '/api/dataset'


class DatasetTests(APITestCase):
    """真实 ORM 和本地向量索引集成测试。"""

    @classmethod
    def setUpTestData(cls):
        """每个测试使用独立事务还原数据。"""
        cls.owner = make_existing_user('datasetowner', 'datasetowner@example.com', 'test-password')
        cls.member = make_existing_user('datasetuser', 'datasetuser@example.com', 'test-password')

    def setUp(self):
        """注入工作区身份，不依赖外部模型或第三方网站。"""
        self.client.force_authenticate(user=self.owner)
        self.dataset = Dataset.objects.create(user=self.owner, name='使用说明', desc='手册')
        self.url = f'{ROOT}/{self.dataset.pk}'
        self.docs = self.url + '/document'

    def data(self, response):
        """所有成功请求均应统一封装。"""
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()['data']

    def test_pagination_bounds(self):
        """越界时返回实际末页，空结果保留第一页，非法页大小返回 400。"""
        Dataset.objects.create(user=self.owner, name='新知识库')
        last = self.data(self.client.get(ROOT + '/2/1'))
        self.assertEqual(last['current'], 2)
        self.assertEqual(len(last['records']), 1)
        for number in (0, 3):
            self.assertEqual(self.data(self.client.get(f'{ROOT}/{number}/1')), last)

        empty = self.data(self.client.get(ROOT + '/3/10', {'name': '不存在'}))
        self.assertEqual(empty, {'total': 0, 'records': [], 'current': 1, 'size': 10})
        for size in (0, 101):
            self.assertEqual(self.client.get(f'{ROOT}/1/{size}').status_code, 400)

    def test_list_and_page_filters(self):
        """列表和分页都在构造筛选语句前校验字段，空条件仍表示不限。"""
        document = Document.objects.create(dataset=self.dataset, name='示例')
        paragraphs = f'{self.docs}/{document.pk}/paragraph'
        for path, params in (
            (ROOT, {'name': '名' * 65}),
            (ROOT, {'desc': '长' * 257}),
            (self.docs, {'name': '名' * 151}),
            (paragraphs, {'title': '题' * 257}),
            (paragraphs, {'content': '文' * 102401}),
        ):
            for suffix in ('', '/1/10'):
                with self.subTest(path=path + suffix, key=next(iter(params))):
                    self.assertEqual(self.client.get(path + suffix, params).status_code, 400)
        self.assertEqual(len(self.data(self.client.get(ROOT, {'name': '', 'desc': ''}))), 1)
        self.assertEqual(len(self.data(self.client.get(self.docs, {'name': ' 示例 '}))), 1)
        query = {'query_text': '样例', 'top_number': 1, 'similarity': 'NaN'}
        self.assertEqual(self.client.get(self.url + '/hit_test', query).status_code, 400)

    @patch('apps.dataset.views.split_file')
    def test_validate_before_reading_uploads(self, split):
        """超出分段上限、无效规则和超限文件都不能进入读取阶段。"""
        url = ROOT + '/document/split'
        for params in ({'limit': 49}, {'limit': 100001}, {'patterns': ['[']}):
            params['file'] = SimpleUploadedFile('a.txt', b'example')
            self.assertEqual(self.client.post(url, params, format='multipart').status_code, 400)
        small = SimpleUploadedFile('a.txt', b'example')
        oversized = SimpleUploadedFile('b.txt', b'example')
        # 只模拟元数据，避免实际分配 100 MB 正文。
        oversized.size = 100 * 1024 * 1024
        self.assertTrue(SplitInput(data={'file': [oversized]}).is_valid())
        self.assertTrue(SplitInput(data={'file': [small] * 50}).is_valid())
        self.assertFalse(SplitInput(data={'file': [small] * 51}).is_valid())
        oversized.size += 1
        serializer = SplitInput(data={'file': [small, oversized]})
        self.assertFalse(serializer.is_valid())
        self.assertIn('file', serializer.errors)
        split.assert_not_called()

    @patch('apps.dataset.web.collect')
    def test_web_meta_validation(self, collect):
        """不合法的站点配置在写入或下载前返回校验失败。"""
        self.dataset.type = Type.WEB
        self.dataset.save(update_fields=['type'])
        invalid = (
            {'source_url': 'wrong'},
            {'source_url': 'https://example.org', 'selector': ['body']},
            {'source_url': 'https://example.org', 'selector': 'article['},
        )
        for meta in invalid:
            self.assertEqual(self.client.put(self.url, {'meta': meta}, format='json').status_code, 400)
            payload = {'name': '站点', 'url': meta['source_url'], 'selector': meta.get('selector')}
            self.assertEqual(self.client.post(ROOT + '/web', payload, format='json').status_code, 400)
        collect.assert_not_called()
        self.dataset.refresh_from_db()
        self.assertEqual(self.dataset.meta, {})

    def test_split_and_dataset_import(self):
        """Markdown 重名标题、文件顺序和普通文本都能正确预览及导入。"""
        rules = self.data(self.client.get(ROOT + '/document/split_pattern'))
        self.assertEqual(rules[0]['key'], '#')
        payload = {
            'file': [
                SimpleUploadedFile('guide.md', '# 安装\n内容有安装二字\n# 安装\n另一段'.encode()),
                SimpleUploadedFile('manual.txt', b'help'),
            ],
            'patterns': ['^# .*'],
            'limit': 120,
            'with_filter': 'true',
        }
        previews = self.data(self.client.post(ROOT + '/document/split', payload, format='multipart'))
        self.assertEqual([item['name'] for item in previews], ['guide.md', 'manual.txt'])
        self.assertEqual([item['content'] for item in previews[0]['content']], ['内容有安装二字', '另一段'])
        self.assertEqual([item['title'] for item in previews[0]['content']], ['安装', '安装'])
        documents = [{'name': item['name'], 'paragraphs': item['content']} for item in previews]
        data = self.data(
            self.client.post(ROOT, {'name': '导入库', 'desc': '测试', 'documents': documents}, format='json')
        )
        self.assertEqual(data['document_count'], 2)
        self.assertEqual(len(data['document_list']), 2)
        self.assertEqual(data['char_length'], len('内容有安装二字另一段help'))
        self.assertEqual(Embedding.objects.count(), 3)
        result = self.data(self.client.get(ROOT + '/1/2', {'name': '导入', 'desc': '测'}))
        self.assertEqual(result['total'], 1)
        self.assertEqual(result['records'][0]['id'], data['id'])
        self.data(self.client.delete(ROOT + '/' + data['id']))
        self.assertFalse(Embedding.objects.exists())

    def test_split_limits_and_invalid_expression(self):
        """超长单行分块，错误规则返回可处理的校验失败。"""
        parts = split_text('# 目录\n## 标题\n' + '正' * 120, limit=50)
        self.assertEqual([len(part['content']) for part in parts], [50, 50, 20])
        self.assertEqual(parts[0]['title'], '目录 标题')
        bad = {'file': SimpleUploadedFile('a.txt', b'sample'), 'patterns': ['[']}
        self.assertEqual(self.client.post(ROOT + '/document/split', bad, format='multipart').status_code, 400)

    def test_batch_and_nested_ownership(self):
        """批量数据必须整体合法，其他知识库中的文档不能通过当前路径访问。"""
        good = {'name': '普通文档', 'paragraphs': [{'title': '问候', 'content': '你好'}]}
        bad = {'name': '超长', 'paragraphs': [{'content': '段' * 102401}]}
        batch = self.docs + '/_bach'
        self.assertEqual(self.client.post(batch, [good, bad], format='json').status_code, 400)
        self.assertFalse(Document.objects.exists())
        documents = self.data(self.client.post(batch, [good, {'name': '空文档'}], format='json'))
        self.assertEqual([item['paragraph_count'] for item in documents], [1, 0])
        result = self.data(self.client.get(self.docs + '/1/1', {'name': '普通'}))
        self.assertEqual(result['records'][0]['id'], documents[0]['id'])
        other = Dataset.objects.create(name='另一个知识库', user=self.owner)
        url = f'{ROOT}/{other.pk}/document/' + documents[0]['id']
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.assertEqual(len(self.data(self.client.get(self.docs))), 2)
        self.data(self.client.delete(self.docs + '/' + documents[0]['id']))
        self.assertFalse(Embedding.objects.exists())

    @patch('apps.dataset.web.request_page')
    def test_background_jobs(self, request_page):
        """真实 Celery eager 消息序列化、结果轮询、隔离和失败回传。"""
        request_page.return_value = (None, '<main>网页正文</main>')
        payload = {'name': '后台导入', 'url': 'https://docs.example.org/', 'desc': '站点文档', 'async': True}

        def submit(action, url, data):
            """提交后通过轮询地址获取结果，避免在接口请求中直接等待 worker。"""
            task_id = self.data(action(url, data, format='json'))['task_id']
            return f'{ROOT}/tasks/{task_id}'

        status = submit(self.client.post, ROOT + '/web', payload)
        created = self.data(self.client.get(status))['result']
        self.client.force_authenticate(user=self.member)
        self.assertEqual(self.client.get(status).status_code, 404)
        self.client.force_authenticate(user=self.owner)
        url = ROOT + '/' + created['id']
        docs = url + '/document'
        new = submit(self.client.post, docs + '/web?async=true', {'source_url_list': [payload['url'] + 'more']})
        document_id = self.data(self.client.get(new))['result'][0]['id']
        for path, body in [
            (docs + '/' + document_id + '/refresh?async=true', {}),
            (docs + '/_bach?async=true', {'id_list': [document_id]}),
            (url + '/sync_web?sync_type=replace&async=true', {}),
        ]:
            status = submit(self.client.put, path, body)
            self.assertEqual(self.data(self.client.get(status)), {'status': 'success', 'result': True})
        request_page.return_value = (None, '')
        status = submit(self.client.post, ROOT + '/web', payload)
        self.assertEqual(self.data(self.client.get(status))['status'], 'failed')
        self.assertEqual(Dataset.objects.filter(name=payload['name']).count(), 1)
        self.assertEqual(self.client.put(url + '/sync_web?sync_type=replace&async=bad').status_code, 400)

    @patch('apps.dataset.web.request_page')
    def test_web_api_and_refresh(self, request_page):
        """网页导入、保存新的选择器、同步和单篇刷新使用前端的请求格式。"""
        request_page.return_value = (None, '<main>旧版内容</main><article>新版内容</article>')
        payload = {'name': '站点', 'desc': '站点文档', 'url': 'https://docs.example.org/', 'selector': 'main'}
        created = self.data(self.client.post(ROOT + '/web', payload, format='json'))
        url = ROOT + '/' + created['id']
        doc = url + '/document/' + created['document_list'][0]['id']
        self.assertEqual(self.data(self.client.get(doc + '/paragraph'))[0]['content'], '旧版内容')
        meta = {**created['meta'], 'selector': 'article'}
        self.data(self.client.put(url, {'meta': meta, 'application_id_list': []}, format='json'))
        self.data(self.client.put(url + '/sync_web?sync_type=replace', {}, format='json'))
        self.assertEqual(self.data(self.client.get(doc + '/paragraph'))[0]['content'], '新版内容')
        request_page.return_value = (None, '<article>单篇刷新</article>')
        self.data(self.client.put(doc + '/refresh'))
        self.assertEqual(self.data(self.client.get(doc + '/paragraph'))[0]['content'], '单篇刷新')
        self.assertEqual(self.client.put(url + '/sync_web?sync_type=wrong').status_code, 400)
        self.assertEqual(request_page.call_count, 3)

    def test_paragraph_and_problem_update(self):
        """更新问题、索引、启用状态、反馈和字数，错误问题编号不得导致部分更新。"""
        document = self.data(self.client.post(self.docs, {'name': '用户手册'}, format='json'))
        doc = self.docs + '/' + document['id']
        paragraphs = doc + '/paragraph'
        content = {'title': '归档', 'content': '清理仓库', 'problem_list': [{'content': '备份指南'}]}
        first = self.data(self.client.post(paragraphs, content, format='json'))
        url = paragraphs + '/' + first['id']
        self.assertEqual(self.data(self.client.get(doc))['char_length'], 4)
        self.assertEqual(len(self.data(self.client.get(paragraphs))), 1)
        page = self.data(self.client.get(paragraphs + '/1/2', {'title': '归档', 'content': '仓'}))
        self.assertEqual(page['records'][0]['id'], first['id'])
        problem = first['problem_list'][0]
        args = {'query_text': '备份指南', 'top_number': 3, 'similarity': 0.9}
        hits = self.data(self.client.get(self.url + '/hit_test', args))
        self.assertEqual(hits[0]['source_id'], problem['id'])
        self.assertEqual(hits[0]['source_type'], '0')
        self.assertFalse(search([self.dataset.pk], '备份指南', exclude_paragraph_ids=[first['id']]))
        for endpoint in (url, doc):
            self.data(self.client.put(endpoint, {'is_active': False}, format='json'))
            self.assertEqual(self.data(self.client.get(self.url + '/hit_test', args)), [])
            self.data(self.client.put(endpoint, {'is_active': True}, format='json'))
            self.assertEqual(len(self.data(self.client.get(self.url + '/hit_test', args))), 1)
        bad = {'content': '错误', 'problem_list': [{'id': str(uuid4()), 'content': '非法编号'}]}
        self.assertEqual(self.client.put(url, bad, format='json').status_code, 400)
        missing = {'problem_list': [{'id': problem['id']}]}
        self.assertEqual(self.client.put(url, missing, format='json').status_code, 400)
        self.assertEqual(self.data(self.client.get(url))['content'], content['content'])
        edit = {'content': '清理文件夹', 'problem_list': [{'id': problem['id'], 'content': '如何整理资料'}]}
        updated = self.data(self.client.put(url, edit, format='json'))
        self.assertEqual(updated['problem_list'][0]['id'], problem['id'])
        self.assertEqual(self.data(self.client.get(doc))['char_length'], 5)
        self.assertEqual(self.data(self.client.get(self.url + '/hit_test', args)), [])
        self.assertEqual(search([self.dataset.pk], '如何整理资料')[0]['source_id'], problem['id'])
        questions = url + '/problem'
        added = self.data(self.client.post(questions, {'content': '新的问题'}, format='json'))
        self.assertEqual(len(self.data(self.client.get(questions))), 2)
        self.data(self.client.delete(questions + '/' + added['id']))
        Embedding.objects.all().delete()
        self.data(self.client.put(doc + '/refresh'))
        self.assertEqual(Embedding.objects.count(), 2)
        self.data(self.client.put(url, {'problem_list': []}, format='json'))
        self.assertFalse(Problem.objects.exists())
        self.assertEqual(Embedding.objects.count(), 1)
        self.data(self.client.delete(url))
        self.assertEqual(self.data(self.client.get(doc))['char_length'], 0)
        self.assertFalse(Paragraph.objects.exists())
        self.assertFalse(Embedding.objects.exists())

    def test_permissions_and_application_links(self):
        """只读成员不得管理文档，应用关联不能覆盖自己不可编辑的记录。"""
        app = Application.objects.create(user=self.owner, name='客户支持')
        private = Application.objects.create(user=self.member, name='成员应用')
        data = {'application_id_list': [str(app.pk)], 'name': '新版手册'}
        linked = self.data(self.client.put(self.url, data, format='json'))
        self.assertEqual(linked['application_id_list'], [str(app.pk)])
        self.assertEqual(linked['application_mapping_count'], 1)
        applications = self.data(self.client.get(self.url + '/application'))
        self.assertEqual([item['id'] for item in applications], [str(app.pk)])
        invalid = {'application_id_list': [str(private.pk)], 'name': '非法变更'}
        self.assertEqual(self.client.put(self.url, invalid, format='json').status_code, 400)
        self.assertEqual(self.data(self.client.get(self.url))['name'], '新版手册')

        visitor = APIClient()
        visitor.force_authenticate(user=self.member)
        self.assertEqual(self.data(visitor.get(ROOT)), [])
        self.assertEqual(visitor.get(self.url).status_code, 403)
        team, _ = Team.objects.get_or_create(user=self.owner, defaults={'name': '协作团队'})
        member = TeamMember.objects.create(team=team, user=self.member)
        grant = TeamMemberPermission.objects.create(
            auth_target_type='DATASET', member=member, target=self.dataset.pk, use=True
        )
        listed = self.data(visitor.get(ROOT))
        self.assertEqual(len(listed), 1)
        self.assertFalse(listed[0]['can_manage'])
        self.assertEqual(self.data(visitor.get(self.url))['application_id_list'], [])
        self.assertEqual(visitor.post(self.docs, {'name': '不可新增'}).status_code, 403)
        grant.manage = True
        grant.save()
        self.assertTrue(self.data(visitor.get(self.url))['can_manage'])
        self.data(visitor.put(self.url, {'application_id_list': [str(private.pk)]}, format='json'))
        self.assertEqual(self.dataset.applications.count(), 2)
        self.data(self.client.delete(self.url))
        self.assertFalse(TeamMemberPermission.objects.filter(target=self.dataset.pk).exists())

    def test_document_import_query_count(self):
        """同一批次内增加文档数量不会逐篇保存文档、正文、问题和向量。"""
        row = {'content': '统一检索', 'problem_list': [{'content': '如何查找'}]}
        items = [{'name': f'文档{i}', 'paragraphs': [row]} for i in range(4)]
        for url in (ROOT, self.docs + '/_bach'):
            totals = []
            for count in (1, 4):
                body = {'name': '批量导入', 'documents': items[:count]} if url == ROOT else items[:count]
                with CaptureQueriesContext(connection) as queries:
                    result = self.data(self.client.post(url, body, format='json'))
                self.assertEqual(len(result['document_list'] if url == ROOT else result), count)
                totals.append(len(queries))
            self.assertEqual(totals[0], totals[1], url)
        with self.assertNumQueries(1):
            summary = [dataset_data(item) for item in annotated_datasets(Dataset.objects.filter(user=self.owner))]
        self.assertEqual(sum(item['document_count'] for item in summary), 10)
        with self.assertNumQueries(1):
            hits = search([self.dataset.pk], '如何查找', top_number=10)
        self.assertEqual(len(hits), 5)

    def test_problem_replacement_and_index_query_count(self):
        """编辑同一段落的多条问题和重建未预加载的索引时，查询数应保持稳定。"""
        counts = []
        for size in (1, 4):
            problems = [{'content': f'问题{i}'} for i in range(size)]
            rows = [{'content': '正文', 'problem_list': problems} for _ in range(size)]
            doc = create_document(self.dataset, {'name': '样本', 'paragraphs': rows}, self.owner)
            paragraphs = list(doc.paragraphs.all())
            with CaptureQueriesContext(connection) as indexing:
                reindex(paragraphs)
            url = f'{self.docs}/{doc.pk}/paragraph'
            with CaptureQueriesContext(connection) as listing:
                listing_data = self.data(self.client.get(url))
            self.assertEqual(len(listing_data), size)
            first = listing_data[0]
            changes = [{'id': item['id'], 'content': '修订' + item['content']} for item in first['problem_list']]
            changes.extend({'content': f'追加{i}'} for i in range(size))
            with CaptureQueriesContext(connection) as editing:
                updated = self.data(self.client.put(url + '/' + first['id'], {'problem_list': changes}, format='json'))
            self.assertEqual(len(updated['problem_list']), 2 * size)
            counts.append((len(indexing), len(listing), len(editing)))
        self.assertEqual(counts[0], counts[1])

    def test_rebuild_uses_latest_paragraph(self):
        """命令选定批次后发生的编辑不能被旧正文的向量覆盖。"""
        doc = create_document(self.dataset, {'name': '测试', 'paragraphs': [{'content': 'before'}]}, self.owner)
        paragraph = doc.paragraphs.get()

        def edit_before_reindex(batch):
            """模拟选中待处理批次后、索引事务开始前完成的编辑。"""
            edit_paragraph(paragraph, {'content': 'after'}, self.owner)
            return reindex(batch)

        with patch('apps.embedding.management.commands.rebuild_embeddings.reindex', side_effect=edit_before_reindex):
            call_command('rebuild_embeddings', '--dataset', str(self.dataset.pk))
        self.assertEqual(search([self.dataset.pk], 'before'), [])
        self.assertEqual(search([self.dataset.pk], 'after')[0]['paragraph_id'], str(paragraph.pk))

    def test_web_replace_query_count(self):
        """按 URL 批量替换页面时，文档编号不变且不会逐篇重新加载及删除。"""
        pages = {}
        for i in range(4):
            url = f'https://example.org/{i}'
            pages[url] = {
                'name': str(i),
                'type': Type.WEB,
                'meta': {'source_url': url},
                'paragraphs': [{'content': '正文'}],
            }
        store_pages(self.dataset, pages, self.owner)
        previous = set(self.dataset.documents.values_list('pk', flat=True))
        counts = []
        for size in (1, 4):
            batch = dict(list(pages.items())[:size])
            for data in batch.values():
                data['paragraphs'] = [{'content': '修改后的正文'}]
            with CaptureQueriesContext(connection) as captured:
                store_pages(self.dataset, batch, self.owner)
            counts.append(len(captured))
        self.assertEqual(counts[0], counts[1])
        self.assertEqual(set(self.dataset.documents.values_list('pk', flat=True)), previous)
        self.assertEqual(self.dataset.documents.filter(char_length=len('修改后的正文')).count(), 4)

    def test_ranking_and_source_deduplication(self):
        """相同段落多条命中只返回一次，投票实时影响排序。"""
        rows = [
            {'content': '网络配置', 'problem_list': [{'content': '网络配置'}]},
            {'content': '网络配置'},
        ]
        self.data(self.client.post(self.docs, {'name': '手册', 'paragraphs': rows}, format='json'))
        winner = Paragraph.objects.last()
        winner.star_num = 2
        winner.save()
        hits = search([self.dataset.pk], '网络配置')
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits[0]['paragraph_id'], str(winner.pk))
        self.assertGreater(hits[0]['comprehensive_score'], hits[1]['comprehensive_score'])
        bad = {'query_text': '网络', 'top_number': 101, 'similarity': -1}
        self.assertEqual(self.client.get(self.url + '/hit_test', bad).status_code, 400)
