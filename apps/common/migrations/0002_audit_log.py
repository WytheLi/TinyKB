import django.db.models.deletion
from django.conf import settings
from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    """增加管理操作审计表，历史操作不生成推测性记录。"""

    dependencies = [
        ('common', '0001_mail_configuration'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='AuditLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='创建时间')),
                ('updated_at', models.DateTimeField(auto_now=True, verbose_name='更新时间')),
                ('workspace_id', models.CharField(db_index=True, default='default', max_length=64, verbose_name='工作区')),
                ('menu', models.CharField(max_length=64, verbose_name='模块')),
                ('operation', models.CharField(max_length=128, verbose_name='操作')),
                ('targets', models.JSONField(blank=True, default=dict, verbose_name='资源编号')),
                ('actor', models.JSONField(blank=True, default=dict, verbose_name='操作账户')),
                ('status', models.PositiveSmallIntegerField(verbose_name='响应状态')),
                ('ip_address', models.GenericIPAddressField(blank=True, null=True, verbose_name='来源地址')),
                ('route', models.CharField(max_length=512, verbose_name='路由模板')),
                ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='%(class)s_created_by', to=settings.AUTH_USER_MODEL, verbose_name='创建人')),
                ('updated_by', models.ForeignKey(blank=True, db_column='updated_by', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='%(class)s_updated_by', to=settings.AUTH_USER_MODEL, verbose_name='更新人')),
            ],
            options={
                'verbose_name': '操作审计',
                'verbose_name_plural': '操作审计',
                'ordering': ('-id',),
            },
        ),
    ]
