"""真实执行问题库升级，验证历史问题和向量不会因合并同名记录而丢失。"""

from django.db import connection
from django.db.migrations.exceptions import IrreversibleError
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

    def test_position_and_source_upgrade(self):
        """旧版序号跨文档累计，新版本按旧展示顺序逐篇归一；带原件时保护回退。"""
        latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
        self.addCleanup(self.migrate_to, latest)
        before = [('dataset', '0005_embedding_and_files')]
        old = self.migrate_to(before)
        user = old.get_model('users', 'User').objects.create(username='migrate', email='migrate@example.org')
        dataset = old.get_model('dataset', 'Dataset').objects.create(user=user, name='手册')
        previous = {}
        paragraphs = old.get_model('dataset', 'Paragraph').objects
        for title in ('文档一', '文档二'):
            doc = old.get_model('dataset', 'Document').objects.create(dataset=dataset, name=title)
            for position in (10, 1, 10):
                paragraphs.create(document=doc, dataset=dataset, position=position, content=str(position), status='1')
            # 同一毫秒内创建的记录可能有相同时间戳，用旧模型真实查询顺序验证升级结果。
            previous[doc.pk] = list(paragraphs.filter(document=doc).values_list('pk', flat=True))
        new = self.migrate_to(latest)
        for doc in new.get_model('dataset', 'Document').objects.all():
            rows = new.get_model('dataset', 'Paragraph').objects.filter(document=doc)
            self.assertEqual(list(rows.values_list('position', 'pk')), list(enumerate(previous[doc.pk])))
        source = new.get_model('dataset', 'DocumentSource').objects.create(file_name='原文件', size=1, content=b'x')
        with self.assertRaisesRegex(IrreversibleError, '文档原件'):
            self.migrate_to(before)
        source.delete()

    def test_embedding_upgrade_and_downgrade(self):
        """旧库升级后默认继续使用本地索引；附件和长段落阻止有损回滚。"""
        latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
        self.addCleanup(self.migrate_to, latest)
        before = [('dataset', '0004_problem_constraints')]
        old = self.migrate_to(before)
        user = old.get_model('users', 'User').objects.create(
            username='archived', email='archived@example.org', password='!legacy'
        )
        dataset = old.get_model('dataset', 'Dataset').objects.create(name='存量手册', user=user)
        doc = old.get_model('dataset', 'Document').objects.create(dataset=dataset, name='指南', status='1')
        part = old.get_model('dataset', 'Paragraph').objects.create(
            dataset=dataset, document=doc, content='旧版内容', status='1'
        )
        # 此项专门验证 0005 的回退保护，不能在回退失败后继续拿后续版本的模型操作 0005 表。
        new = self.migrate_to([('dataset', '0005_embedding_and_files')])
        dataset = new.get_model('dataset', 'Dataset').objects.get(pk=dataset.pk)
        self.assertIsNone(dataset.embedding_mode_id)
        current = new.get_model('dataset', 'Paragraph').objects.get(pk=part.pk)
        self.assertEqual((current.status, current.content, current.position), ('1', '旧版内容', 0))
        attachment = new.get_model('dataset', 'File').objects.create(file_name='asset.bin', content=b'test')
        with self.assertRaisesRegex(IrreversibleError, '文件表'):
            self.migrate_to(before)
        attachment.refresh_from_db()
        self.assertEqual(bytes(attachment.content), b'test')
        attachment.delete()
        model = new.get_model('setting', 'Model').objects.create(
            user_id=user.pk, name='向量', provider='local', model_type='EMBEDDING', model_name='local', credential='!'
        )
        dataset.embedding_mode = model
        dataset.save()
        with self.assertRaisesRegex(IrreversibleError, '独立向量模型'):
            self.migrate_to(before)
        dataset.refresh_from_db()
        self.assertEqual(dataset.embedding_mode_id, model.pk)
        dataset.embedding_mode = None
        dataset.save()
        current.content = '文' * 4097
        current.save()
        with self.assertRaisesRegex(IrreversibleError, '4096'):
            self.migrate_to(before)
        current.refresh_from_db()
        self.assertEqual(len(current.content), 4097)
        current.content = '旧版内容'
        current.save()
        restored = self.migrate_to(before)
        original = restored.get_model('dataset', 'Paragraph').objects.get(pk=part.pk)
        self.assertEqual((original.document_id, original.content), (doc.pk, '旧版内容'))
