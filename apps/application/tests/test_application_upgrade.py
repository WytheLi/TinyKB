"""验证分享端归属、应用包、版本、附件和模型分片。"""

import json
from unittest.mock import patch
from uuid import uuid4

from django.core.cache import caches
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.test import APITestCase

from apps.application.chat import reasoning_chunks
from apps.application.models import Application
from apps.application.models import ChatRecord
from apps.application.tests.test_application import ROOT
from apps.application.tests.test_application import client_for
from apps.application.tests.test_workflows import edge
from apps.application.tests.test_workflows import example
from apps.application.tests.test_workflows import node
from apps.dataset.models import Dataset
from apps.dataset.models import Document
from apps.function_lib.models import FunctionLib
from apps.setting.models import Team
from apps.setting.models import TeamMember
from apps.setting.models import TeamMemberPermission
from apps.users.tests.fixtures import make_existing_user
from core.authentication import issue_token


class ApplicationUpgradeTests(APITestCase):
    """以管理端、分享端和另一名访客交替访问，验证每次操作重新鉴权。"""

    @classmethod
    def setUpTestData(cls):
        """所有场景使用真实测试账号并通过管理 API 建立应用。"""
        cls.owner = make_existing_user('app-new', 'new-app@example.org', 'password')

    def setUp(self):
        """每个用例创建新的独立访客会话。"""
        self.client = client_for(issue_token(self.owner))
        data = {'name': '助手', 'type': 'SIMPLE', 'file_upload_enable': True}
        result = self.data(self.client.post(ROOT, data, format='json'))
        self.base = ROOT + '/' + result['id']
        self.app = Application.objects.get(pk=result['id'])
        self.link = self.data(self.client.get(self.base + '/access_token'))['access_token']
        self.guest = self.visitor()

    def data(self, response):
        """输出可读的接口错误。"""
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()['data']

    def visitor(self):
        """独立签发凭证，未提供上次登录信息。"""
        token = self.data(self.client.post('/chat/api/auth/anonymous', {'access_token': self.link}, format='json'))
        return client_for(token)

    def open_chat(self):
        """独立分享路径从凭证解析应用。"""
        return self.data(self.guest.get('/chat/api/open'))

    def ask(self, chat_id, **fields):
        """阻塞调用，以便直接断言持久化结果。"""
        return self.guest.post(
            '/chat/api/chat_message/' + chat_id, {'message': '问题', 'stream': False, **fields}, format='json'
        )

    def test_history_owner_and_public_execution(self):
        """允许查看执行步骤时仍然不能取得知识库原文和其他访客的对话。"""
        self.data(self.client.put(self.base + '/access_token', {'show_exec': True}, format='json'))
        chat_id = self.open_chat()
        result = self.data(self.ask(chat_id))
        self.assertNotIn('paragraph_list', result['execution_details']['search_step'])
        path = '/chat/api/historical_conversation/' + chat_id
        self.data(self.guest.put(path, {'abstract': '我的标题'}, format='json'))
        self.assertEqual(self.data(self.guest.get('/chat/api/historical_conversation'))[0]['abstract'], '我的标题')
        self.assertEqual(self.visitor().put(path, {'abstract': '改名'}, format='json').status_code, 404)
        self.data(self.guest.delete(path))
        self.assertEqual(self.data(self.guest.get('/chat/api/historical_conversation')), [])
        self.assertEqual(self.ask(chat_id).status_code, 404)

    @override_settings(LOGIN_CAPTCHA=True)
    def test_password_captcha(self):
        """图形码一次有效，不能用同一验证码开启第二份密码会话。"""
        self.data(
            self.client.put(self.base + '/access_token', {'password': 'secret', 'authentication': True}, format='json')
        )
        image = self.data(self.client.get('/chat/api/captcha'))
        key = str(image['captcha_id'])
        body = {
            'access_token': self.link,
            'password': 'secret',
            'captcha_id': key,
            'captcha': caches['user_cache'].get('login-captcha:' + key),
        }
        self.data(self.client.post(ROOT + '/authentication', body, format='json'))
        self.assertEqual(self.client.post(ROOT + '/authentication', body, format='json').status_code, 400)

    def test_attachment_binding_and_revalidation(self):
        """未通过服务端授权的下载、跨会话附件和被停用的上传全部拒绝。"""
        chat_id = self.open_chat()
        upload = SimpleUploadedFile('test.txt', b'document text')
        meta = self.data(self.guest.post('/chat/api/oss/file', {'chat_id': chat_id, 'file': upload}))
        self.assertEqual(self.guest.get(meta['url']).content, b'document text')
        self.assertEqual(self.visitor().get(meta['url']).status_code, 403)
        self.assertEqual(self.ask(self.open_chat(), document_list=[meta]).status_code, 400)
        self.assertEqual(self.ask(chat_id, image_list=[meta]).status_code, 400)
        answer = self.data(
            self.ask(chat_id, document_list=[{**meta, 'url': 'https://wrong.invalid', 'text': 'forged'}])
        )
        self.assertEqual(answer['attachments'], [meta])
        self.assertEqual(ChatRecord.objects.get().attachments, [meta])
        self.assertEqual(self.visitor().get(meta['url']).status_code, 403)
        Application.objects.filter(pk=self.app.pk).update(file_upload_enable=False)
        self.assertEqual(self.ask(chat_id, document_list=[meta]).status_code, 403)

    def test_published_upload_policy(self):
        """草稿的附件开关不能绕过已发布版本，重新发布时同步更新。"""
        graph = example()
        base = graph['nodes'][0]['properties']
        base['node_data']['file_upload_enable'] = True
        base['user_input_field_list'] = [{'field': 'customer', 'credential': 'internal'}]
        Application.objects.filter(pk=self.app.pk).update(type='WORK_FLOW', work_flow=graph)
        self.data(self.client.put(self.base + '/publish', {}, format='json'))
        self.data(self.client.put(self.base, {'file_upload_enable': False}, format='json'))
        profile = self.data(self.guest.get('/chat/api/application/profile'))
        self.assertTrue(profile['file_upload_enable'])
        self.assertNotIn('credential', profile['user_input_field_list'][0])
        chat_id = self.open_chat()
        file = SimpleUploadedFile('test.txt', b'document')
        meta = self.data(self.guest.post('/chat/api/oss/file', {'chat_id': chat_id, 'file': file}))
        self.data(self.ask(chat_id, document_list=[meta]))
        base['node_data']['file_upload_enable'] = False
        self.data(self.client.put(self.base + '/publish', {'work_flow': graph}, format='json'))
        self.assertEqual(self.ask(chat_id, document_list=[meta]).status_code, 403)

    def test_stale_form_turn(self):
        """同一节点在新问题中再次暂停，旧轮次的输入不能写入新流程。"""
        graph = example('收到 {{表单.note}}')
        graph['nodes'].append(node('表单', 'form', form_field_list=[{'field': 'note', 'required': True}]))
        graph['edges'] = [edge('开始', '表单'), edge('表单', '输出')]
        Application.objects.filter(pk=self.app.pk).update(type='WORK_FLOW', work_flow=graph)
        self.data(self.client.put(self.base + '/publish', {}, format='json'))
        chat_id = self.open_chat()
        previous = self.data(self.ask(chat_id))['form']['runtime_node_id']
        current = self.data(self.ask(chat_id))['form']['runtime_node_id']
        values = {'note': '确认'}
        self.assertEqual(self.ask(chat_id, runtime_node_id=previous, node_data=values).status_code, 400)
        answer = self.data(self.ask(chat_id, runtime_node_id=current, node_data=values))
        self.assertEqual(answer['content'], '收到 确认')
        self.assertEqual(self.ask(chat_id, runtime_node_id=current, node_data=values).status_code, 400)

    def test_client_history_scope_and_order(self):
        """管理集成密钥不能在独立聊天端读取访客记录，历史倒序在分页前生效。"""
        chat_id = self.open_chat()
        first = self.data(self.ask(chat_id))
        second = self.data(self.ask(chat_id))
        path = '/chat/api/historical_conversation_record/' + chat_id + '/1/1'
        self.assertEqual(self.data(self.guest.get(path))['records'][0]['id'], first['id'])
        self.assertEqual(self.data(self.guest.get(path, {'order_asc': 'false'}))['records'][0]['id'], second['id'])
        self.assertEqual(self.guest.get(path, {'order_asc': 'unexpected'}).status_code, 400)
        key = self.data(self.client.post(self.base + '/api_key'))
        self.assertEqual(client_for(key['secret_key'], 'Bearer').get(path).status_code, 403)

    def test_shared_user_log_isolation(self):
        """有调用权限的工作区用户不能浏览其他访客的日志或批量转存问答。"""
        shared = make_existing_user('reader-app', 'reader-app@example.org', 'password')
        client = client_for(issue_token(shared))
        team, _ = Team.objects.get_or_create(user=self.owner, defaults={'name': '团队'})
        member = TeamMember.objects.create(team=team, user=shared)
        permission = TeamMemberPermission.objects.create(
            member=member, auth_target_type='APPLICATION', target=self.app.pk, use=True
        )
        chat_id = self.open_chat()
        record = self.data(self.ask(chat_id))
        path = self.base + '/chat/' + chat_id + '/chat_record'
        self.assertEqual(client.get(self.base + '/chat/open').status_code, 200)
        self.assertEqual(client.get(self.base + '/chat').status_code, 403)
        self.assertEqual(client.get(path).status_code, 403)
        self.assertEqual(client.get(path + '/' + record['id']).status_code, 403)
        self.assertEqual(client.post(self.base + '/add_knowledge', {}, format='json').status_code, 403)
        permission.manage = True
        permission.save()
        self.assertEqual(client.get(path).status_code, 200)

    def test_knowledge_fields_and_owner_filter(self):
        """工作区知识库别名经过同一授权校验，未授权编号不能写入。"""
        dataset = Dataset.objects.create(name='规则', user=self.owner)
        payload = {'knowledge_id_list': [str(dataset.pk)]}
        app = self.data(self.client.put(self.base, payload, format='json'))
        self.assertEqual(app['dataset_id_list'], payload['knowledge_id_list'])
        self.assertEqual(app['knowledge_id_list'], payload['knowledge_id_list'])
        self.assertEqual(self.data(self.client.get(ROOT, {'create_user': self.owner.pk + 1})), [])
        payload = {'knowledge_id_list': [str(uuid4())]}
        self.assertEqual(self.client.put(self.base, payload, format='json').status_code, 400)
        self.assertTrue(self.app.datasets.filter(pk=dataset.pk).exists())

    def test_snapshot_and_json_config(self):
        """导出的配置没有原访问令牌、资源绑定，导入另建新应用。"""
        first = self.data(self.client.put(self.base + '/publish', {'name': '初版'}, format='json'))
        self.data(self.client.put(self.base, {'name': '改名'}, format='json'))
        version = self.data(self.client.get(self.base + '/application_version/' + first['id']))
        self.assertEqual(version['snapshot']['name'], '助手')
        package = self.client.get(self.base + '/export').content
        self.assertNotIn(self.link.encode(), package)
        imported = self.data(self.client.post(ROOT + '/import', {'file': SimpleUploadedFile('app.mk', package)}))
        self.assertNotEqual(imported['id'], str(self.app.pk))
        self.assertTrue(imported['file_upload_enable'])
        bad = SimpleUploadedFile('bad.mk', b'unsupported format')
        self.assertEqual(self.client.post(ROOT + '/import', {'file': bad}).status_code, 400)
        self.assertEqual(Application.objects.count(), 2)

    def test_workflow_package_remaps_tools(self):
        """工具复制为私有资源，原配置中的凭据和标识不用于执行。"""
        tool = FunctionLib.objects.create(user=self.owner, name='计算', code='def main():\n    return 23')
        graph = example()
        graph['nodes'][0]['properties']['input_field_list'] = [{'field': 'api_key', 'default_value': 'private-one'}]
        graph['nodes'][1]['properties']['node_data']['settings'] = {'headers': {'Authorization': 'private-two'}}
        graph['nodes'][2].update(type='function-lib-node', properties={'node_data': {'function_lib_id': str(tool.pk)}})
        self.app.type = 'WORK_FLOW'
        self.app.work_flow = graph
        self.app.save()
        package = self.client.get(self.base + '/export').content
        self.assertNotIn(b'private-one', package)
        self.assertNotIn(b'private-two', package)
        self.assertEqual(len(json.loads(package)['tool_list']), 1)
        new = self.data(self.client.post(ROOT + '/import', {'file': SimpleUploadedFile('flow.mk', package)}))
        tool_id = new['work_flow']['nodes'][2]['properties']['node_data']['function_lib_id']
        self.assertNotEqual(tool_id, str(tool.pk))
        self.assertTrue(FunctionLib.objects.filter(pk=tool_id, permission_type='PRIVATE', user=self.owner).exists())

    def test_batch_add_to_knowledge(self):
        """包含非法会话编号时整个操作失败，合法提交一次性生成问答和标注。"""
        chat_id = self.open_chat()
        self.data(self.ask(chat_id))
        self.data(self.ask(chat_id))
        dataset = Dataset.objects.create(name='收录', user=self.owner)
        document = Document.objects.create(dataset=dataset, name='记录')
        payload = {
            'chat_ids': [chat_id, str(uuid4())],
            'knowledge_id': str(dataset.pk),
            'document_id': str(document.pk),
        }
        self.assertEqual(self.client.post(self.base + '/add_knowledge', payload, format='json').status_code, 400)
        self.assertFalse(document.paragraphs.exists())
        payload['chat_ids'] = [chat_id]
        self.assertEqual(self.data(self.client.post(self.base + '/add_knowledge', payload, format='json')), 2)
        self.assertEqual(document.paragraphs.count(), 2)
        self.assertEqual(ChatRecord.improvements.through.objects.count(), 2)

    def test_reasoning_chunks(self):
        """思考开始、结束标识可跨任意数量分片，关闭时不透出中间内容。"""
        chunks = ['A<t', 'hin', 'k>secret</thi', 'nk>B']
        enabled = list(reasoning_chunks(chunks, {'reasoning_content_enable': True}))
        self.assertEqual(''.join(x for x, _ in enabled), 'AB')
        self.assertEqual(''.join(y for _, y in enabled), 'secret')
        self.assertEqual(list(reasoning_chunks(chunks, {})), [('A', ''), ('B', '')])

    @patch('apps.application.chat.providers.chat', return_value=['<think>step', '</think>ok'])
    @patch('apps.application.chat.selected_model')
    def test_reasoning_and_document_input(self, _, chat):
        """模型收到真实文档内容，普通答案与用户允许展示的思考过程分开存储。"""
        Application.objects.filter(pk=self.app.pk).update(
            model_setting={'prompt': '{question}', 'reasoning_content_enable': True}
        )
        chat_id = self.open_chat()
        upload = SimpleUploadedFile('input.txt', b'body from server')
        meta = self.data(self.guest.post('/chat/api/oss/file', {'chat_id': chat_id, 'file': upload}))
        result = self.data(self.ask(chat_id, document_list=[meta]))
        self.assertIn('body from server', chat.call_args.args[1][-1]['content'])
        self.assertEqual((result['content'], result['reasoning_content']), ('ok', 'step'))
        self.assertEqual(ChatRecord.objects.get().reasoning_content, 'step')
