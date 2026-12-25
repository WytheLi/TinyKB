"""工作流预览、发布、版本与可绑定资源。"""

import json

from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from apps.function_lib.models import FunctionLib
from apps.function_lib.serializers import FunctionSerializer
from apps.setting import providers
from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import PAGE_PARAMETERS
from core.swagger_schema import TEXT_RESPONSES
from core.swagger_schema import StandardResponseSerializer

from .authentication import application_for
from .chat import open_chat
from .flow.graph import Plan
from .models import Application
from .models import WorkFlowVersion
from .serializers import ApplicationInput
from .serializers import ApplicationSerializer
from .serializers import TimestampFields
from .services import save_application
from .views import ManagementView
from .views import allowed_models
from .views import serialized_list


class Preview(serializers.Serializer):
    """调试使用本次提交的画布，不创建发布记录。"""

    id = serializers.UUIDField(required=False, allow_null=True)
    application_id = serializers.UUIDField(required=False, allow_null=True)
    work_flow = serializers.DictField()


class PublishInput(serializers.Serializer):
    """可发布当前草稿，也可同时保存并发布。"""

    work_flow = serializers.DictField(required=False)
    name = serializers.CharField(required=False, max_length=128, allow_blank=True)


class VersionQuery(serializers.Serializer):
    """按历史版本名筛选。"""

    name = serializers.CharField(required=False, max_length=128, allow_blank=True)


class VersionName(serializers.Serializer):
    """历史版本只允许修改显示名称。"""

    name = serializers.CharField(max_length=128)


class Version(TimestampFields, serializers.ModelSerializer):
    """发布者身份复用 BaseModel 的创建人。"""

    publish_user_id = serializers.IntegerField(source='created_by_id', read_only=True, allow_null=True)
    application_id = serializers.UUIDField(read_only=True)

    class Meta:
        """历史列表无需加载工作流正文。"""

        model = WorkFlowVersion
        fields = ('id', 'application_id', 'name', 'publish_user_name', 'publish_user_id', 'create_time', 'update_time')


class VersionDetail(Version):
    """详情返回可供预览和恢复的完整画布。"""

    class Meta(Version.Meta):
        """图内容只读，恢复时写入应用草稿。"""

        fields = (*Version.Meta.fields, 'work_flow', 'snapshot')


class PreviewFlow(ManagementView):
    """创建临时工作流会话。"""

    @extend_schema(tags=['应用编排'], summary='调试工作流', request=Preview, responses=TEXT_RESPONSES)
    def post(self, request):
        """在创建会话和实际执行时均重新验证资源范围。"""
        data = validated(Preview, request.data)
        pk = data.get('id') or data.get('application_id')
        owner = application_for(request, pk, 'MANAGE').user if pk else request.user
        Plan(data['work_flow'], owner, request.user, application_id=pk)
        data.update(id=pk, multiple_rounds_dialogue=True, problem_optimization=False)
        return StandardResponse(data=open_chat(request, data=data))


class Publish(ManagementView):
    """为简易应用和通过校验的工作流保存完整版本。"""

    @extend_schema(
        tags=['应用编排'], summary='发布应用版本', request=PublishInput, responses=StandardResponseSerializer
    )
    @transaction.atomic
    def put(self, request, application_id):
        """锁住应用后读取草稿，避免并发保存导致版本内容错位。"""
        data = validated(PublishInput, request.data)
        application_for(request, application_id, 'MANAGE')
        app = get_object_or_404(Application.objects.select_for_update(), pk=application_id)
        graph = data.get('work_flow', app.work_flow)
        if app.type == 'WORK_FLOW':
            plan = Plan(graph, app.user, request.user, application_id=app.pk)
            base = plan.base.get('node_data') or {}
            if not isinstance(base, dict):
                raise ValidationError('基本信息格式错误')
            names = (
                'name',
                'desc',
                'prologue',
                'stt_model_enable',
                'tts_model_enable',
                'tts_model_params_setting',
                'tts_model_id',
                'stt_model_id',
                'tts_type',
                'tts_autoplay',
                'stt_autosend',
                'file_upload_enable',
                'file_upload_setting',
            )
            payload = {key: base[key] for key in names if key in base}
            if not payload.get('name'):
                payload.pop('name', None)
            for key in ('stt_model_id', 'tts_model_id'):
                if payload.get(key) == '':
                    payload[key] = None
            config = validated(ApplicationInput, payload, partial=True)
            config['work_flow'] = graph
            app = save_application(request.user, config, app)
        elif graph:
            raise ValidationError('简易应用不能发布工作流画布')
        # 简易应用沿用保存即生效，显式发布会留下可恢复的完整配置。
        fields = ApplicationInput().fields
        snapshot = {
            key: value
            for key, value in ApplicationSerializer(app).data.items()
            if key in fields and key not in ('work_flow', 'folder_id')
        }
        version = WorkFlowVersion.objects.create(
            application=app,
            name=data.get('name') or timezone.localtime().strftime('%Y-%m-%d %H:%M:%S'),
            work_flow=graph,
            snapshot=json.loads(json.dumps(snapshot, cls=DjangoJSONEncoder)),
            created_by=request.user,
            publish_user_name=request.user.username,
        )
        return StandardResponse(data=VersionDetail(version).data)


