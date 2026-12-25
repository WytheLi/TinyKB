"""验证 LogicFlow 节点图，并为每次执行批量解析当前可用的资源。"""

import json
from collections import defaultdict
from graphlib import CycleError
from graphlib import TopologicalSorter
from hashlib import sha256

from django.db.models import Exists
from django.db.models import OuterRef
from django.db.models import Subquery
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from apps.application.models import Application
from apps.application.models import WorkFlowVersion
from apps.dataset.models import Dataset
from apps.embedding.services import require_compatible
from apps.function_lib.mcp import selected
from apps.function_lib.models import FunctionLib
from apps.function_lib.runner import parse
from apps.function_lib.serializers import Field
from apps.function_lib.serializers import check_fields
from apps.setting import providers
from apps.setting.access import visible
from apps.setting.models import Model
from apps.setting.models import ModelProvider
from apps.setting.models import ProviderModel
from core.serializers import SimilarityField
from core.serializers import validated

SYSTEM_FIELDS = {'time', 'chat_id', 'history_context', 'start_time', 'chat_user_id', 'chat_user_type', 'chat_user'}
ATTACHMENTS = ('document', 'audio', 'image', 'other', 'video')
MODEL_TYPES = {'image-understand-node': 'IMAGE', 'image-generate-node': 'TTI'}
MODEL_FIELDS = {'reranker_model_id': 'RERANKER', 'tts_model_id': 'TTS', 'stt_model_id': 'STT'}
ALIASES = {
    'tool-node': 'function-node',
    'tool-lib-node': 'function-lib-node',
    'search-knowledge-node': 'search-dataset-node',
}
COMPARISONS = (
    'eq',
    'ne',
    'not_eq',
    'gt',
    'ge',
    'lt',
    'le',
    'contain',
    'not_contain',
    'is_null',
    'is_not_null',
    'is_true',
    'is_not_true',
    'len_eq',
    'len_gt',
    'len_ge',
    'len_lt',
    'len_le',
)


class Edge(serializers.Serializer):
    """连线端点必须引用当前画布节点。"""

    sourceNodeId = serializers.CharField(max_length=128)
    targetNodeId = serializers.CharField(max_length=128)
    sourceAnchorId = serializers.CharField(max_length=320, required=False, default='', allow_blank=True)


class InputOption(serializers.Serializer):
    """单选字段的展示文字与实际值。"""

    key = serializers.CharField(max_length=256)
    value = serializers.CharField(max_length=256)


class InputVariable(serializers.Serializer):
    """全局变量不能覆盖当前聊天标识或历史。"""

    field = serializers.RegexField(r'^[\w-]{1,64}$')
    label = serializers.CharField(max_length=256, allow_blank=True, required=False)
    attrs = serializers.DictField(required=False)
    required = serializers.BooleanField(default=False)
    default_value = serializers.JSONField(required=False, allow_null=True)
    input_type = serializers.CharField(default='TextInput', max_length=64)
    option_list = InputOption(many=True, required=False, allow_null=True, max_length=256)

    def to_internal_value(self, data):
        """兼容旧 API 变量以 variable 作为字段名的画布。"""
        if isinstance(data, dict) and 'variable' in data and 'field' not in data:
            data = {**data, 'field': data['variable']}
        return super().to_internal_value(data)

    def validate(self, attrs):
        """发布前检查下拉项和默认值，禁止发布无法填写的表单。"""
        if attrs['field'] in ('__proto__', 'constructor', 'prototype'):
            raise ValidationError('输入字段名无效')
        if attrs['input_type'] == 'PasswordInput' and attrs.get('default_value'):
            raise ValidationError('密码字段不能配置默认值')
        if attrs['input_type'] in ('SingleSelect', 'MultiSelect', 'RadioCard') and not attrs.get('option_list'):
            raise ValidationError('请配置选项')
        validate_form_value(attrs, attrs.get('default_value'))
        return attrs


