"""对知识库共享问题、文档批量管理与格式解析执行端到端回归检查。"""

from io import BytesIO
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from docx import Document as WordDocument
from docx.shared import Inches
from PIL import Image as PillowImage
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject
from pypdf.generic import DictionaryObject
from pypdf.generic import NameObject
from rest_framework.test import APIClient
from rest_framework.test import APITestCase

from apps.dataset.models import Dataset
from apps.dataset.models import Document
from apps.dataset.models import Image
from apps.dataset.models import Problem
from apps.dataset.services import create_document
from apps.embedding.models import Embedding
from apps.embedding.services import search
from apps.users.tests.fixtures import make_existing_user


def png():
    """内存中生成真实的小型 PNG 文件。"""
    buf = BytesIO()
    PillowImage.new('RGB', (2, 2), 'red').save(buf, format='PNG')
    return buf.getvalue()


class LibraryTests(APITestCase):
    """通过公开接口验证多对多关系、批量操作和权限边界。"""

    @classmethod
    def setUpTestData(cls):
        """同名问题位于两篇文档，另有一个空目标知识库。"""
        cls.user = make_existing_user('librarian', 'librarian@example.com', 'test-password')
        cls.other = make_existing_user('outsider', 'outsider@example.com', 'test-password')
        cls.dataset = Dataset.objects.create(name='手册', user=cls.user)
        cls.target = Dataset.objects.create(name='目标', user=cls.user)
        cls.root = f'/api/dataset/{cls.dataset.pk}'
        cls.docs = cls.root + '/document'
        cls.library = cls.root + '/problem'
        cls.first, cls.second = [
            create_document(
                cls.dataset, {'name': text, 'paragraphs': [{'content': text, 'problem_list': ['安装条件']}]}, cls.user
            )
            for text in ('系统简述', '硬件需求')
        ]
        cls.paragraph = cls.first.paragraphs.get()
        cls.segments = f'{cls.docs}/{cls.first.pk}/paragraph'
        cls.questions = f'{cls.segments}/{cls.paragraph.pk}/problem'
        cls.problem = cls.dataset.problems.get()

    def setUp(self):
        """使用工作区身份请求接口。"""
        self.client.force_authenticate(self.user)

    def call(self, method, url, data=None, status=200):
        """对成功响应解包，失败时只核对状态码。"""
        result = getattr(self.client, method)(url, data, format='json')
        self.assertEqual(result.status_code, status, result.content[:500])
        return result.json()['data'] if status == 200 else None

    def test_shared_problem_lifecycle(self):
        """同名问题复用编号，修改影响所有索引，解除关联不删除独立问题。"""
        url = f'{self.library}/{self.problem.pk}'
        items = self.call('get', self.library + '/1/10?content=安装')
        self.assertEqual(items['records'][0]['paragraph_count'], 2)
        self.assertEqual(len(self.call('get', url + '/paragraph')), 2)
        self.call('put', url, {'content': '适配环境'})
        self.assertEqual(len(search([self.dataset.pk], '适配环境', similarity=0.95)), 2)
        pair = f'{self.questions}/{self.problem.pk}'
        self.call('put', pair + '/un_association')
        self.assertEqual(len(search([self.dataset.pk], '适配环境', similarity=0.95)), 1)
        for _ in range(2):
            self.call('put', pair + '/association')
        self.assertEqual(Embedding.objects.filter(problem=self.problem).count(), 2)
        created = self.call('post', self.library, ['适配环境', ' 备份 ', '备份'])
        self.assertEqual(len(created), 1)
        self.call('put', url, {'content': '备份'}, status=400)
        self.call('delete', self.library + '/_batch', [created[0]['id']])
        self.call('delete', url)
        self.assertEqual(Embedding.objects.count(), 2)
        self.assertFalse(self.dataset.problems.exists())

    def test_atomic_scope(self):
        """管理权限、父级关系和整批归属均校验，错误编号不产生部分删除。"""
        private = Dataset.objects.create(user=self.other, name='其他')
        foreign = create_document(private, {'name': '其他'})
        question = Problem.objects.create(dataset=private, content='无关问题')
        self.call('delete', self.docs + '/_bach', {'id_list': [str(self.first.pk), str(foreign.pk)]}, 400)
        self.call('put', f'{self.docs}/migrate/{private.pk}', [str(self.first.pk)], 403)
        self.call('put', f'{self.questions}/{question.pk}/association', status=404)
        self.call('delete', self.library + '/_batch', [str(question.pk), str(self.problem.pk)], 400)
        self.assertEqual(Document.objects.count(), 3)
        self.assertEqual(Problem.objects.count(), 2)
        self.assertEqual(self.dataset.documents.count(), 2)

    def test_migrate_documents_and_segments(self):
        """跨库移动复用同名问题，留在原库的段落仍能命中，文档字数准确。"""
        target_doc = create_document(self.target, {'name': '目标文档'})
        target_problem = Problem.objects.create(dataset=self.target, content='安装条件')
        self.call('put', f'{self.docs}/migrate/{self.target.pk}', [str(self.second.pk)])
        self.assertEqual(len(search([self.dataset.pk], '安装条件', similarity=0.95)), 1)
        hits = search([self.target.pk], '安装条件', similarity=0.95)
        self.assertEqual(hits[0]['source_id'], str(target_problem.pk))
        migration = f'{self.segments}/migrate/dataset/{self.target.pk}/document/{target_doc.pk}'
        self.call('put', migration, [str(self.paragraph.pk)])
        target_doc.refresh_from_db()
        self.first.refresh_from_db()
        self.assertEqual((target_doc.char_length, self.first.char_length), (4, 0))
        self.assertEqual(self.target.problems.count(), 1)
        self.assertEqual(len(search([self.target.pk], '安装条件', similarity=0.95)), 2)
        self.assertFalse(search([self.dataset.pk], '安装条件'))
        endpoint = f'/api/dataset/{self.target.pk}/document/{target_doc.pk}/paragraph/_batch'
        self.call('delete', endpoint, {'id_list': [str(self.paragraph.pk)]})
        target_doc.refresh_from_db()
        self.assertEqual(target_doc.char_length, 0)
        self.assertEqual(Embedding.objects.filter(problem=target_problem).count(), 1)

    def test_hit_settings_and_batch(self):
        """单篇和批量命中方式复用阈值约束，普通文件批量刷新可恢复检索。"""
        ids = {'id_list': [str(self.first.pk), str(self.second.pk)]}
        url = self.docs + '/batch_hit_handling'
        data = {**ids, 'hit_handling_method': 'directly_return', 'directly_return_similarity': 1.25}
        for value in ('NaN', -1, 2.1):
            self.call('put', url, {**data, 'directly_return_similarity': value}, 400)
        self.call('put', url, data)
        result = self.call('get', f'{self.docs}/{self.first.pk}')
        self.assertEqual(result['directly_return_similarity'], 1.25)
        self.assertEqual(result['hit_handling_method'], 'directly_return')
        self.call('put', f'{self.docs}/{self.first.pk}', {'directly_return_similarity': 0.8})
        Embedding.objects.all().delete()
        self.call('put', self.docs + '/_bach', ids)
        self.assertEqual(Embedding.objects.count(), 4)
        self.call('delete', self.docs + '/_bach', ids)
        self.assertFalse(self.dataset.documents.exists())
        self.assertFalse(Embedding.objects.exists())

    @override_settings(WEB_SYNC_MAX_PAGES=3)
    @patch('apps.dataset.web.request_page')
    def test_selected_urls(self, request_page):
        """显式导入不追踪页面内链接，批量刷新保留文档编号与个性化设置。"""
        request_page.return_value = (None, '<article>网站正文<a href="/other">导航</a></article>')
        body = {
            'source_url_list': ['https://example.org/page', 'https://example.org/page#section'],
            'selector': 'article',
        }
        docs = self.call('post', self.docs + '/web', body)
        self.assertEqual(len(docs), 1)
        self.assertEqual(request_page.call_count, 1)
        key = docs[0]['id']
        self.call('put', self.docs + '/' + key, {'meta': {'source_url': 'wrong'}}, 400)
        self.call('put', self.docs + '/' + key, {'name': '网页', 'hit_handling_method': 'directly_return'})
        request_page.return_value = (None, '<article>新内容</article>')
        self.call('put', self.docs + '/_bach', {'id_list': [key]})
        doc = self.dataset.documents.get(pk=key)
        self.assertEqual(doc.name, '网页')
        self.assertEqual(doc.hit_handling_method, 'directly_return')
        self.assertEqual(doc.paragraphs.get().content, '新内容')

    def test_image_and_word_preview(self):
        """图片 URL 可公开读取，Word 真实标题、表格和多处复用的插图可解析。"""
        invalid = SimpleUploadedFile('test.png', b'bad')
        self.assertEqual(self.client.post('/api/image', {'file': invalid}, format='multipart').status_code, 400)
        image = SimpleUploadedFile('test.png', png())
        url = self.client.post('/api/image', {'file': image}, format='multipart').json()['data']
        result = APIClient().get(url)
        self.assertEqual(result.content, png())
        self.assertEqual(result['Content-Type'], 'image/png')
        document = WordDocument()
        document.add_heading('常见问题', level=1)
        document.add_paragraph('手册')
        document.add_table(rows=2, cols=2).cell(0, 0).text = '姓名'
        for _ in range(2):
            document.add_picture(BytesIO(png()), width=Inches(1))
        buf = BytesIO()
        document.save(buf)
        files = [
            SimpleUploadedFile('test.docx', buf.getvalue()),
            SimpleUploadedFile('test.log', '中文日志'.encode('gbk')),
        ]
        result = self.client.post('/api/dataset/document/split', {'file': files}, format='multipart')
        word, log = result.json()['data']
        row = word['content'][0]
        self.assertEqual(row['title'], '常见问题')
        self.assertIn('| 姓名 |', row['content'])
        self.assertEqual(row['content'].count('/api/image/'), 2)
        self.assertEqual(Image.objects.count(), 2)
        self.assertEqual(log['content'][0]['content'], '中文日志')

    def test_pdf_preview(self):
        """内存构造含文本层的 PDF，覆盖可搜索正文的实际解析过程。"""
        writer = PdfWriter()
        page = writer.add_blank_page(300, 300)
        font = DictionaryObject(
            {
                NameObject('/Type'): NameObject('/Font'),
                NameObject('/Subtype'): NameObject('/Type1'),
                NameObject('/BaseFont'): NameObject('/Helvetica'),
            }
        )
        page[NameObject('/Resources')] = DictionaryObject(
            {NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(b'BT /F1 12 Tf 36 100 Td (TinyKB) Tj ET')
        # PDF 内容流必须作为间接对象写入，确保两种解析器都能读取合法的页面结构。
        page.replace_contents(stream)
        buf = BytesIO()
        writer.write(buf)
        data = {'file': SimpleUploadedFile('guide.pdf', buf.getvalue())}
        response = self.client.post('/api/dataset/document/split', data, format='multipart')
        self.assertEqual(response.json()['data'][0]['content'][0]['content'], 'TinyKB')
