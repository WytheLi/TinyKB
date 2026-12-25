"""验证工作流扩展节点和跨轮执行，模型及外部工具仅使用模拟调用。"""

from unittest.mock import patch
from uuid import uuid4

from django.core.management import call_command
from django.test import TestCase
from django.test import override_settings
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.application.flow.engine import Workflow
from apps.application.flow.engine import form_values
from apps.application.flow.graph import Plan
from apps.application.models import Application
from apps.application.models import WorkFlowVersion
from apps.application.tests.test_application import ROOT
from apps.application.tests.test_workflows import edge
from apps.application.tests.test_workflows import example
from apps.application.tests.test_workflows import node
from apps.setting import endpoints
from apps.setting.models import Model
from apps.users.tests.fixtures import make_existing_user


def series(*steps):
    """生成顺序执行的工作流，节点名与引用 ID 一致。"""
    graph = example()
    graph['nodes'] = graph['nodes'][:2] + list(steps)
    ids = [item['id'] for item in graph['nodes'][1:]]
    graph['edges'] = [edge(a, b) for a, b in zip(ids, ids[1:])]
    return graph


def collect():
    """创建带有必填项和布尔值的中途表单。"""
    return node(
        '登记',
        'form',
        form_content_format='请登记 {{开始.question}} {{form}}',
        form_field_list=[
            {'field': 'name', 'label': '姓名', 'required': True},
            {'field': 'agree', 'input_type': 'SwitchInput', 'default_value': False},
        ],
    )


