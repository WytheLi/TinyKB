"""验证 Django 认证入口与登录接口对用户名、邮箱和停用账户的处理。"""

from django.contrib.auth import aauthenticate
from django.contrib.auth import authenticate
from django.test import TestCase

from apps.users.models import User


class AuthenticationBackendTests(TestCase):
    """通过 Django 公共入口测试项目实际启用的认证后端。"""

    password = 'Tiny-Test-42'

    @classmethod
    def setUpTestData(cls):
        """准备一个正常账户和一个密码有效但已停用的账户。"""
        cls.member = User.objects.create_user('reader', 'reader@example.org', cls.password)
        cls.disabled = User.objects.create_user('disabled', 'disabled@example.org', cls.password, is_active=False)

    def test_username_or_email(self):
        """共用登录框接受普通用户名和任意大小写的邮箱。"""
        for account in (self.member.username, self.member.email, self.member.email.upper()):
            with self.subTest(account=account):
                user = authenticate(username=account, password=self.password)
                self.assertEqual(user, self.member)
                self.assertEqual(user.backend, 'core.auth_backends.AuthenticationBackend')
                self.assertEqual(user.date_joined, self.member.date_joined)

    async def test_async_email_login(self):
        """异步入口同样支持显式邮箱参数和大小写匹配。"""
        user = await aauthenticate(email=self.member.email.upper(), password=self.password)
        self.assertEqual(user, self.member)

    def test_explicit_email_resolves_ambiguous_account(self):
        """同一凭据能匹配两个账户时拒绝猜测，指定邮箱后只匹配邮箱所属账户。"""
        User.objects.create_user(self.member.email, 'other@example.org', self.password)
        self.assertIsNone(authenticate(username=self.member.email, password=self.password))
        self.assertEqual(authenticate(email=self.member.email, password=self.password), self.member)

    def test_invalid_password_and_disabled_user_are_rejected(self):
        """密码错误或账户停用时，Django 认证不返回用户。"""
        self.assertIsNone(authenticate(email=self.member.email, password='incorrect'))
        self.assertIsNone(authenticate(username=self.disabled.username, password=self.password))

    def test_login_reports_disabled_only_after_password_check(self):
        """停用账户只有在密码正确时才返回停用提示，密码错误仍返回通用错误码。"""
        for password, code in ((self.password, 100001), ('incorrect', 1000)):
            with self.subTest(code=code):
                response = self.client.post(
                    '/api/user/login',
                    {'username': self.disabled.email, 'password': password},
                    content_type='application/json',
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()['code'], code)
