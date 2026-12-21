"""手动登记计划接入的模型供应商。基础模型由 Celery 从供应商接口同步。"""

import argparse
import os
import sys
from pathlib import Path

import django


def initialize_providers():
    """只补充缺失的供应商，重跑保留已有名称、启用状态、排序及同步时间。"""
    from apps.setting import providers
    from apps.setting.models import ModelProvider

    cloud = ModelProvider.Deployment.CLOUD
    local = ModelProvider.Deployment.LOCAL
    # 排列顺序即新供应商的默认展示顺序，已实现调用适配器的服务首次登记时启用。
    entries = (
        (providers.AZURE, 'Azure OpenAI', cloud),
        (providers.WENXIN, '千帆大模型', cloud),
        ('model_deepseek_provider', 'DeepSeek', cloud),
        ('model_qwen_provider', '通义千问 Qwen', cloud),
        ('model_glm_provider', 'GLM', cloud),
        ('model_kimi_provider', '月之暗面（Kimi）', cloud),
        ('model_anthropic_provider', 'Anthropic', cloud),
        ('model_openai_provider', 'OpenAI', cloud),
        ('model_ollama_provider', 'Ollama', local),
        ('model_vllm_provider', 'vLLM', local),
    )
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


def main():
    """加载目标环境，允许在项目目录外执行初始化脚本。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--settings', default=os.getenv('DJANGO_SETTINGS_MODULE', 'settings.development'))
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    os.environ['DJANGO_SETTINGS_MODULE'] = args.settings
    django.setup()
    initialize_providers()
    print(f'供应商初始化完成（{args.settings}），已存在的记录保持不变。')


if __name__ == '__main__':
    main()
