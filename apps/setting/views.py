"""团队、供应商和模型管理接口。"""

from functools import partial

from django.db import IntegrityError
from django.db import transaction
from django.db.models import Exists
from django.db.models import OuterRef
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.views import APIView

from core.permissions import WorkspacePermission
from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import ACTION_RESPONSES
from core.swagger_schema import ErrorResponse

from . import providers
from . import team
from .access import visible
from .models import Model
from .parameters import ParameterField
from .serializers import CatalogInput
from .serializers import CatalogQuery
from .serializers import DetailsResponse
from .serializers import EntriesResponse
from .serializers import ModelMetaSerializer
from .serializers import ModelQuery
from .serializers import ModelSerializer
from .serializers import ProviderActionPath
from .tasks import schedule_download

LIST = {200: EntriesResponse, 'default': ErrorResponse}
DETAIL = {200: DetailsResponse, 'default': ErrorResponse}


class WorkspaceView(APIView):
    """工作区管理接口仅接受有业务角色的登录用户。"""

    permission_classes = [WorkspacePermission]


class Members(WorkspaceView):
    """当前登录用户的团队。"""

    @extend_schema(tags=['团队'], summary='获取团队成员', operation_id='team_member_list', responses=LIST)
    def get(self, request):
        """所有者始终排在成员列表首位。"""
        return StandardResponse(data=team.members(request.user))

    @extend_schema(tags=['团队'], summary='邀请成员', request=team.InvitationSerializer, responses=LIST)
    def post(self, request):
        """输入用户名或邮箱，复用批量添加的原子性校验。"""
        params = validated(team.InvitationSerializer, request.data)
        return StandardResponse(data=team.invite(request.user, [params['username_or_email']]))


class BatchMembers(WorkspaceView):
    """批量邀请团队成员。"""

    @extend_schema(
        tags=['团队'],
        summary='批量邀请成员',
        request={'application/json': {'type': 'array', 'items': {'type': 'integer'}}},
        responses=LIST,
    )
    def post(self, request):
        """接受用户主键数组。"""
        ids = validated(team.MemberIdsSerializer, request.data, allow_empty=False, max_length=500)
        return StandardResponse(data=team.invite(request.user, ids))


