"""确保迁移、供应商初始化和远程模型同步的职责独立。"""

from django.test import TestCase
from django.utils import timezone

from apps.setting import providers
from apps.setting.models import ModelProvider
from apps.setting.models import ProviderModel
from scripts.init_model_providers import initialize_providers


class ProviderInitTests(TestCase):
    """验证空库初始化和重复部署。"""

    def test_initialize_providers(self):
        """迁移仅创建目录表，手动初始化只写供应商，不插入任何基础模型。"""
        self.assertFalse(ModelProvider.objects.exists())
        initialize_providers()
        self.assertEqual(ModelProvider.objects.count(), 10)
        self.assertEqual(
            list(providers.active_providers().values_list('code', flat=True)), [providers.AZURE, providers.WENXIN]
        )
        local = ModelProvider.objects.filter(deployment_type=ModelProvider.Deployment.LOCAL)
        self.assertEqual(set(local.values_list('code', flat=True)), {'model_ollama_provider', 'model_vllm_provider'})
        self.assertFalse(ProviderModel.objects.exists())

    def test_repeat_preserves_existing_provider(self):
        """重跑只补缺项，供应商的人工调整和上次同步记录都不被覆盖。"""
        provider = ModelProvider.objects.create(
            code=providers.AZURE, name='自定义资源', sort_order=42, is_active=False, last_synced_at=timezone.now()
        )
        before = ModelProvider.objects.values().get(pk=provider.pk)
        initialize_providers()
        initialize_providers()
        self.assertEqual(ModelProvider.objects.count(), 10)
        self.assertEqual(ModelProvider.objects.values().get(pk=provider.pk), before)
