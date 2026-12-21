"""个人模型增加下载状态和进度，原有模型继续可用。"""

from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    """独立维护个人模型下载状态，供应商及目录仍通过脚本与定时任务维护。"""

    dependencies = [('setting', '0003_model_catalog')]
    operations = [
        migrations.AddField(
            model_name='model',
            name='status',
            field=models.CharField(
                choices=[('SUCCESS', '可用'), ('DOWNLOAD', '下载中'), ('ERROR', '下载失败')],
                default='SUCCESS',
                max_length=20,
            ),
        ),
        migrations.AddField(model_name='model', name='meta', field=models.JSONField(blank=True, default=dict)),
    ]
