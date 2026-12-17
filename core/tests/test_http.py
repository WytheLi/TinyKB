"""验证标准响应和异常处理边界。"""

from unittest.mock import patch

from django.test import SimpleTestCase
from redis.exceptions import ConnectionError

from core.response import StandardResponse


class HttpContractTests(SimpleTestCase):
    """无需真实用户或邮件服务的接口回归测试。"""

    def test_error_contract(self):
        """认证挑战、无效输入和方法错误均使用标准 JSON 响应。"""
        self.assertIn(b'"data": false', StandardResponse(data=False).content)
        response = self.client.get('/api/user')
        self.assertIn('WWW-Authenticate', response)
        for response, status in (
            (response, 401),
            (self.client.get('/api/user/login'), 405),
            (self.client.post('/api/user/login', '{}', content_type='application/json'), 400),
            (self.client.post('/api/user/login', '{', content_type='application/json'), 400),
        ):
            with self.subTest(status=status):
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json()['code'], status)
                self.assertTrue(response.json()['message'])

    def test_unexpected_failures_are_sanitized(self):
        """模拟缓存和业务服务故障，客户端不得收到内部异常文本。"""
        for error, status in ((ConnectionError('private details'), 503), (RuntimeError('private details'), 500)):
            with self.subTest(status=status), patch('apps.users.views.Login.post', side_effect=error):
                with self.assertLogs('core.middleware.exceptions', level='ERROR'):
                    response = self.client.post('/api/user/login')
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.json()['code'], status)
                self.assertNotIn(b'private details', response.content)
