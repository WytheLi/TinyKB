"""知识库模型绑定、批处理和文件交换的集成回归。"""

from io import BytesIO
from unittest.mock import patch

import pymupdf
from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook
from openpyxl import load_workbook
from rest_framework.test import APIClient
from rest_framework.test import APITestCase

from apps.dataset.models import Dataset
from apps.dataset.models import Document
from apps.dataset.models import Problem
from apps.dataset.services import create_document
from apps.embedding.models import Embedding
from apps.embedding.services import search
from apps.setting.models import Model
from apps.users.tests.fixtures import make_existing_user


class DatasetUpgradeTests(APITestCase):
    """只使用隔离测试库和本地构造的文档，模型请求由替身接管。"""

    @classmethod
    def setUpTestData(cls):
        """准备知识库和不同用途的模型，使用合成凭据。"""
        cls.owner = make_existing_user('retriever', 'retriever@example.org', 'test-password')
        cls.dataset = Dataset.objects.create(user=cls.owner, name='使用手册')
        cls.root = f'/api/dataset/{cls.dataset.pk}'
        cls.docs = cls.root + '/document'
        cls.vector, cls.chat = [
            Model.objects.create(
                user=cls.owner, name=kind, model_type=kind, model_name=kind, provider='local', credential='not-used'
            )
            for kind in ('EMBEDDING', 'LLM')
        ]

    def setUp(self):
        """只替换第三方调用，保留真实角色和资源权限检查。"""
        self.client.force_authenticate(self.owner)
        guard = patch('apps.setting.providers.check_model')
        guard.start()
        self.addCleanup(guard.stop)

    def data(self, response):
        """核对标准响应并返回业务数据。"""
        self.assertEqual(response.status_code, 200, response.content[:400])
        return response.json()['data']

    @patch('apps.setting.providers.embed_query', return_value=[1, 0])
    @patch('apps.setting.providers.embed')
    def test_per_dataset_model(self, encode, query):
        """模型选择、归一化、共享问题批量推理、切换模型和全文模式互不干扰。"""
        encode.side_effect = lambda model, values: [[3, 0] if text == '操作步骤' else [0, 2] for text in values]
        payload = {
            'name': '新库',
            'embedding_mode_id': str(self.vector.pk),
            'documents': [
                {
                    'name': '手册',
                    'paragraphs': [
                        {'content': '文档一', 'problem_list': ['操作步骤']},
                        {'content': '文档二', 'problem_list': ['操作步骤']},
                    ],
                }
            ],
        }
        result = self.data(self.client.post('/api/dataset', payload, format='json'))
        self.assertEqual(result['embedding_mode_id'], str(self.vector.pk))
        self.assertEqual(encode.call_count, 1)
        self.assertEqual(len(encode.call_args.args[1]), 3)
        dataset = Dataset.objects.get(pk=result['id'])
        hits = search([dataset.pk], '提问', similarity=0.9)
        self.assertEqual(len(hits), 2)
        self.assertTrue(all(item['similarity'] == 1 for item in hits))
        search([dataset.pk], '文档', search_mode='keywords')
        self.assertEqual(query.call_count, 1)
        url = '/api/dataset/' + result['id']
        self.data(self.client.put(url, {'embedding_mode_id': None}, format='json'))
        self.assertFalse(any('$dense' in row.embedding for row in Embedding.objects.all()))
        self.assertEqual(len(search([dataset.pk], '操作步骤', similarity=0.99)), 2)
        payload['embedding_mode_id'] = str(self.chat.pk)
        self.assertEqual(self.client.post('/api/dataset', payload, format='json').status_code, 400)
        self.assertEqual(Dataset.objects.count(), 2)

    def test_sheet_import_and_export(self):
        """Excel 模板、CSV 问答、跨行合并表格和长正文导出回读。"""
        for value in ('csv', 'excel'):
            result = self.client.get('/api/dataset/document/template/export', {'type': value})
            self.assertEqual(result.status_code, 200)
            self.assertIn('attachment', result['Content-Disposition'])
        raw = '分段标题,分段内容,问题\n指南,"你好,世界","介绍\n入门"\n'
        file = SimpleUploadedFile('指南.csv', raw.encode('utf-8-sig'))
        dataset = self.data(self.client.post('/api/dataset/qa', {'file': file, 'name': '帮助'}, format='multipart'))
        self.assertEqual(dataset['document_count'], 1)
        self.assertEqual(Problem.objects.count(), 2)
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(['城市', '门店'])
        sheet.append(['上海', '长宁'])
        sheet.append([None, '静安'])
        sheet.merge_cells('A2:A3')
        output = BytesIO()
        workbook.save(output)
        file = SimpleUploadedFile('门店.xlsx', output.getvalue())
        docs = self.data(self.client.post(self.docs + '/table', {'file': file}, format='multipart'))
        doc = Document.objects.get(pk=docs[0]['id'])
        self.assertEqual(doc.paragraphs.last().content, '城市: 上海; 门店: 静安')
        text = '=SUM(1,2)' + '字' * 40000
        item = create_document(self.dataset, {'name': '测试/问答', 'paragraphs': [{'content': text}]})
        response = self.client.get(f'{self.docs}/{item.pk}/export')
        xlsx = load_workbook(BytesIO(response.content))
        self.assertEqual(xlsx.active['B2'].data_type, 's')
        file = SimpleUploadedFile('导出.xlsx', response.content)
        added = self.data(self.client.post(self.docs + '/qa', {'file': file}, format='multipart'))
        self.assertEqual(Document.objects.get(pk=added[0]['id']).paragraphs.get().content, text)
        self.assertEqual(len(load_workbook(BytesIO(self.client.get(self.root + '/export').content)).worksheets), 3)

    @patch('apps.dataset.processing.redis_lock')
    @patch('apps.setting.providers.complete', return_value='如何操作？\n如何操作？\n需要准备什么？')
    def test_generation_and_batch_associations(self, complete, lock):
        """生成问题按行去重，批量关联不得跨库或跨文档，索引重建保留关联。"""
        doc = create_document(
            self.dataset, {'name': '材料', 'paragraphs': [{'content': '第一步'}, {'content': '第二步'}]}
        )
        segments = list(doc.paragraphs.all())
        self.assertEqual(self.data(self.client.get(self.root + '/model'))[0]['id'], str(self.chat.pk))
        options = {'prompt': '生成问题 {data}', 'model_id': str(self.chat.pk)}
        body = {**options, 'paragraph_id_list': [str(segments[0].pk)]}
        url = f'{self.docs}/{doc.pk}/paragraph/batch_generate_related'
        self.data(self.client.put(url, body, format='json'))
        complete.assert_called_once_with(self.chat, [{'role': 'user', 'content': '生成问题 第一步'}])
        self.assertEqual(self.dataset.problems.count(), 2)
        body = {
            'problem_id_list': [str(q.pk) for q in self.dataset.problems.all()],
            'paragraph_list': [{'document_id': str(doc.pk), 'paragraph_id': str(p.pk)} for p in segments],
        }
        self.data(self.client.post(self.root + '/problem/_batch', body, format='json'))
        self.assertEqual(Embedding.objects.count(), 6)
        body['paragraph_list'][0]['document_id'] = str(self.dataset.pk)
        self.assertEqual(self.client.post(self.root + '/problem/_batch', body, format='json').status_code, 400)
        body = {**options, 'document_id_list': [str(doc.pk)]}
        self.data(self.client.put(self.docs + '/batch_generate_related', body, format='json'))
        self.assertEqual(complete.call_count, 3)
        Embedding.objects.all().delete()
        self.data(self.client.put(self.docs + '/batch_refresh', {'id_list': [str(doc.pk)]}, format='json'))
        self.assertEqual(Embedding.objects.count(), 6)
        self.data(self.client.put(self.root + '/re_embedding'))
        self.assertEqual(Embedding.objects.count(), 6)

    def test_file_and_markup(self):
        """原始附件按文件名下载，HTML 和带书签的 PDF 按章节提取正文。"""
        upload = SimpleUploadedFile('sample.html', b'<h1>Help</h1><p>Example</p><script>discard()</script>')
        url = self.data(self.client.post('/api/file', {'file': upload}, format='multipart'))
        response = APIClient().get(url)
        self.assertIn('attachment', response['Content-Disposition'])
        self.assertIn(b'<h1>Help</h1>', response.content)
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            page.insert_text((50, 50), 'Chapter\nContents')
            pdf.set_toc([[1, 'Chapter', 1]])
            book = SimpleUploadedFile('test.pdf', pdf.tobytes())
        files = [SimpleUploadedFile('guide.html', response.content), book]
        data = self.data(self.client.post('/api/dataset/document/split', {'file': files}, format='multipart'))
        self.assertEqual(data[0]['content'], [{'title': 'Help', 'content': 'Example'}])
        self.assertEqual(data[1]['content'], [{'title': 'Chapter', 'content': 'Contents'}])

    def test_document_filters_and_limits(self):
        """精确筛选禁用文档，导入超长正文必须返回错误而不能截断。"""
        name = '册' * 64
        self.assertEqual(self.data(self.client.put(self.root, {'name': name}, format='json'))['name'], name)
        create_document(self.dataset, {'name': '已启用'})
        doc = create_document(self.dataset, {'name': '已禁用'})
        Document.objects.filter(pk=doc.pk).update(is_active=False, status='4')
        self.assertEqual(len(self.data(self.client.get(self.docs))), 2)
        page = self.data(self.client.get(self.docs + '/1/10', {'is_active': 'false', 'status': '4'}))
        self.assertEqual([row['id'] for row in page['records']], [str(doc.pk)])
        self.assertEqual(self.client.get(self.docs, {'status': 'wrong'}).status_code, 400)
        file = SimpleUploadedFile('long.csv', ('分段内容\n' + '字' * 102401).encode())
        self.assertEqual(self.client.post(self.docs + '/qa', {'file': file}, format='multipart').status_code, 400)
        self.assertEqual(self.dataset.documents.count(), 2)

    def test_bound_model_deletion_and_visibility(self):
        """仅拥有模型者可以删除，知识库绑定期间即使所有者也不能删除。"""
        url = f'/api/model/{self.vector.pk}'
        body = {'embedding_mode_id': str(self.vector.pk)}
        another = make_existing_user('other', 'other@example.org', 'test-password')
        self.client.force_authenticate(another)
        self.assertEqual(self.client.delete(url).status_code, 404)
        response = self.client.post('/api/dataset', {'name': '其他库', **body}, format='json')
        self.assertEqual(response.status_code, 400)
        self.client.force_authenticate(self.owner)
        self.data(self.client.put(self.root, body, format='json'))
        self.assertEqual(self.client.delete(url).status_code, 400)
        self.dataset.refresh_from_db()
        self.assertEqual(self.dataset.embedding_mode_id, self.vector.pk)
        self.data(self.client.put(self.root, {'embedding_mode_id': None}, format='json'))
        self.data(self.client.delete(url))
        self.assertFalse(Model.objects.filter(pk=self.vector.pk).exists())

    @patch('apps.dataset.tasks.enqueue', return_value={'task_id': 'test'})
    @patch('apps.dataset.web.collect')
    def test_reindex_web_document(self, collect, enqueue):
        """显式重建 Web 文档向量时保留手工修改，不应重新采集网页。"""
        doc = create_document(
            self.dataset,
            {
                'name': '网页',
                'type': '1',
                'meta': {'source_url': 'https://example.org'},
                'paragraphs': [{'content': '人工修改'}],
            },
        )
        old = doc.paragraphs.get()
        url = f'{self.docs}/{doc.pk}/refresh?reindex_only=true'
        Embedding.objects.all().delete()
        self.data(self.client.put(url))
        self.assertEqual(doc.paragraphs.get(pk=old.pk).content, '人工修改')
        self.assertEqual(Embedding.objects.get().paragraph_id, old.pk)
        self.data(self.client.put(url + '&async=true'))
        enqueue.assert_called_once_with(self.owner, 'reindex', {'document_id_list': [str(doc.pk)]}, self.dataset.pk)
        collect.assert_not_called()
        self.assertEqual(self.client.put(url.replace('true', 'invalid')).status_code, 400)
