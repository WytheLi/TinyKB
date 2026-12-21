"""用内存网页验证采集边界、正文同步和索引更新。"""

from unittest.mock import patch

from django.test import TestCase
from django.test import override_settings
from rest_framework.exceptions import ValidationError

from apps.dataset import web
from apps.dataset.models import Dataset
from apps.embedding.services import search
from apps.users.tests.fixtures import make_existing_user


@override_settings(WEB_SYNC_MAX_PAGES=10)
class WebSyncTests(TestCase):
    """采集采用固定页面响应，不访问网络。"""

    @classmethod
    def setUpTestData(cls):
        """准备一个知识库所有者。"""
        cls.user = make_existing_user('collector', 'collector@example.org', 'tiny-test-42')

    def setUp(self):
        """网页同时包含同站链接、锚点重复、站外链接与相对图片。"""
        self.home = 'https://docs.example.org/'
        self.data = {'name': '站点', 'url': self.home, 'selector': 'article'}
        self.pages = {
            self.home: '<a href="/detail">第二页</a><a href="/detail#anchor">重复</a>'
            '<a href="https://other.example.org/">外部</a><article>第一篇文档</article>',
            self.home + 'detail': '<article>第二篇文档 <img src="/icon.png" alt="图" /></article>',
        }
        mock = patch('apps.dataset.web.request_page', side_effect=lambda url, timeout: (None, self.pages[url]))
        self.fetch = mock.start()
        self.addCleanup(mock.stop)

    def test_replace_complete_and_refresh_are_scoped(self):
        """同一网址可以属于多个知识库，替换与刷新均不跨库更新。"""
        first = web.create_web(self.data, self.user)
        self.assertEqual(self.fetch.call_count, 2)
        other = web.create_web({**self.data, 'name': '副本'}, self.user)
        detail = first.documents.get(name='第二页')
        self.assertIn(self.home + 'icon.png', detail.paragraphs.get().content)
        self.pages[self.home + 'detail'] = '<article>同步索引验证</article>'
        web.refresh_web(detail, self.user)
        detail.refresh_from_db()
        self.assertEqual(detail.char_length, len('同步索引验证'))
        self.assertEqual(search([first.id], '同步索引验证')[0]['document_id'], str(detail.pk))
        self.assertNotIn('同步索引验证', other.documents.get(name='第二页').paragraphs.get().content)
        self.pages[self.home] = '<article>新版入口</article>'
        web.sync_web(first, 'replace', self.user)
        self.assertTrue(first.documents.filter(pk=detail.pk).exists())
        web.sync_web(first, 'complete', self.user)
        self.assertEqual(first.documents.count(), 1)
        self.assertEqual(other.documents.count(), 2)
        self.assertEqual(search([first.id], '同步索引验证'), [])

    def test_failed_complete_keeps_original(self):
        """下载失败、无有效正文和非法模式都不删除原文档。"""
        dataset = web.create_web(self.data, self.user)
        self.pages[self.home] = '<main>没有匹配内容</main>'
        self.fetch.side_effect = OSError()
        with self.assertRaises(ValidationError):
            web.sync_web(dataset, 'complete', self.user)
        self.assertEqual(dataset.documents.count(), 2)
        for mode in ['invalid', '']:
            with self.assertRaises(ValidationError):
                web.sync_web(dataset, mode, self.user)
        self.fetch.side_effect = lambda url, timeout: (None, self.pages[url])
        with self.assertRaises(ValidationError):
            web.sync_web(dataset, 'complete', self.user)
        self.assertEqual(dataset.documents.count(), 2)
        self.assertEqual(Dataset.objects.count(), 1)

    def test_title_without_paragraphs_preserves_content(self):
        """只有标题的网页不能用空段落覆盖现有文档和索引。"""
        dataset = web.create_web(self.data, self.user)
        document = dataset.documents.get(name=self.home)
        original = document.paragraphs.get()
        self.pages[self.home] = '<article><h1>只有标题</h1></article>'
        with self.assertRaises(ValidationError):
            web.refresh_web(document, self.user)
        with self.assertRaises(ValidationError):
            web.sync_web(dataset, 'complete', self.user)
        self.assertEqual(document.paragraphs.get().pk, original.pk)
        self.assertEqual(search([dataset.pk], '第一篇文档')[0]['paragraph_id'], str(original.pk))

    def test_homepage_link_does_not_duplicate_root(self):
        """入口没有显式路径时，导航栏的根路径仍指向同一页。"""
        self.fetch.return_value = (None, '<a href="/">首页</a><article>内容</article>')
        self.fetch.side_effect = None
        dataset = web.create_web({**self.data, 'url': self.home.rstrip('/')}, self.user)
        self.assertEqual(dataset.documents.count(), 1)
        self.assertEqual(self.fetch.call_count, 1)
        # 模拟历史入口省略斜杠的存量文档，替换同步仍应保留其编号。
        document = dataset.documents.get()
        document.meta['source_url'] = self.home.rstrip('/')
        document.save(update_fields=['meta'])
        web.sync_web(dataset, 'replace', self.user)
        self.assertEqual(dataset.documents.get().pk, document.pk)

    def test_stale_refresh_does_not_undo_site_sync(self):
        """旧选择器启动的单篇刷新不能覆盖其间已同步的新选择器正文。"""
        dataset = web.create_web(self.data, self.user)
        document = dataset.documents.get(name=self.home)
        dataset.meta['selector'] = 'main'
        dataset.save(update_fields=['meta'])
        self.pages[self.home] = '<article>旧正文</article><main>最新正文</main>'
        web.sync_web(dataset, 'replace', self.user)
        with self.assertRaises(ValidationError):
            web.refresh_web(document, self.user)
        self.assertEqual(document.paragraphs.get().content, '最新正文')

    def test_address_and_redirect_constraints(self):
        """无效输入及跨站重定向必须在读取目标内容前终止。"""
        with self.assertRaises(ValidationError):
            web.site_url('file:///example')
        self.fetch.side_effect = lambda *args: ('https://different.example.org/', None)
        with self.assertRaises(ValidationError):
            web.create_web(self.data, self.user)
        self.assertEqual(self.fetch.call_count, 1)
        self.assertFalse(Dataset.objects.exists())


class OfflineVectorTests(TestCase):
    """模拟本地句向量模型，验证模型切换和索引重建。"""

    @override_settings(EMBEDDING_MODEL_NAME='test-model', VECTOR_STORE_NAME='local')
    def test_rebuild_dense_vectors(self):
        """同一段落可在本地稀疏和语义向量之间切换。"""
        from django.core.management import call_command

        from apps.dataset.services import create_document
        from apps.embedding.models import Embedding

        user = make_existing_user('writer', 'writer@example.org', 'tiny-test-42')
        dataset = Dataset.objects.create(name='产品', user=user)
        with patch('apps.embedding.semantic.encoder') as encoder:
            encoder.return_value.encode.return_value.tolist.return_value = [0.6, 0.8]
            create_document(dataset, {'name': '示例', 'paragraphs': [{'content': '安装'}]}, user)
            self.assertEqual(search([dataset.pk], '部署')[0]['similarity'], 1)
        with self.settings(EMBEDDING_MODEL_NAME=''):
            call_command('rebuild_embeddings', '--dataset', str(dataset.id))
            self.assertNotIn('$dense', Embedding.objects.get().embedding)
            self.assertEqual(search([dataset.pk], '安装')[0]['content'], '安装')
