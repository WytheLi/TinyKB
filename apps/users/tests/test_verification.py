"""验证码保护及 Redis 令牌过期行为。"""

import json
from smtplib import SMTPAuthenticationError
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.core import mail
from django.core.cache import caches
from rest_framework.test import APITestCase

from apps.users.tests.fixtures import make_existing_user
from apps.users.verification import REGISTER
from apps.users.verification import EmailVerification
from core.authentication import issue_token
from core.jwt_handler import jwt_encode_handler
from core.jwt_handler import jwt_payload_handler
from core.stat_code import StatCode


class VerificationTests(APITestCase):
    """测试邮件失败重试、验证码有效期和登录会话撤销。"""

    def setUp(self):
        """测试邮箱仅投递到 Django 测试发件箱。"""
        self.email = f'test-{uuid4().hex}@example.org'
        self.data = {'email': self.email, 'type': REGISTER}

    def test_mail_failure_allows_retry(self):
        """发信异常不外泄服务端错误，也不会留下冷却时间。"""
        error = SMTPAuthenticationError(535, f'SMTP failure {self.email}'.encode())
        with (
            self.assertLogs('apps.users.mail', level='ERROR') as logs,
            patch('django.core.mail.backends.locmem.EmailBackend.send_messages', side_effect=error),
        ):
            response = self.client.post('/api/user/send_email', self.data, format='json')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()['code'], StatCode.EMAIL_SEND_ERROR)
        self.assertNotIn(b'SMTP failure', response.content)
        diagnostic = '\n'.join(logs.output)
        self.assertIn('SMTPAuthenticationError', diagnostic)
        self.assertIn('smtp_code=535', diagnostic)
        self.assertNotIn(self.email, diagnostic)
        self.assertNotIn('SMTP failure', diagnostic)
        retry = self.client.post('/api/user/send_email', self.data, format='json')
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('TinyKB', mail.outbox[0].subject)

    def test_code_attempts_and_expiration(self):
        """保留验证码前导零，反复错误后使原验证码失效。"""
        verification = EmailVerification(self.email, REGISTER)
        # 账户资格由请求序列化器判断，验证码签发本身无需访问用户表。
        # 读取全站邮件配置一次，验证码本身仍只存储在 Redis 中。
        with self.assertNumQueries(1), patch('apps.users.verification.secrets.randbelow', return_value=123):
            verification.send()
        self.assertIn('000123', mail.outbox[-1].body)
        self.assertGreater(verification.cache.ttl(verification.key), 0)
        self.assertLessEqual(verification.cache.ttl(verification.key), settings.VERIFICATION_CODE_EXPIRE_TIME)
        self.assertNotIn('"000123"', json.dumps(verification.cache.get(verification.key)))
        for code in ['123456'] * 5 + ['000123']:
            response = self.client.post('/api/user/check_code', {**self.data, 'code': code}, format='json')
            self.assertEqual(response.status_code, 400)
        self.assertIsNone(verification.cache.get(verification.key))

    def test_redis_revocation_and_expired_jwt(self):
        """令牌签名有效也不能绕过 Redis 撤销，过期 JWT 同样被拒绝。"""
        user = make_existing_user('test-user', self.email, 'Testing-42')
        token = issue_token(user)
        self.client.credentials(HTTP_AUTHORIZATION=f'{settings.JWT_AUTH_HEADER_PREFIX} {token}')
        response = self.client.get('/api/user')
        self.assertEqual(response.status_code, 200)
        caches['token_cache'].delete(response.wsgi_request.auth.jti)
        self.assertEqual(self.client.get('/api/user').status_code, 401)

        # 保留 Redis 会话，确保本次拒绝来自 JWT 的过期校验。
        with self.settings(JWT_EXPIRATION_DELTA=-60):
            payload = jwt_payload_handler(user)
        expired = jwt_encode_handler(payload)
        caches['token_cache'].set(payload['jti'], user.get_session_auth_hash(), timeout=60)
        self.client.credentials(HTTP_AUTHORIZATION=f'{settings.JWT_AUTH_HEADER_PREFIX} {expired}')
        self.assertEqual(self.client.get('/api/user').status_code, 401)
