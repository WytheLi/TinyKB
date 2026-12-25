"""工作区目录和资源归档。默认根目录无需写入数据库。"""

from django.apps import apps
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import StandardResponseSerializer

from .models import Folder
from .team import team_for
from .views import WorkspaceView

RESOURCES = {
    'knowledge': 'dataset.Dataset',
    'application': 'application.Application',
    'tool': 'function_lib.FunctionLib',
}


class FolderField(serializers.UUIDField):
    """兼容工作区根目录标记和原有未分类资源。"""

    def __init__(self, **kwargs):
        """缺省表示不更改目录，显式空值表示移回根目录。"""
        kwargs.setdefault('required', False)
        super().__init__(allow_null=True, **kwargs)

    def to_internal_value(self, data):
        """外部的根节点标识在数据库中对应 NULL。"""
        return None if data in ('root', 'default', '') else super().to_internal_value(data)


def validate_folder(user, source, folder_id):
    """写资源前核对目录归属，禁止跨账户和跨资源类型引用。"""
    if folder_id and not Folder.objects.filter(pk=folder_id, owner=user, source=source).exists():
        raise ValidationError('目标目录不存在或无权操作')
    return folder_id


class DirectoryInput(serializers.Serializer):
    """创建和修改共用名称、描述和上级目录。"""

    name = serializers.CharField(max_length=64)
    desc = serializers.CharField(max_length=200, allow_blank=True, required=False)
    parent_id = FolderField()


class Placement(serializers.Serializer):
    """批量移动同一类型的资源。"""

    folder_id = FolderField(required=True)
    ids = serializers.ListField(child=serializers.UUIDField(), allow_empty=False, max_length=1000)


def directory_data(row):
    """只公开工作区目录的基本信息。"""
    return {
        'id': row.id,
        'name': row.name,
        'desc': row.desc,
        'parent_id': row.parent_id or 'default',
        'user_id': row.owner_id,
        'workspace_id': 'default',
    }


def directories(user, source):
    """列表和单项操作均按资源类型和所有者隔离。"""
    if source not in RESOURCES:
        raise ValidationError('不支持的目录类型')
    return Folder.objects.filter(owner=user, source=source)


@transaction.atomic
def save_directory(request, source, folder_id=None):
    """锁定同一所有者后校验移动和重名，限制为根目录加两级目录。"""
    data = validated(DirectoryInput, request.data, partial=bool(folder_id))
    user = request.user
    team_for(user, for_update=True)
    rows = directories(user, source)
    obj = get_object_or_404(rows, pk=folder_id) if folder_id else Folder(owner=user, source=source, created_by=user)
    parent = data.get('parent_id', obj.parent_id)
    if parent:
        target = get_object_or_404(rows, pk=parent)
        if target.parent_id or parent == folder_id or (folder_id and obj.children.exists()):
            raise ValidationError('目录不能循环嵌套或超过三级')
    name = data.get('name', obj.name)
    if rows.filter(parent_id=parent, name=name).exclude(pk=obj.pk).exists():
        raise ValidationError('同级目录名称不能重复')
    obj.name, obj.desc, obj.parent_id = name, data.get('desc', obj.desc), parent
    obj.updated_by = user
    obj.save()
    return StandardResponse(data=directory_data(obj))


class Folders(WorkspaceView):
    """管理当前工作区的资源分类。"""

    @extend_schema(tags=['目录'], operation_id='folder_tree', responses=StandardResponseSerializer)
    def get(self, request, source):
        """两次查询取得目录和可移动资源，组装目录树时不逐节点读库。"""
        source = source.lower()
        rows = directories(request.user, source)
        tree = {row.id: {**directory_data(row), 'children': []} for row in rows}
        roots = []
        for item in tree.values():
            parent = tree.get(item['parent_id'])
            (parent['children'] if parent else roots).append(item)
        entries = apps.get_model(RESOURCES[source]).objects.filter(user=request.user).values_list('id', 'folder_id')
        return StandardResponse(
            data={
                'children': roots,
                'id': 'default',
                'name': '根目录',
                'resources': {str(key): value for key, value in entries},
            }
        )

    @extend_schema(tags=['目录'], request=DirectoryInput, responses=StandardResponseSerializer)
    def post(self, request, source):
        """在指定目录下创建子目录。"""
        return save_directory(request, source.lower())

    @extend_schema(
        tags=['目录'], operation_id='folder_move_resources', request=Placement, responses=StandardResponseSerializer
    )
    @transaction.atomic
    def put(self, request, source):
        """将本人资源移入目标目录，批量请求中存在越权条目时整体回滚。"""
        source = source.lower()
        directories(request.user, source)
        data = validated(Placement, request.data)
        team_for(request.user, for_update=True)
        folder_id = validate_folder(request.user, source, data['folder_id'])
        rows = apps.get_model(RESOURCES[source]).objects.filter(user=request.user, pk__in=data['ids'])
        if rows.update(folder_id=folder_id, updated_at=timezone.now(), updated_by=request.user) != len(data['ids']):
            raise ValidationError('资源不存在、重复或不属于当前账户')
        return StandardResponse(data=True)


class FolderDetail(WorkspaceView):
    """目录详情、重命名、移动和删除。"""

    @extend_schema(tags=['目录'], operation_id='folder_detail', responses=StandardResponseSerializer)
    def get(self, request, source, folder_id):
        """只读取有权管理的目录。"""
        return StandardResponse(
            data=directory_data(get_object_or_404(directories(request.user, source.lower()), pk=folder_id))
        )

    @extend_schema(tags=['目录'], request=DirectoryInput(partial=True), responses=StandardResponseSerializer)
    def put(self, request, source, folder_id):
        """同时支持重命名和移动。"""
        return save_directory(request, source.lower(), folder_id)

    @extend_schema(tags=['目录'], responses=StandardResponseSerializer)
    @transaction.atomic
    def delete(self, request, source, folder_id):
        """拒绝删除非空目录，防止误删子目录或解除资源归档。"""
        team_for(request.user, for_update=True)
        source = source.lower()
        obj = get_object_or_404(directories(request.user, source), pk=folder_id)
        if obj.children.exists() or apps.get_model(RESOURCES[source]).objects.filter(folder=obj).exists():
            raise ValidationError('请先移出子目录和资源')
        obj.delete()
        return StandardResponse(data=True)
