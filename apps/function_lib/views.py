"""函数库查询、维护和受控调试。"""

from django.db import transaction
from django.db.models import Exists
from django.db.models import OuterRef
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.views import APIView

from apps.setting.access import visible
from core.pagination import page
from core.permissions import WorkspacePermission
from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import PAGE_PARAMETERS
from core.swagger_schema import StandardResponseSerializer

from . import runner
from .models import FunctionLib
from .serializers import Code
from .serializers import Debug
from .serializers import FunctionSerializer
from .serializers import Query


def filtered(request):
    """只检索本人的私有函数及公开函数。"""
    # QueryDict 对未提交的复选框自动补 False，筛选接口需要区分未指定与明确停用。
    filters = validated(Query, request.query_params.dict())
    scope = filters.pop('scope', None)
    rows = FunctionLib.visible(request.user)
    if scope == 'INTERNAL':
        rows = rows.filter(tool_type='INTERNAL')
    elif scope:
        rows = rows.filter(permission_type='PUBLIC' if scope == 'SHARED' else 'PRIVATE')
    for name in ('name', 'desc', 'label'):
        if value := filters.pop(name, ''):
            rows = rows.filter(**{name + '__icontains': value})
    return with_management(rows.filter(**filters), request.user)


def with_management(rows, user):
    """详情与列表在同一条 SQL 内获取用户的管理权限。"""
    manageable = visible(FunctionLib.objects.filter(pk=OuterRef('pk')), user, 'TOOL', 'MANAGE')
    return rows.annotate(manageable=Exists(manageable))


class Library(APIView):
    """函数资源需要工作区用户身份。"""

    permission_classes = [WorkspacePermission]


class Functions(Library):
    """新建与查询函数。"""

    @extend_schema(
        tags=['函数库'], operation_id='function_list', parameters=[Query], responses=StandardResponseSerializer
    )
    def get(self, request):
        """提供当前可见的函数定义。"""
        return StandardResponse(data=FunctionSerializer(filtered(request), many=True).data)

    @extend_schema(tags=['函数库'], request=FunctionSerializer, responses=StandardResponseSerializer)
    def post(self, request):
        """复制操作按新建处理，所有者始终为当前用户。"""
        form = FunctionSerializer(data=request.data, context={'user': request.user})
        form.is_valid(raise_exception=True)
        form.save(user=request.user, created_by=request.user)
        return StandardResponse(data=form.data)


class FunctionPage(Library):
    """按页加载函数资源。"""

    @extend_schema(
        tags=['函数库'],
        operation_id='function_page',
        parameters=[Query, *PAGE_PARAMETERS],
        responses=StandardResponseSerializer,
    )
    def get(self, request, current_page, page_size):
        """只序列化当前页记录。"""
        return StandardResponse(
            data=page(filtered(request), current_page, page_size, lambda obj: FunctionSerializer(obj).data)
        )


class Detail(Library):
    """公开可见不授予修改权。"""

    @extend_schema(tags=['函数库'], responses=StandardResponseSerializer)
    def get(self, request, function_lib_id):
        """读取可查看的函数。"""
        obj = get_object_or_404(with_management(FunctionLib.visible(request.user), request.user), pk=function_lib_id)
        return StandardResponse(data=FunctionSerializer(obj).data)

    @extend_schema(tags=['函数库'], request=FunctionSerializer(partial=True), responses=StandardResponseSerializer)
    @transaction.atomic
    def put(self, request, function_lib_id):
        """锁定工具后再校验，避免修改代码与所有者写入凭据并发执行。"""
        rows = FunctionLib.objects.select_for_update(of=('self',))
        obj = get_object_or_404(visible(rows, request.user, 'TOOL', 'MANAGE'), pk=function_lib_id)
        obj.manageable = True
        form = FunctionSerializer(obj, data=request.data, partial=True, context={'user': request.user})
        form.is_valid(raise_exception=True)
        form.save(updated_by=request.user)
        return StandardResponse(data=form.data)

    @extend_schema(tags=['函数库'], responses=StandardResponseSerializer)
    def delete(self, request, function_lib_id):
        """删除后已发布的引用也会在执行前重新校验。"""
        get_object_or_404(
            visible(FunctionLib.objects.all(), request.user, 'TOOL', 'MANAGE'), pk=function_lib_id
        ).delete()
        return StandardResponse(data=True)


class CheckCode(Library):
    """按编辑器的行列格式报告语法问题。"""

    @extend_schema(tags=['函数库'], request=Code, responses=StandardResponseSerializer)
    def post(self, request):
        """此接口不执行代码。"""
        code = validated(Code, request.data)['code']
        try:
            runner.parse(code)
        except ValidationError as exc:
            line = getattr(exc.__cause__, 'lineno', 1) or 1
            return StandardResponse(data=[{'line': line, 'column': 0, 'type': 'error', 'message': str(exc.detail[0])}])
        return StandardResponse(data=[])


class TestFunction(Library):
    """按工作流执行器的实际规则调试函数。"""

    @extend_schema(tags=['函数库'], request=Debug, responses=StandardResponseSerializer)
    def post(self, request):
        """调试结果不保存。"""
        data = validated(Debug, request.data)
        args = {arg['name']: arg.get('value') for arg in data['debug_field_list']}
        return StandardResponse(
            data=runner.run_with_init(
                data['code'], data['input_field_list'], args, data['init_field_list'], data['init_params']
            )
        )
