import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    """为个人团队扩展资源分类及跟随角色的授权。"""

    dependencies = [
        ('setting', '0005_model_permissions_params'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='teammemberpermission',
            name='follow_role',
            field=models.BooleanField(default=False),
        ),
        migrations.AlterField(
            model_name='teammemberpermission',
            name='auth_target_type',
            field=models.CharField(choices=[('DATASET', '数据集'), ('APPLICATION', '应用'), ('TOOL', '工具'), ('MODEL', '模型')], max_length=16),
        ),
        migrations.CreateModel(
            name='Folder',
            fields=[
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='创建时间')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='更新时间')),
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('source', models.CharField(choices=[('application', '应用'), ('knowledge', '知识库'), ('tool', '工具')], max_length=16)),
                ('name', models.CharField(max_length=64)),
                ('desc', models.CharField(blank=True, max_length=200)),
                ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='%(class)s_created_by', to=settings.AUTH_USER_MODEL, verbose_name='创建人')),
                ('owner', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL)),
                ('parent', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='children', to='setting.folder')),
                ('updated_by', models.ForeignKey(blank=True, db_column='updated_by', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='%(class)s_updated_by', to=settings.AUTH_USER_MODEL, verbose_name='更新人')),
            ],
            options={
                'ordering': ('name', 'id'),
                'constraints': [models.UniqueConstraint(condition=models.Q(('parent', None)), fields=('owner', 'source', 'name'), name='unique_root_folder'), models.UniqueConstraint(fields=('parent', 'name'), name='unique_child_folder')],
            },
        ),
    ]
