"""可复用的工作流函数和可见范围。"""

from uuid import uuid4

from django.conf import settings
from django.db import models

from apps.setting.access import visible
from core.models import BaseModel


class FunctionLib(BaseModel):
    """函数由创建者维护，公开函数可被其他用户查看、复制或引用。"""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.CharField(max_length=64)
    desc = models.CharField(max_length=128, blank=True)
    code = models.TextField(max_length=102400)
    input_field_list = models.JSONField(default=list, blank=True)
    permission_type = models.CharField(
        max_length=10, choices=[('PUBLIC', '公开'), ('PRIVATE', '私有')], default='PRIVATE'
    )
    is_active = models.BooleanField(default=True)
    folder = models.ForeignKey('setting.Folder', null=True, blank=True, on_delete=models.SET_NULL)
    init_field_list = models.JSONField(default=list, blank=True)
    init_params = models.TextField(blank=True)
    icon = models.TextField(blank=True)
    label = models.CharField(max_length=128, blank=True)
    template_id = models.UUIDField(null=True, blank=True)
    tool_type = models.CharField(max_length=16, choices=[('CUSTOM', '自定义'), ('INTERNAL', '内置')], default='CUSTOM')

    @classmethod
    def visible(cls, user):
        """所有接口与执行器复用同一范围，停用账户的公开函数不可调用。"""
        return visible(cls.objects.all(), user, 'TOOL')

    class Meta:
        """新建的函数排在前面。"""

        db_table = 'function_lib'
        ordering = ['-created_at', 'id']
