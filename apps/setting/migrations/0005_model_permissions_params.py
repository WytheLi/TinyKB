"""保留已有模型私有属性，按需增加参数、共享和下载暂停能力。"""

from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    """模型基础目录与个人参数表单独立保存。"""

    dependencies = [('setting', '0004_model_download')]
    operations = [
        migrations.AddField(
            model_name='model',
            name='permission_type',
            field=models.CharField(
                choices=[('PRIVATE', '私有'), ('PUBLIC', '公开')], default='PRIVATE', max_length=20
            ),
        ),
        migrations.AddField(
            model_name='model', name='model_params_form', field=models.JSONField(default=list, blank=True)
        ),
        migrations.AlterField(
            model_name='model',
            name='status',
            field=models.CharField(
                choices=[
                    ('SUCCESS', '可用'),
                    ('DOWNLOAD', '下载中'),
                    ('PAUSE_DOWNLOAD', '已暂停'),
                    ('ERROR', '下载失败'),
                ],
                default='SUCCESS',
                max_length=20,
            ),
        ),
    ]
