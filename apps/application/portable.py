"""应用配置包采用纯 JSON，导入只创建新资源，不执行文件里的对象或脚本。"""

import json

from django.db import transaction
from django.http import HttpResponse
from django.utils.http import content_disposition_header
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.renderers import JSONRenderer

from apps.function_lib.models import FunctionLib
from apps.function_lib.serializers import FunctionSerializer
from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import StandardResponseSerializer

from .authentication import application_for
from .flow.graph import validate_structure
from .serializers import ApplicationInput
from .serializers import ApplicationSerializer
from .services import save_application
from .views import ManagementView

VERSION = 'tinykb.application.v1'
TOOL_KEYS = ('function_lib_id', 'tool_lib_id', 'tool_id')

TOOL_FIELDS = ('name', 'desc', 'code', 'input_field_list', 'is_active', 'tool_type', 'label', 'init_field_list')
SECRET_KEYS = {
    'mcp_servers',
    'init_params',
    'credential',
    'api_key',
    'apikey',
    'headers',
    'authorization',
    'password',
    'secret_key',
    'access_token',
}


def remove_credentials(value):
    """递归清理内嵌节点、工具初始值和模型参数里的凭据，保留参数定义。"""
    if isinstance(value, list):
        for item in value:
            remove_credentials(item)
    elif isinstance(value, dict):
        name = value.get('field') or value.get('name') or value.get('variable')
        if value.get('input_type') == 'PasswordInput' or str(name).lower() in SECRET_KEYS:
            value.pop('default_value', None)
            value.pop('value', None)
        for key in list(value):
            if key.lower() in SECRET_KEYS:
                value.pop(key)
            else:
                remove_credentials(value[key])


def node_settings(graph):
    """只访问结构已校验的节点参数。"""
    for node in graph.get('nodes', []):
        data = (node.get('properties') or {}).get('node_data')
        if isinstance(data, dict):
            yield data


def detach(config):
    """移除原工作区绑定，导入者必须在本地重新选择模型、知识库和子应用。"""
    remove_credentials(config)
    for key in ('model_id', 'icon', 'folder_id', 'dataset_id_list', 'tts_model_id', 'stt_model_id'):
        config.pop(key, None)
    config.update(stt_model_enable=False, tts_model_enable=False)
    for data in node_settings(config.get('work_flow', {})):
        for key in ('dataset_id_list', 'knowledge_id_list'):
            if key in data:
                data[key] = []
        for key in (
            'model_id',
            'tts_model_id',
            'stt_model_id',
            'application_id',
            'rerank_model_id',
            'reranker_model_id',
        ):
            if key in data:
                data[key] = None
        for key in ('stt_model_enable', 'tts_model_enable', 'mcp_enable'):
            if key in data:
                data[key] = False


class ApplicationExport(ManagementView):
    """只打包应用配置和当前操作者有权查看的工具。"""

    @extend_schema(tags=['应用'], summary='导出应用配置', responses={200: OpenApiTypes.BINARY})
    def get(self, request, application_id):
        """密钥、历史记录、工具运行凭据等均排除在配置包之外。"""
        app = application_for(request, application_id, 'MANAGE')
        allowed = ApplicationInput().fields
        config = {key: value for key, value in ApplicationSerializer(app).data.items() if key in allowed}
        detach(config)
        ids = {str(data[key]) for data in node_settings(app.work_flow) for key in TOOL_KEYS if data.get(key)}
        if ids:
            ids = set(validated(ToolIds, {'ids': list(ids)})['ids'])
        functions = FunctionLib.visible(request.user).filter(pk__in=ids)
        fields = ('id', *TOOL_FIELDS)
        tools = [{k: row[k] for k in fields if k in row} for row in FunctionSerializer(functions, many=True).data]
        remove_credentials(tools)
        if len(tools) != len(ids):
            raise ValidationError('工作流中有无权导出的工具，请先移除引用')
        payload = JSONRenderer().render({'version': VERSION, 'application': config, 'tool_list': tools})
        response = HttpResponse(payload, content_type='application/octet-stream')
        response['Content-Disposition'] = content_disposition_header(True, app.name + '.mk')
        response['Cache-Control'] = 'no-store'
        return response


class ToolIds(serializers.Serializer):
    """导出未发布的草稿时，工具引用可能不完整。"""

    ids = serializers.ListField(child=serializers.UUIDField(), max_length=256)


class PackageFile(serializers.Serializer):
    """拒绝过大文件、未知版本和不可解析的数据。"""

    file = serializers.FileField()

    def validate_file(self, value):
        """只解析 JSON 配置，拒绝可执行序列化对象。"""
        if value.size > 8 * 1024 * 1024:
            raise ValidationError('配置包不能超过 8 MB')
        try:
            return validated(Package, json.loads(value.read().decode('utf-8-sig')))
        except (ValueError, RecursionError) as exc:
            raise ValidationError('请选择 TinyKB 导出的应用配置文件') from exc


class Package(serializers.Serializer):
    """可携带工作流引用的工具清单。"""

    version = serializers.ChoiceField(choices=[VERSION])
    application = ApplicationInput()
    tool_list = serializers.ListField(child=serializers.DictField(), max_length=256, default=list)


class ApplicationImport(ManagementView):
    """同一事务创建工具、应用和全新的访问凭证。"""

    parser_classes = [MultiPartParser]

    @extend_schema(tags=['应用'], summary='导入应用配置', request=PackageFile, responses=StandardResponseSerializer)
    @transaction.atomic
    def post(self, request):
        """工具以私有副本导入并映射新标识，绝不覆盖现有资源。"""
        package = validated(PackageFile, request.data)['file']
        config = package['application']
        graph = config.get('work_flow', {})
        validate_structure(graph, draft=True)
        detach(config)
        tools = package['tool_list']
        ids = validated(ToolIds, {'ids': [tool.get('id') for tool in tools]})['ids']
        if len(set(ids)) != len(ids):
            raise ValidationError('配置包工具编号重复')
        functions = []
        for tool in tools:
            payload = {key: tool[key] for key in TOOL_FIELDS if key in tool}
            remove_credentials(payload)
            data = validated(FunctionSerializer, payload)
            data.update(permission_type='PRIVATE', user=request.user, created_by=request.user)
            functions.append(FunctionLib(**data))
        mapping = {str(key): str(fn.pk) for key, fn in zip(ids, functions)}
        used = set()
        for node in node_settings(graph):
            for field in TOOL_KEYS:
                if node.get(field):
                    original = str(node[field])
                    if original not in mapping:
                        raise ValidationError('配置包缺少引用的工具')
                    used.add(original)
                    node[field] = mapping[original]
        if used != mapping.keys():
            raise ValidationError('配置包包含未引用的工具')
        FunctionLib.objects.bulk_create(functions)
        app = save_application(request.user, config)
        return StandardResponse(data=ApplicationSerializer(app).data)
