"""管理应用、分享链接、集成密钥及应用知识库。"""

import json
from pathlib import Path

from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.views import APIView

from apps.common.views import PublicView
from apps.dataset.images import save_image
from apps.dataset.services import annotated_datasets
from apps.dataset.services import dataset_data
from apps.embedding.services import search
from apps.setting.access import visible
from apps.setting.models import Model
from core.pagination import page
from core.permissions import WorkspacePermission
from core.response import StandardResponse
from core.serializers import validated
from core.swagger_schema import ACTION_RESPONSES
from core.swagger_schema import PAGE_PARAMETERS
from core.swagger_schema import TEXT_RESPONSES

from . import schema
from .authentication import ApplicationAuth
from .authentication import ApplicationAuthentication
from .authentication import ChatPermission
from .authentication import application_for
from .authentication import apply_cross_origin
from .authentication import exchange_access_token
from .flow.graph import InputVariable
from .flow.graph import base_properties
from .models import ApplicationAccessToken
from .models import ApplicationApiKey
from .models import new_access_token
from .serializers import ApplicationInput
from .serializers import ApplicationListSerializer
from .serializers import ApplicationModelSerializer
from .serializers import ApplicationQuery
from .serializers import ApplicationSerializer
from .serializers import EmbedQuery
from .serializers import ExchangeInput
from .serializers import HitInput
from .serializers import IconInput
from .serializers import KeyInput
from .serializers import KeySerializer
from .serializers import LinkInput
from .serializers import LinkSerializer
from .serializers import ProfileSerializer
from .services import application_detail
from .services import application_list
from .services import available_datasets
from .services import delete_application
from .services import published_application
from .services import save_application


def serialized_list(queryset, serializer, current_page=None, page_size=None):
    """使用同一份序列化配置输出列表或一页数据。"""
    if current_page is None:
        return StandardResponse(data=serializer(queryset, many=True).data)
    return StandardResponse(data=page(queryset, current_page, page_size, lambda item: serializer(item).data))


class ManagementView(APIView):
    """管理请求必须由工作区成员通过用户 JWT 发起。"""

    permission_classes = [WorkspacePermission]


class InvocationView(APIView):
    """应用调用入口还支持应用密钥或分享链接兑换的令牌。"""

    authentication_classes = [ApplicationAuthentication]
    permission_classes = [ChatPermission]

    def finalize_response(self, request, response, *args, **kwargs):
        """JSON 及流式响应共享密钥的来源授权规则。"""
        response = super().finalize_response(request, response, *args, **kwargs)
        return apply_cross_origin(request, response)


class Applications(ManagementView):
    """当前工作区中用户可使用的应用。"""

    @extend_schema(
        operation_id='application_list',
        tags=['应用'],
        summary='应用列表',
        parameters=[ApplicationQuery],
        responses=schema.APPLICATIONS,
    )
    def get(self, request):
        """按名称、描述筛选应用。"""
        filters = validated(ApplicationQuery, request.query_params)
        return serialized_list(application_list(request.user, filters), ApplicationListSerializer)

    @extend_schema(tags=['应用'], summary='创建应用', request=ApplicationInput, responses=ACTION_RESPONSES)
    def post(self, request):
        """同时创建公开链接与知识库关联。"""
        data = validated(ApplicationInput, request.data)
        app = save_application(request.user, data)
        return StandardResponse(data=ApplicationSerializer(app).data if 'type' in data else True)


class ApplicationPage(ManagementView):
    """分页查询可使用的应用。"""

    @extend_schema(
        operation_id='application_page',
        tags=['应用'],
        summary='分页查询应用',
        parameters=[ApplicationQuery, *PAGE_PARAMETERS],
        responses=schema.APPLICATION_PAGE,
    )
    def get(self, request, current_page, page_size):
        """只序列化本页的数据。"""
        filters = validated(ApplicationQuery, request.query_params)
        return serialized_list(
            application_list(request.user, filters), ApplicationListSerializer, current_page, page_size
        )


class Detail(InvocationView):
    """单个应用配置。"""

    @extend_schema(tags=['应用'], summary='应用详情', responses=schema.DETAIL)
    def get(self, request, application_id):
        """只展示当前操作者可关联的知识库。"""
        application = application_for(request, application_id)
        if isinstance(request.auth, ApplicationAuth) and request.auth.public:
            raise PermissionDenied('公开链接只能访问聊天页资料')
        return StandardResponse(data=ApplicationSerializer(application_detail(application, request.user)).data)

    @extend_schema(tags=['应用'], summary='更新应用', request=ApplicationInput(partial=True), responses=schema.DETAIL)
    def put(self, request, application_id):
        """只更新本次明确提交的字段。"""
        application = application_for(request, application_id, 'MANAGE')
        data = validated(ApplicationInput, request.data, partial=True)
        application = save_application(request.user, data, application)
        return StandardResponse(data=ApplicationSerializer(application_detail(application, request.user)).data)

    @extend_schema(tags=['应用'], summary='删除应用', responses=ACTION_RESPONSES)
    def delete(self, request, application_id):
        """删除关联日志和访问设置，保留知识库内容。"""
        delete_application(application_for(request, application_id, 'MANAGE'))
        return StandardResponse(data=True)


