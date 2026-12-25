"""确保迁移、供应商初始化和远程模型同步的职责独立。"""

from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from apps.setting import providers
from apps.setting.models import ModelProvider
from apps.setting.models import ProviderModel


class ProviderInitTests(TestCase):
    """验证空库初始化和重复部署。"""

    def test_initialize_providers(self):
        """迁移仅创建目录表，手动初始化只写供应商，不插入任何基础模型。"""
        self.assertFalse(ModelProvider.objects.exists())
        output = StringIO()
        call_command('init_model_providers', stdout=output)
        self.assertIn('供应商初始化完成', output.getvalue())
        self.assertEqual(ModelProvider.objects.count(), 18)
        self.assertEqual(
            set(providers.active_providers().values_list('code', flat=True)), set(providers.ADAPTER_FIELDS)
        )
        local = ModelProvider.objects.filter(deployment_type=ModelProvider.Deployment.LOCAL)
        self.assertEqual(
            set(local.values_list('code', flat=True)),
            {'model_ollama_provider', 'model_vllm_provider', 'model_local_provider', 'model_xinference_provider'},
        )
        self.assertFalse(ProviderModel.objects.exists())

    def test_repeat_preserves_existing_provider(self):
        """重跑只补缺项，供应商的人工调整和上次同步记录都不被覆盖。"""
        provider = ModelProvider.objects.create(
            code=providers.AZURE, name='自定义资源', sort_order=42, is_active=False, last_synced_at=timezone.now()
        )
        before = ModelProvider.objects.values().get(pk=provider.pk)
        call_command('init_model_providers', verbosity=0)
        call_command('init_model_providers', verbosity=0)
        self.assertEqual(ModelProvider.objects.count(), 18)
        self.assertEqual(ModelProvider.objects.values().get(pk=provider.pk), before)

    def test_enable_adapted_provider_on_existing_database(self):
        """升级时仅启用指定适配器，其他人工停用项和原名称保持不变。"""
        ModelProvider.objects.create(code='model_deepseek_provider', name='专用服务', is_active=False)
        ModelProvider.objects.create(code='model_glm_provider', name='停用', is_active=False)
        ModelProvider.objects.create(code='model_qwen_provider', name='测试千问', is_active=False)
        call_command(
            'init_model_providers', '--enable=model_deepseek_provider', '--enable=model_qwen_provider', verbosity=0
        )
        self.assertTrue(providers.active_providers().filter(name='测试千问').exists())
        self.assertTrue(providers.active_providers().filter(name='专用服务').exists())
        self.assertFalse(providers.active_providers().filter(name='停用').exists())

    def test_unsupported_provider_leaves_database_unchanged(self):
        """启用未适配的供应商时，整条命令在写入前失败。"""
        with self.assertRaisesMessage(CommandError, '可启用的供应商'):
            call_command('init_model_providers', '--enable', 'model_anthropic_provider')
        self.assertFalse(ModelProvider.objects.exists())
