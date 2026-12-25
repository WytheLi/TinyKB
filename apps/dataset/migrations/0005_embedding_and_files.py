import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations
from django.db import models
from django.db.migrations.exceptions import IrreversibleError
from django.db.models.functions import Length


def ensure_legacy_compatible(apps, schema_editor):
    """先检查旧结构无法保存的内容，再允许删除文件表、绑定列和缩短正文。"""
    alias = schema_editor.connection.alias
    if apps.get_model('dataset', 'File').objects.using(alias).exists():
        raise IrreversibleError('旧版本不支持文件表，请先备份并迁出已上传的附件')
    datasets = apps.get_model('dataset', 'Dataset').objects.using(alias)
    if datasets.filter(embedding_mode_id__isnull=False).exists():
        raise IrreversibleError('旧版本不支持独立向量模型，请先将所有知识库切回内置模型并重建索引')
    paragraphs = apps.get_model('dataset', 'Paragraph').objects.using(alias)
    if paragraphs.annotate(length=Length('content')).filter(length__gt=4096).exists():
        raise IrreversibleError('分段正文超过旧版上限 4096 字符，请先拆分长段落')


class Migration(migrations.Migration):
    """原有知识库保留内置索引，允许显式指定模型和存储长段落。"""

    dependencies = [
        ('dataset', '0004_problem_constraints'),
        ('setting', '0004_model_download'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='paragraph',
            options={'ordering': ('created_at', 'position', 'id')},
        ),
        migrations.AddField(
            model_name='paragraph',
            name='position',
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='dataset',
            name='embedding_mode',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='embedding_datasets',
                to='setting.model',
            ),
        ),
        migrations.AlterField(
            model_name='document',
            name='status',
            field=models.CharField(
                choices=[('0', '导入中'), ('1', '已完成'), ('2', '导入失败'), ('3', '排队中'), ('4', '生成问题中')],
                default='3',
                max_length=1,
            ),
        ),
        migrations.AlterField(
            model_name='paragraph',
            name='content',
            field=models.CharField(max_length=102400),
        ),
        migrations.AlterField(
            model_name='paragraph',
            name='status',
            field=models.CharField(
                choices=[('0', '导入中'), ('1', '已完成'), ('2', '导入失败'), ('3', '排队中'), ('4', '生成问题中')],
                default='0',
                max_length=1,
            ),
        ),
        migrations.CreateModel(
            name='File',
            fields=[
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='创建时间')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='更新时间')),
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('file_name', models.CharField(max_length=256)),
                ('content', models.BinaryField()),
                (
                    'created_by',
                    models.ForeignKey(
                        blank=True,
                        db_column='created_by',
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='%(class)s_created_by',
                        to=settings.AUTH_USER_MODEL,
                        verbose_name='创建人',
                    ),
                ),
                (
                    'updated_by',
                    models.ForeignKey(
                        blank=True,
                        db_column='updated_by',
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='%(class)s_updated_by',
                        to=settings.AUTH_USER_MODEL,
                        verbose_name='更新人',
                    ),
                ),
            ],
            options={
                'db_table': 'dataset_file',
            },
        ),
        # 逆向执行时从最后一项开始，任何有损变更前先核实数据可被旧表完整容纳。
        migrations.RunPython(migrations.RunPython.noop, ensure_legacy_compatible),
    ]
