import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations
from django.db import models
from django.db.migrations.exceptions import IrreversibleError


def initialize_positions(apps, schema_editor):
    """按原展示顺序把历史序号变成每篇文档独立、从零开始的连续值。"""
    # PostgreSQL 与 SQLite 均支持窗口函数，避免将整个知识库加载进 Python。
    schema_editor.execute(
        'WITH positions AS ('
        ' SELECT id, ROW_NUMBER() OVER (PARTITION BY document_id ORDER BY created_at, position, id) - 1 AS ordinal'
        ' FROM paragraph'
        ') UPDATE paragraph SET position = positions.ordinal FROM positions WHERE paragraph.id = positions.id'
    )
    for name in ('Document', 'Paragraph'):
        rows = apps.get_model('dataset', name).objects.using(schema_editor.connection.alias)
        rows.filter(status='2').update(index_state='3')
        rows.filter(status__in=['0', '3']).update(index_state='n')


def protect_sources(apps, schema_editor):
    """旧版无法读取原文件，存在原件时阻止直接回退丢失数据。"""
    if apps.get_model('dataset', 'DocumentSource').objects.using(schema_editor.connection.alias).exists():
        raise IrreversibleError('请先备份并迁出文档原件，再回退数据库结构')


class Migration(migrations.Migration):
    """保留原始文档、目录、分段顺序与独立任务状态。"""

    dependencies = [
        ('dataset', '0005_embedding_and_files'),
        ('setting', '0006_workspace'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='DocumentSource',
            fields=[
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='创建时间')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='更新时间')),
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('file_name', models.CharField(max_length=256)),
                ('size', models.PositiveBigIntegerField()),
                ('content', models.BinaryField()),
            ],
            options={
                'abstract': False,
            },
        ),
        migrations.AlterModelOptions(
            name='paragraph',
            options={'ordering': ('position', 'created_at', 'id')},
        ),
        migrations.AddField(
            model_name='dataset',
            name='file_count_limit',
            field=models.PositiveSmallIntegerField(default=50),
        ),
        migrations.AddField(
            model_name='dataset',
            name='file_size_limit',
            field=models.PositiveSmallIntegerField(default=100),
        ),
        migrations.AddField(
            model_name='dataset',
            name='folder',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='setting.folder'
            ),
        ),
        migrations.AddField(
            model_name='document',
            name='generate_state',
            field=models.CharField(
                choices=[
                    ('0', '排队中'),
                    ('1', '执行中'),
                    ('2', '成功'),
                    ('3', '失败'),
                    ('5', '已取消'),
                    ('n', '未执行'),
                ],
                default='n',
                max_length=1,
            ),
        ),
        migrations.AddField(
            model_name='document',
            name='index_state',
            field=models.CharField(
                choices=[
                    ('0', '排队中'),
                    ('1', '执行中'),
                    ('2', '成功'),
                    ('3', '失败'),
                    ('5', '已取消'),
                    ('n', '未执行'),
                ],
                default='2',
                max_length=1,
            ),
        ),
        migrations.AddField(
            model_name='document',
            name='sync_state',
            field=models.CharField(
                choices=[
                    ('0', '排队中'),
                    ('1', '执行中'),
                    ('2', '成功'),
                    ('3', '失败'),
                    ('5', '已取消'),
                    ('n', '未执行'),
                ],
                default='n',
                max_length=1,
            ),
        ),
        migrations.AddField(
            model_name='document',
            name='task_id',
            field=models.UUIDField(editable=False, null=True),
        ),
        migrations.AddField(
            model_name='paragraph',
            name='generate_state',
            field=models.CharField(
                choices=[
                    ('0', '排队中'),
                    ('1', '执行中'),
                    ('2', '成功'),
                    ('3', '失败'),
                    ('5', '已取消'),
                    ('n', '未执行'),
                ],
                default='n',
                max_length=1,
            ),
        ),
        migrations.AddField(
            model_name='paragraph',
            name='index_state',
            field=models.CharField(
                choices=[
                    ('0', '排队中'),
                    ('1', '执行中'),
                    ('2', '成功'),
                    ('3', '失败'),
                    ('5', '已取消'),
                    ('n', '未执行'),
                ],
                default='2',
                max_length=1,
            ),
        ),
        migrations.AddField(
            model_name='paragraph',
            name='sync_state',
            field=models.CharField(
                choices=[
                    ('0', '排队中'),
                    ('1', '执行中'),
                    ('2', '成功'),
                    ('3', '失败'),
                    ('5', '已取消'),
                    ('n', '未执行'),
                ],
                default='n',
                max_length=1,
            ),
        ),
        migrations.AlterField(
            model_name='document',
            name='status',
            field=models.CharField(
                choices=[
                    ('0', '导入中'),
                    ('1', '已完成'),
                    ('2', '导入失败'),
                    ('3', '排队中'),
                    ('4', '生成问题中'),
                    ('5', '已取消'),
                ],
                default='3',
                max_length=1,
            ),
        ),
        migrations.AlterField(
            model_name='paragraph',
            name='status',
            field=models.CharField(
                choices=[
                    ('0', '导入中'),
                    ('1', '已完成'),
                    ('2', '导入失败'),
                    ('3', '排队中'),
                    ('4', '生成问题中'),
                    ('5', '已取消'),
                ],
                default='0',
                max_length=1,
            ),
        ),
        migrations.AddIndex(
            model_name='paragraph',
            index=models.Index(fields=['document', 'position'], name='paragraph_doc_position_idx'),
        ),
        migrations.AddField(
            model_name='documentsource',
            name='created_by',
            field=models.ForeignKey(
                blank=True,
                db_column='created_by',
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='%(class)s_created_by',
                to=settings.AUTH_USER_MODEL,
                verbose_name='创建人',
            ),
        ),
        migrations.AddField(
            model_name='documentsource',
            name='updated_by',
            field=models.ForeignKey(
                blank=True,
                db_column='updated_by',
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='%(class)s_updated_by',
                to=settings.AUTH_USER_MODEL,
                verbose_name='更新人',
            ),
        ),
        migrations.AddField(
            model_name='document',
            name='source_file',
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='documents',
                to='dataset.documentsource',
            ),
        ),
        migrations.AddField(
            model_name='file',
            name='source_type',
            field=models.CharField(blank=True, default='', max_length=32),
        ),
        migrations.AddField(
            model_name='file',
            name='source_id',
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.RunPython(initialize_positions, protect_sources),
    ]