class NodeTests(TestCase):
    """检查节点之间的数据流、发布权限和暂停状态隔离。"""

    @classmethod
    def setUpTestData(cls):
        """预登记模型协议，真实密钥和网络均不参与测试。"""
        cls.user = make_existing_user('nodes', 'nodes@example.org', 'pass1')
        call_command('init_model_providers', verbosity=0)

    def setUp(self):
        """每个测试独占一个内存会话。"""
        self.state = {'participant': 'guest:alice'}
        self.chat_id = str(uuid4())

    def answer(self, graph, **data):
        """同一会话的每一轮都重新编译工作流，模拟线上版本和权限变更。"""
        plan = Plan(graph, self.user)
        inputs = form_values(plan, {}, False, state=self.state, data=data)
        self.flow = Workflow(plan, self.chat_id, [], '原始问题', inputs, [], {}, state=self.state, data=data)
        return ''.join(self.flow.generate())

    def model(self, kind):
        """创建一条已就绪的模型资源。"""
        row = Model.objects.create(
            user=self.user, provider=endpoints.OPENAI, name=kind, model_type=kind, model_name=kind, credential=''
        )
        return str(row.pk)

    @patch('apps.application.flow.engine.runner.run', return_value='只执行一次')
    def test_form_continues_without_replaying_tools(self, run):
        """缺少必填值不能继续，恢复时复用上游结果且不能重放。"""
        graph = series(
            node('工具', 'tool', code='def main():\n    return 1'),
            collect(),
            node('输出', 'reply', content='{{登记.name}}/{{登记.agree}}/{{工具.result}}'),
        )
        self.assertEqual(self.answer(graph), '请登记 原始问题')
        self.assertEqual(self.flow.pending['node_id'], '登记')
        for invalid in ({'node_id': '伪造', 'node_data': {'name': '甲'}}, {'node_id': '登记', 'node_data': {}}):
            with self.assertRaises(ValidationError):
                self.answer(graph, **invalid)
        payload = {'node_id': '登记', 'node_data': {'name': '甲'}}
        self.assertEqual(self.answer(graph, **payload), '甲/false/只执行一次')
        run.assert_called_once()
        self.assertIsNone(self.flow.pending)
        with self.assertRaises(ValidationError):
            self.answer(graph, **payload)

    def test_published_revision_changed(self):
        """不同版本不能复用未提交的表单和已执行节点。"""
        graph = series(collect(), node('输出', 'reply', content='{{登记.name}}'))
        self.answer(graph)
        graph['nodes'][-1]['properties']['node_data']['content'] = '变化'
        with self.assertRaises(ValidationError):
            self.answer(graph, node_id='登记', node_data={'name': '测试'})

    def test_preview_collects_values_over_http(self):
        """调试会话必须通过同一会话令牌恢复，提交后不能重复执行。"""
        graph = series(collect(), node('输出', 'reply', content='{{开始.question}} / {{登记.name}}'))
        client = APIClient()
        client.force_authenticate(self.user)
        opened = client.post(ROOT + '/chat_workflow/open', {'work_flow': graph}, format='json')
        self.assertEqual(opened.status_code, 200, opened.content)
        url = ROOT + '/chat_message/' + opened.json()['data']
        first = client.post(url, {'message': '初始问题', 'stream': False}, format='json')
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(first.json()['data']['form']['node_id'], '登记')
        body = {'message': '已提交', 'stream': False, 'node_id': '登记', 'node_data': {'name': '小李'}}
        completed = client.post(url, body, format='json')
        self.assertEqual(completed.status_code, 200, completed.content)
        self.assertEqual(completed.json()['data']['content'], '初始问题 / 小李')
        self.assertEqual(client.post(url, body, format='json').status_code, 400)

    @patch('apps.setting.providers.chat', side_effect=[['首次回复'], ['再次回复']])
    def test_node_history_stays_within_the_node(self, respond):
        """节点记忆只包含自身的问题和回答，不混入同工作流其他节点。"""
        graph = series(
            node(
                '模型',
                'ai-chat',
                model_id=self.model('LLM'),
                dialogue_type='NODE',
                dialogue_number=1,
                prompt='节点问题',
            ),
            node('输出', 'reply', content='其他 {{模型.answer}}'),
        )
        self.assertEqual(self.answer(graph), '其他 首次回复')
        self.assertEqual(self.answer(graph), '其他 再次回复')
        self.assertEqual([m['content'] for m in respond.call_args.args[1]], ['节点问题', '首次回复', '节点问题'])

    @patch('apps.setting.providers.chat', return_value=['<re', 'ason>隐藏</re', 'ason>回答'])
    def test_reasoning_boundaries(self, respond):
        """标记可以跨分片，只有启用推理展示的节点输出推理字段。"""
        settings = {'reasoning_content_start': '<reason>', 'reasoning_content_end': '</reason>'}
        graph = series(node('模型', 'ai-chat', model_id=self.model('LLM'), prompt='问题', model_setting=settings))
        self.assertEqual(self.answer(graph), '回答')
        self.assertEqual(self.flow.details['模型']['reasoning_content'], '')
        settings['reasoning_content_enable'] = True
        self.assertEqual(self.answer(graph), '回答')
        self.assertEqual(self.flow.details['模型']['reasoning_content'], '隐藏')

    def test_form_password_not_implicitly_echoed(self):
        """导入画布设置了表单输出时，提交操作仍不能直接回显密码。"""
        form = node(
            '表单', 'form', form_field_list=[{'field': 'secret', 'input_type': 'PasswordInput'}], is_result=True
        )
        graph = series(form, node('完成', 'reply', content='收到'))
        self.answer(graph)
        self.assertEqual(self.answer(graph, node_id='表单', node_data={'secret': '敏感输入'}), '收到')
        self.assertNotIn('敏感输入', str(self.flow.details))

    @patch('apps.application.chat.simple_sources')
    @patch('apps.application.chat.answer_chunks', return_value=(['<thi', 'nk>内部信息</think>回答'], ''))
    def test_simple_application_uses_visible_answer(self, chunks, sources):
        """下游节点和访客只接收简易子应用返回的正式回答。"""
        app = Application.objects.create(user=self.user, name='简易子应用')
        graph = series(
            node('引用', 'application', application_id=str(app.pk), question_reference_address=['开始', 'question'])
        )
        sources.return_value = (
            None,
            [],
            {'rounds': 0, 'problem_optimization': False, 'dataset_setting': {}, 'model_setting': {}},
        )
        self.assertEqual(self.answer(graph), '回答')
        self.assertNotIn('内部信息', str(self.state))

    @override_settings(MCP_SERVERS={'test': {'url': 'https://example.org/mcp'}})
    def test_unregistered_mcp_server_rejected(self):
        """未认可的目标在网络请求前和工作流发布前均被拒绝。"""
        graph = series(
            node(
                '工具',
                'mcp',
                mcp_servers={'test': {'url': 'https://invalid.example'}},
                mcp_server='test',
                mcp_tool='sum',
            )
        )
        with self.assertRaises(ValidationError):
            self.answer(graph)

    def test_variables_and_boolean_branch(self):
        """按序赋值支持引用与类型，并禁止覆盖服务端会话标识。"""
        rules = [
            {'fields': ['global', 'flag'], 'source': 'custom', 'type': 'boolean', 'value': True},
            {'fields': ['global', 'value'], 'source': 'reference', 'reference': ['开始', 'question']},
        ]
        graph = series(
            node('改写', 'variable-assign', variable_list=rules),
            node(
                '选择',
                'condition',
                branch=[
                    {'id': 'yes', 'conditions': [{'field': ['global', 'flag'], 'compare': 'is_true'}]},
                    {'id': 'no', 'conditions': []},
                ],
            ),
        )
        graph['nodes'][0]['properties']['input_field_list'] = [{'variable': 'flag'}, {'variable': 'value'}]
        graph['nodes'].extend(
            [node('回答', 'reply', content='{{全局变量.value}}'), node('兜底', 'reply', content='跳过')]
        )
        graph['edges'].extend([edge('选择', '回答', 'yes'), edge('选择', '兜底', 'no')])
        self.assertEqual(self.answer(graph), '原始问题')
        rules[0]['fields'][1] = 'chat_id'
        with self.assertRaises(ValidationError):
            self.answer(graph)

    @override_settings(MCP_SERVERS={'registered': {'url': 'https://example.org/mcp'}})
    @patch('apps.function_lib.mcp.call_tool', return_value='工具结果')
    def test_mcp_structured_inputs(self, invoke):
        """工具参数允许变量引用和模板，未选服务不随请求发出。"""
        graph = series(
            node(
                '外部',
                'mcp',
                mcp_servers={'registered': {}},
                mcp_server='registered',
                mcp_tool='find',
                tool_params={'query': ['开始', 'question'], 'nested': {'q': '{{开始.question}}!'}, 'limit': 3},
            )
        )
        self.assertEqual(self.answer(graph), '工具结果')
        invoke.assert_called_once_with(
            {'registered': {}}, 'find', {'query': '原始问题', 'nested': {'q': '原始问题!'}, 'limit': 3}
        )

    def test_application_uses_published_graph_and_rechecks_access(self):
        """子流程只运行已发布版本，支持中断回传，拒绝当前应用及无权访问的应用。"""
        app = Application.objects.create(user=self.user, type='WORK_FLOW', name='子应用', work_flow=example('草稿'))
        graph = series(
            node('引用', 'application', application_id=str(app.pk), question_reference_address=['开始', 'question'])
        )
        with self.assertRaises(ValidationError):
            self.answer(graph)
        WorkFlowVersion.objects.create(
            application=app,
            name='发布',
            publish_user_name=self.user.username,
            work_flow=series(collect(), node('输出', 'reply', content='您好 {{登记.name}}')),
        )
        self.assertEqual(self.answer(graph), '请登记 原始问题')
        self.assertEqual(self.answer(graph, node_id='登记', node_data={'name': '乙'}), '您好 乙')
        with self.assertRaises(ValidationError):
            Plan(graph, self.user, application_id=app.pk)
        other = make_existing_user('outside', 'outside@example.org', 'pass1')
        with self.assertRaises(ValidationError):
            Plan(graph, other)

    def test_document_content_and_metadata(self):
        """文件正文由文档提取节点提供，开始节点详情中只有文件描述。"""
        graph = series(
            node('提取', 'document-extract', document_list=['开始', 'document']),
            node('输出', 'reply', content='{{提取.content}}'),
        )
        doc = {'name': '文档.txt', 'id': str(uuid4()), 'text': '正文', 'type': 'document'}
        self.assertEqual(self.answer(graph, document_list=[doc]), '### 文档.txt\n正文')
        self.assertNotIn('text', self.flow.details['开始']['document'][0])

    @patch('apps.setting.providers.chat', return_value=['模型回复'])
    @patch('apps.setting.providers.generate_image', return_value=['https://example.org/a.png'])
    def test_image_generation_and_vision(self, generate, respond):
        """图片输出可供视觉模型直接消费。"""
        graph = series(
            node('绘图', 'image-generate', model_id=self.model('TTI'), prompt='{{开始.question}}'),
            node(
                '识别',
                'image-understand',
                model_id=self.model('IMAGE'),
                image_list=['绘图', 'image_list'],
                prompt='内容',
            ),
        )
        self.assertEqual(self.answer(graph), '模型回复')
        self.assertEqual(generate.call_args.args[1], '原始问题')
        self.assertEqual(respond.call_args.args[1][-1]['content'][1]['image_url']['url'], 'https://example.org/a.png')

    @patch('apps.application.attachments.save_generated_file')
    @patch('apps.setting.providers.text_to_speech', return_value=b'audio')
    @patch('apps.setting.providers.speech_to_text', return_value='语音文本')
    def test_speech_conversion(self, transcribe, synthesize, save):
        """转写结果用于语音合成，执行日志不记录媒体数据。"""
        save.return_value = {'id': 'generated', 'name': 'a.mp3', 'url': '/api/a', 'type': 'audio'}
        graph = series(
            node('转写', 'speech-to-text', stt_model_id=self.model('STT'), audio_list=['开始', 'audio']),
            node('播放', 'text-to-speech', tts_model_id=self.model('TTS'), content_list=['转写', 'result']),
        )
        audio = {'id': str(uuid4()), 'name': 'a.mp3', 'type': 'audio', 'data_url': 'data:audio/mpeg;base64,YQ=='}
        self.assertEqual(self.answer(graph, audio_list=[audio]), '[播放语音](/api/a)')
        self.assertEqual(transcribe.call_args.args[1], b'a')
        self.assertEqual(synthesize.call_args.args[1], '语音文本')
        self.assertNotIn('data_url', str(self.flow.details))
