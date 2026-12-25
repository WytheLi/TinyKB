from django.contrib.auth.models import AbstractUser
from django.contrib.auth.models import Group
from django.contrib.auth.models import Permission
from django.db import models

from core.models import BaseModel

from .fields import AccountEmailField


class User(AbstractUser, BaseModel):
    """沿用 Django 的用户管理器和登录标识，创建账户时由父类自动记录 date_joined。"""

    # 原表没有姓名列，空字符串让父类的姓名方法仍返回可用的文本。
    first_name = ''
    last_name = ''

    email = AccountEmailField(unique=True, verbose_name='邮箱')
    username = models.CharField(max_length=150, unique=True, verbose_name='用户名')
    password = models.CharField(max_length=150, verbose_name='密码')
    is_active = models.BooleanField(default=True)
    nick_name = models.CharField(max_length=64, blank=True, verbose_name='姓名')
    phone = models.CharField(max_length=32, blank=True, verbose_name='手机号')
    language = models.CharField(max_length=10, default='zh-CN', verbose_name='界面语言')
    must_change_password = models.BooleanField(default=False, verbose_name='下次登录时修改初始密码')
    # 后台访问资格独立于业务角色，已有账户和新注册账户默认关闭。
    is_staff = models.BooleanField(default=False, verbose_name='可登录管理站点')
    # 保留原反向访问名，同时支持 Django UserManager.with_perm() 使用的 user 查询路径。
    groups = models.ManyToManyField(
        Group, related_name='tinykb_users', related_query_name='user', blank=True, verbose_name='角色组'
    )
    user_permissions = models.ManyToManyField(
        Permission, related_name='tinykb_users', related_query_name='user', blank=True, verbose_name='用户权限'
    )

    class Meta:
        """保留已有表名及唯一约束。"""

        db_table = 'user'
