"""验证账户管理器与 Django 管理命令、后台登录的衔接。"""

import os
from unittest.mock import patch

from django.contrib.auth.models import AbstractUser
from django.contrib.auth.models import UserManager
from django.core.management import call_command
from django.db import transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.users.models import User


class UserManagerTests(TestCase):
    """区分管理器直接创建账户与通过注册接口分配默认组的行为。"""

    def test_inherits_django_user_manager(self):
        """与脚手架一致，由 AbstractUser 提供默认管理器及认证字段配置。"""
        self.assertTrue(issubclass(User, AbstractUser))
        self.assertFalse(User._meta.local_managers)
        self.assertIs(type(User.objects), UserManager)
        self.assertIs(User.objects.model, User)
        self.assertEqual(User.USERNAME_FIELD, 'username')
        self.assertEqual(User.REQUIRED_FIELDS, ['email'])
        self.assertEqual(User().get_full_name(), '')
        self.assertEqual(User().get_short_name(), '')

    def test_create_user_normalizes_email_and_hashes_password(self):
        """普通账户自动记录加入时间，保存规范化邮箱和密码哈希，默认无后台权限或角色组。"""
        password = 'Tiny-Test-42'
        started = timezone.now()
        user = User.objects.create_user(username='reader', email='Reader@EXAMPLE.ORG', password=password)
        user.refresh_from_db()
        self.assertLessEqual(started, user.date_joined)
        self.assertLessEqual(user.date_joined, user.created_at)
        self.assertEqual(user.email, 'reader@example.org')
        self.assertNotEqual(user.password, password)
        self.assertTrue(user.check_password(password))
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.groups.exists())

    def test_create_user_requires_email(self):
        """缺失或空白邮箱无法用于创建账户。"""
        for fields in ({}, {'email': None}, {'email': ''}, {'email': '   '}):
            # 邮箱约束在写入时校验，每次预期失败都回滚到独立保存点。
            with (
                self.subTest(fields=fields),
                self.assertRaisesMessage(ValueError, '邮箱不能为空'),
                transaction.atomic(),
            ):
                User.objects.create_user(username='reader', **fields)
        self.assertFalse(User.objects.filter(username='reader').exists())

    def test_create_superuser_rejects_conflicting_flags(self):
        """创建超级用户时不能显式关闭工作人员或超级用户标志。"""
        for flag in ('is_staff', 'is_superuser'):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                User.objects.create_superuser(username='operator', email='operator@example.org', **{flag: False})
        self.assertFalse(User.objects.filter(username='operator').exists())

    def test_createsuperuser_command_and_admin_login(self):
        """创建管理员时写入加入时间，后台登录只更新最后登录时间。"""
        password = 'Tiny-Test-Admin-42'
        started = timezone.now()
        # 仅在非交互式命令执行期间提供测试密码，退出上下文即恢复原环境。
        with patch.dict(os.environ, DJANGO_SUPERUSER_PASSWORD=password):
            call_command(
                'createsuperuser', interactive=False, username='operator', email='Admin@Example.org', verbosity=0
            )
        admin = User.objects.get(username='operator')
        joined = admin.date_joined
        self.assertLessEqual(started, joined)
        self.assertLessEqual(joined, admin.created_at)
        self.assertEqual(admin.email, 'admin@example.org')
        self.assertTrue(admin.is_staff)
        self.assertTrue(admin.is_superuser)
        self.assertFalse(admin.groups.exists())
        self.assertIsNone(admin.last_login)
        index = reverse('admin:index')
        response = self.client.post(
            reverse('admin:login'), {'username': admin.username, 'password': password, 'next': index}
        )
        self.assertRedirects(response, index)
        admin.refresh_from_db()
        self.assertEqual(admin.date_joined, joined)
        self.assertIsNotNone(admin.last_login)
