"""覆盖工作区知识库扩展，真实写入隔离库，网络与队列调用由替身接管。"""

from datetime import timedelta
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.dataset import processing
from apps.dataset.models import Dataset
from apps.dataset.models import DocumentSource
from apps.dataset.models import File
from apps.dataset.models import Image
from apps.dataset.models import State
from apps.dataset.models import Status
from apps.dataset.services import create_document
from apps.dataset.tasks import cleanup_sources
from apps.dataset.tests.test_library import png
from apps.embedding.models import Embedding
from apps.setting.models import Model
from apps.users.tests.fixtures import make_existing_user


class KnowledgeTests(APITestCase):
    """验证原件、压缩包与知识库任务的访问控制和数据一致性。"""

    @classmethod
    def setUpTestData(cls):
        """准备两位用户与两个知识库。"""
        cls.user = make_existing_user('archivist', 'archives@example.org', 'test-password')
        cls.other = make_existing_user('another', 'another@example.org', 'test-password')
        cls.dataset = Dataset.objects.create(name='帮助', user=cls.user)
        cls.other_dataset = Dataset.objects.create(name='手册', user=cls.other)
        cls.root = f'/api/dataset/{cls.dataset.pk}'
        cls.docs = cls.root + '/document'

    def setUp(self):
        """所有直接请求均以当前知识库拥有者身份发起。"""
        self.client.force_authenticate(self.user)

    def data(self, response):
        """提取成功的标准响应。"""
        self.assertEqual(response.status_code, 200, response.content[:300])
        return response.json()['data']

    def doc(self, *contents):
        """按指定顺序导入一篇普通文档。"""
        return create_document(self.dataset, {'name': '指南', 'paragraphs': [{'content': text} for text in contents]})

    def test_workspace_filters_and_authorization(self):
        """目录和创建者筛选组合查询，工作区的知识库接口沿用现有权限。"""
        url = '/api/workspace/default/knowledge'
        row = self.data(self.client.get(url, {'create_user': self.user.pk, 'folder_id': 'default'}))[0]
        self.assertTrue(row['can_manage'])
        self.assertEqual(row['username'], self.user.username)
        self.assertEqual(row['id'], str(self.dataset.pk))
        self.assertEqual(self.data(self.client.get(url, {'create_user': self.other.pk})), [])
        self.assertIn(self.client.get(f'{url}/{self.other_dataset.pk}/export_zip').status_code, (403, 404))
        self.assertEqual(self.client.get(url, {'folder_id': 'broken'}).status_code, 400)

    def test_attachment_lifetime_and_access(self):
        """显式来源先验证权限，临时文件过期后即时拒绝读取，再由定时任务清理。"""
        url = '/api/oss/file'

        def upload(**source):
            """模拟前端上传普通文件。"""
            return self.client.post(url, {'file': SimpleUploadedFile('note.txt', b'ok'), **source}, format='multipart')

        self.assertEqual(upload(source_type='KNOWLEDGE', source_id=str(self.other_dataset.pk)).status_code, 400)
        self.assertEqual(upload(source_type='KNOWLEDGE', source_id='wrong').status_code, 400)
        doc = self.doc('内容')
        linked = self.data(upload(source_type='DOCUMENT', source_id=str(doc.pk)))
        self.assertEqual(self.client.get(linked).content, b'ok')
        temporary = self.data(upload())
        File.objects.update(created_at=timezone.now() - timedelta(hours=4))
        self.assertEqual(self.client.get(temporary).status_code, 404)
        self.assertEqual(self.client.get(linked).content, b'ok')
        doc.delete()
        self.assertEqual(self.client.get(linked).status_code, 404)
        cleanup_sources()
        self.assertFalse(File.objects.exists())

    def test_private_original_and_upload_limits(self):
        """原件不能从公共附件路径获取，也不能借用其他用户的预览编号。"""
        self.data(self.client.put(self.root, {'file_count_limit': 1, 'file_size_limit': 1}, format='json'))
        raw = b'# Example\nContent'
        files = [SimpleUploadedFile(name, raw) for name in ('a.md', 'b.md')]
        url = self.docs + '/split'
        self.assertEqual(self.client.post(url, {'file': files}, format='multipart').status_code, 400)
        self.assertFalse(DocumentSource.objects.exists())
        file = SimpleUploadedFile('a.md', raw)
        row = self.data(self.client.post(url, {'file': file}, format='multipart'))[0]
        key = row['source_file_id']
        body = [{'name': '改过名字', 'source_file_id': key, 'paragraphs': row['content']}]
        doc = self.data(self.client.put(self.docs + '/batch_create', body, format='json'))[0]
        path = self.docs + '/' + doc['id'] + '/download_source_file'
        self.assertEqual(self.client.get(path).content, raw)
        self.assertEqual(self.client.get('/api/file/' + key).status_code, 404)
        self.client.force_authenticate(self.other)
        self.assertIn(self.client.get(path).status_code, (403, 404))
        other = f'/api/dataset/{self.other_dataset.pk}/document'
        self.assertEqual(self.client.post(other, body[0], format='json').status_code, 400)
        DocumentSource.objects.update(created_at=timezone.now() - timedelta(days=1))
        cleanup_sources()
        self.assertTrue(DocumentSource.objects.exists())
        self.dataset.documents.all().delete()
        cleanup_sources()
        self.assertFalse(DocumentSource.objects.exists())

    def test_zip_roundtrip(self):
        """导出并重新导入正文、问题与图片，重写为目标库中的新图片地址。"""
        stream = BytesIO()
        with ZipFile(stream, 'w') as archive:
            archive.writestr('guide/page.md', '# 说明\n![样例](../cover.png)')
            archive.writestr('cover.png', png())
        upload = SimpleUploadedFile('manual.zip', stream.getvalue())
        row = self.data(self.client.post(self.docs + '/split', {'file': upload}, format='multipart'))[0]
        first = Image.objects.get()
        self.assertIn(str(first.pk), row['content'][0]['content'])
        row['content'][0]['problem_list'] = ['怎么用']
        doc = create_document(self.dataset, {'name': '手册', 'paragraphs': row['content']})
        for url in [self.root, f'{self.docs}/{doc.pk}']:
            result = self.client.get(url + '/export_zip')
            self.assertEqual(result['Content-Type'], 'application/zip')
            with ZipFile(BytesIO(result.content)) as archive:
                self.assertIn('knowledge.xlsx', archive.namelist())
                self.assertEqual(archive.read(f'api/file/{first.pk}'), png())
        upload = SimpleUploadedFile('知识库.zip', result.content)
        imported = self.data(self.client.post(self.docs + '/qa', {'file': upload}, format='multipart'))[0]
        segment = self.dataset.paragraphs.get(document_id=imported['id'])
        self.assertEqual(segment.problems.get().content, '怎么用')
        self.assertIn(str(Image.objects.exclude(pk=first.pk).get().pk), segment.content)
        stream = BytesIO()
        with ZipFile(stream, 'w') as archive:
            archive.writestr('../outside.md', '非法路径')
        upload = SimpleUploadedFile('bad.zip', stream.getvalue())
        self.assertEqual(self.client.post(self.docs + '/split', {'file': upload}, format='multipart').status_code, 400)

    def test_reorder_and_association(self):
        """顺序变更不能影响其他文档，新增、删除和表格导出均沿用调整后的顺序。"""
        doc = self.doc('第一', '第二', '第三')
        other = self.doc('其他一', '其他二')
        url = f'{self.docs}/{doc.pk}/paragraph'
        target = doc.paragraphs.last()
        self.data(self.client.put(f'{url}/adjust_position?paragraph_id={target.pk}&new_position=1'))
        self.assertEqual(list(doc.paragraphs.values_list('content', flat=True)), ['第三', '第一', '第二'])
        self.assertEqual(list(other.paragraphs.values_list('position', flat=True)), [0, 1])
        invalid = f'{url}/adjust_position?paragraph_id={other.paragraphs.first().pk}&new_position=1'
        self.assertEqual(self.client.put(invalid).status_code, 404)
        self.assertEqual(
            self.client.put(f'{url}/adjust_position?paragraph_id={target.pk}&new_position=0').status_code, 400
        )
        question = self.dataset.problems.create(content='如何调整？')
        args = f'?paragraph_id={target.pk}&problem_id={question.pk}'
        self.data(self.client.put(url + '/association' + args))
        self.assertEqual(target.problems.count(), 1)
        self.data(self.client.put(url + '/unassociation' + args))
        self.assertEqual(target.problems.count(), 0)
        self.data(self.client.delete(f'{url}/{target.pk}'))
        self.data(self.client.post(url, {'content': '追加'}, format='json'))
        self.assertEqual([p['position'] for p in self.data(self.client.get(url))], [1, 2, 3])
        page = self.data(self.client.get(self.docs + '/1/10', {'order_by': 'paragraph_count'}))
        self.assertEqual(page['records'][0]['id'], str(other.pk))

    @patch('apps.dataset.tasks.run_web_job.apply_async')
    def test_cancel_before_worker(self, dispatch):
        """验证入队即能取消，取消后旧消息不能覆盖新任务。"""
        first, second = self.doc('a'), self.doc('b')
        key = self.data(self.client.put(self.root + '/embedding?async=true'))['task_id']
        dispatch.assert_called_once()
        row = self.data(self.client.get(self.docs + '/1/10'))['records'][0]
        self.assertEqual(row['task_status'], 'nn0')
        self.assertEqual(row['status_meta']['aggs'], [{'status': 'nn0', 'count': 1}])
        self.data(self.client.put(f'{self.docs}/{first.pk}/cancel_task', {'type': 1}, format='json'))
        self.data(
            self.client.put(self.docs + '/batch_cancel_task', {'type': 1, 'id_list': [str(second.pk)]}, format='json')
        )
        self.assertFalse(processing.run(self.dataset, 'reindex', {}, self.user, key))
        self.assertEqual(self.dataset.documents.filter(status=Status.CANCELLED).count(), 2)
        self.assertEqual(self.dataset.paragraphs.filter(index_state=State.CANCELLED).count(), 2)
        Embedding.objects.all().delete()
        body = {'id_list': [str(first.pk)], 'state_list': ['5']}
        self.data(self.client.put(self.docs + '/batch_refresh', body, format='json'))
        self.assertEqual(Embedding.objects.get().paragraph.document_id, first.pk)
        self.assertEqual(first.paragraphs.get().index_state, State.SUCCESS)
        self.assertEqual(first.paragraphs.get().status, Status.SUCCESS)
        self.assertIsNone(self.dataset.documents.get(pk=first.pk).task_id)

    @patch('apps.dataset.tasks.run_web_job.apply_async')
    def test_expired_queue_retry(self, dispatch):
        """已过期消息无需等待后台清理即可重试，延迟投递不会误执行。"""
        doc = self.doc('已排队')
        first = self.data(self.client.put(self.root + '/embedding?async=true'))['task_id']
        self.dataset.documents.update(updated_at=timezone.now() - timedelta(hours=1))
        self.data(self.client.put(self.root + '/embedding?async=true'))
        self.assertEqual(dispatch.call_count, 2)
        self.assertFalse(processing.run(self.dataset, 'reindex', {}, self.user, first))
        self.assertEqual(doc.paragraphs.get().index_state, State.PENDING)
        self.dataset.documents.update(updated_at=timezone.now() - timedelta(hours=1))
        cleanup_sources()
        self.assertEqual(doc.paragraphs.get().index_state, State.FAILED)
        self.assertIsNone(self.dataset.documents.get(pk=doc.pk).task_id)

    @patch('apps.setting.providers.check_model')
    @patch('apps.setting.providers.complete')
    def test_whole_library_generation_and_retry(self, complete, check):
        """按状态生成全库问题，成功的分段不再次调用模型。"""
        model = Model.objects.create(user=self.user, name='测试', model_type='LLM', model_name='llm', provider='local')
        doc = self.doc('安装流程', '连接说明')
        doc.paragraphs.filter(content='连接说明').update(generate_state=State.SUCCESS)
        complete.return_value = '如何安装'
        body = {'model_id': str(model.pk), 'prompt': '提问 {data}', 'state_list': ['n']}
        for _ in range(2):
            self.data(self.client.put(self.root + '/generate_related', body, format='json'))
        complete.assert_called_once_with(model, [{'role': 'user', 'content': '提问 安装流程'}])
        self.assertEqual(doc.paragraphs.filter(generate_state=State.SUCCESS).count(), 2)
        self.assertEqual(doc.paragraphs.filter(status=Status.SUCCESS).count(), 2)
        self.assertEqual(self.dataset.problems.get().content, '如何安装')