def validate_form_value(field, value):
    """仅校验已填写的输入，必填规则与访问渠道由调用处处理。"""
    if value in (None, ''):
        return
    if field['input_type'] in ('SingleSelect', 'RadioCard', 'MultiSelect'):
        choice = serializers.ChoiceField(choices=[o['value'] for o in field['option_list']])
        if field['input_type'] == 'MultiSelect':
            choice = serializers.ListField(child=choice, max_length=256)
        choice.run_validation(value)
    elif field['input_type'] == 'SwitchInput':
        serializers.BooleanField().run_validation(value)
    elif field['input_type'] == 'DatePicker':
        serializers.DateField(input_formats=['%Y-%m-%d']).run_validation(value)


def mcp_config(value):
    """发布和执行前均校验管理端登记的 MCP 服务，计划中不保留连接密钥。"""
    return {name: {} for name in selected(value)}


class ReasoningSettings(serializers.Serializer):
    """节点独立控制推理内容的展示和自定义分隔符。"""

    reasoning_content_enable = serializers.BooleanField(default=False)
    reasoning_content_start = serializers.CharField(max_length=128, default='<think>')
    reasoning_content_end = serializers.CharField(max_length=128, default='</think>')


class ModelNode(serializers.Serializer):
    """模型提示词和历史轮次。"""

    model_id = serializers.UUIDField()
    system = serializers.CharField(max_length=102400, required=False, allow_null=True, allow_blank=True)
    prompt = serializers.CharField(max_length=102400)
    dialogue_number = serializers.IntegerField(min_value=0, max_value=100, default=0)
    model_params_setting = serializers.DictField(required=False, allow_null=True)
    model_setting = ReasoningSettings(required=False, default=dict)
    dialogue_type = serializers.ChoiceField(choices=('NODE', 'WORKFLOW'), default='WORKFLOW')
    mcp_enable = serializers.BooleanField(default=False)
    mcp_servers = serializers.JSONField(required=False, allow_null=True)

    def validate(self, attrs):
        """关闭工具调用时忽略上一次保存的配置。"""
        if attrs['mcp_enable']:
            attrs['mcp_servers'] = mcp_config(attrs.get('mcp_servers'))
        return attrs


class SearchSettings(serializers.Serializer):
    """检索和重排共用候选条数、分值、上下文预算。"""

    top_n = serializers.IntegerField(min_value=1, max_value=100, default=3)
    similarity = SimilarityField(max_value=2, default=0)
    max_paragraph_char_number = serializers.IntegerField(min_value=1, max_value=102400, default=5000)
    search_mode = serializers.ChoiceField(choices=['embedding', 'keywords', 'blend'], default='embedding')


class Address(serializers.ListField):
    """上游节点编号、字段名及可选子属性。"""

    def __init__(self, **kwargs):
        """限制变量引用深度。"""
        super().__init__(child=serializers.CharField(max_length=128), min_length=2, max_length=10, **kwargs)


class SearchNode(serializers.Serializer):
    """支持一次检索多个采用同一向量模型的知识库。"""

    dataset_id_list = serializers.ListField(child=serializers.UUIDField(), allow_empty=False, max_length=100)
    dataset_setting = SearchSettings()
    show_knowledge = serializers.BooleanField(default=True)
    question_reference_address = Address()


class RankNode(serializers.Serializer):
    """将多路召回结果交给重排模型。"""

    reranker_model_id = serializers.UUIDField()
    reranker_setting = SearchSettings()
    show_knowledge = serializers.BooleanField(default=False)
    reranker_reference_list = serializers.ListField(child=Address(), allow_empty=False, max_length=100)
    question_reference_address = Address()


class Condition(serializers.Serializer):
    """比较器和目标值由固定枚举定义。"""

    field = Address()
    compare = serializers.ChoiceField(choices=COMPARISONS)
    value = serializers.JSONField(required=False, allow_null=True)


class Branch(serializers.Serializer):
    """条件按画布定义顺序匹配。"""

    id = serializers.CharField(max_length=128)
    type = serializers.CharField(max_length=64, default='IF')
    condition = serializers.ChoiceField(choices=['and', 'or', 'AND', 'OR'], default='and')
    conditions = Condition(many=True, default=list, max_length=64)


