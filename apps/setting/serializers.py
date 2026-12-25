"""模型配置校验和工作区接口文档。"""

import re
from contextlib import closing

from django.conf import settings
from django.utils import timezone
from rest_framework import serializers

from core.exceptions import AppApiException
from core.swagger_schema import StandardResponseSerializer

from . import downloads
from . import endpoints
from . import inference
from . import model_catalog
from . import providers
from . import spark
from .access import visible
from .models import Model


class ProviderCode(serializers.ChoiceField):
    """旧接口的智谱编码与已登记的 GLM 指向同一条供应商记录。"""

    def __init__(self, **kwargs):
        """所有读写接口共用适配器范围。"""
        super().__init__(choices=list(providers.ADAPTER_FIELDS), **kwargs)

    def to_internal_value(self, data):
        """只在输入侧兼容别名，存储和响应使用本项目编码。"""
        return super().to_internal_value(endpoints.GLM if data == 'model_zhipu_provider' else data)


class ModelParameters(serializers.Serializer):
    """表单联动和模型筛选共用模型类型、名称及供应商归属校验。"""

    model_type = serializers.ChoiceField(choices=providers.MODEL_TYPES, required=False, allow_blank=True)
    model_name = serializers.CharField(max_length=128, required=False, allow_blank=True)

    def validate(self, attrs):
        """筛选时可以只传基础模型名称，联动操作的供应商由已校验的路径决定。"""
        provider = self.context.get('provider') or attrs.get('provider')
        name = attrs.get('model_name')
        kind = attrs.get('model_type')
        if provider and kind and kind not in providers.ADAPTER_FIELDS[provider]:
            raise serializers.ValidationError({'model_type': '供应商不支持该模型类型'})
        candidates = [provider] if provider else providers.ADAPTER_FIELDS
        if not name:
            return attrs
        if not model_catalog.listed_models(kind).filter(provider_id__in=candidates, model_name=name).exists():
            # 已移出目录的动态模型仍允许原所有者筛选并打开表单，不泄露其他账号的配置。
            user = self.context.get('user')
            models = Model.objects.filter(provider__in=candidates, model_name=name)
            if kind:
                models = models.filter(model_type=kind)
            if not user or not visible(models, user, 'MODEL').exists():
                raise serializers.ValidationError({'model_name': '不支持的基础模型'})
        return attrs


class ModelQuery(ModelParameters):
    """模型列表只接受名称、供应商、模型类型和基础模型作为筛选条件。"""

    name = serializers.CharField(max_length=128, required=False, allow_blank=True)
    provider = ProviderCode(required=False, allow_blank=True)
    permission_type = serializers.ChoiceField(choices=Model.Permission.choices, required=False, allow_blank=True)
    create_user = serializers.IntegerField(min_value=1, required=False, source='user_id')


class ProviderActionPath(serializers.Serializer):
    """仅允许已登记供应商及目录操作，兼容历史联动表单的路径。"""

    provider = ProviderCode()
    method = serializers.ChoiceField(choices=list(providers.CATALOG_METHODS))

    def validate_method(self, value):
        """将历史操作名转换为与 GET 接口一致的目录操作。"""
        return providers.CATALOG_METHODS[value]


class CatalogInput(ModelParameters):
    """供应商联动表单按操作阶段要求已选模型类型和基础模型。"""

    def validate(self, attrs):
        """类型列表无需前置选择，凭据表单必须指定当前供应商的基础模型。"""
        attrs = super().validate(attrs)
        method = self.context['method']
        if method != 'model_type_list' and not attrs.get('model_type'):
            raise serializers.ValidationError({'model_type': '请选择模型类型'})
        if method == 'model_form' and not attrs.get('model_name'):
            raise serializers.ValidationError({'model_name': '请选择基础模型'})
        return attrs


class CatalogQuery(CatalogInput):
    """GET 目录接口从查询参数获取供应商。"""

    provider = ProviderCode()


class ModelMetaSerializer(serializers.ModelSerializer):
    """轮询进度只读取公开字段，不取出或解密个人凭据。"""

    class Meta:
        """显式声明状态接口返回的模型信息。"""

        model = Model
        fields = ('id', 'name', 'provider', 'model_name', 'model_type', 'status', 'meta')
        read_only_fields = fields


def validated_credentials(provider, kind, incoming, prior):
    """按供应商表单校验必填项，沿用原有脱敏字段并限制网络目标。"""
    credentials = {}
    for field, label in providers.ADAPTER_FIELDS[provider][kind].items():
        value = incoming.get(field, prior.get(field))
        if field.endswith(providers.SECRET_SUFFIXES) and value == providers.MASK:
            value = prior.get(field)
        if not value and (provider, field) in providers.OPTIONAL_FIELDS:
            continue
        if not value or not value.strip() or not value.isprintable():
            raise serializers.ValidationError(f'请填写有效的 {label}')
        credentials[field] = value
    if provider == providers.AZURE:
        providers.azure_host(credentials['api_base'])
        version = credentials.get('api_version')
        if version and not re.fullmatch(r'\d{4}-\d{2}-\d{2}(-preview)?', version):
            raise serializers.ValidationError('请输入有效的 Azure API 版本')
    elif kind in ('STT', 'TTS') and (provider, kind) in inference.SPEECH_URLS:
        address = credentials.get('spark_api_url') or credentials.get('volcanic_api_url')
        if address != inference.SPEECH_URLS[(provider, kind)]:
            raise serializers.ValidationError('请使用供应商官方语音服务地址')
    elif provider == endpoints.SPARK and kind == 'LLM':
        spark.chat_path(credentials['spark_api_url'])
    elif provider == endpoints.BEDROCK:
        if not re.fullmatch(r'[a-z]{2}(-[a-z]+){1,2}-\d+', credentials['region_name']):
            raise serializers.ValidationError('请输入有效的 AWS 区域')
    elif provider in endpoints.CLOUD_BASES or provider in endpoints.SELF_HOSTED:
        # api_base 仅作用户确认，不将部署者的内部域名回填到空白表单。
        endpoints.service_url(provider, incoming.get('api_base', credentials.get('api_base')))
    return credentials