def versions(request, application_id):
    """只允许本应用管理员查询版本，避免跨应用取回私有脚本。"""
    app = application_for(request, application_id, 'MANAGE')
    query = validated(VersionQuery, request.query_params)
    return app.versions.filter(name__icontains=query.get('name', '')).defer('work_flow', 'snapshot')


class Versions(ManagementView):
    """按发布时间列出快照。"""

    @extend_schema(
        tags=['应用编排'],
        operation_id='workflow_versions',
        parameters=[VersionQuery],
        responses=StandardResponseSerializer,
    )
    def get(self, request, application_id):
        """返回全部版本元数据。"""
        return serialized_list(versions(request, application_id), Version)


class VersionPage(ManagementView):
    """分页展示发布历史。"""

    @extend_schema(
        tags=['应用编排'],
        operation_id='workflow_version_page',
        parameters=[VersionQuery, *PAGE_PARAMETERS],
        responses=StandardResponseSerializer,
    )
    def get(self, request, application_id, current_page, page_size):
        """查询当前页元数据，避免反复传输大型流程图。"""
        return serialized_list(versions(request, application_id), Version, current_page, page_size)


class Snapshot(ManagementView):
    """读取快照或给历史版本命名。"""

    def get_version(self, request, application_id, work_flow_version_id):
        """同时验证应用归属和版本编号。"""
        app = application_for(request, application_id, 'MANAGE')
        return get_object_or_404(app.versions, pk=work_flow_version_id)

    @extend_schema(tags=['应用编排'], summary='获取版本详情', responses=StandardResponseSerializer)
    def get(self, request, application_id, work_flow_version_id):
        """恢复操作由前端将此内容写回草稿，不改变线上版本。"""
        return StandardResponse(
            data=VersionDetail(self.get_version(request, application_id, work_flow_version_id)).data
        )

    @extend_schema(tags=['应用编排'], summary='版本重命名', request=VersionName, responses=StandardResponseSerializer)
    def put(self, request, application_id, work_flow_version_id):
        """重命名保留发布人和发布时间。"""
        row = self.get_version(request, application_id, work_flow_version_id)
        row.name = validated(VersionName, request.data)['name']
        row.updated_by = request.user
        row.save(update_fields=['name', 'updated_at', 'updated_by'])
        return StandardResponse(data=VersionDetail(row).data)


class ModelParameters(ManagementView):
    """返回应用允许选用模型的参数定义。"""

    @extend_schema(tags=['应用编排'], summary='查询模型参数表单', responses=StandardResponseSerializer)
    def get(self, request, application_id, model_id):
        """模型元数据不包含任何凭据。"""
        app = application_for(request, application_id, 'MANAGE')
        model = get_object_or_404(allowed_models(app, request.user), pk=model_id)
        return StandardResponse(data=providers.model_params_form(model))


def available_functions(request, application_id):
    """编辑者与应用所有者必须都能读取节点引用的函数。"""
    app = application_for(request, application_id, 'MANAGE')
    return FunctionLib.visible(app.user).filter(pk__in=FunctionLib.visible(request.user), is_active=True)


class Functions(ManagementView):
    """工作流可用函数。"""

    @extend_schema(tags=['应用编排'], operation_id='application_functions', responses=StandardResponseSerializer)
    def get(self, request, application_id):
        """列出双方可使用的启用函数。"""
        return serialized_list(available_functions(request, application_id), FunctionSerializer)


class FunctionDetail(ManagementView):
    """读取函数节点的当前定义。"""

    @extend_schema(tags=['应用编排'], operation_id='application_function_detail', responses=StandardResponseSerializer)
    def get(self, request, application_id, function_lib_id):
        """不允许引用已被禁用的函数。"""
        fn = get_object_or_404(available_functions(request, application_id), pk=function_lib_id)
        return StandardResponse(data=FunctionSerializer(fn).data)
