"""保留旧用户的登录状态，新增管理员维护的用户资料。"""

from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    """初始密码标记只在管理员创建账户或重设密码时开启。"""

    dependencies = [('users', '0002_initialize_role_groups')]
    operations = [
        migrations.AddField('user', 'nick_name', models.CharField(blank=True, max_length=64, verbose_name='姓名')),
        migrations.AddField('user', 'phone', models.CharField(blank=True, max_length=32, verbose_name='手机号')),
        migrations.AddField(
            'user', 'must_change_password', models.BooleanField(default=False, verbose_name='下次登录时修改初始密码')
        ),
    ]
