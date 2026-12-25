import django.db.models.deletion
from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    """将既有函数按原权限保留为自定义工具。"""

    dependencies = [
        ('function_lib', '0001_workflow'),
        ('setting', '0006_workspace'),
    ]

    operations = [
        migrations.AddField(
            model_name='functionlib',
            name='folder',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, to='setting.folder'),
        ),
        migrations.AddField(
            model_name='functionlib',
            name='icon',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='functionlib',
            name='init_field_list',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name='functionlib',
            name='init_params',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='functionlib',
            name='label',
            field=models.CharField(blank=True, max_length=128),
        ),
        migrations.AddField(
            model_name='functionlib',
            name='template_id',
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='functionlib',
            name='tool_type',
            field=models.CharField(choices=[('CUSTOM', '自定义'), ('INTERNAL', '内置')], default='CUSTOM', max_length=16),
        ),
    ]
