"""验证业务账户继承的审计字段及个人资料的输出边界。"""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.utils import timezone

from apps.users.models import User
from apps.users.serializers import UserSerializer
from core.models import BaseModel


class BaseModelTests(TestCase):
    """通过实际用户表检查抽象基类的字段定义和写入行为。"""

    def test_operator_fields_reference_configured_user(self):
        """操作人关联指向项目用户模型，沿用脚手架的列名。"""
        self.assertTrue(BaseModel._meta.abstract)
        self.assertTrue(issubclass(User, BaseModel))
        for name in ('created_by', 'updated_by'):
            with self.subTest(field=name):
                field = User._meta.get_field(name)
                self.assertIs(field.related_model, get_user_model())
                self.assertEqual(field.db_column, name)
                self.assertTrue(field.null)
                self.assertTrue(field.blank)

    def test_saving_user_preserves_creation_time(self):
        """未指定操作人时允许创建账户，之后正常保存只刷新更新时间。"""
        # 固定两个写入时刻，避免时间精度差异导致测试结果不稳定。
        created = timezone.now().replace(microsecond=0)
        updated = created + timedelta(minutes=1)
        with patch('django.utils.timezone.now', return_value=created):
            user = User.objects.create_user(username='reader', email='reader@example.org')
        user.refresh_from_db()
        self.assertEqual(user.created_at, created)
        self.assertEqual(user.updated_at, created)
        self.assertIsNone(user.created_by_id)
        self.assertIsNone(user.updated_by_id)

        user.username = 'reader2'
        with patch('django.utils.timezone.now', return_value=updated):
            user.save()
        user.refresh_from_db()
        self.assertEqual(user.created_at, created)
        self.assertEqual(user.updated_at, updated)

    def test_deleting_operator_preserves_account_and_group(self):
        """操作人只用于内部审计，删除后保留账户及原分组，两个外键均置空。"""
        operator = User.objects.create_user(username='operator', email='operator@example.org')
        user = User.objects.create_user(
            username='member', email='member@example.org', created_by=operator, updated_by=operator
        )
        group = Group.objects.get(name='USER')
        user.groups.add(group)
        user.refresh_from_db()
        self.assertEqual(user.created_by, operator)
        self.assertEqual(user.updated_by, operator)
        # 在审计信息完整时检查序列化结果，防止个人资料泄露操作人或时间戳。
        self.assertEqual(UserSerializer(user).data, {'id': user.pk, 'username': user.username, 'email': user.email})

        operator.delete()
        user.refresh_from_db()
        self.assertIsNone(user.created_by_id)
        self.assertIsNone(user.updated_by_id)
        self.assertEqual(user.groups.get(), group)