class ConditionNode(serializers.Serializer):
    """条件分支按端口 ID 路由。"""

    branch = Branch(many=True, allow_empty=False, max_length=64)


class Binding(serializers.Serializer):
    """函数库参数仅绑定值，类型取自已保存定义。"""

    name = serializers.CharField(max_length=64)
    value = serializers.JSONField(required=False, allow_null=True)


class InlineField(Field):
    """内联函数参数还需设置具体值或变量引用。"""

    value = serializers.JSONField(required=False, allow_null=True)


class ScriptNode(serializers.Serializer):
    """内联函数使用与函数库一致的解释器。"""

    code = serializers.CharField(max_length=102400, trim_whitespace=False)
    input_field_list = InlineField(many=True, max_length=64, default=list)


class LibraryNode(serializers.Serializer):
    """函数库引用在执行前再次校验可见范围。"""

    function_lib_id = serializers.UUIDField()
    input_field_list = Binding(many=True, max_length=64, default=list)


class ReplyNode(serializers.Serializer):
    """支持固定内容、插值模板和字段引用。"""

    reply_type = serializers.ChoiceField(choices=('text', 'content', 'referencing'), default='text')
    content = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=102400)
    fields = serializers.ListField(required=False, allow_null=True, max_length=10)

    def validate(self, attrs):
        """引用模式必须提供路径，模板模式需要非空内容。"""
        if attrs['reply_type'] == 'referencing':
            attrs['fields'] = Address().run_validation(attrs.get('fields'))
        elif not attrs.get('content'):
            raise ValidationError('回复内容不能为空')
        return attrs


class FormNode(serializers.Serializer):
    """交互表单的字段只由发布者声明，访客只能提交值。"""

    form_field_list = InputVariable(many=True, allow_empty=False, max_length=64)
    form_content_format = serializers.CharField(max_length=10240, default='{{form}}')

    def validate_form_field_list(self, fields):
        """节点状态和系统字段不允许被表单覆盖。"""
        names = {field['field'] for field in fields}
        reserved = {'type', 'index', 'status', 'run_time', 'result', 'branch_id', 'is_submit', 'form_data'}
        if len(names) != len(fields) or names.intersection(reserved):
            raise ValidationError('表单字段重复或使用了保留名称')
        return fields


class Assignment(serializers.Serializer):
    """修改全局变量，支持固定文本、数值、JSON 和上游引用。"""

    fields = Address()
    source = serializers.ChoiceField(choices=('reference', 'custom'))
    type = serializers.ChoiceField(
        choices=('string', 'json', 'num', 'number', 'boolean', 'int', 'float'), default='string'
    )
    value = serializers.JSONField(required=False, allow_null=True)
    reference = serializers.ListField(required=False, allow_null=True)

    def validate(self, attrs):
        """固定值在发布时转换，引用仅在执行时取值。"""
        if attrs['source'] == 'reference':
            attrs['reference'] = Address().run_validation(attrs.get('reference'))
            return attrs
        kind = attrs['type']
        value = attrs.get('value')
        if kind == 'json':
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except ValueError as exc:
                    raise ValidationError('变量赋值需要有效的 JSON') from exc
            if not isinstance(value, (list, dict)):
                raise ValidationError('JSON 变量必须为对象或数组')
            attrs['value'] = value
        else:
            converter = {
                'string': serializers.CharField(allow_blank=True, trim_whitespace=False),
                'boolean': serializers.BooleanField(),
                'int': serializers.IntegerField(),
            }.get(kind, serializers.FloatField())
            attrs['value'] = converter.run_validation(value)
        return attrs


class AssignNode(serializers.Serializer):
    """按配置顺序赋值。"""

    variable_list = Assignment(many=True, allow_empty=False, max_length=64)


