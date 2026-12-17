from django.apps import AppConfig


class UsersConfig(AppConfig):
    """统一用户模型，分别控制业务角色和后台访问资格。"""

    name = 'apps.users'
    # 显式保留旧标签，使迁移记录、内容类型及权限名称在目录调整后保持一致。
    label = 'users'
    verbose_name = 'TinyKB 用户'
