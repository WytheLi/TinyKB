"""管理员权限、临时登录会话和系统邮箱配置回归。"""

from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import Group
from django.test import override_settings
from rest_framework.test import APITestCase

from apps.common.email_settings import MASK
from apps.common.models import MailConfiguration
from apps.setting.models import Team
from apps.users.mail import send_verification_email
from apps.users.models import User
from core.authentication import issue_token

from .fixtures import make_existing_user


class AdministrationTests(APITestCase):
    """业务管理端使用已有 Django 角色组和用户认证入口。"""

    @classmethod
    def setUpTestData(cls):
        """普通用户与管理员都不需要 Django 站点访问资格。"""
        cls.admin = make_existing_user('admin-test', 'admin@example.org', 'Secret111')
        cls.admin.groups.add(Group.objects.get(name='ADMIN'))
        cls.user = make_existing_user('member-test', 'member@example.org', 'Secret222')

    def setUp(self):
        """默认使用管理员身份。"""
        self.client.force_authenticate(self.admin)

    def test_management_permissions(self):
        """普通用户无权管理账户或配置邮箱，管理员不能接管其他管理员。"""
        url = '/api/user_manage/' + str(self.admin.pk)
        self.assertEqual(self.client.delete(url).status_code, 403)
        self.assertEqual(self.client.put(url, {'is_active': False}, format='json').status_code, 403)
        self.client.force_authenticate(self.user)
        self.assertEqual(self.client.get('/api/user_manage/1/10').status_code, 403)
        self.assertEqual(self.client.get('/api/email_setting').status_code, 403)

    def test_new_account_and_initial_password(self):
        """首登用户不能通过直接请求跳过改密；改密后临时令牌立即失效。"""
        payload = {
            'username': 'user0',
            'email': 'Owner0@example.org',
            'nick_name': '项目组',
            'password': 'temporary',
            'role': 'ADMIN',
            'is_staff': True,
        }
        response = self.client.post('/api/user_manage', payload, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        user = User.objects.get(username='user0')
        self.assertTrue(Team.objects.filter(user=user).exists())
        self.assertFalse(user.is_staff)
        self.assertEqual(response.json()['data']['role'], 'USER')
        self.assertNotIn('password', response.json()['data'])
        self.assertEqual(
            self.client.get('/api/user_manage/1/10', {'email_or_username': 'owner0'}).json()['data']['total'], 1
        )
        url = '/api/user_manage/' + str(user.pk)
        self.assertEqual(self.client.put(url, {'role': 'ADMIN'}, format='json').status_code, 400)
        self.assertEqual(self.client.put(url, {'phone': '10086'}, format='json').status_code, 200)
        self.client.force_authenticate(None)
        self.client.credentials(HTTP_AUTHORIZATION=f'{settings.JWT_AUTH_HEADER_PREFIX} {issue_token(user)}')
        self.assertTrue(self.client.get('/api/user').json()['data']['must_change_password'])
        self.assertEqual(self.client.get('/api/dataset').status_code, 403)
        password = {'password': 'changed1', 're_password': 'changed1'}
        reset = self.client.post('/api/user/current/initial_password', password, format='json')
        self.assertEqual(reset.status_code, 200, reset.content)
        self.assertEqual(self.client.get('/api/user').status_code, 401)
        user.refresh_from_db()
        self.assertFalse(user.must_change_password)
        self.assertTrue(user.check_password('changed1'))
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.put(url + '/re_password', password, format='json').status_code, 200)
        self.assertTrue(self.client.get(url).json()['data']['must_change_password'])
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.assertFalse(Team.objects.filter(user_id=user.pk).exists())

    @override_settings(ALLOW_REGISTRATION=False)
    def test_public_profile(self):
        """关闭注册时同时关闭发送注册验证码的入口。"""
        self.client.force_authenticate(None)
        self.assertFalse(self.client.get('/api/profile').json()['data']['allow_registration'])
        self.assertEqual(self.client.post('/api/user/register', {}, format='json').status_code, 403)
        data = {'type': 'register', 'email': 'test@example.org'}
        self.assertEqual(self.client.post('/api/user/send_email', data, format='json').status_code, 403)

    @patch('apps.common.email_settings.EmailBackend')
    def test_mail_configuration(self, smtp):
        """测试连接无副作用，密码加密保存，重新定向服务器不可套取旧凭据。"""
        url = '/api/email_setting'
        data = {
            'email_host': 'smtp.example.org',
            'email_port': 465,
            'email_host_user': 'mail',
            'email_host_password': 'mail-password',
            'email_use_tls': False,
            'email_use_ssl': True,
            'from_email': 'sender@example.org',
        }
        self.assertEqual(self.client.post(url, data, format='json').status_code, 200)
        self.assertFalse(MailConfiguration.objects.exists())
        self.assertEqual(self.client.put(url, data, format='json').status_code, 200)
        self.assertNotEqual(MailConfiguration.objects.get().email_host_password, data['email_host_password'])
        saved = self.client.get(url).json()['data']
        self.assertEqual(saved['email_host_password'], MASK)
        self.assertEqual(self.client.put(url, saved, format='json').status_code, 200)
        with patch('apps.users.mail.send_mail', return_value=1) as send:
            send_verification_email('user@example.org', '注册', '000000')
            self.assertEqual(send.call_args.kwargs['from_email'], data['from_email'])
            self.assertEqual(smtp.call_args.kwargs['password'], data['email_host_password'])
        smtp.reset_mock()
        saved['email_host'] = 'other.example.org'
        self.assertEqual(self.client.put(url, saved, format='json').status_code, 400)
        smtp.assert_not_called()
