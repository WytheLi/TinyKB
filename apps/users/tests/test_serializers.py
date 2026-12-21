"""直接验证注册序列化器的字段边界、默认授权和事务行为。"""

from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import Group
from django.contrib.auth.models import Permission
from django.db import IntegrityError
from django.db.models.signals import m2m_changed
from django.test import TestCase
from django.test import override_settings
from django.utils import timezone

from apps.users.models import User
from apps.users.serializers import RegisterSerializer
from apps.users.verification import REGISTER
from apps.users.verification import EmailVerification


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class RegisterSerializerTests(TestCase):
    """从待注册状态开始测试，确保账户和组成员关系由序列化器一起写入。"""

    def setUp(self):
        """固定随机数以便复用原验证码，仍走实际的验证码发送和 Redis 校验逻辑。"""
        self.email = f'register-{uuid4().hex}@example.org'
        with patch('apps.users.verification.secrets.randbelow', return_value=123):
            EmailVerification(self.email, REGISTER).send()
        self.form = {
            'email': f'  {self.email.upper()}  ',
            'username': 'tinyuser',
            'password': 'Tiny-Password-42',
            're_password': 'Tiny-Password-42',
            'code': '000123',
        }

    def test_save_persists_only_registration_fields(self):
        """注册只允许写入账户字段，不能通过提交授权字段修改默认权限。"""
        permission = Permission.objects.get(content_type__app_label='users', codename='delete_user')
        form = {
            **self.form,
            'is_active': False,
            'is_staff': True,
            'is_superuser': True,
            'date_joined': '2000-01-01T00:00:00Z',
            'groups': [Group.objects.get(name='ADMIN').pk],
            'user_permissions': [permission.pk],
        }
        serializer = RegisterSerializer(data=form)
        serializer.is_valid(raise_exception=True)
        self.assertFalse(User.objects.filter(email=self.email).exists())
        started = timezone.now()
        user = serializer.save()
        self.assertIsInstance(user, User)
        self.assertEqual(serializer.data, {'username': form['username'], 'email': self.email})
        self.assertFalse(hasattr(user, 'code'))
        self.assertFalse(hasattr(user, 're_password'))
        user.refresh_from_db()
        # 加入时间由服务器在创建账户时生成，忽略客户端伪造的日期。
        self.assertLessEqual(started, user.date_joined)
        self.assertLessEqual(user.date_joined, user.created_at)
        self.assertEqual(user.username, form['username'])
        self.assertEqual(user.email, self.email)
        self.assertNotEqual(user.password, form['password'])
        self.assertTrue(user.check_password(form['password']))
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.user_permissions.exists())
        self.assertEqual(user.groups.get().name, 'USER')
        self.assertEqual(user.team.name, f'{user.username}的团队')

    def test_failed_membership_write_rolls_back_and_allows_retry(self):
        """组关系写入后失败时，账户和成员关系同时回滚，原验证码仍可重试。"""
        serializer = RegisterSerializer(data=self.form)
        serializer.is_valid(raise_exception=True)

        def fail_after_add(sender, action, instance, **kwargs):
            """在真实写入后模拟数据库异常，验证已保存的记录也会回滚。"""
            if action == 'post_add' and instance.email == self.email:
                raise IntegrityError('测试组绑定失败')

        membership = User.groups.through
        previous_count = membership.objects.count()
        m2m_changed.connect(fail_after_add, sender=membership)
        try:
            with self.assertRaises(IntegrityError):
                serializer.save()
        finally:
            m2m_changed.disconnect(fail_after_add, sender=membership)
        self.assertFalse(User.objects.filter(email=self.email).exists())
        self.assertEqual(membership.objects.count(), previous_count)

        retry = RegisterSerializer(data=self.form)
        retry.is_valid(raise_exception=True)
        self.assertEqual(retry.save().groups.get().name, 'USER')