class AvailableDatasets(ManagementView):
    """应用编辑可使用的数据源。"""

    @extend_schema(tags=['应用'], summary='列出可关联知识库', responses=schema.RELATED)
    def get(self, request, application_id):
        """取操作者和应用所有者可见知识库的交集。"""
        app = application_for(request, application_id)
        # 先限定授权范围，再一次聚合文档数量、字数和应用关联数量。
        datasets = annotated_datasets(available_datasets(request.user, app.user))
        return StandardResponse(data=[dataset_data(item) for item in datasets])


class HitTest(InvocationView):
    """对应用已关联的知识库执行检索测试。"""

    @extend_schema(tags=['应用'], summary='应用命中测试', parameters=[HitInput], responses=schema.RELATED)
    def get(self, request, application_id):
        """不向没有授权的知识库发送检索请求。"""
        app = application_for(request, application_id)
        if isinstance(request.auth, ApplicationAuth) and request.auth.public:
            raise PermissionDenied('公开链接不支持命中测试')
        query = validated(HitInput, request.query_params)
        ids = available_datasets(app.user, app.user).filter(applications=app).values_list('pk', flat=True)
        hits = search(list(ids), **query) if ids else []
        return StandardResponse(data=hits)


class Keys(ManagementView):
    """应用管理员个人签发的集成密钥。"""

    @extend_schema(tags=['应用密钥'], summary='获取密钥列表', responses=schema.KEYS)
    def get(self, request, application_id):
        """只列出当前管理员创建的密钥。"""
        app = application_for(request, application_id, 'MANAGE')
        keys = ApplicationApiKey.objects.filter(application=app, user=request.user)
        return serialized_list(keys, KeySerializer)

    @extend_schema(tags=['应用密钥'], summary='新建密钥', request=None, responses=schema.KEY)
    def post(self, request, application_id):
        """服务端生成随机密钥。"""
        app = application_for(request, application_id, 'MANAGE')
        key = ApplicationApiKey.objects.create(application=app, user=request.user, created_by=request.user)
        return StandardResponse(data=KeySerializer(key).data)


class KeyDetail(ManagementView):
    """管理已有密钥。"""

    def get_key(self, request, application_id, api_key_id):
        """同时约束应用、签发人和目标密钥。"""
        app = application_for(request, application_id, 'MANAGE')
        return get_object_or_404(ApplicationApiKey, pk=api_key_id, application=app, user=request.user)

    @extend_schema(tags=['应用密钥'], summary='启停密钥', request=KeyInput, responses=schema.KEY)
    def put(self, request, application_id, api_key_id):
        """状态变更对后续请求立即生效。"""
        key = self.get_key(request, application_id, api_key_id)
        data = validated(KeyInput, request.data)
        for field, value in data.items():
            setattr(key, field, value)
        key.updated_by = request.user
        key.save(update_fields=[*data, 'updated_at', 'updated_by'])
        return StandardResponse(data=KeySerializer(key).data)

    @extend_schema(tags=['应用密钥'], summary='删除密钥', responses=ACTION_RESPONSES)
    def delete(self, request, application_id, api_key_id):
        """删除指定密钥。"""
        self.get_key(request, application_id, api_key_id).delete()
        return StandardResponse(data=True)


class AccessLink(ManagementView):
    """每个正式应用具有独立的公开访问设置。"""

    @extend_schema(tags=['应用分享'], summary='获取公开链接', responses=schema.LINK)
    def get(self, request, application_id):
        """兼容旧应用缺失公开访问设置的情况。"""
        app = application_for(request, application_id)
        link, _ = ApplicationAccessToken.objects.get_or_create(application=app)
        return StandardResponse(data=LinkSerializer(link).data)

    @extend_schema(tags=['应用分享'], summary='更新公开链接', request=LinkInput, responses=schema.LINK)
    @transaction.atomic
    def put(self, request, application_id):
        """管理员可关闭、重新开启或重新生成公开链接。"""
        app = application_for(request, application_id, 'MANAGE')
        data = validated(LinkInput, request.data)
        link, _ = ApplicationAccessToken.objects.select_for_update().get_or_create(application=app)
        if data.pop('access_token_reset'):
            link.access_token = new_access_token()
        if password := data.pop('password', None):
            link.password_hash = make_password(password)
        if data.get('authentication', link.authentication) and not link.password_hash:
            raise ValidationError('请设置访问密码')
        if data.get('authentication') is False:
            link.password_hash = ''
        for field, value in data.items():
            setattr(link, field, value)
        link.updated_by = request.user
        link.save()
        return StandardResponse(data=LinkSerializer(link).data)