class AppInput(serializers.Serializer):
    """将上游变量传递给子应用声明的表单或 API 参数。"""

    field = serializers.CharField(max_length=64, required=False)
    variable = serializers.CharField(max_length=64, required=False)
    value = serializers.ListField(default=list, allow_null=True)

    def validate(self, attrs):
        """未绑定的参数交给子应用使用自身默认值。"""
        attrs['field'] = attrs.get('field') or attrs.get('variable')
        if not attrs['field']:
            raise ValidationError('请指定子应用的参数名')
        if attrs['value']:
            attrs['value'] = Address().run_validation(attrs['value'])
        return attrs


class ApplicationNode(serializers.Serializer):
    """子应用只接受显式传递的消息、附件和输入字段。"""

    application_id = serializers.UUIDField()
    question_reference_address = Address()
    api_input_field_list = AppInput(many=True, max_length=64, default=list)
    user_input_field_list = AppInput(many=True, max_length=64, default=list)
    image_list = serializers.ListField(default=list)
    document_list = serializers.ListField(default=list)
    audio_list = serializers.ListField(default=list)


class DocumentNode(serializers.Serializer):
    """读取已通过会话归属校验的文档内容。"""

    document_list = Address()


class TranscriptionNode(serializers.Serializer):
    """识别当前对话绑定的音频。"""

    stt_model_id = serializers.UUIDField()
    audio_list = Address()


class SpeechNode(serializers.Serializer):
    """按给定模型和参数合成上游文本。"""

    tts_model_id = serializers.UUIDField()
    content_list = Address()
    model_params_setting = serializers.DictField(default=dict)


class VisionNode(ModelNode):
    """允许指定来自开始节点或图片生成节点的图片。"""

    image_list = Address(default=lambda: ['start-node', 'image'])


class ImageNode(serializers.Serializer):
    """正向和反向提示词均允许引用上游变量。"""

    model_id = serializers.UUIDField()
    prompt = serializers.CharField(max_length=102400)
    negative_prompt = serializers.CharField(default='', allow_blank=True, allow_null=True, max_length=102400)
    model_params_setting = serializers.DictField(default=dict)
    dialogue_number = serializers.IntegerField(min_value=0, max_value=100, default=0)
    dialogue_type = serializers.ChoiceField(choices=('NODE', 'WORKFLOW'), default='NODE')


class McpNode(serializers.Serializer):
    """MCP 工具只能使用所选服务，参数运行时再展开。"""

    mcp_servers = serializers.JSONField()
    mcp_server = serializers.CharField(max_length=128)
    mcp_tool = serializers.CharField(max_length=128)
    tool_params = serializers.DictField(default=dict)

    def validate(self, attrs):
        """限制执行器只能访问单个已声明的 MCP 服务。"""
        servers = mcp_config(attrs['mcp_servers'])
        name = attrs['mcp_server']
        if name not in servers:
            raise ValidationError('请选择可用的 MCP 服务')
        attrs['mcp_servers'] = {name: servers[name]}
        return attrs


SCHEMAS = {
    'ai-chat-node': ModelNode,
    'question-node': ModelNode,
    'search-dataset-node': SearchNode,
    'reranker-node': RankNode,
    'condition-node': ConditionNode,
    'function-node': ScriptNode,
    'function-lib-node': LibraryNode,
    'reply-node': ReplyNode,
    'form-node': FormNode,
    'variable-assign-node': AssignNode,
    'application-node': ApplicationNode,
    'document-extract-node': DocumentNode,
    'image-understand-node': VisionNode,
    'image-generate-node': ImageNode,
    'speech-to-text-node': TranscriptionNode,
    'text-to-speech-node': SpeechNode,
    'mcp-node': McpNode,
}
KINDS = ('base-node', 'start-node', *SCHEMAS, *ALIASES)
TERMINAL = {
    'reply-node',
    'ai-chat-node',
    'function-node',
    'function-lib-node',
    'application-node',
    'image-understand-node',
    'image-generate-node',
    'speech-to-text-node',
    'text-to-speech-node',
    'mcp-node',
}


