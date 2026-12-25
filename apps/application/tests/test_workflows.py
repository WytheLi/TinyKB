"""从接口验证草稿、发布、执行、身份隔离与历史持久化。"""

import json
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.application.chat import chat_key
from apps.application.models import Application
from apps.application.models import Chat
from apps.application.models import ChatRecord
from apps.application.tasks import clean_application_history
from apps.application.tests.test_application import ROOT
from apps.application.tests.test_application import client_for
from apps.setting.models import Model
from apps.users.tests.fixtures import make_existing_user
from core.authentication import issue_token


def node(key, kind, **data):
    """生成画布实际使用的节点结构。"""
    return {'id': key, 'type': kind + '-node', 'properties': {'stepName': key, 'node_data': data}}


def edge(source, target, branch=''):
    """分支端口与编辑器使用相同命名。"""
    return {
        'sourceNodeId': source,
        'targetNodeId': target,
        'sourceAnchorId': source + ('_' + branch if branch else '') + '_right',
    }


def example(content='回答 {{开始.question}}'):
    """最小可运行工作流，不依赖外部供应商。"""
    return {
        'nodes': [
            node('base', 'base', name='工作流示例'),
            node('开始', 'start'),
            node('输出', 'reply', content=content),
        ],
        'edges': [edge('开始', '输出')],
    }


