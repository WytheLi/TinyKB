"""工具库模板、可移植 JSON 包和工作流 MCP 工具发现。"""

import base64
import json
from io import BytesIO

from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from PIL import Image
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import ValidationError

from apps.application.authentication import application_for
from apps.setting.folders import FolderField
from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import StandardResponseSerializer

from . import mcp
from .models import FunctionLib
from .presets import TEMPLATES
from .serializers import FunctionSerializer
from .views import Library


class ToolUpload(serializers.Serializer):
    """只接收由工具库生成的可读 JSON 描述。"""

    file = serializers.FileField()
    folder_id = FolderField()

    def validate_file(self, file):
        """解析前限制体积，导入时不还原执行状态、所有者或凭据。"""
        if file.size > 1024 * 1024:
            raise ValidationError('工具文件不能超过 1 MB')
        try:
            package = json.load(file)
        except (ValueError, RecursionError):
            raise ValidationError('请选择有效的 JSON 工具文件') from None
        if not isinstance(package, dict) or package.get('version') != 1 or not isinstance(package.get('tool'), dict):
            raise ValidationError('工具版本或内容无效')
        return package['tool']


class InstallInput(serializers.Serializer):
    """安装内置模板时可指定名称和目录。"""

    name = serializers.CharField(required=False, max_length=64, allow_blank=True)
    folder_id = FolderField()


PORTABLE = ('name', 'desc', 'code', 'input_field_list', 'init_field_list', 'label')


def install(request, definition, options, *, template=None):
    """导入和安装一律创建全新的私有工具。"""
    data = {key: definition[key] for key in PORTABLE if key in definition}
    data.update(name=options.get('name') or data.get('name'), folder_id=options.get('folder_id'))
    form = FunctionSerializer(data=data, context={'user': request.user})
    form.is_valid(raise_exception=True)
    origin = {'template_id': template, 'tool_type': 'INTERNAL'} if template else {}
    form.save(user=request.user, created_by=request.user, updated_by=request.user, is_active=False, **origin)
    return StandardResponse(data=form.data)


class Templates(Library):
    """展示内置搜索和数据库工具。"""

    @extend_schema(tags=['工具库'], responses=StandardResponseSerializer)
    def get(self, request):
        """模板中仅包含启动参数的声明。"""
        return StandardResponse(data=TEMPLATES)


class InstallTool(Library):
    """把内置工具复制到当前用户的工作区。"""

    @extend_schema(tags=['工具库'], request=InstallInput, responses=StandardResponseSerializer)
    def post(self, request, function_lib_id):
        """内置工具默认停用，配置好沙箱和启动参数后再启用。"""
        data = validated(InstallInput, request.data)
        for item in TEMPLATES:
            if item['id'] == function_lib_id:
                return install(request, item, data, template=function_lib_id)
        raise NotFound('内置工具不存在')


class ImportTool(Library):
    """从文件创建工具。"""

    @extend_schema(tags=['工具库'], request=ToolUpload, responses=StandardResponseSerializer)
    def post(self, request):
        """上传不会执行代码。"""
        data = validated(ToolUpload, request.data)
        return install(request, data['file'], data)


class ExportTool(Library):
    """下载去除用户设置的工具定义。"""

    @extend_schema(tags=['工具库'], responses=dict)
    def get(self, request, function_lib_id):
        """导出依赖白名单，防止后续新增敏感字段时被意外包含。"""
        tool = get_object_or_404(FunctionLib.visible(request.user), pk=function_lib_id)
        package = {'version': 1, 'tool': {key: getattr(tool, key) for key in PORTABLE}}
        response = JsonResponse(package, json_dumps_params={'ensure_ascii': False})
        response['Content-Disposition'] = f'attachment; filename="tool-{tool.pk}.json"'
        return response


class ToolIconInput(serializers.Serializer):
    """只接收小型 PNG、WebP 或 JPEG 图标，拒绝可执行格式。"""

    file = serializers.FileField()

    def validate_file(self, file):
        """检查实际图片类型及像素大小，避免信任扩展名。"""
        if file.size > 128 * 1024:
            raise ValidationError('图标不得超过 128 KB')
        raw = file.read()
        try:
            with Image.open(BytesIO(raw)) as image:
                if image.format not in ('PNG', 'JPEG', 'WEBP') or max(image.size) > 1024:
                    raise ValidationError('请使用 1024 像素以内的 PNG、JPEG 或 WebP 图标')
                mime = Image.MIME[image.format]
                image.verify()
        except (OSError, ValueError, Image.DecompressionBombError):
            raise ValidationError('图片格式错误') from None
        return f'data:{mime};base64,' + base64.b64encode(raw).decode()


class ToolIcon(Library):
    """更新工具图标。"""

    @extend_schema(tags=['工具库'], request=ToolIconInput, responses=StandardResponseSerializer)
    def put(self, request, function_lib_id):
        """图标与记录一同删除，不留下独立的孤立附件。"""
        tool = get_object_or_404(FunctionLib, user=request.user, pk=function_lib_id)
        tool.icon = validated(ToolIconInput, request.data)['file']
        tool.updated_by = request.user
        tool.save(update_fields=['icon', 'updated_at', 'updated_by'])
        return StandardResponse(data=tool.icon)

    post = put


class MCPInput(serializers.Serializer):
    """指定应用使用的 MCP 服务列表。"""

    mcp_servers = serializers.JSONField()


class MCPTools(Library):
    """应用管理者可在编排时发现可用工具。"""

    @extend_schema(tags=['应用'], request=MCPInput, responses=StandardResponseSerializer)
    def post(self, request, application_id):
        """先鉴权，再连接预登记的服务。"""
        application_for(request, application_id, 'MANAGE')
        data = validated(MCPInput, request.data)
        return StandardResponse(data=mcp.list_tools(data['mcp_servers']))
