"""使用真实迁移链验证默认角色组的初始化和存量账户升级。"""

from datetime import timedelta

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone


class RoleMigrationTests(TransactionTestCase):
    """使用各版本的历史模型，避免依赖当前用户模型的行为。"""

    before = ('users', '0001_initial')
    after = ('users', '0002_initialize_role_groups')
    roles = ('ADMIN', 'USER', 'SESSION')

    def migrate_to(self, *targets):
        """每次重新读取已应用的迁移，返回本次迁移后的历史模型注册表。"""
        return MigrationExecutor(connection).migrate(list(targets)).apps

    def setUp(self):
        """清理测试库在初次建库时已生成的预置组，用例失败时也恢复到最新迁移。"""
        latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
        self.addCleanup(self.migrate_to, *latest)
        self.old = self.migrate_to(self.before)
        # 反向迁移保留组数据，各用例需要独立构造升级前的状态。
        self.old.get_model('auth', 'Group').objects.filter(name__in=self.roles).delete()

    def assert_profile_permissions(self, group):
        """预置管理组和用户组只授予业务用户的查看和修改权限。"""
        permissions = group.permissions.values_list('content_type__app_label', 'content_type__model', 'codename')
        self.assertEqual(set(permissions), {('users', 'user', 'view_user'), ('users', 'user', 'change_user')})

    def test_first_install_before_post_migrate(self):
        """新库执行数据迁移时，Django 可能尚未创建用户内容类型和默认权限。"""
        content_types = self.old.get_model('contenttypes', 'ContentType')
        # 删除测试库预生成的内容类型及其关联权限，直接运行迁移，不触发 post_migrate。
        content_types.objects.filter(app_label='users', model='user').delete()
        groups = self.migrate_to(self.after).get_model('auth', 'Group')
        for name in ('ADMIN', 'USER'):
            with self.subTest(name=name):
                self.assert_profile_permissions(groups.objects.get(name=name))
        self.assertFalse(groups.objects.get(name='SESSION').permissions.exists())

    def test_existing_groups_and_accounts_are_not_reassigned(self):
        """已有同名组保留自定义授权和空权限，未分组的旧账户不自动加入任何组。"""
        User = self.old.get_model('users', 'User')
        Group = self.old.get_model('auth', 'Group')
        content_type, _ = self.old.get_model('contenttypes', 'ContentType').objects.get_or_create(
            app_label='users', model='user'
        )
        custom = self.old.get_model('auth', 'Permission').objects.create(
            content_type=content_type, codename='export_user', name='导出账户'
        )
        admin = Group.objects.create(name='ADMIN')
        reader = Group.objects.create(name='USER')
        session = Group.objects.create(name='SESSION')
        reader.permissions.add(custom)
        session.permissions.add(custom)
        member = User.objects.create(username='member', email='member@example.org', password='!member')
        member.groups.add(reader, session)
        unassigned = User.objects.create(username='legacy', email='legacy@example.org', password='!legacy')

        new = self.migrate_to(self.after)
        Group = new.get_model('auth', 'Group')
        User = new.get_model('users', 'User')
        self.assertFalse(Group.objects.get(pk=admin.pk).permissions.exists())
        for group in (reader, session):
            self.assertEqual(Group.objects.get(pk=group.pk).permissions.get().pk, custom.pk)
        upgraded = User.objects.get(pk=member.pk)
        self.assertSetEqual(set(upgraded.groups.values_list('pk', flat=True)), {reader.pk, session.pk})
        self.assertFalse(User.objects.get(pk=unassigned.pk).groups.exists())

    def test_rollback_and_retry_only_fill_missing_groups(self):
        """回滚不删除共享组，重试只补缺失的组和权限，不恢复管理员已撤销的授权。"""
        Group = self.migrate_to(self.after).get_model('auth', 'Group')
        ids = dict(Group.objects.filter(name__in=self.roles).values_list('name', 'pk'))
        Group.objects.get(name='USER').permissions.clear()

        old = self.migrate_to(self.before)
        Group = old.get_model('auth', 'Group')
        self.assertEqual(dict(Group.objects.filter(name__in=self.roles).values_list('name', 'pk')), ids)
        self.assert_profile_permissions(Group.objects.get(name='ADMIN'))
        self.assertFalse(Group.objects.get(name='USER').permissions.exists())

        # 模拟部分初始化数据缺失，避免将“重试”误实现为重置所有组的权限。
        Group.objects.get(name='ADMIN').delete()
        old.get_model('auth', 'Permission').objects.filter(
            content_type__app_label='users', content_type__model='user', codename='view_user'
        ).delete()
        Group = self.migrate_to(self.after).get_model('auth', 'Group')
        self.assert_profile_permissions(Group.objects.get(name='ADMIN'))
        self.assertFalse(Group.objects.get(pk=ids['USER']).permissions.exists())
        self.assertEqual(Group.objects.get(name='SESSION').pk, ids['SESSION'])

    def test_initialize_teams_preserves_joined_time_and_groups(self):
        """团队初始化不覆盖历史账户的加入日期、审计时间和分组。"""
        old = self.migrate_to(self.after)
        OldUser = old.get_model('users', 'User')
        group = old.get_model('auth', 'Group').objects.get(name='USER')
        history = {}
        for days in (7, 90):
            name = f'legacy{days}'
            user = OldUser.objects.create(username=name, email=f'{name}@example.org', password='!legacy')
            user.groups.add(group)
            # 直接更新历史值，避开 auto_now_add，确保两条记录的创建时间不同。
            created_at = timezone.now() - timedelta(days=days)
            OldUser.objects.filter(pk=user.pk).update(created_at=created_at)
            history[user.pk] = (created_at, user.updated_at, user.date_joined)

        migrated = self.migrate_to(('setting', '0002_initialize_teams'))
        User = migrated.get_model('users', 'User')
        Team = migrated.get_model('setting', 'Team')
        for pk, (created_at, updated_at, joined) in history.items():
            with self.subTest(pk=pk):
                user = User.objects.get(pk=pk)
                self.assertEqual(user.date_joined, joined)
                self.assertEqual(Team.objects.get(user_id=pk).name, f'{user.username}的团队')
                self.assertEqual((user.created_at, user.updated_at), (created_at, updated_at))
                self.assertEqual(user.groups.get().pk, group.pk)
