from django.apps import AppConfig


class CommonConfig(AppConfig):
    """提供公共视图并注册项目级文档扩展。"""

    name = 'apps.common'
    verbose_name = '公共服务'