class Member(WorkspaceView):
    """团队成员资源授权。"""

    @extend_schema(tags=['团队'], summary='成员资源权限', responses=DETAIL)
    def get(self, request, member_id):
        """获取按资源类型分组的权限。"""
        member = team.find_member(request.user, member_id)
        serializer = team.GrantsSerializer(member, context={'request': request})
        return StandardResponse(data=serializer.permission_matrix())

    @extend_schema(tags=['团队'], summary='更新成员权限', request=team.GrantsSerializer, responses=DETAIL)
    @transaction.atomic
    def put(self, request, member_id):
        """全量校验后只保存所选项。"""
        member = team.find_member(request.user, member_id, writing=True)
        serializer = team.GrantsSerializer(member, data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return StandardResponse(data=serializer.permission_matrix())

    @extend_schema(tags=['团队'], summary='移除团队成员', responses=ACTION_RESPONSES)
    @transaction.atomic
    def delete(self, request, member_id):
        """删除成员的同时收回其资源授权。"""
        team.find_member(request.user, member_id, writing=True).delete()
        return StandardResponse(data=True)


class Providers(WorkspaceView):
    """供应商能力和动态凭据表单。"""

    @extend_schema(tags=['模型'], summary='列出模型供应商', responses=LIST)
    def get(self, request):
        """展示已实现的供应商。"""
        return StandardResponse(
            data=[{'provider': item.code, 'name': item.name, 'icon': ''} for item in providers.active_providers()]
        )


class Catalog(WorkspaceView):
    """读取供应商元数据。"""

    @extend_schema(
        tags=['模型'],
        summary='供应商模型类型、基础模型与凭据表单',
        parameters=[CatalogQuery],
        responses=LIST,
    )
    def get(self, request, method):
        """动态表单的依赖选项由客户端按步骤请求。"""
        params = validated(CatalogQuery, request.query_params, context={'method': method, 'user': request.user})
        if method == 'model_params_form':
            model = Model(
                provider=params['provider'], model_type=params['model_type'], model_name=params.get('model_name', '')
            )
            return StandardResponse(data=providers.model_params_form(model))
        return StandardResponse(data=providers.catalog(params['provider'], method, params.get('model_type')))


class ProviderAction(WorkspaceView):
    """供应商联动表单的选项接口。"""

    @extend_schema(tags=['模型'], summary='获取联动选项', request=CatalogInput, responses=LIST)
    def post(self, request, provider, method):
        """只执行支持的元数据查询。"""
        path = validated(ProviderActionPath, {'provider': provider, 'method': method})
        params = validated(CatalogInput, request.data, context={**path, 'user': request.user})
        return StandardResponse(data=providers.catalog(**path, model_type=params.get('model_type')))


def save_model(request, instance=None):
    """保存当前用户的配置，数据库唯一约束负责处理并发重名。"""
    serializer = ModelSerializer(instance, data=request.data, partial=bool(instance), context={'request': request})
    serializer.is_valid(raise_exception=True)
    try:
        with transaction.atomic():
            model = serializer.save(
                user=request.user, updated_by=request.user, **({} if instance else {'created_by': request.user})
            )
            if model.status == Model.Status.DOWNLOAD:
                transaction.on_commit(partial(schedule_download, str(model.pk), model.updated_at.isoformat()))
    except IntegrityError as exc:
        raise ValidationError('同名模型已存在') from exc
    return StandardResponse(data=serializer.data)


class Models(WorkspaceView):
    """登录用户的模型目录。"""

    @extend_schema(
        tags=['模型'],
        summary='模型列表',
        operation_id='model_list',
        parameters=[ModelQuery],
        responses=LIST,
    )
    def get(self, request, shared=False):
        """支持模糊名称和精确供应商、类型、基础模型筛选。"""
        params = validated(ModelQuery, request.query_params, context={'user': request.user})
        rows = visible(Model.objects.select_related('user'), request.user, 'MODEL').order_by('-created_at', 'id')
        if shared:
            rows = rows.filter(permission_type=Model.Permission.PUBLIC)
        delegated = visible(Model.objects.filter(pk=OuterRef('pk')), request.user, 'MODEL', 'MANAGE')
        rows = rows.annotate(can_manage=Exists(delegated))
        for field, value in params.items():
            if value:
                rows = rows.filter(**{'name__icontains' if field == 'name' else field: value})
        return StandardResponse(data=ModelSerializer(rows, many=True, context={'viewer': request.user}).data)

    @extend_schema(tags=['模型'], summary='新增模型', request=ModelSerializer, responses=DETAIL)
    def post(self, request):
        """创建模型前检查输入和供应商可用性。"""
        return save_model(request)

    @extend_schema(
        tags=['模型'],
        summary='添加并下载本地模型',
        operation_id='model_download',
        request=ModelSerializer,
        responses=DETAIL,
    )
    def put(self, request):
        """兼容下载入口，重用新增模型的权限、目录和凭据校验。"""
        return save_model(request)


class ModelMeta(WorkspaceView):
    """本地模型下载进度。"""

    @extend_schema(tags=['模型'], summary='查询个人模型下载状态', responses=DETAIL)
    def get(self, request, model_id):
        """查询时按当前用户过滤，数据库也不读取密钥列。"""
        row = get_object_or_404(Model.objects.defer('credential'), pk=model_id, user=request.user)
        return StandardResponse(data=ModelMetaSerializer(row).data)


class ModelDetail(WorkspaceView):
    """模型凭据不通过团队资源授权共享。"""

    @extend_schema(tags=['模型'], summary='模型详情', responses=DETAIL)
    def get(self, request, model_id):
        """只返回本人配置的脱敏详情。"""
        return StandardResponse(data=ModelSerializer(get_object_or_404(Model, pk=model_id, user=request.user)).data)

    @extend_schema(tags=['模型'], summary='编辑模型', request=ModelSerializer, responses=DETAIL)
    def put(self, request, model_id):
        """局部更新配置，保留未修改的密钥。"""
        return save_model(request, get_object_or_404(Model, pk=model_id, user=request.user))

    @extend_schema(tags=['模型'], summary='删除模型', responses=ACTION_RESPONSES)
    @transaction.atomic
    def delete(self, request, model_id):
        """仅允许删除本人未被应用引用的模型，避免解除现有应用的对话配置。"""
        from apps.application.models import Application

        model = get_object_or_404(Model.objects.select_for_update(), pk=model_id, user=request.user)
        # 一次查询覆盖应用的三种模型引用，另查知识库绑定，防止误清空外键。
        related = Application.objects.filter(Q(model=model) | Q(stt_model=model) | Q(tts_model=model))
        if related.exists() or model.embedding_datasets.exists():
            raise ValidationError('模型已关联知识库或应用，请先解除关联')
        model.delete()
        return StandardResponse(data=True)


class PauseDownload(WorkspaceView):
    """暂停后旧任务失去更新权限，下一次保存重新派发任务。"""

    @extend_schema(tags=['模型'], summary='暂停模型下载', request=None, responses=ACTION_RESPONSES)
    @transaction.atomic
    def put(self, request, model_id):
        """只有所有者可暂停下载中的模型。"""
        model = get_object_or_404(Model.objects.select_for_update(), pk=model_id, user=request.user)
        if model.status != Model.Status.DOWNLOAD:
            raise ValidationError('模型当前未在下载')
        model.status = Model.Status.PAUSE_DOWNLOAD
        model.updated_by = request.user
        model.save(update_fields=['status', 'updated_by', 'updated_at'])
        return StandardResponse(data=True)


class ModelParamsForm(WorkspaceView):
    """模型使用者可读取参数约束，所有者与受托管理者可修改参数。"""

    @extend_schema(tags=['模型'], summary='模型参数表单', responses=LIST)
    def get(self, request, model_id):
        """按需返回默认值或已保存的参数定义。"""
        model = get_object_or_404(visible(Model.objects.defer('credential'), request.user, 'MODEL'), pk=model_id)
        return StandardResponse(data=providers.model_params_form(model))

    @extend_schema(
        tags=['模型'], summary='保存模型参数表单', request=ParameterField(many=True), responses=ACTION_RESPONSES
    )
    @transaction.atomic
    def put(self, request, model_id):
        """空列表恢复默认表单，禁止同名参数重复定义。"""
        model = get_object_or_404(
            visible(Model.objects.select_for_update(of=('self',)), request.user, 'MODEL', 'MANAGE'), pk=model_id
        )
        if model.status == Model.Status.DOWNLOAD:
            raise ValidationError('下载中不能修改模型参数')
        fields = validated(ParameterField, request.data, many=True, context={'model': model}, max_length=30)
        if len(fields) != len({entry['field'] for entry in fields}):
            raise ValidationError('参数名称不能重复')
        Model.objects.filter(pk=model.pk).update(
            model_params_form=fields, updated_by=request.user, updated_at=timezone.now()
        )
        return StandardResponse(data=True)
