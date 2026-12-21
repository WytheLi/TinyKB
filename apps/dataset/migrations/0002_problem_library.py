import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    """先建关联表，保留旧字段供数据迁移回填。"""

    dependencies = [
        ('dataset', '0001_initial'),
        ('embedding', '0002_problem_index'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='Image',
            fields=[
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='创建时间')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='更新时间')),
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('image', models.BinaryField()),
                ('image_name', models.CharField(max_length=256)),
                ('content_type', models.CharField(max_length=32)),
            ],
            options={
                'db_table': 'dataset_image',
            },
        ),
        migrations.CreateModel(
            name='ProblemParagraphMapping',
            fields=[
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='创建时间')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='更新时间')),
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
            ],
            options={
                'db_table': 'problem_paragraph_mapping',
            },
        ),
        migrations.AddField(
            model_name='document',
            name='directly_return_similarity',
            field=models.FloatField(default=0.9),
        ),
        migrations.AddField(
            model_name='document',
            name='hit_handling_method',
            field=models.CharField(
                choices=[('optimization', '模型优化'), ('directly_return', '直接返回')],
                default='optimization',
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name='image',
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
            model_name='image',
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
            model_name='problemparagraphmapping',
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
            model_name='problemparagraphmapping',
            name='paragraph',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='dataset.paragraph'),
        ),
        migrations.AddField(
            model_name='problemparagraphmapping',
            name='problem',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to='dataset.problem'),
        ),
        migrations.AddField(
            model_name='problemparagraphmapping',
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
        migrations.AlterField(
            model_name='problem',
            name='paragraph',
            field=models.ForeignKey(
                null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='dataset.paragraph'
            ),
        ),
        migrations.AlterField(
            model_name='problem',
            name='document',
            field=models.ForeignKey(
                null=True, on_delete=django.db.models.deletion.CASCADE, related_name='+', to='dataset.document'
            ),
        ),
        migrations.AddField(
            model_name='paragraph',
            name='problems',
            field=models.ManyToManyField(
                related_name='paragraphs', through='dataset.ProblemParagraphMapping', to='dataset.problem'
            ),
        ),
        migrations.AddConstraint(
            model_name='problemparagraphmapping',
            constraint=models.UniqueConstraint(fields=('paragraph', 'problem'), name='paragraph_problem_unique'),
        ),
    ]
