"""验证同一份索引的多种检索方式及数据集隔离。"""

from unittest.mock import patch

from django.test import TestCase

from apps.dataset.models import Dataset
from apps.dataset.models import Document
from apps.dataset.models import Paragraph
from apps.dataset.models import Problem
from apps.users.tests.fixtures import make_existing_user

from .models import Embedding
from .serializers import SearchInput
from .services import reindex
from .services import search


class SearchTests(TestCase):
    """按真实的中文角色查询构造小型回归样本。"""

    @classmethod
    def setUpTestData(cls):
        """正文、问题和多个引用共享同一套检索过滤条件。"""
        owner = make_existing_user('retrieval', 'retrieval@example.org', 'Test-pass-123')
        dataset = Dataset.objects.create(user=owner, name='需求文档')
        doc = Document.objects.create(dataset=dataset, name='资源系统', hit_handling_method='directly_return')
        cls.role = Paragraph.objects.create(
            dataset=dataset, document=doc, title='角色与权限', content='系统中的用户包括项目管理员及项目成员'
        )
        cls.time = Paragraph.objects.create(
            dataset=dataset, document=doc, title='考勤展示', content='总览页按不同用户的视角显示考勤记录'
        )
        cls.term = Problem.objects.create(dataset=dataset, content='如何切换项目')
        cls.term.paragraphs.add(cls.role, cls.time)
        cls.ids = [dataset.pk]
        reindex([cls.role, cls.time])

    def test_keyword_only(self):
        """全文检索不加载语义模型，标题中的核心词应优先于重复单字。"""
        with patch('apps.embedding.services.vectorize', side_effect=AssertionError), self.assertNumQueries(1):
            rows = search(self.ids, '系统用户角色', search_mode='keywords')
        self.assertEqual(rows[0]['id'], str(self.role.pk))
        self.assertEqual(rows[0]['hit_handling_method'], 'directly_return')
        self.assertEqual(search(self.ids, '火星气象', search_mode='keywords'), [])

    def test_blend_and_shared_problem(self):
        """混合模式在阈值筛选前融合，两处关联均可命中，重新索引不影响其他引用。"""
        self.assertEqual(Embedding.objects.filter(problem=self.term).count(), 2)
        kwargs = {'search_mode': 'blend', 'similarity': 1.2}
        results = search(self.ids, self.term.content, **kwargs)
        self.assertEqual({row['id'] for row in results}, {str(self.role.pk), str(self.time.pk)})
        self.assertTrue(all(row['source_id'] == str(self.term.pk) for row in results))
        self.assertEqual(search([], self.term.content, **kwargs), [])
        self.role.problems.remove(self.term)
        reindex([self.role])
        self.assertEqual([r['id'] for r in search(self.ids, self.term.content, **kwargs)], [str(self.time.pk)])
        self.time.is_active = False
        self.time.save(update_fields=['is_active'])
        self.assertFalse(search(self.ids, self.term.content, **kwargs))

    def test_mode_limits(self):
        """阈值不能跨模式复用，也不能传入无穷大或未注册算法。"""
        for mode, value, ok in [
            ('keywords', 1.1, False),
            ('blend', 1.2, True),
            ('invalid', 0, False),
            ('embedding', 0.6, True),
            ('blend', float('nan'), False),
        ]:
            with self.subTest(mode=mode, threshold=value):
                form = SearchInput(
                    data={'query_text': '权限', 'top_number': 5, 'search_mode': mode, 'similarity': value}
                )
                self.assertEqual(form.is_valid(), ok)