class Exchange(PublicView):
    """公开访问入口。"""

    @extend_schema(tags=['应用分享'], summary='兑换访客凭证', request=ExchangeInput, responses=TEXT_RESPONSES, auth=[])
    def post(self, request):
        """链接本身不能直接用作会话凭证。"""
        data = validated(ExchangeInput, request.data)
        previous = request.headers.get('Authorization', '').rsplit(' ', 1)[-1]
        password = data.get('password') or (data.get('authentication_value') or {}).get('value', '')
        return StandardResponse(
            data=exchange_access_token(
                data['access_token'], previous, password, request.META.get('REMOTE_ADDR', ''), captcha=data
            )
        )


class Profile(InvocationView):
    """应用访客读取聊天页资料。"""

    @extend_schema(tags=['应用分享'], summary='获取聊天页资料', responses=schema.PROFILE)
    def get(self, request):
        """从凭证中取得应用标识，禁止客户端另行指定。"""
        if not isinstance(request.auth, ApplicationAuth):
            raise PermissionDenied('请使用应用访问凭证')
        app = published_application(application_for(request, request.auth.application_id))
        show_source = request.auth.link.show_source if request.auth.public else True
        profile = dict(ProfileSerializer(app).data)
        if app.type == 'WORK_FLOW':
            base = base_properties(app.work_flow)
            profile['user_input_field_list'] = validated(
                InputVariable, base.get('user_input_field_list') or [], many=True
            )
            for field in ('name', 'desc', 'prologue'):
                if field in base.get('node_data', {}):
                    profile[field] = base['node_data'][field]
        profile.update(
            show_source=show_source,
            show_history=not request.auth.public or request.auth.link.show_history,
            show_exec=not request.auth.public or request.auth.link.show_exec,
            language=request.auth.link.language if request.auth.public else '',
        )
        return StandardResponse(data=profile)


class ModelFilter(serializers.Serializer):
    """编辑器可按节点限制可选模型类型。"""

    model_type = serializers.ChoiceField(
        choices=['LLM', 'IMAGE', 'TTI', 'RERANKER', 'STT', 'TTS', 'EMBEDDING'], default='LLM'
    )


def allowed_models(app, user):
    """协作者只能选择双方均可见的模型或保留当前绑定。"""
    from django.db.models import Q

    models = visible(Model.objects.all(), app.user, 'MODEL')
    if user.pk != app.user_id:
        models = models.filter(
            Q(pk__in=visible(Model.objects.all(), user, 'MODEL'))
            | Q(pk__in=[app.model_id, app.stt_model_id, app.tts_model_id])
        )
    return models


class AvailableModels(ManagementView):
    """提供应用设置可用的模型元数据，团队管理员可保留已有绑定。"""

    @extend_schema(tags=['应用'], summary='应用可用模型', parameters=[ModelFilter], responses=schema.RELATED)
    def get(self, request, application_id):
        """仅返回可用于问答的模型基本信息，绝不返回凭据。"""
        app = application_for(request, application_id, 'MANAGE')
        filters = validated(ModelFilter, request.query_params)
        models = allowed_models(app, request.user).filter(**filters).defer('credential').order_by('-created_at')
        return serialized_list(models, ApplicationModelSerializer)


class Icon(ManagementView):
    """应用头像由公共图片服务管理。"""

    parser_classes = [MultiPartParser]

    @extend_schema(tags=['应用'], summary='修改应用图标', request=IconInput, responses=schema.DETAIL)
    @transaction.atomic
    def put(self, request, application_id):
        """先校验应用权限，再保存图片和头像地址。"""
        app = application_for(request, application_id, 'MANAGE')
        upload = validated(IconInput, request.data)['file']
        app.icon = save_image(upload, request.user)
        app.updated_by = request.user
        app.save(update_fields=['icon', 'updated_by', 'updated_at'])
        return StandardResponse(data=ApplicationSerializer(application_detail(app, request.user)).data)


class Embed(PublicView):
    """让外部页面在右下角打开独立聊天窗口。"""

    @extend_schema(
        tags=['应用分享'], summary='嵌入脚本', parameters=[EmbedQuery], responses={200: OpenApiTypes.STR}, auth=[]
    )
    def get(self, request):
        """脚本从自身 URL 读取参数，避免将外部输入拼入可执行代码。"""
        query = validated(EmbedQuery, request.query_params)
        link = get_object_or_404(
            ApplicationAccessToken, access_token=query['token'], is_active=True, application__user__is_active=True
        )
        # 仅将经序列化器校验的允许来源作为 JSON 写入脚本；最终嵌入权限由 iframe 响应头控制。
        allowed = link.white_list if link.white_active else None
        script = Path(__file__).with_name('embed.js').read_text(encoding='utf-8')
        response = HttpResponse(script.replace('/*origins*/null', json.dumps(allowed)), content_type='text/javascript')
        response['Cache-Control'] = 'no-store'
        response['Cross-Origin-Resource-Policy'] = 'cross-origin'
        return response