class Node(serializers.Serializer):
    """保留原始画布坐标与显示属性，服务端只解析运行所需字段。"""

    id = serializers.CharField(max_length=128)
    type = serializers.ChoiceField(choices=KINDS)
    properties = serializers.DictField(required=False, default=dict)


class Graph(serializers.Serializer):
    """限制一次对话可调度的节点与连线总数。"""

    nodes = Node(many=True, max_length=100)
    edges = Edge(many=True, max_length=400)


def validate_structure(graph, *, draft=False):
    """草稿允许空画布，仍限制大小并拒绝重复编号或悬空连线。"""
    if draft and not graph:
        return
    if len(json.dumps(graph, ensure_ascii=False)) > 2000000:
        raise ValidationError('工作流配置过大')
    parsed = validated(Graph, graph)
    ids = {node['id'] for node in parsed['nodes']}
    if len(ids) != len(parsed['nodes']) or ids.intersection({'global', 'search_step', 'chat_step', 'problem_padding'}):
        raise ValidationError('节点编号重复或保留')
    if any(edge['sourceNodeId'] not in ids or edge['targetNodeId'] not in ids for edge in parsed['edges']):
        raise ValidationError('工作流包含无效连线')
    return parsed


def base_properties(graph):
    """从配置节点读取表单和应用信息，避免把整张流程图发给访客。"""
    return next((n.get('properties', {}) for n in graph.get('nodes', []) if n.get('type') == 'base-node'), {})


