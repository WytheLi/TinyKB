"""后台管理的全局系统配置。"""

from django.db import models

from core.models import BaseModel


class MailConfiguration(BaseModel):
    """全站共用一个 SMTP 配置，凭据单独加密。"""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    email_host = models.CharField(max_length=253)
    email_port = models.PositiveIntegerField()
    email_host_user = models.CharField(max_length=254)
    email_host_password = models.TextField()
    email_use_tls = models.BooleanField()
    email_use_ssl = models.BooleanField()
    from_email = models.EmailField()


class AuditLog(BaseModel):
    """保留操作时的账户标识，用户删除后仍可追溯资源变更。"""

    workspace_id = models.CharField('工作区', max_length=64, default='default', db_index=True)
    menu = models.CharField('模块', max_length=64)
    operation = models.CharField('操作', max_length=128)
    targets = models.JSONField('资源编号', default=dict, blank=True)
    actor = models.JSONField('操作账户', default=dict, blank=True)
    status = models.PositiveSmallIntegerField('响应状态')
    ip_address = models.GenericIPAddressField('来源地址', null=True, blank=True)
    route = models.CharField('路由模板', max_length=512)

    class Meta:
        """按时间倒序分页，避免在记录增长后扫描全表排序。"""

        verbose_name = '操作审计'
        verbose_name_plural = verbose_name
        ordering = ('-id',)
