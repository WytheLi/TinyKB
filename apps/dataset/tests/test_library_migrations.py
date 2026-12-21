"""真实执行问题库升级，验证历史问题和向量不会因合并同名记录而丢失。"""

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class LibraryMigrationTests(TransactionTestCase):
    """用测试库中各版本的历史模型创建存量数据。"""

    def migrate_to(self, targets):
        """每次重新载入迁移图，避免使用旧版本的已应用缓存。"""
        return MigrationExecutor(connection).migrate(targets).apps

    def test_shared_questions_and_vectors(self):
        """同库问题并为一条，历史关系、命中和反馈计数、向量和文档归属都可恢复。"""
        latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
        self.addCleanup(self.migrate_to, latest)
        before = [('dataset', '0001_initial'), ('embedding', '0001_initial')]
        old = self.migrate_to(before)
        user = old.get_model('users', 'User').objects.create(
            username='legacy', email='legacy@example.org', password='!legacy'
        )
        Dataset = old.get_model('dataset', 'Dataset')
        source = Dataset.objects.create(name='手册', user=user)
        other = Dataset.objects.create(name='其他库', user=user)
        originals = {}
        vectors = {}
        for number, dataset in enumerate((source, source, other), 1):
            doc = old.get_model('dataset', 'Document').objects.create(
                dataset=dataset, name=f'文档{number}', char_length=3
            )
            paragraph = old.get_model('dataset', 'Paragraph').objects.create(
                dataset=dataset, document=doc, content=f'正文{number}'
            )
            problem = old.get_model('dataset', 'Problem').objects.create(
                dataset=dataset,
                document=doc,
                paragraph=paragraph,
                content='安装条件',
                hit_num=number,
                star_num=1,
                trample_num=number - 1,
            )
            if number == 1:
                # 首个问题尚未生成索引，重复添加后才创建了向量。
                problem = old.get_model('dataset', 'Problem').objects.create(
                    dataset=dataset, document=doc, paragraph=paragraph, content='安装条件'
                )
            vector = old.get_model('embedding', 'Embedding').objects.create(
                source_id=problem.pk, source_type='0', paragraph=paragraph, problem=problem, embedding={'a': number}
            )
            originals[paragraph.pk] = doc.pk
            vectors[vector.pk] = vector.embedding
        new = self.migrate_to(latest)
        problems = new.get_model('dataset', 'Problem').objects
        self.assertEqual(problems.count(), 2)
        merged = problems.get(dataset_id=source.pk)
        self.assertEqual((merged.hit_num, merged.star_num, merged.trample_num), (3, 2, 1))
        self.assertEqual(merged.paragraphs.count(), 2)
        entries = new.get_model('embedding', 'Embedding').objects.all()
        self.assertEqual(dict(entries.values_list('pk', 'embedding')), vectors)
        for entry in entries:
            self.assertEqual(entry.source_id, entry.problem_id)
            self.assertTrue(entry.search_terms)
            self.assertEqual(entry.paragraph.document_id, originals[entry.paragraph_id])
            self.assertEqual(entry.problem.dataset_id, entry.paragraph.dataset_id)
            self.assertEqual(entry.paragraph.document.hit_handling_method, 'optimization')
        # 原版本不支持共享问题，回退时每个原始段落都需要独立的问题与唯一索引。
        restored = self.migrate_to(before)
        rows = restored.get_model('dataset', 'Problem').objects
        self.assertEqual(dict(rows.values_list('paragraph_id', 'document_id')), originals)
        entries = restored.get_model('embedding', 'Embedding').objects
        self.assertEqual(dict(entries.values_list('pk', 'embedding')), vectors)