class ModelSerializer(serializers.ModelSerializer):
    """在保存前合并脱敏字段，禁止跨账户复用凭据。"""

    credential = serializers.DictField(
        child=serializers.CharField(max_length=2048, trim_whitespace=False, allow_blank=True), write_only=True
    )
    provider = ProviderCode()
    model_type = serializers.ChoiceField(choices=providers.MODEL_TYPES)
    username = serializers.CharField(source='user.username', read_only=True)
    user_id = serializers.IntegerField(read_only=True)

    class Meta:
        """显式限定允许提交的字段，所有者由认证上下文指定。"""

        model = Model
        fields = (
            *ModelMetaSerializer.Meta.fields,
            'credential',
            'is_active',
            'permission_type',
            'user_id',
            'username',
        )
        read_only_fields = ('status', 'meta')

    def validate(self, attrs):
        """检查供应商、模型、名称和连接信息。编辑名称时不重复请求模型。"""
        owner = self.context['request'].user
        old = self.instance
        if old and old.status == Model.Status.DOWNLOAD:
            raise serializers.ValidationError('下载中不能编辑模型，请等待下载结束')
        name = attrs.get('name')
        if name and (not old or name != old.name) and Model.objects.filter(user=owner, name=name).exists():
            raise serializers.ValidationError('模型名称已存在')
        provider = attrs.get('provider', old.provider if old else None)
        if old and old.provider != provider:
            raise serializers.ValidationError('无法更换已有配置的供应商')
        kind = attrs.get('model_type', old.model_type if old else None)
        if kind not in providers.ADAPTER_FIELDS[provider] or (old and old.model_type != kind):
            raise serializers.ValidationError('不支持的模型类型，已有模型不能切换用途')
        base = attrs.get('model_name', old.model_name if old else '')
        same_model = old is not None and old.model_name == base
        if not same_model and not model_catalog.selectable(provider, base, kind):
            raise serializers.ValidationError('不支持的基础模型或模型已退役，请选择其他模型')
        # 供应商不可更换，编辑时沿用该账户原有的脱敏凭据。
        prior = providers.decrypt(old.credential) if old else {}
        credentials = validated_credentials(provider, kind, attrs.get('credential', {}), prior)
        if not same_model or prior != credentials or old.status in (Model.Status.ERROR, Model.Status.PAUSE_DOWNLOAD):
            # 个人部署可能不在公共目录中。保留原模型时允许轮换凭据，但不复用已停用的接口。
            if same_model and not model_catalog.can_invoke(provider, base, kind):
                raise serializers.ValidationError('当前模型已停用，请先更换基础模型')
            if provider == endpoints.LOCAL:
                inference.local_path(base)
            if provider == endpoints.OLLAMA and downloads.needs_download(base, credentials, kind):
                attrs.update(status=Model.Status.DOWNLOAD, meta={})
            elif settings.MODEL_VERIFY_ON_SAVE and kind == 'LLM':
                # 连接测试只读取第一个文本块，随后关闭连接。
                with closing(
                    providers.generate(provider, base, credentials, [{'role': 'user', 'content': 'Hi'}])
                ) as stream:
                    next(stream)
            elif settings.MODEL_VERIFY_ON_SAVE and kind in ('EMBEDDING', 'RERANKER'):
                probe = Model(provider=provider, model_name=base, model_type=kind)
                if kind == 'EMBEDDING':
                    inference.embed(probe, credentials, ['Hi'])
                else:
                    inference.rerank(probe, credentials, 'Hi', [{'page_content': 'Hi'}], 1)
            if 'status' not in attrs:
                attrs.update(status=Model.Status.SUCCESS, meta={})
            attrs['credential'] = providers.encrypt(credentials)
        else:
            attrs.pop('credential', None)
        return attrs

    def update(self, instance, validated_data):
        """校验供应商连接期间不持有数据库锁，写入时再核对原配置版本。"""
        current = Model.objects.filter(pk=instance.pk, user_id=instance.user_id, updated_at=instance.updated_at)
        # 条件更新不会覆盖并发修改，也不会将已删除的模型重新插入。
        if not current.update(**validated_data, updated_at=timezone.now()):
            raise AppApiException(409, '模型配置已变更或删除，请刷新后重试', 409)
        instance.refresh_from_db()
        return instance

    def to_representation(self, instance):
        """响应中不发送真实密钥。保留固定占位符意味着沿用原值。"""
        result = super().to_representation(instance)
        viewer = self.context.get('viewer')
        if viewer and viewer.pk != instance.user_id:
            # 公开仅授予使用权限，第三方看不到凭据字段或个人部署信息。
            result['can_manage'] = getattr(instance, 'can_manage', False)
            return result
        result['credential'] = {
            k: providers.MASK if k.endswith(providers.SECRET_SUFFIXES) else v
            for k, v in providers.decrypt(instance.credential).items()
        }
        return result


class EntriesResponse(StandardResponseSerializer):
    """工作区列表响应。"""

    data = serializers.ListField(child=serializers.DictField())


class DetailsResponse(StandardResponseSerializer):
    """单个资源或权限矩阵。"""

    data = serializers.DictField()
