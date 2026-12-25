"""手动登记模型供应商。基础模型由 Celery 从供应商接口同步。"""

from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone

from apps.setting import capabilities
from apps.setting import endpoints
from apps.setting.models import ModelProvider

CLOUD = ModelProvider.Deployment.CLOUD
LOCAL = ModelProvider.Deployment.LOCAL
# 排列顺序即新供应商的默认展示顺序，已实现调用适配器的服务首次登记时启用。
ENTRIES = (
    (capabilities.AZURE, 'Azure OpenAI', CLOUD),
    (capabilities.WENXIN, '千帆大模型', CLOUD),
    (endpoints.DEEPSEEK, 'DeepSeek', CLOUD),
    (endpoints.QWEN, '通义千问 Qwen', CLOUD),
    (endpoints.GLM, '智谱 GLM', CLOUD),
    (endpoints.KIMI, '月之暗面（Kimi）', CLOUD),
    (endpoints.ANTHROPIC, 'Anthropic', CLOUD),
    (endpoints.OPENAI, 'OpenAI', CLOUD),
    (endpoints.OLLAMA, 'Ollama', LOCAL),
    (endpoints.VLLM, 'vLLM', LOCAL),
    (endpoints.SPARK, '讯飞星火', CLOUD),
    (endpoints.GEMINI, 'Google Gemini', CLOUD),
    (endpoints.VOLC, '火山引擎', CLOUD),
    (endpoints.TENCENT, '腾讯混元', CLOUD),
    (endpoints.BEDROCK, 'AWS Bedrock', CLOUD),
    (endpoints.LOCAL, '本地模型', LOCAL),
    (endpoints.XINFERENCE, 'Xinference', LOCAL),
    (endpoints.BAILIAN, '阿里云百炼', CLOUD),
    (endpoints.SILICON, '硅基流动', CLOUD),
    (endpoints.REGOLO, 'Regolo', CLOUD),
    (endpoints.TENCENT_CLOUD, '腾讯云', CLOUD),
)


class Command(BaseCommand):
    """补齐供应商，保留管理员对已有记录的调整。"""

    help = '初始化模型供应商，已有记录仅在显式指定 --enable 时启用'

    def add_arguments(self, parser):
        """允许在一次初始化中指定多个需要启用的供应商。"""
        parser.add_argument('--enable', action='append', default=[], help='显式启用供应商编码，可重复指定')

    def handle(self, *args, **options):
        """在同一事务中登记缺失的供应商并启用指定的适配器。"""
        enable = options['enable']
        if set(enable).difference(capabilities.ADAPTER_FIELDS):
            raise CommandError('可启用的供应商包括 ' + ', '.join(capabilities.ADAPTER_FIELDS))
        with transaction.atomic():
            ModelProvider.objects.bulk_create(
                [
                    ModelProvider(
                        code=code,
                        name=name,
                        deployment_type=deployment,
                        sort_order=position,
                        is_active=code in capabilities.ADAPTER_FIELDS,
                    )
                    for position, (code, name, deployment) in enumerate(ENTRIES)
                ],
                ignore_conflicts=True,
            )
            if enable:
                ModelProvider.objects.filter(code__in=enable, is_active=False).update(
                    is_active=True, updated_at=timezone.now()
                )
        if options['verbosity']:
            self.stdout.write(f'供应商初始化完成（{settings.SETTINGS_MODULE}），未显式启用的已有记录保持不变。')
