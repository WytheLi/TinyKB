"""真实 Redis 会话与数据库日志的端到端一致性。"""

import json
from io import BytesIO
from unittest.mock import patch

from django.conf import settings
from django.core.management import call_command
from rest_framework.test import APITestCase

from apps.application.chat import NO_ANSWER
from apps.application.models import Application
from apps.application.models import Chat
from apps.application.models import ChatRecord
from apps.dataset.models import Dataset
from apps.dataset.models import Document
from apps.dataset.models import Paragraph
from apps.setting import providers
from apps.setting.models import Model
from apps.setting.models import ModelProvider
from apps.users.tests.fixtures import make_existing_user
from core.authentication import issue_token

ROOT = '/api/application'


def parse_event(chunk):
    """解析客户端收到的单条 SSE 消息。"""
    return json.loads(chunk.decode().removeprefix('data: '))


class ConversationTests(APITestCase):
    """覆盖模型增量回答、原文回复、投票、日志和标注。"""

    @classmethod
    def setUpTestData(cls):
        """模型和知识库均为测试用户所有，模型请求在测试中替换为本地迭代器。"""
        call_command('init_model_providers', verbosity=0)
        cls.owner = make_existing_user('chatowner', 'chatowner@example.com', 'test-password')
        cls.model = Model.objects.create(
            user=cls.owner, name='问答模型', model_name='gpt-4-0613', provider=providers.AZURE, credential=''
        )
        cls.app = Application.objects.create(name='知识助手', user=cls.owner, model=cls.model, dialogue_number=3)
        cls.url = f'{ROOT}/{cls.app.pk}/chat'

    def setUp(self):
        """为每条测试构建独立的认证凭证。"""
        self.auth = f'{settings.JWT_AUTH_HEADER_PREFIX} {issue_token(self.owner)}'
        self.client.credentials(HTTP_AUTHORIZATION=self.auth)

    def ask(self, chat_id, question):
        """消费整个响应，确保问答迭代器已完成数据写入。"""
        response = self.client.post(
            f'{ROOT}/chat_message/{chat_id}', {'message': question}, format='json', HTTP_ACCEPT='text/event-stream'
        )
        self.assertTrue(response.streaming)
        self.assertIn('text/event-stream', response['Content-Type'])
        events = [parse_event(chunk) for chunk in response.streaming_content]
        self.assertTrue(events[-1]['is_end'])
        self.assertEqual({event['chat_id'] for event in events}, {chat_id})
        self.assertEqual(len({event['id'] for event in events}), 1)
        return events

    def test_invalid_chat_inputs(self):
        """筛选、提问、反馈、标注均应先校验，错误入参不能写入对话或段落。"""
        dataset = Dataset.objects.create(user=self.owner, name='知识库')
        document = Document.objects.create(dataset=dataset, name='手册')
        chat = Chat.objects.create(application=self.app, abstract='摘要', participant='owner')
        record = ChatRecord.objects.create(chat=chat, index=0, problem_text='提问', answer_text='回答')
        base = f'{self.url}/{chat.pk}/chat_record/{record.pk}'
        mark = f'{base}/dataset/{dataset.pk}/document_id/{document.pk}/improve'
        for method, url, payload in [
            ('get', self.url, {'abstract': '文' * 257}),
            ('get', self.url + '/1/20', {'history_day': 0}),
            ('post', f'{ROOT}/chat_message/{chat.pk}', {'message': '  '}),
            ('post', f'{ROOT}/chat_message/{chat.pk}', {'message': '问' * 102401}),
            ('put', base + '/vote', {'vote_status': '2'}),
            ('put', mark, {'content': '文' * 102401}),
            ('put', mark, {'title': '题' * 257, 'content': '修订'}),
        ]:
            with self.subTest(method=method, url=url, fields=list(payload)):
                result = getattr(self.client, method)(url, payload, format='json')
                self.assertEqual(result.status_code, 400)
        record.refresh_from_db()
        self.assertEqual(record.vote_status, '-1')
        self.assertFalse(Paragraph.objects.exists())

    @patch('apps.setting.providers.HTTPSConnection')
    def test_qianfan_chat(self, connection):
        """千帆使用配置中的模型 ID 和密钥，日志只保存最终回答。"""
        self.model.provider = providers.WENXIN
        self.model.model_name = 'chat-model'
        self.model.credential = providers.encrypt({'api_key': 'new-key'})
        self.model.save()
        chat_id = self.client.get(self.url + '/open').json()['data']

        response = BytesIO(
            b'data: {"choices":[{"delta":{"reasoning_content":"thought"}}]}\n'
            b'data: {"choices":[{"delta":{"content":"answer"}}]}\n\ndata: [DONE]\n'
        )
        response.status = 200
        connection.return_value.getresponse.return_value = response
        with patch.object(providers, 'check_model', wraps=providers.check_model) as check:
            events = self.ask(chat_id, '提问')
        check.assert_called_once_with(self.model)
        self.assertEqual([event['content'] for event in events], ['answer', ''])
        self.assertEqual(ChatRecord.objects.get().answer_text, 'answer')
        method, path, body, headers = connection.return_value.request.call_args.args
        self.assertEqual((method, path), ('POST', '/v2/chat/completions'))
        self.assertEqual(json.loads(body)['model'], self.model.model_name)
        self.assertEqual(headers['Authorization'], 'Bearer new-key')

    def test_disabled_provider_blocks_open_chat(self):
        """会话建立后停用供应商，下一轮应在开始流式响应前拒绝调用。"""
        chat_id = self.client.get(self.url + '/open').json()['data']
        ModelProvider.objects.filter(pk=self.model.provider).update(is_active=False)
        with patch.object(providers, 'chat') as chat:
            result = self.client.post(f'{ROOT}/chat_message/{chat_id}', {'message': '提问'}, format='json')
        self.assertEqual(result.status_code, 400)
        self.assertFalse(result.streaming)
        chat.assert_not_called()

    @patch('apps.application.chat.providers.chat', return_value=['欢迎', '使用'])
    def test_stream_history_and_delete(self, provider):
        """连续问题使用已完成的上下文，明细 ID 与流中返回的 ID 相同。"""
        chat_id = self.client.get(self.url + '/open').json()['data']
        self.assertFalse(Chat.objects.exists())
        first = self.ask(chat_id, '如何开始？')
        self.assertEqual([part['content'] for part in first], ['欢迎', '使用', ''])
        self.assertFalse(first[0]['is_end'])
        self.ask(chat_id, '下一步？')
        self.assertEqual(
            provider.call_args.args[1],
            [
                {'role': 'user', 'content': '如何开始？'},
                {'role': 'assistant', 'content': '欢迎使用'},
                {'role': 'user', 'content': '下一步？'},
            ],
        )
        logs = self.client.get(self.url + '/1/5', {'abstract': '开始', 'history_day': 1}).json()['data']
        self.assertEqual(logs['records'][0]['chat_record_count'], 2)
        self.assertEqual(self.client.get(self.url, {'abstract': '无关'}).json()['data'], [])
        url = f'{self.url}/{chat_id}'
        records = self.client.get(url + '/chat_record/').json()['data']
        self.assertEqual(records[0]['id'], first[-1]['id'])
        self.assertEqual(records[0]['answer_text'], '欢迎使用')
        self.assertGreater(records[1]['message_tokens'], 0)
        self.assertEqual(self.client.get(url + '/chat_record/2/1').json()['data']['records'], records[1:])
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.assertFalse(ChatRecord.objects.exists())
        self.assertEqual(self.client.post(f'{ROOT}/chat_message/{chat_id}', {'message': '继续'}).status_code, 404)

    @patch('apps.application.chat.providers.chat', return_value=['答复'])
    def test_active_chat_follows_dialogue_setting(self, provider):
        """正式会话跟随应用开关，关闭期间的问答不能在重新开启后回流。"""
        chat_id = self.client.get(self.url + '/open').json()['data']
        self.ask(chat_id, '第一问')
        url = f'{ROOT}/{self.app.pk}'
        for enabled, question in [(False, '关闭时'), (True, '开启后')]:
            response = self.client.put(url, {'multiple_rounds_dialogue': enabled}, format='json')
            self.assertEqual(response.status_code, 200)
            self.ask(chat_id, question)
            self.assertEqual(provider.call_args.args[1], [{'role': 'user', 'content': question}])
        self.ask(chat_id, '再次追问')
        self.assertEqual([part['content'] for part in provider.call_args.args[1]], ['开启后', '答复', '再次追问'])
        self.assertEqual(ChatRecord.objects.count(), 4)

    @patch('apps.application.chat.providers.chat', return_value=['预览回答'])
    def test_preview_excludes_logs(self, provider):
        """预览不保存日志，后续模型停用会阻止继续请求。"""
        data = {'model_id': str(self.model.pk), 'multiple_rounds_dialogue': False}
        chat_id = self.client.post(ROOT + '/chat/open', data, format='json').json()['data']
        self.assertEqual(self.ask(chat_id, '试试')[0]['content'], '预览回答')
        self.assertFalse(Chat.objects.exists())
        self.model.is_active = False
        self.model.save()
        self.assertEqual(self.client.post(f'{ROOT}/chat_message/{chat_id}', {'message': '继续'}).status_code, 400)
        provider.assert_called_once()

    @patch('apps.application.chat.providers.chat', side_effect=RuntimeError('模型连接中断'))
    def test_failed_turn_can_retry(self, provider):
        """上游故障通过结束事件通知，不保留失败轮次或阻止后续请求。"""
        chat_id = self.client.get(self.url + '/open').json()['data']
        with self.assertLogs('apps.application.chat', level='ERROR'):
            failed = self.ask(chat_id, '试试')
        self.assertIn('error', failed[-1])
        self.assertFalse(Chat.objects.exists())
        provider.side_effect = None
        provider.return_value = ['继续回答']
        self.ask(chat_id, '再试')
        self.assertEqual(ChatRecord.objects.get().answer_text, '继续回答')

    @patch('apps.application.chat.search')
    def test_source_vote_improve_and_repeat(self, search):
        """模型移除后保留原文问答能力，投票和标注更新知识库及日志。"""
        dataset = Dataset.objects.create(user=self.owner, name='知识库')
        document = Document.objects.create(dataset=dataset, name='手册')
        paragraph = Paragraph.objects.create(dataset=dataset, document=document, title='说明', content='原文')
        self.app.datasets.add(dataset)
        self.model.delete()
        search.return_value = [
            {
                'dataset_id': str(dataset.pk),
                'paragraph_id': str(paragraph.pk),
                'content': paragraph.content,
                'source_type': '1',
                'source_id': str(paragraph.pk),
            }
        ]
        chat_id = self.client.get(self.url + '/open').json()['data']
        result = self.ask(chat_id, '说明')[-1]
        self.assertEqual(result['content'], paragraph.content)
        self.assertTrue(result['operate'])
        record = f'{self.url}/{chat_id}/chat_record/' + result['id']
        vote = record + '/vote'
        self.assertEqual(self.client.put(vote, {'vote_status': '0'}).status_code, 200)
        self.assertEqual(self.client.put(vote, {'vote_status': '1'}).status_code, 400)
        paragraph.refresh_from_db()
        self.assertEqual((paragraph.hit_num, paragraph.star_num), (1, 1))
        self.client.put(vote, {'vote_status': '-1'})
        self.client.put(vote, {'vote_status': '1'})
        paragraph.refresh_from_db()
        self.assertEqual((paragraph.star_num, paragraph.trample_num), (0, 1))
        # 标注调用真实的段落创建流程，关联原提问，保留原始答案。
        edit = f'{record}/dataset/{dataset.pk}/document_id/{document.pk}/improve'
        improved = self.client.put(edit, {'title': '新说明', 'content': '手工修订'}).json()['data']
        paragraphs = self.client.get(record + '/improve').json()['data']
        self.assertEqual(improved['improve_paragraph_id_list'], [paragraphs[0]['id']])
        self.assertEqual(paragraphs[0]['content'], '手工修订')
        self.assertEqual(improved['answer_text'], '原文')
        log = self.client.get(self.url).json()['data'][0]
        self.assertEqual((log['trample_num'], log['mark_sum']), (1, 1))
        search.return_value = []
        self.assertEqual(self.ask(chat_id, '说明')[-1]['content'], NO_ANSWER)
        self.assertEqual(search.call_args.args[-1], [str(paragraph.pk)])

    async def test_asgi_stream(self):
        """异步部署下流仍逐条传递，避免强制收集同步迭代器。"""
        headers = {'Authorization': self.auth}
        opened = await self.async_client.get(self.url + '/open', headers=headers)
        chat_id = opened.json()['data']
        with patch('apps.application.chat.providers.chat', return_value=['分', '片']):
            response = await self.async_client.post(
                f'{ROOT}/chat_message/{chat_id}', {'message': '测试'}, content_type='application/json', headers=headers
            )
            self.assertTrue(response.is_async)
            events = [parse_event(chunk) async for chunk in response.streaming_content]
        self.assertEqual([part['content'] for part in events], ['分', '片', ''])
        self.assertTrue(events[-1]['is_end'])
