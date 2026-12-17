"""初始化 TinyKB 的 Django 角色组，保留已有分组和管理员的授权调整。"""

from django.db import migrations


def initialize_role_groups(apps, schema_editor):
    """仅在首次创建角色组时分配默认权限，不改动已有用户的成员关系。"""
    db = schema_editor.connection.alias
    ContentType = apps.get_model('contenttypes', 'ContentType')
    Permission = apps.get_model('auth', 'Permission')
    Group = apps.get_model('auth', 'Group')

    # 新库的 post_migrate 尚未运行，先按业务模型创建所需的两项权限。
    content_type, _ = ContentType.objects.using(db).get_or_create(app_label='users', model='user')
    profile_permissions = []
    for action in ('view', 'change'):
        permission, _ = Permission.objects.using(db).get_or_create(
            content_type=content_type, codename=f'{action}_user', defaults={'name': f'Can {action} user'}
        )
        profile_permissions.append(permission)

    # ADMIN 与 USER 初始均可查看个人资料、修改密码，不因此获得 Django 后台资格。
    for name in ('ADMIN', 'USER'):
        group, created = Group.objects.using(db).get_or_create(name=name)
        if created:
            group.permissions.add(*profile_permissions)

    # SESSION 初始没有业务权限。已有的同名组保留原配置。
    Group.objects.using(db).get_or_create(name='SESSION')


class Migration(migrations.Migration):
    """回退时保留共享的权限组，避免移除已有成员或管理员追加的授权。"""

    dependencies = [
        ('users', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(initialize_role_groups, reverse_code=migrations.RunPython.noop),
    ]
