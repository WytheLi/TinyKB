"""按前端请求顺序验证账户流程，使用真实 Redis 和 Django 测试发件箱。"""

import re
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.models import Group
from django.contrib.auth.models import Permission
from django.core import mail
from django.test import override_settings
from django.utils.html import strip_tags
from rest_framework.test import APITestCase

from apps.users.models import User
from apps.users.tests.fixtures import make_existing_user


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class UserApiTests(APITestCase):
    """通过 HTTP 契约校验九个用户接口，不依赖内部的缓存键名或验证码生成逻辑。"""

    username = 'tinyuser'
    password = 'Tiny-Original-42'
    new_password = 'Tiny-Updated-57'

    def setUp(self):
        """各用例使用不同邮箱，避免 Redis 中仍有效的发送冷却时间干扰其他测试。"""
        self.email = f'case-{uuid4().hex}@example.com'

    def existing_user(self):
        """为需要已注册用户的场景准备本用例的测试账户。"""
        return make_existing_user(self.username, self.email, self.password)

    def assert_result(self, response, status=200):
        """校验成功和失败的标准响应，并返回成功时的业务数据。"""
        payload = response.json()
        self.assertEqual(response.status_code, status, payload)
        self.assertIsInstance(payload['message'], str)
        if status == 200:
            self.assertEqual(payload['code'], 200)
            return payload['data']
        self.assertNotEqual(payload['code'], 200)

    def post(self, action, data=None, status=200):
        """发送 JSON 请求，和 webui 使用相同的 API 路径及字段格式。"""
        response = self.client.post(f'/api/user/{action}', data or {}, format='json')
        return self.assert_result(response, status)

    def send_code(self, purpose, *, current=False):
        """从本次发送的邮件正文中提取六位验证码，包括可能存在的前导零。"""
        count = len(mail.outbox)
        if current:
            result = self.post('current/send_email')
        else:
            result = self.post('send_email', {'email': self.email, 'type': purpose})
        self.assertIs(result, True)
        self.assertEqual(len(mail.outbox), count + 1)
        message = mail.outbox[-1]
        self.assertEqual(message.to, [self.email])
        content = message.body or strip_tags(message.alternatives[0].content)
        codes = re.findall(r'(?<!\d)\d{6}(?!\d)', content)
        self.assertEqual(len(codes), 1)
        return codes[0]

    def login(self, username=None, password=None):
        """登录并设置后续请求的认证头，同时保留该会话便于验证令牌撤销。"""
        token = self.post('login', {'username': username or self.username, 'password': password or self.password})
        self.assertIsInstance(token, str)
        header = f'{settings.JWT_AUTH_HEADER_PREFIX} {token}'
        self.client.credentials(HTTP_AUTHORIZATION=header)
        return header

    def registration_form(self):
        """从测试发件箱获取验证码，构造前端的注册请求。"""
        return {
            'email': self.email,
            'username': self.username,
            'password': self.password,
            're_password': self.password,
            'code': self.send_code('register'),
        }

    def test_register_check_code_and_login(self):
        """校验验证码不消耗它，完成注册后才失效，用户名及邮箱均可登录。"""
        form = self.registration_form()
        check = {'email': self.email, 'type': 'register', 'code': form['code']}
        self.assertIs(self.post('check_code', check), True)
        self.post('check_code', {**check, 'type': 'reset_password'}, status=400)
        self.post('register', {**form, 're_password': self.new_password}, status=400)
        self.assertEqual(self.post('register', form), '注册成功')
        self.post('check_code', check, status=400)
        user = User.objects.get(username=self.username)
        self.assertTrue(user.check_password(self.password))
        self.assertNotEqual(user.password, self.password)
        self.assertEqual(list(user.groups.values_list('name', flat=True)), ['USER'])
        for account in (self.username, self.email):
            with self.subTest(account=account):
                self.login(username=account)
                profile = self.assert_result(self.client.get('/api/user'))
                self.assertEqual(profile['id'], user.pk)
                self.assertEqual(profile['username'], self.username)
                self.assertEqual(profile['email'], self.email)
                self.assertEqual(profile['role'], 'USER')
                self.assertFalse(profile['must_change_password'])
                self.assertNotIn('password', profile)
                self.assertIs(self.post('logout'), True)
                self.assert_result(self.client.get('/api/user'), status=401)
                self.client.credentials()

    def test_registration_ignores_submitted_groups(self):
        """客户端指定管理员分组时仍只分配普通用户组。"""
        form = self.registration_form()
        form['groups'] = [Group.objects.get(name='ADMIN').pk]
        self.assertEqual(self.post('register', form), '注册成功')
        user = User.objects.get(username=self.username)
        self.assertEqual(list(user.groups.values_list('name', flat=True)), ['USER'])

    def test_missing_default_group_rolls_back_registration(self):
        """缺少默认组时返回 503，不留账户，管理员恢复组后可使用原验证码重试。"""
        form = self.registration_form()
        group = Group.objects.get(name='USER')
        # 临时改名以保留原组的权限，模拟默认组缺失及管理员恢复配置。
        group.name = 'UNAVAILABLE'
        group.save(update_fields=['name'])
        self.post('register', form, status=503)
        self.assertFalse(User.objects.filter(email=self.email).exists())
        self.assertFalse(Group.objects.filter(name='USER').exists())
        group.name = 'USER'
        group.save(update_fields=['name'])
        self.assertEqual(self.post('register', form), '注册成功')
        self.assertEqual(User.objects.get(email=self.email).groups.get(), group)

    def test_send_code_throttle_and_account_checks(self):
        """发信前校验用途和账户状态，重复发送不能替换仍有效的验证码。"""
        params = {'email': self.email, 'type': 'register'}
        self.post('send_email', {**params, 'email': 'invalid'}, status=400)
        self.post('send_email', {**params, 'type': 'register_extra'}, status=400)
        self.post('send_email', {**params, 'type': 'reset_password'}, status=400)
        code = self.send_code('register')
        self.post('send_email', params, status=429)
        self.assertIs(self.post('check_code', {**params, 'code': code}), True)
        self.assertEqual(len(mail.outbox), 1)

    def test_duplicate_email_and_username(self):
        """重复邮箱不得重新注册，已有用户名也不能绑定到另一邮箱。"""
        self.existing_user()
        self.post('send_email', {'email': self.email, 'type': 'register'}, status=400)
        self.email = f'another-{self.email}'
        form = self.registration_form()
        for name in ('short', 'a' * 21, self.username, 'ｔｉｎｙｕｓｅｒ'):
            with self.subTest(username=name):
                self.post('register', {**form, 'username': name}, status=400)
        self.assertFalse(User.objects.filter(email=self.email).exists())

    def test_register_and_login_with_normalized_username(self):
        """原生管理器将全角用户名转为半角，注册时的写入值与登录查询保持一致。"""
        form = {**self.registration_form(), 'username': 'ｔｉｎｙｕｓｅｒ'}
        self.assertEqual(self.post('register', form), '注册成功')
        self.login(username=form['username'])
        profile = self.assert_result(self.client.get('/api/user'))
        self.assertEqual(profile['username'], self.username)

    def test_forgot_password_revokes_existing_logins(self):
        """找回密码时重新验证邮件凭据，成功后所有旧令牌和验证码均失效。"""
        self.existing_user()
        sessions = [self.login(), self.login()]
        self.client.credentials()
        code = self.send_code('reset_password')
        check = {'email': self.email, 'type': 'reset_password', 'code': code}
        self.assertIs(self.post('check_code', check), True)
        form = {'email': self.email, 'code': code, 'password': self.new_password, 're_password': self.new_password}
        # 修改一位数字，保证错误验证码不会碰巧等于随机生成的真值。
        wrong_code = str((int(code[0]) + 1) % 10) + code[1:]
        self.post('re_password', {**form, 'code': wrong_code}, status=400)
        self.assertIs(self.post('re_password', form), True)
        self.post('re_password', form, status=400)
        for header in sessions:
            self.client.credentials(HTTP_AUTHORIZATION=header)
            self.assert_result(self.client.get('/api/user'), status=401)
        self.client.credentials()
        self.post('login', {'username': self.username, 'password': self.password}, status=400)
        self.login(password=self.new_password)

    def test_change_current_password(self):
        """已登录用户无需提交邮箱即可修改密码，修改成功后必须重新登录。"""
        self.existing_user()
        self.login()
        code = self.send_code('reset_password', current=True)
        form = {'code': code, 'password': self.new_password, 're_password': self.new_password}
        self.post('current/reset_password', {**form, 're_password': self.password}, status=400)
        self.assertIs(self.post('current/reset_password', form), True)
        self.assert_result(self.client.get('/api/user'), status=401)
        self.client.credentials()
        self.login(password=self.new_password)

    def test_current_password_ignores_submitted_account(self):
        """申请验证码和提交新密码都绑定当前身份，不能通过请求字段更换目标。"""
        current = self.existing_user()
        other = make_existing_user('otheruser', 'someone-else@example.org', self.password)
        previous_update = current.updated_at
        self.login()
        target = {'id': other.pk, 'email': other.email, 'type': 'register'}
        self.post('current/send_email', target)
        self.assertEqual(mail.outbox[-1].to, [current.email])
        code = re.search(r'\b[0-9]{6}\b', mail.outbox[-1].body).group()
        form = {**target, 'code': code, 'password': self.new_password, 're_password': self.new_password}
        self.post('current/reset_password', form)
        current.refresh_from_db()
        other.refresh_from_db()
        self.assertGreater(current.updated_at, previous_update)
        self.assertEqual(current.updated_by_id, current.pk)
        self.assertTrue(current.check_password(self.new_password))
        self.assertTrue(other.check_password(self.password))

    def test_protected_routes_require_authentication(self):
        """匿名请求和格式错误的令牌都应收到标准化的未认证响应。"""
        self.assert_result(self.client.get('/api/user'), status=401)
        for action in ('current/send_email', 'current/reset_password', 'logout'):
            with self.subTest(action=action):
                self.post(action, status=401)
        self.client.credentials(HTTP_AUTHORIZATION=f'{settings.JWT_AUTH_HEADER_PREFIX} invalid')
        self.assert_result(self.client.get('/api/user'), status=401)

    def test_email_can_overlap_another_username(self):
        """即使存在同名用户名，邮箱和正确密码仍能登录原账户。"""
        self.email = 'case@example.org'
        user = self.existing_user()
        make_existing_user(username=self.email, email='other@example.org', password=self.new_password)
        self.login(username=self.email)
        self.assertEqual(self.assert_result(self.client.get('/api/user'))['id'], user.pk)

    def test_logout_does_not_revoke_other_sessions(self):
        """同一账户两次登录获得独立会话，退出仅影响当前设备。"""
        user = self.existing_user()
        first = self.login()
        self.assertNotEqual(first, self.login())
        self.post('logout')
        self.assert_result(self.client.get('/api/user'), status=401)
        self.client.credentials(HTTP_AUTHORIZATION=first)
        self.assertEqual(self.assert_result(self.client.get('/api/user'))['id'], user.pk)

    def test_disabled_user_loses_access(self):
        """禁用账户后即使缓存中仍有有效会话也不能访问受保护的接口。"""
        user = self.existing_user()
        self.login()
        user.is_active = False
        user.save(update_fields=['is_active'])
        self.assert_result(self.client.get('/api/user'), status=401)

    def test_group_membership_changes_apply_to_active_session(self):
        """在同一个 JWT 上切换预置组或移除全部组，认证仍有效，权限随分组变化。"""
        user = self.existing_user()
        self.login()
        self.assert_result(self.client.get('/api/user'))
        user.groups.set([Group.objects.get(name='SESSION')])
        self.assert_result(self.client.get('/api/user'), status=403)
        self.post('current/send_email', status=403)
        self.post('current/reset_password', status=403)
        self.assertEqual(len(mail.outbox), 0)

        user.groups.set([Group.objects.get(name='ADMIN')])
        self.assert_result(self.client.get('/api/user'))
        code = self.send_code('reset_password', current=True)
        user.groups.clear()
        self.assert_result(self.client.get('/api/user'), status=403)
        self.post('current/send_email', status=403)
        form = {'code': code, 'password': self.new_password, 're_password': self.new_password}
        self.post('current/reset_password', form, status=403)
        self.assertIs(self.post('logout'), True)

    def test_custom_group_permissions_apply_without_relogin(self):
        """多组权限取并集，组权限的增删立即影响已有 JWT 可访问的接口。"""
        user = self.existing_user()
        reader = Group.objects.create(name='资料读者')
        editor = Group.objects.create(name='密码编辑者')
        # 按业务模型限定权限，避免把 Django 管理员账户的同名权限当成业务权限。
        permissions = Permission.objects.filter(content_type__app_label='users', content_type__model='user')
        view = permissions.get(codename='view_user')
        change = permissions.get(codename='change_user')
        self.login()
        user.groups.set([reader])
        self.assert_result(self.client.get('/api/user'), status=403)
        reader.permissions.add(view)
        self.assert_result(self.client.get('/api/user'))
        self.post('current/send_email', status=403)
        self.post('current/reset_password', status=403)

        editor.permissions.add(change)
        user.groups.add(editor)
        self.assert_result(self.client.get('/api/user'))
        code = self.send_code('reset_password', current=True)
        form = {'code': code, 'password': self.new_password, 're_password': self.new_password}
        editor.permissions.remove(change)
        self.post('current/reset_password', form, status=403)
        self.assert_result(self.client.get('/api/user'))

        # 只有修改权限时仍可提交之前申请的验证码，拒绝访问时不应消耗验证码。
        reader.permissions.remove(view)
        editor.permissions.add(change)
        self.assert_result(self.client.get('/api/user'), status=403)
        self.assertIs(self.post('current/reset_password', form), True)
