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