class Plan:
    """发布、预览和实际执行共用同一套结构和权限校验。"""

    def __init__(self, graph, owner, actor=None, *, application_id=None, parents=()):
        """构造拓扑层级并批量装载模型、函数和知识库。"""
        parsed = validate_structure(graph)
        self.path = (*parents, str(application_id)) if application_id else parents
        self.revision = sha256(json.dumps(graph, sort_keys=True).encode()).hexdigest()
        self.nodes = {n['id']: n for n in parsed['nodes'] if n['type'] != 'base-node'}
        self.base = base_properties(graph)
        if len(parsed['nodes']) - len(self.nodes) > 1:
            raise ValidationError('只能有一个基本信息节点')
        self.incoming = defaultdict(list)
        self.outgoing = defaultdict(list)
        self.names = {}
        self.start = None
        self.variables = {}
        for group in ('user_input_field_list', 'api_input_field_list', 'input_field_list'):
            fields = validated(InputVariable, self.base.get(group) or [], many=True)
            for f in fields:
                name = f['field']
                if name in self.variables or name in SYSTEM_FIELDS:
                    raise ValidationError('输入变量重复或使用了保留名称')
                self.variables[name] = (group, f)
        for edge in parsed['edges']:
            source, target = edge['sourceNodeId'], edge['targetNodeId']
            if source not in self.nodes or target not in self.nodes:
                raise ValidationError('基本信息节点不能连接到运行流程')
            self.incoming[target].append(edge)
            self.outgoing[source].append(edge)
        for key, node in self.nodes.items():
            self.validate_node(key, node)
        if self.start is None or len(self.nodes) < 2:
            raise ValidationError('需要开始节点和回答节点')
        self.layers = self.topological_layers()
        self.load_resources(owner, actor)
        self.validate_references()

    def references(self, node):
        """仅解析显式引用，普通数组和字典形参保留原值。"""
        data = node['data']
        if 'question_reference_address' in data:
            yield data['question_reference_address']
        for name in ('image_list', 'document_list', 'audio_list', 'content_list'):
            if data.get(name):
                yield Address().run_validation(data[name])
        for group in ('user_input_field_list', 'api_input_field_list'):
            for item in data.get(group, []):
                if item['value']:
                    yield item['value']
        for assignment in data.get('variable_list', []):
            target = assignment['fields']
            if len(target) != 2 or target[0] != 'global' or target[1] not in self.variables:
                raise ValidationError('请指定已声明的全局变量')
            if assignment['source'] == 'reference':
                yield assignment['reference']
        yield from data.get('reranker_reference_list', [])
        if data.get('reply_type') == 'referencing':
            yield data['fields']
        for branch in data.get('branch', []):
            for condition in branch['conditions']:
                yield condition['field']
        if 'input_field_list' in data:
            fields = check_fields(data['input_field_list'])
            script = self.functions.get(data.get('function_lib_id'))
            declared = script.input_field_list if script else fields
            values = {field['name']: field.get('value') for field in fields}
            if values.keys() - {field['name'] for field in declared}:
                raise ValidationError('函数参数已变更，请重新绑定')
            for field in declared:
                value = values.get(field['name'])
                if value in (None, '', []):
                    if field.get('is_required') and (value != [] or field.get('source') == 'reference'):
                        raise ValidationError('请绑定必填函数参数')
                elif field.get('source') == 'reference':
                    yield Address().run_validation(value)

    def validate_references(self):
        """逐层归并可达上游，阻止错误引用下游或并行分支导致空答案。"""
        ancestors = {}
        for layer in self.layers:
            for key in layer:
                parents = {edge['sourceNodeId'] for edge in self.incoming[key]}
                ancestors[key] = parents.union(*(ancestors[parent] for parent in parents))
                for name, field, *_ in self.references(self.nodes[key]):
                    if name in ('global', '全局变量'):
                        if field not in self.variables and field not in SYSTEM_FIELDS:
                            raise ValidationError(f'未定义全局变量 {field}')
                    elif (name if name in self.nodes else self.names.get(name)) not in ancestors[key]:
                        raise ValidationError(f'{name} 不是当前节点的上游')

    def validate_node(self, key, node):
        """执行前检查起点、终点、分支出口和每种节点的参数。"""
        kind = node['kind'] = ALIASES.get(node['type'], node['type'])
        props = node['properties']
        name = props.get('stepName') or key
        if not isinstance(name, str) or name in self.names or name == '全局变量':
            raise ValidationError('节点名称重复或无效')
        self.names[name] = key
        raw = props.get('node_data') or {}
        if not isinstance(raw, dict):
            raise ValidationError('无效节点参数')
        # 旧工作流保留已发布字段，新工具库和知识库节点映射到同一套运行逻辑。
        if node['type'] == 'tool-lib-node':
            raw = {**raw, 'function_lib_id': raw.get('tool_lib_id') or raw.get('function_lib_id')}
        elif node['type'] == 'search-knowledge-node':
            raw = {
                **raw,
                'dataset_id_list': raw.get('knowledge_id_list') or raw.get('dataset_id_list'),
                'dataset_setting': raw.get('knowledge_setting') or raw.get('dataset_setting'),
                'show_knowledge': raw.get('show_knowledge', False),
            }
        if kind == 'image-understand-node' and not raw.get('image_list'):
            start = next((pk for pk, n in self.nodes.items() if n['type'] == 'start-node'), 'start-node')
            raw = {**raw, 'image_list': [start, 'image']}
        node['join'] = serializers.ChoiceField(choices=('AND', 'OR')).run_validation(props.get('condition', 'OR'))
        if kind == 'start-node':
            if self.start or self.incoming[key]:
                raise ValidationError('流程必须使用唯一且没有上游的开始节点')
            self.start = key
        elif not self.incoming[key]:
            raise ValidationError(f'{name} 没有上游节点')
        node['name'] = name
        node['data'] = validated(SCHEMAS[kind], raw) if kind in SCHEMAS else {}
        node['output'] = serializers.BooleanField().run_validation(raw.get('is_result', not self.outgoing[key]))
        if kind == 'function-node':
            parse(node['data']['code'])
        if kind == 'condition-node':
            ports = {key + '_' + branch['id'] + '_right' for branch in node['data']['branch']}
            if len(ports) != len(node['data']['branch']) or ports != {e['sourceAnchorId'] for e in self.outgoing[key]}:
                raise ValidationError(f'{name} 分支端口需要逐个连接')
        if not self.outgoing[key]:
            if kind not in TERMINAL:
                raise ValidationError(f'{name} 缺少下游回答节点')
            node['output'] = True

    def topological_layers(self):
        """先验证整张图无环，再按依赖关系分层，每个节点最多执行一次。"""
        sorter = TopologicalSorter({key: {e['sourceNodeId'] for e in self.incoming[key]} for key in self.nodes})
        try:
            sorter.prepare()
        except CycleError as exc:
            raise ValidationError('工作流不能包含循环连线') from exc
        layers = []
        while sorter.is_active():
            keys = sorter.get_ready()
            layers.append(keys)
            sorter.done(*keys)
        return layers

    def load_resources(self, owner, actor):
        """在同一批查询中核对绑定资源，编辑其他人的应用还需操作者本人的使用权。"""
        models = set()
        apps = set()
        functions = set()
        datasets = set()
        for node in self.nodes.values():
            data = node['data']
            models.update(data[key] for key in ('model_id', *MODEL_FIELDS) if key in data)
            if 'application_id' in data:
                apps.add(data['application_id'])
            if 'function_lib_id' in data:
                functions.add(data['function_lib_id'])
            datasets.update(data.get('dataset_id_list', []))
        # 一次查询同时校验所有节点模型的可用性，避免按节点查询模型目录。
        enabled = ModelProvider.objects.filter(pk=OuterRef('provider'), is_active=True)
        retired = ProviderModel.objects.filter(
            provider_id=OuterRef('provider'),
            model_type=OuterRef('model_type'),
            model_name=OuterRef('model_name'),
            retired_at__lte=timezone.now(),
        )
        model_rows = visible(
            Model.objects.filter(Exists(enabled), ~Exists(retired), pk__in=models, is_active=True, status='SUCCESS'),
            owner,
            'MODEL',
        )
        sources = visible(Dataset.objects.filter(pk__in=datasets), owner, 'DATASET')
        scripts = FunctionLib.visible(owner).filter(pk__in=functions, is_active=True)
        children = visible(
            Application.objects.select_related('user').filter(pk__in=apps, user__is_active=True), owner, 'APPLICATION'
        )
        if actor and actor != owner:
            model_rows = visible(model_rows, actor, 'MODEL')
            sources = visible(sources, actor, 'DATASET')
            scripts = scripts.filter(pk__in=FunctionLib.visible(actor))
            children = visible(children, actor, 'APPLICATION')
        # 只读取最新发布快照，子应用管理员尚未保存或发布的变更不会泄露到父应用。
        latest = WorkFlowVersion.objects.filter(application_id=OuterRef('pk')).values('work_flow')[:1]
        self.apps = children.defer('work_flow').annotate(published_flow=Subquery(latest)).in_bulk()
        for app in self.apps.values():
            if str(app.pk) in self.path or len(self.path) >= 5:
                raise ValidationError('子应用不能循环调用，调用深度不能超过五层')
            if app.type == 'WORK_FLOW' and not app.published_flow:
                raise ValidationError('子应用尚未发布')
        self.models = model_rows.in_bulk()
        self.functions = scripts.in_bulk()
        rows = sources.only('id', 'embedding_mode_id').in_bulk()
        if (
            functions != self.functions.keys()
            or datasets != rows.keys()
            or models != self.models.keys()
            or apps != self.apps.keys()
        ):
            raise ValidationError('引用资源已停用、不存在或无使用权限')
        for node in self.nodes.values():
            data = node['data']
            for field, kind in {'model_id': MODEL_TYPES.get(node['kind'], 'LLM'), **MODEL_FIELDS}.items():
                if field in data:
                    model = self.models[data[field]]
                    if model.model_type != kind or kind not in providers.ADAPTER_FIELDS.get(model.provider, {}):
                        raise ValidationError('节点的模型类型不匹配')
                    if kind in ('LLM', 'IMAGE', 'TTI', 'TTS'):
                        providers.model_parameters(model, data.get('model_params_setting'))
            if 'dataset_id_list' in data:
                require_compatible([rows[pk] for pk in data['dataset_id_list']])
