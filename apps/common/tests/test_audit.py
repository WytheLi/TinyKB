"""管理操作审计回归测试。"""

from rest_framework.test import APITestCase

from apps.common.models import AuditLog
from apps.users.tests.fixtures import make_existing_user


class AuditTests(APITestCase):
    """各个入口的成功和失败操作均不能写入凭据。"""

    def test_audit(self):
        """操作人由认证结果提供，路由、请求体和查询字符串中的秘密不入库。"""
        user = make_existing_user('audit', 'audit@example.org', 'mock-password')
        self.client.force_authenticate(user)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.get('/api/user')
            response = self.client.post(
                '/admin/api/workspace/default/tool?private=private-test',
                {'name': '工具', 'code': 'def main(): return 1', 'input_field_list': []},
                format='json',
            )
            self.assertEqual(response.status_code, 200, response.content)
            tool_id = response.json()['data']['id']
            self.client.put(
                '/api/function_lib/' + tool_id, {'init_params': {'undeclared': 'private-test'}}, format='json'
            )
        failure, success = AuditLog.objects.all()
        self.assertEqual(failure.status, 400)
        self.assertEqual(failure.targets, {'function_lib_id': tool_id})
        self.assertEqual(success.actor['username'], user.username)
        self.assertEqual(success.status, 200)
        self.assertNotIn('private-test', str(list(AuditLog.objects.values())))

    def test_login_identity(self):
        """未认证尝试不创建操作人，登录成功后按认证结果留存账户标识。"""
        user = make_existing_user('login', 'login@example.org', 'audit-password')
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post('/api/user/login', {}, format='json')
            result = self.client.post(
                '/api/user/login', {'username': user.username, 'password': 'audit-password'}, format='json'
            )
            self.assertEqual(result.status_code, 200, result.content)
        record = AuditLog.objects.get()
        self.assertEqual(record.actor['id'], str(user.pk))
        self.assertNotIn('audit-password', str(record.__dict__))
