"""手动登记计划接入的模型供应商。基础模型由 Celery 从供应商接口同步。"""

import argparse
import os
import sys
from pathlib import Path

import django


def initialize_providers(*, enable=()):
    """补充缺失项，已有记录仅在管理员显式指定 --enable 时启用。"""
    from django.db import transaction
    from django.utils import timezone

    from apps.setting import endpoints
    from apps.setting import providers
    from apps.setting.models import ModelProvider

    cloud = ModelProvider.Deployment.CLOUD
    local = ModelProvider.Deployment.LOCAL
    # 排列顺序即新供应商的默认展示顺序，已实现调用适配器的服务首次登记时启用。
    entries = (
        (providers.AZURE, 'Azure OpenAI', cloud),
        (providers.WENXIN, '千帆大模型', cloud),
        (endpoints.DEEPSEEK, 'DeepSeek', cloud),
        (endpoints.QWEN, '通义千问 Qwen', cloud),
        (endpoints.GLM, '智谱 GLM', cloud),
        (endpoints.KIMI, '月之暗面（Kimi）', cloud),
        ('model_anthropic_provider', 'Anthropic', cloud),
        (endpoints.OPENAI, 'OpenAI', cloud),
        (endpoints.OLLAMA, 'Ollama', local),
        ('model_vllm_provider', 'vLLM', local),
        (endpoints.SPARK, '讯飞星火', cloud),
    )
    if set(enable).difference(providers.ADAPTER_FIELDS):
        raise ValueError('可启用的供应商包括 ' + ', '.join(providers.ADAPTER_FIELDS))
    with transaction.atomic():
        ModelProvider.objects.bulk_create(
            [
                ModelProvider(
                    code=code,
                    name=name,
                    deployment_type=deployment,
                    sort_order=position,
                    is_active=code in providers.ADAPTER_FIELDS,
                )
                for position, (code, name, deployment) in enumerate(entries)
            ],
            ignore_conflicts=True,
        )
        if enable:
            ModelProvider.objects.filter(code__in=enable, is_active=False).update(
                is_active=True, updated_at=timezone.now()
            )


def main():
    """加载目标环境，允许在项目目录外执行初始化脚本。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--settings', default=os.getenv('DJANGO_SETTINGS_MODULE', 'settings.development'))
    parser.add_argument('--enable', action='append', default=[], help='显式启用已登记的供应商编码，允许重复指定')
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    os.environ['DJANGO_SETTINGS_MODULE'] = args.settings
    django.setup()
    try:
        initialize_providers(enable=args.enable)
    except ValueError as exc:
        parser.error(str(exc))
    print(f'供应商初始化完成（{args.settings}），未显式启用的已有记录保持不变。')


if __name__ == '__main__':
    main()
