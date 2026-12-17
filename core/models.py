"""项目业务模型共用的创建和修改信息。"""

from django.conf import settings
from django.db import models


class BaseModel(models.Model):
    """为业务记录补充时间和操作人，允许匿名注册、历史数据等场景没有操作人。"""

    created_at = models.DateTimeField(auto_now_add=True, verbose_name='创建时间')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新时间')
    # 使用可替换用户模型及动态反向关系名，删除操作人时保留业务记录。
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='%(class)s_created_by',
        db_column='created_by',
        verbose_name='创建人',
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='%(class)s_updated_by',
        db_column='updated_by',
        verbose_name='更新人',
    )

    class Meta:
        """只在继承的具体模型上建列。"""

        abstract = True
