"""团队和资源授权保留 TinyKB 的 Django 用户与角色组。"""

from uuid import uuid4

from django.conf import settings
from django.db import models

from core.models import BaseModel


class Team(BaseModel):
    """每个账户拥有自己的团队，团队标识与所有者主键一致。"""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, primary_key=True, on_delete=models.CASCADE)
    name = models.CharField(max_length=160)


class TeamMember(BaseModel):
    """成员和团队所有者分开存放，所有者权限不依赖可编辑的成员记录。"""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    team = models.ForeignKey(Team, related_name='members', on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    class Meta:
        """并发邀请同一个账户也只能创建一条成员记录。"""

        constraints = [models.UniqueConstraint(fields=['team', 'user'], name='unique_team_member')]


class TeamMemberPermission(BaseModel):
    """按资源记录使用和管理权限，撤销成员关系时自动收回授权。"""

    class Target(models.TextChoices):
        """可按团队成员共享的资源。"""

        DATASET = 'DATASET', '数据集'
        APPLICATION = 'APPLICATION', '应用'
        TOOL = 'TOOL', '工具'
        MODEL = 'MODEL', '模型'

    member = models.ForeignKey(TeamMember, related_name='permissions', on_delete=models.CASCADE)
    auth_target_type = models.CharField(max_length=16, choices=Target.choices)
    target = models.UUIDField()
    use = models.BooleanField(default=False)
    manage = models.BooleanField(default=False)
    follow_role = models.BooleanField(default=False)

    class Meta:
        """同一成员在同一资源上仅保留一份授权。"""

        constraints = [
            models.UniqueConstraint(fields=['member', 'auth_target_type', 'target'], name='unique_member_resource')
        ]


class Folder(BaseModel):
    """默认工作区按所有者和资源类型组织目录，根目录由接口虚拟生成。"""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    source = models.CharField(
        max_length=16, choices=[('application', '应用'), ('knowledge', '知识库'), ('tool', '工具')]
    )
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE, related_name='children')
    name = models.CharField(max_length=64)
    desc = models.CharField(max_length=200, blank=True)

    class Meta:
        """数据库约束同时覆盖根目录与子目录的同名冲突。"""

        ordering = ('name', 'id')
        constraints = [
            models.UniqueConstraint(
                fields=['owner', 'source', 'name'], condition=models.Q(parent=None), name='unique_root_folder'
            ),
            models.UniqueConstraint(fields=['parent', 'name'], name='unique_child_folder'),
        ]


class ModelProvider(BaseModel):
    """公共模型供应商。稳定编码供 API 和调用适配器使用，展示名可以独立调整。"""

    class Deployment(models.TextChoices):
        """区分云服务和本地部署的推理服务。"""

        CLOUD = 'cloud', '云服务'
        LOCAL = 'local', '本地部署'

    code = models.CharField(primary_key=True, max_length=64)
    name = models.CharField(max_length=128)
    deployment_type = models.CharField(max_length=16, choices=Deployment.choices, default=Deployment.CLOUD)
    is_active = models.BooleanField(default=False)
    sort_order = models.PositiveIntegerField(default=0)
    last_synced_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """相同排序值时按供应商编码稳定展示。"""

        ordering = ('sort_order', 'code')


class ProviderModel(BaseModel):
    """供应商支持的基础模型。移出公共列表不会抹去历史记录或影响个人部署。"""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    provider = models.ForeignKey(ModelProvider, on_delete=models.PROTECT, related_name='catalog_models')
    model_type = models.CharField(max_length=32, default='LLM')
    model_name = models.CharField(max_length=128)
    display_name = models.CharField(max_length=256)
    is_listed = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)
    retired_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """同一供应商的同类型模型按调用标识去重，不同供应商可使用相同标识。"""

        ordering = ('sort_order', 'model_name')
        constraints = [
            models.UniqueConstraint(fields=('provider', 'model_type', 'model_name'), name='unique_provider_model')
        ]
        indexes = [
            models.Index(fields=('provider', 'model_type', 'is_listed', 'sort_order'), name='provider_catalog_idx')
        ]


class Model(BaseModel):
    """个人配置保留供应商编码和模型 ID 快照，凭据只在此表加密保存。"""

    class Status(models.TextChoices):
        """本地基础模型尚未拉取成功时，禁止进入应用对话。"""

        SUCCESS = 'SUCCESS', '可用'
        DOWNLOAD = 'DOWNLOAD', '下载中'
        PAUSE_DOWNLOAD = 'PAUSE_DOWNLOAD', '已暂停'
        ERROR = 'ERROR', '下载失败'

    class Permission(models.TextChoices):
        """公开模型可供工作区使用，凭据及管理权限始终归创建人所有。"""

        PRIVATE = 'PRIVATE', '私有'
        PUBLIC = 'PUBLIC', '公开'

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.CharField(max_length=128)
    model_type = models.CharField(max_length=32, default='LLM')
    model_name = models.CharField(max_length=128)
    provider = models.CharField(max_length=64)
    credential = models.TextField()
    is_active = models.BooleanField(default=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SUCCESS)
    meta = models.JSONField(default=dict, blank=True)
    permission_type = models.CharField(max_length=20, choices=Permission.choices, default=Permission.PRIVATE)
    model_params_form = models.JSONField(default=list, blank=True)

    class Meta:
        """模型名称在单个账户内唯一。"""

        constraints = [models.UniqueConstraint(fields=['user', 'name'], name='unique_user_model_name')]
