"""工作区别名、目录隔离、工具和模型授权的回归场景。"""

import json
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth.models import Group
from django.core.cache import caches
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image
from rest_framework.exceptions import ValidationError

from apps.dataset.models import Dataset
from apps.function_lib import mcp
from apps.function_lib import runner
from apps.function_lib.models import FunctionLib
from apps.setting import endpoints
from apps.setting import providers
from apps.setting.access import visible
from apps.setting.models import Model
from apps.setting.models import TeamMember
from apps.setting.team import team_for

from .test_settings import SettingsCase

ROOT = '/api/workspace/default/'
TOOL = ROOT + 'tool'


class WorkspaceTests(SettingsCase):
    """管理员和业务用户的操作都必须绑定当前团队或资源所有者。"""

    def test_folder_tree(self):
        """同名、目录深度、资源归属和移动失败回滚。"""
        url = ROOT + 'knowledge/folder'
        parent = self.client.post(url, {'name': '项目'}, format='json').json()['data']['id']
        self.assertEqual(self.client.post(url, {'name': '项目'}, format='json').status_code, 400)
        result = self.client.post(url, {'name': '说明', 'parent_id': parent}, format='json')
        leaf = result.json()['data']['id']
        self.assertEqual(self.client.post(url, {'name': '告警', 'parent_id': leaf}, format='json').status_code, 400)
        self.assertEqual(self.client.put(url + '/' + parent, {'parent_id': leaf}, format='json').status_code, 400)
        own = Dataset.objects.create(name='项目说明', user=self.owner)
        other = Dataset.objects.create(name='他人资源', user=self.reader)
        bad = {'ids': [own.pk, other.pk], 'folder_id': leaf}
        self.assertEqual(self.client.put(url, bad, format='json').status_code, 400)
        own.refresh_from_db()
        self.assertIsNone(own.folder_id)
        self.assertEqual(self.client.put(url, {**bad, 'ids': [own.pk]}, format='json').status_code, 200)
        tree = self.client.get('/admin' + url).json()['data']
        self.assertEqual(tree['children'][0]['children'][0]['id'], leaf)
        self.assertEqual(tree['resources'], {str(own.pk): leaf})
        self.assertEqual(self.client.delete(url + '/' + leaf).status_code, 400)
        self.client.force_authenticate(self.reader)
        self.assertEqual(self.client.get(url + '/' + parent).status_code, 404)
        self.assertEqual(self.client.get('/api/workspace/unknown/knowledge').status_code, 404)

    def test_tool_transfer(self):
        """在两个 API 入口间导入导出，保留启动声明且不导出密钥。"""
        payload = {
            'name': '合并',
            'code': 'def main(value, token):\n    return value + token',
            'input_field_list': [{'name': 'value', 'type': 'string'}],
            'init_field_list': [{'field': 'token', 'input_type': 'PasswordInput', 'label': '令牌'}],
            'init_params': {'token': 'example-credential'},
        }
        response = self.client.post(TOOL, payload, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotIn(b'example-credential', response.content)
        tool = FunctionLib.objects.get()
        self.assertNotIn('example-credential', tool.init_params)
        self.assertEqual(runner.run_tool(tool, {'value': 'a', 'token': 'tampered'}), 'aexample-credential')
        self.assertTrue(self.client.get(TOOL).json()['data'][0]['can_manage'])
        self.assertEqual(self.client.get(TOOL, {'is_active': 'false'}).json()['data'], [])
        download = self.client.get(f'/admin{TOOL}/{tool.pk}/export')
        self.assertNotIn(b'example-credential', download.content)
        self.assertNotIn('init_params', download.json()['tool'])
        uploaded = SimpleUploadedFile('test.json', download.content)
        imported = self.client.post(TOOL + '/import', {'file': uploaded}, format='multipart')
        self.assertEqual(imported.status_code, 200, imported.content)
        self.assertFalse(imported.json()['data']['is_active'])
        self.assertEqual(FunctionLib.objects.count(), 2)
        self.client.force_authenticate(self.reader)
        self.assertEqual(self.client.get(f'{TOOL}/{tool.pk}/export').status_code, 404)

    def test_builtin_tools(self):
        """模板安装不需要在 Web 进程执行任何外部代码。"""
        presets = self.client.get('/api/workspace/internal/tool').json()['data']
        self.assertEqual(len(presets), 5)
        url = TOOL + '/' + presets[0]['id'] + '/add_internal_tool'
        row = self.client.post(url, {}, format='json').json()['data']
        self.assertEqual(row['tool_type'], 'INTERNAL')
        self.assertFalse(row['is_active'])
        self.assertEqual(self.client.get(TOOL, {'scope': 'INTERNAL'}).json()['data'][0]['id'], row['id'])

        file = SimpleUploadedFile('builtin.json', self.client.get(TOOL + '/' + row['id'] + '/export').content)
        self.assertEqual(self.client.post(TOOL + '/import', {'file': file}, format='multipart').status_code, 200)

    def test_tool_management(self):
        """持管理授权的成员能调整启停，不能改写带有启动凭据的脚本。"""
        tool = FunctionLib.objects.create(
            user=self.owner,
            name='工具',
            code='def main(key): return 1',
            init_params=providers.encrypt({'key': 'secret'}),
            init_field_list=[{'field': 'key', 'input_type': 'PasswordInput', 'required': True, 'label': '密钥'}],
        )
        url = f'{TOOL}/{tool.pk}'
        self.assertTrue(self.client.get(url).json()['data']['can_manage'])
        image = BytesIO()
        Image.new('RGB', (32, 32)).save(image, 'JPEG')
        icon = SimpleUploadedFile('tool.jpg', image.getvalue(), content_type='image/jpeg')
        result = self.client.put(url + '/edit_icon', {'file': icon}, format='multipart')
        self.assertTrue(result.json()['data'].startswith('data:image/jpeg;base64,'))
        member = TeamMember.objects.create(team=team_for(self.owner), user=self.reader)
        member.permissions.create(auth_target_type='TOOL', target=tool.pk, manage=True)
        self.client.force_authenticate(self.reader)
        self.assertTrue(self.client.get(url).json()['data']['can_manage'])
        result = self.client.put(url, {'is_active': False}, format='json')
        self.assertTrue(result.json()['data']['can_manage'])
        denied = self.client.put(url, {'code': 'def main(key): return key'}, format='json')
        self.assertEqual(denied.status_code, 400)
        tool.refresh_from_db()
        self.assertFalse(tool.is_active)
        self.assertEqual(runner.run_tool(tool, {}), 1)

    def test_grants(self):
        """用户角色变化和主动撤销无需等待缓存，授权不泄露凭据。"""
        member = TeamMember.objects.create(team=team_for(self.owner), user=self.reader)
        model = Model.objects.create(
            user=self.owner,
            name='专用模型',
            provider=endpoints.OPENAI,
            model_name='test',
            credential=providers.encrypt({'api_key': 'secret'}),
        )
        url = ROOT + f'user_resource_permission/user/{self.reader.pk}/resource/MODEL'
        row = {
            'target_id': model.pk,
            'auth_type': 'ROLE',
            'permission': {'ROLE': True, 'VIEW': False, 'MANAGE': False},
        }
        response = self.client.put(url, {'user_resource_permission_list': [row]}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['data'][0]['permission']['VIEW'])
        self.reader.groups.clear()
        self.assertFalse(self.client.get(url).json()['data'][0]['permission']['VIEW'])
        self.reader.groups.add(Group.objects.get(name='USER'))
        self.client.force_authenticate(self.reader)
        self.assertNotIn('credential', self.client.get(ROOT + 'model').json()['data'][0])
        self.assertFalse(visible(Model.objects.all(), self.reader, 'MODEL', 'MANAGE').exists())
        self.reader.groups.add(Group.objects.get(name='ADMIN'))
        self.assertTrue(visible(Model.objects.all(), self.reader, 'MODEL', 'MANAGE').exists())
        member.delete()
        self.assertEqual(self.client.get(ROOT + 'model_list').json()['data'], [])

    @override_settings(LOGIN_CAPTCHA=True)
    def test_captcha(self):
        """验证码消费一次后，正确密码也无法重放。"""
        self.client.force_authenticate(None)
        result = self.client.get('/admin/api/user/captcha').json()['data']
        self.assertTrue(result['captcha'].startswith('data:image/png;base64,'))
        answer = caches['user_cache'].get('login-captcha:' + result['captcha_id'])
        form = {
            'username': self.owner.email,
            'password': 'example-owner-42',
            'captcha_id': result['captcha_id'],
            'captcha': answer.lower(),
        }
        self.assertEqual(self.client.post('/api/user/login', form, format='json').status_code, 200)
        self.assertEqual(self.client.post('/api/user/login', form, format='json').status_code, 400)

    def test_batch_delete(self):
        """一次请求中包含受保护账户时不删除任何普通账户。"""
        self.owner.groups.add(Group.objects.get(name='ADMIN'))
        endpoint = '/api/user_manage/batch_delete'
        ids = [self.reader.pk, self.owner.pk]
        self.assertEqual(self.client.post(endpoint, {'ids': ids}, format='json').status_code, 403)
        self.assertEqual(self.client.post(endpoint, {'ids': [self.reader.pk]}, format='json').status_code, 200)
        self.assertFalse(type(self.reader).objects.filter(pk=self.reader.pk).exists())


class ProviderExtensionTests(SettingsCase):
    """多模态和工具调用使用本地模拟服务。"""

    def test_multimodal(self):
        """可见回答和思考片段分离，图片生成走独立的模型用途。"""
        model = Model(
            provider=endpoints.OPENAI,
            credential=providers.encrypt({'api_key': 'example'}),
            model_type='IMAGE',
            model_name='test',
        )
        messages = [
            {'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,YQ=='}}]}
        ]
        with patch.object(providers, 'post') as post:
            post.return_value.__enter__.return_value = BytesIO(
                b'data: {"choices":[{"delta":{"reasoning_content":"trace","content":"answer"}}]}\ndata: [DONE]\n'
            )
            result = list(providers.chat(model, messages))
            self.assertEqual(result, ['answer'])
            self.assertEqual(result[0].reasoning_content, 'trace')
            self.assertEqual(post.call_args.args[2]['messages'], messages)
        model.model_type = 'TTI'
        with patch('apps.setting.inference.request', return_value={'data': [{'b64_json': 'YQ=='}]}):
            self.assertEqual(providers.generate_image(model, 'test'), ['data:image/png;base64,YQ=='])
            with self.assertRaises(ValidationError):
                providers.generate_image(model, 'test', {'n': 5})

    @override_settings(MCP_SERVERS={'search': {'url': 'https://trusted.invalid/mcp'}})
    def test_mcp(self):
        """管理员登记地址不可被工作流覆盖，HTTP 工具调用先初始化并复用会话。"""
        with patch('apps.function_lib.mcp.requests.Session') as client:
            with self.assertRaises(ValidationError):
                mcp.list_tools({'search': {'url': 'http://wrong.invalid'}})
            client.assert_not_called()
            session = client.return_value.__enter__.return_value
            response = session.post.return_value.__enter__.return_value
            response.headers = {'Mcp-Session-Id': 'trusted'}
            response.status_code = 200
            response.raw.read.side_effect = [
                json.dumps({'id': 1, 'result': {}}).encode(),
                json.dumps({'id': 2, 'result': {'tools': [{'name': 'find'}]}}).encode(),
                json.dumps({'id': 1, 'result': {}}).encode(),
                json.dumps({'id': 2, 'result': {'content': [{'type': 'text', 'text': 'ok'}]}}).encode(),
            ]
            self.assertEqual(mcp.list_tools({'search': {}})[0]['name'], 'find')
            self.assertEqual(mcp.call_tool({'search': {}}, 'find', {}), 'ok')
            self.assertEqual(session.post.call_count, 6)
