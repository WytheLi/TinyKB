"""首次保存邮箱配置前，继续沿用环境变量。"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    """只创建全局 SMTP 配置表。"""

    initial = True
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(
            name='MailConfiguration',
            fields=[
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='创建时间')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='更新时间')),
                ('id', models.PositiveSmallIntegerField(default=1, editable=False, primary_key=True, serialize=False)),
                ('email_host', models.CharField(max_length=253)),
                ('email_port', models.PositiveIntegerField()),
                ('email_host_user', models.CharField(max_length=254)),
                ('email_host_password', models.TextField()),
                ('email_use_tls', models.BooleanField()),
                ('email_use_ssl', models.BooleanField()),
                ('from_email', models.EmailField(max_length=254)),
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
        )
    ]
