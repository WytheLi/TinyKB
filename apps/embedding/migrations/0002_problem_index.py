"""扩展问题索引，既有段落只补分词，不调用外部向量模型。"""

import django.db.models.deletion
from django.db import migrations
from django.db import models


def index_terms(apps, schema_editor):
    """分批处理存量数据，完成后一次性创建 PostgreSQL 检索索引。"""
    from apps.embedding.keywords import terms

    rows = apps.get_model('embedding', 'Embedding').objects.using(schema_editor.connection.alias)
    source = rows.select_related('paragraph', 'problem').order_by('pk')
    query = source
    while batch := list(query[:300]):
        for item in batch:
            if item.problem_id:
                item.search_terms = terms(item.problem.content)
            else:
                item.search_terms = terms(item.paragraph.content, item.paragraph.title)
        rows.bulk_update(batch, ['search_terms'], batch_size=100)
        query = source.filter(pk__gt=batch[-1].pk)
    if schema_editor.connection.vendor == 'postgresql':
        schema_editor.execute(
            'CREATE INDEX embedding_terms_gin ON embedding USING gin (to_tsvector(\'simple\'::regconfig, search_terms))'
        )


def drop_terms_index(apps, schema_editor):
    """在撤销分词列之前移除数据库专用索引。"""
    if schema_editor.connection.vendor == 'postgresql':
        schema_editor.execute('DROP INDEX IF EXISTS embedding_terms_gin')


class Migration(migrations.Migration):
    """同一个问题的索引按段落隔离。"""

    dependencies = [('embedding', '0001_initial')]
    operations = [
        migrations.RemoveConstraint(model_name='embedding', name='embedding_source_unique'),
        migrations.AlterField(
            model_name='embedding',
            name='problem',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name='embeddings',
                to='dataset.problem',
            ),
        ),
        migrations.AddConstraint(
            model_name='embedding',
            constraint=models.UniqueConstraint(
                fields=('source_type', 'source_id', 'paragraph'), name='embedding_source_unique'
            ),
        ),
        migrations.AddField(
            model_name='embedding', name='search_terms', field=models.TextField(default='', editable=False)
        ),
        migrations.RunPython(index_terms, drop_terms_index),
    ]
