"""保留现有账号，以简体中文作为初始偏好。"""

from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    """仅添加语言字段，不改变原有身份认证信息。"""

    dependencies = [('users', '0003_account_details')]
    operations = [
        migrations.AddField(
            model_name='user', name='language',
            field=models.CharField(default='zh-CN', max_length=10, verbose_name='界面语言'),
        ),
    ]