class WorkflowTests(APITestCase):
    """通过实际 JWT 和公开令牌验证端到端行为。"""

    @classmethod
    def setUpTestData(cls):
        """分别创建所有者和没有授权的另一个账户。"""
        cls.owner = make_existing_user('flow', 'flow@example.org', 'pass1')
        cls.other = make_existing_user('reader', 'reader@example.org', 'pass2')

    def setUp(self):
        """每条用例单独创建流程草稿和公开访问入口。"""
        self.client = client_for(issue_token(self.owner))
        self.reader = client_for(issue_token(self.other))
        data = {'name': '工作流示例', 'type': 'WORK_FLOW', 'work_flow': example()}
        self.base = ROOT + '/' + self.data(self.client.post(ROOT, data, format='json'))['id']
        self.link = self.data(self.client.get(self.base + '/access_token'))['access_token']

    def data(self, response):
        """失败时同时报告标准响应内容。"""
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()['data']

    def guest(self, password=''):
        """每次无前次令牌的调用都分配新访客身份。"""
        body = {'access_token': self.link, 'password': password}
        return client_for(self.data(self.client.post(ROOT + '/authentication', body, format='json')))

    def publish(self, graph=None):
        """直接发布草稿或指定新版本。"""
        return self.data(self.client.put(self.base + '/publish', {'work_flow': graph} if graph else {}, format='json'))

    def ask(self, client, chat_id=None, question='如何使用', **extra):
        """用非流式返回验证对话内容。"""
        if not chat_id:
            chat_id = self.data(client.get(self.base + '/chat/open'))
        return self.data(
            client.post(
                ROOT + '/chat_message/' + chat_id, {'message': question, 'stream': False, **extra}, format='json'
            )
        )

    def test_version_publish_and_restore(self):
        """更名与保存草稿不改变当前发布版本，重新发布才对访客生效。"""
        self.assertEqual(self.client.get(self.base + '/chat/open').status_code, 400)
        draft = self.data(self.client.get(ROOT))[0]
        self.assertFalse(draft['is_publish'])
        self.assertNotIn('work_flow', draft)
        first = self.publish()
        self.assertTrue(self.data(self.client.get(ROOT + '/1/10'))['records'][0]['is_publish'])
        url = self.base + '/work_flow_version'
        guest = self.guest()
        self.data(self.client.put(self.base, {'work_flow': example('草稿')}, format='json'))
        self.assertEqual(self.ask(guest)['content'], '回答 如何使用')
        second = self.publish()
        self.assertEqual(self.ask(guest)['content'], '草稿')
        self.data(self.client.put(url + '/' + first['id'], {'name': '首版'}, format='json'))
        page = self.data(self.client.get(url + '/1/10'))
        self.assertEqual(page['records'][0]['id'], second['id'])
        original = self.data(self.client.get(url + '/' + first['id']))
        self.publish(original['work_flow'])
        self.assertEqual(self.ask(guest)['content'], '回答 如何使用')
        self.assertEqual(self.reader.get(url).status_code, 403)
        self.assertEqual(self.reader.put(self.base + '/publish', {}, format='json').status_code, 403)

    def test_invalid_graph_and_preview(self):
        """环路、没有上游或越权的节点不能发布，预览不持久化。"""
        broken = example()
        broken['edges'].append(edge('输出', '开始'))
        self.assertEqual(
            self.client.put(self.base + '/publish', {'work_flow': broken}, format='json').status_code, 400
        )
        self.assertFalse(Application.objects.get().versions.exists())
        draft = example()
        draft['nodes'][0]['properties']['user_input_field_list'] = [{'field': 'name', 'required': True}]
        draft['nodes'][2]['properties']['node_data']['content'] = '你好 {{全局变量.name}}'
        chat = self.data(self.client.post(ROOT + '/chat_workflow/open', {'work_flow': draft}, format='json'))
        result = self.ask(self.client, chat, form_data={'name': '用户'})
        self.assertEqual(result['content'], '你好 用户')
        self.assertIn('输出', result['execution_details'])
        self.assertFalse(Chat.objects.exists())

    def test_reference_and_form_validation(self):
        """禁止引用其他分支和保留变量，单选项在提交对话前校验。"""
        graph = example()
        graph['nodes'][2] = node('输出', 'reply', reply_type='referencing', fields=['输出', 'answer'])
        self.assertEqual(self.client.put(self.base + '/publish', {'work_flow': graph}, format='json').status_code, 400)
        graph['nodes'][2]['properties']['node_data']['fields'] = ['global', 'category']
        self.assertEqual(self.client.put(self.base + '/publish', {'work_flow': graph}, format='json').status_code, 400)
        graph['nodes'][0]['properties']['user_input_field_list'] = [
            {
                'field': 'category',
                'input_type': 'SingleSelect',
                'required': True,
                'option_list': [{'key': '售后', 'value': 'support'}],
            }
        ]
        self.publish(graph)
        chat = self.data(self.client.get(self.base + '/chat/open'))
        invalid = {'form_data': {'category': 'bad'}, 'message': '提问', 'stream': False}
        self.assertEqual(self.client.post(ROOT + '/chat_message/' + chat, invalid, format='json').status_code, 400)
        self.assertEqual(self.ask(self.client, chat, form_data={'category': 'support'})['content'], 'support')

    def test_restore_visitor_form(self):
        """恢复访客表单时过滤 API 专用字段、未声明字段和执行上下文。"""
        graph = example('{{全局变量.category}}')
        settings = graph['nodes'][0]['properties']
        settings['user_input_field_list'] = [{'field': 'category'}]
        settings['api_input_field_list'] = [{'field': 'internal'}]
        self.publish(graph)
        guest = self.guest()
        form = {'category': '售后', 'internal': 'ignored', 'time': 'invalid'}
        result = self.ask(guest, form_data=form)
        history = self.base + '/chat/' + result['chat_id'] + '/chat_record/1/10'
        record = self.data(guest.get(history))['records'][0]
        self.assertEqual(record['form_data'], {'category': '售后'})
        self.assertNotIn('execution_details', record)

    def test_branches_and_parallel_join(self):
        """未选分支跳过，并行分支都完成后下游聚合节点只执行一次。"""
        graph = example('{{甲.answer}}/{{乙.answer}}')
        branches = [
            {
                'id': 'yes',
                'type': 'IF',
                'conditions': [{'field': ['开始', 'question'], 'compare': 'contain', 'value': '使用'}],
            },
            {'id': 'no', 'type': 'ELSE', 'conditions': []},
        ]
        graph['nodes'] += [
            node('路由', 'condition', branch=branches),
            node('甲', 'reply', content='A', is_result=False),
            node('乙', 'reply', content='B', is_result=False),
            node('其他', 'reply', content='未命中'),
        ]
        graph['edges'] = [
            edge('开始', '路由'),
            edge('路由', '甲', 'yes'),
            edge('路由', '乙', 'yes'),
            edge('路由', '其他', 'no'),
            edge('甲', '输出'),
            edge('乙', '输出'),
        ]
        self.publish(graph)
        self.assertEqual(self.ask(self.client)['content'], 'A/B')
        other = self.ask(self.client, question='其他')
        self.assertEqual(other['content'], '未命中')
        self.assertNotIn('输出', other['execution_details'])

    def test_password_and_history(self):
        """保护密码不可回显，访客隔离，缓存失效后恢复上下文，删除不影响后台记录。"""
        self.publish()
        link = self.base + '/access_token'
        protected = self.data(self.client.put(link, {'authentication': True, 'password': 'secret'}, format='json'))
        self.assertNotIn('password', protected)
        self.assertNotIn('password_hash', protected)
        self.assertEqual(self.client.post(ROOT + '/authentication', {'access_token': self.link}).status_code, 403)
        guest = self.guest('secret')
        stranger = self.guest('secret')
        first = self.ask(guest)
        chat = first['chat_id']
        cache.delete(chat_key(chat))
        self.assertEqual(self.ask(guest, chat)['content'], '回答 如何使用')
        page = self.base + '/chat/client/1/10'
        self.assertEqual(self.data(guest.get(page))['total'], 1)
        self.assertEqual(self.data(stranger.get(page))['total'], 0)
        records = self.base + '/chat/' + chat + '/chat_record/1/10'
        self.assertEqual(stranger.get(records).status_code, 403)
        rows = self.data(guest.get(records))['records']
        self.assertEqual(len(rows), 2)
        self.assertNotIn('execution_details', rows[0])
        self.assertNotIn('paragraph_list', rows[0])
        self.data(guest.delete(self.base + '/chat/client/' + chat))
        self.assertEqual(self.data(guest.get(page))['total'], 0)
        self.assertTrue(Chat.objects.filter(is_deleted=True).exists())
        self.data(self.client.put(link, {'password': 'fresh'}, format='json'))
        self.assertEqual(guest.get(page).status_code, 401)

    def test_openai_response_and_stream(self):
        """密钥限定在所属应用，兼容响应不能带 TinyKB 的业务信封。"""
        self.publish()
        key = self.data(self.client.post(self.base + '/api_key'))['secret_key']
        api = client_for(key, 'Bearer')
        url = self.base + '/chat/completions'
        payload = {'messages': [{'role': 'user', 'content': '测试'}]}
        self.assertEqual(self.guest().post(url, payload, format='json').status_code, 403)
        result = api.post(url, payload, format='json').json()
        self.assertEqual(result['choices'][0]['message']['content'], '回答 测试')
        payload.update(stream=True, chat_id=result['chat_id'])
        stream = api.post(url, payload, format='json')
        frames = b''.join(stream.streaming_content).decode().strip().split('\n\n')
        self.assertEqual(frames[-1], 'data: [DONE]')
        self.assertEqual(json.loads(frames[-2][6:])['choices'][0]['finish_reason'], 'stop')
        self.assertEqual(ChatRecord.objects.count(), 2)

    def test_functions_and_revocation(self):
        """函数的权限与参数由服务端决定，已发布版本也不能继续调用停用的函数。"""
        url = '/api/function_lib'
        args = [{'name': 'x', 'type': 'string', 'is_required': True, 'source': 'reference'}]
        fn = {'name': '大写', 'code': 'def main(x):\n    return x.strip().upper()', 'input_field_list': args}
        item = self.data(self.client.post(url, fn, format='json'))
        self.assertEqual(self.reader.get(url + '/' + item['id']).status_code, 404)
        self.assertTrue(self.data(self.client.post(url + '/pylint', {'code': 'not valid python'}, format='json')))
        self.assertEqual(
            self.data(
                self.client.post(
                    url + '/debug', {**fn, 'debug_field_list': [{'name': 'x', 'value': ' ab '}]}, format='json'
                )
            ),
            'AB',
        )
        graph = example()
        graph['nodes'][2] = node(
            '输出',
            'function-lib',
            function_lib_id=item['id'],
            input_field_list=[{'name': 'x', 'value': ['开始', 'question']}],
        )
        self.publish(graph)
        self.assertEqual(self.ask(self.client, question='word')['content'], 'WORD')
        self.data(
            self.client.put(url + '/' + item['id'], {'is_active': False, 'permission_type': 'PUBLIC'}, format='json')
        )
        self.assertEqual(self.reader.delete(url + '/' + item['id']).status_code, 404)
        self.assertEqual(self.client.put(self.base + '/publish', {}, format='json').status_code, 400)
        self.assertEqual(
            self.client.post(url, {**fn, 'code': 'import os\ndef main(x):\n    return x'}, format='json').status_code,
            400,
        )

    @patch('apps.application.flow.engine.providers.chat')
    @patch('apps.application.flow.engine.providers.rerank')
    def test_retrieval_ranking_and_model_nodes(self, rerank, chat):
        """真实查询段落，模拟两次模型与一次重排调用，并在下架后拒绝再次执行。"""
        from apps.dataset.models import Dataset
        from apps.dataset.models import Document
        from apps.dataset.models import Paragraph
        from apps.embedding.services import reindex
        from apps.setting import endpoints
        from apps.setting import providers
        from apps.setting.models import ModelProvider

        call_command('init_model_providers', verbosity=0)
        llm = Model.objects.create(
            user=self.owner, name='对话', model_type='LLM', provider=providers.AZURE, model_name='gpt-4'
        )
        rank = Model.objects.create(
            user=self.owner, name='重排', model_type='RERANKER', provider=endpoints.XINFERENCE, model_name='ranker'
        )
        dataset = Dataset.objects.create(user=self.owner, name='指南')
        doc = Document.objects.create(dataset=dataset, name='说明书')
        paragraph = Paragraph.objects.create(
            dataset=dataset, document=doc, title='系统用户角色', content='角色包括管理员和成员'
        )
        reindex([paragraph])
        graph = example()
        graph['nodes'][2:] = [
            node('补全', 'question', model_id=str(llm.pk), prompt='补全 {{开始.question}}'),
            node(
                '检索',
                'search-dataset',
                dataset_id_list=[str(dataset.pk)],
                dataset_setting={'search_mode': 'keywords'},
                question_reference_address=['补全', 'answer'],
            ),
            node(
                '重排',
                'reranker',
                reranker_model_id=str(rank.pk),
                reranker_reference_list=[['检索', 'paragraph_list']],
                question_reference_address=['补全', 'answer'],
                reranker_setting={},
            ),
            node(
                '输出',
                'ai-chat',
                model_id=str(llm.pk),
                system='请用中文',
                prompt='结合 {{重排.result}} 回答 {{开始.question}}',
            ),
        ]
        keys = ['开始', '补全', '检索', '重排', '输出']
        graph['edges'] = [edge(x, y) for x, y in zip(keys, keys[1:])]
        self.publish(graph)
        chat.side_effect = [['系统用户角色'], ['管理员', '和成员']]
        rerank.return_value = [{'metadata': {'relevance_score': 0.9}, 'page_content': paragraph.content}]
        result = self.ask(self.client, question='有哪些角色？')
        self.assertEqual(result['content'], '管理员和成员')
        self.assertEqual(result['execution_details']['检索']['paragraph_list'][0]['paragraph_id'], str(paragraph.pk))
        self.assertIn(paragraph.content, rerank.call_args.args[2][0]['page_content'])
        self.assertIn(paragraph.content, chat.call_args.args[1][-1]['content'])
        self.assertEqual(ChatRecord.objects.get().paragraph_id, paragraph.pk)
        ModelProvider.objects.filter(pk=llm.provider).update(is_active=False)
        self.assertEqual(self.client.put(self.base + '/publish', {}, format='json').status_code, 400)

    def test_cleanup_retention(self):
        """到期日志和缓存同时清理，永久保留时不处理。"""
        self.publish()
        chat = self.ask(self.client)['chat_id']
        Chat.objects.filter(pk=chat).update(created_at=timezone.now() - timedelta(days=181))
        Application.objects.update(clean_time=0)
        clean_application_history()
        self.assertTrue(Chat.objects.exists())
        Application.objects.update(clean_time=180)
        clean_application_history()
        self.assertFalse(Chat.objects.exists())
        self.assertIsNone(cache.get(chat_key(chat)))

    @patch('apps.application.invocation.providers.text_to_speech', return_value=b'audio')
    @patch('apps.application.invocation.providers.speech_to_text', return_value='识别文本')
    @patch('apps.application.invocation.providers.check_model')
    def test_audio(self, check, stt, tts):
        """访客的语音端点只使用应用绑定模型。"""
        models = {
            kind: Model.objects.create(user=self.owner, name=kind, provider='voice', model_name=kind, model_type=kind)
            for kind in ('TTS', 'STT')
        }
        graph = example()
        graph['nodes'][0]['properties']['node_data'].update(
            stt_model_enable=True,
            tts_model_enable=True,
            tts_type='TTS',
            tts_model_id=str(models['TTS'].pk),
            stt_model_id=str(models['STT'].pk),
        )
        self.publish(graph)
        guest = self.guest()
        upload = SimpleUploadedFile('input.wav', b'demo', content_type='audio/wav')
        self.assertEqual(
            self.data(guest.post(self.base + '/speech_to_text', {'file': upload}, format='multipart')), '识别文本'
        )
        self.assertEqual(guest.post(self.base + '/text_to_speech', {'text': '测试'}, format='json').content, b'audio')
        self.assertEqual(guest.post(self.base + '/play_demo_text', {}, format='json').status_code, 401)
