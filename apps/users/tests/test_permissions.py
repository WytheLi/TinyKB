"""Django 角色组、业务账户与管理站点的权限边界。"""

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import Group
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from apps.users.models import User
from apps.users.tests.fixtures import make_existing_user


class RoleGroupTests(TestCase):
    """通过 Django 原生权限和管理页面验证授权与角色分配。"""

    @classmethod
    def setUpTestData(cls):
        """使用同一用户模型创建两个独立账户，后台资格与业务角色分别授权。"""
        cls.account = make_existing_user('profile', 'profile@example.org', 'Tiny-Test-42')
        cls.admin = get_user_model().objects.create_superuser(username='admin', email='admin@example.org')
        cls.change_url = reverse('admin:users_user_change', args=[cls.account.pk])

    def test_initial_permissions(self):
        """预置组只包含业务用户的模型权限，不会获得 Django 后台权限。"""
        for name in ('ADMIN', 'USER'):
            self.account.groups.set([Group.objects.get(name=name)])
            account = User.objects.get(pk=self.account.pk)
            self.assertEqual(account.get_group_permissions(), {'users.view_user', 'users.change_user'})
            self.assertTrue(account.has_perms(['users.view_user', 'users.change_user']))
            self.assertFalse(account.is_staff)
            self.assertFalse(account.has_perm('auth.change_user'))
        self.assertFalse(Group.objects.get(name='SESSION').permissions.exists())
        self.assertFalse(self.admin.groups.exists())

    def test_manager_finds_accounts_by_role_permission(self):
        """原生管理器可按组权限查询账户，同时保留已有的组成员反向访问名。"""
        group = self.account.groups.get()
        self.assertIn(self.account, group.tinykb_users.all())
        readers = User.objects.with_perm('users.view_user', include_superusers=False)
        self.assertIn(self.account, readers)
        self.account.groups.clear()
        self.assertNotIn(self.account, readers.all())

    def test_admin_assigns_existing_and_custom_groups(self):
        """在原生组页面管理权限，再从业务用户页面分配多个组。"""
        self.client.force_login(self.admin)
        permission = Permission.objects.get(content_type__app_label='users', codename='view_user')
        added = self.client.post(
            reverse('admin:auth_group_add'), {'name': '只读', 'permissions': [permission.pk], '_save': '1'}
        )
        self.assertEqual(added.status_code, 302)
        reader = Group.objects.get(name='只读')
        session = Group.objects.get(name='SESSION')
        page = self.client.get(self.change_url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, self.account.password)
        response = self.client.post(
            self.change_url,
            {'groups': [reader.pk, session.pk], 'is_active': 'on', '_save': '1'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertSetEqual(set(self.account.groups.all()), {reader, session})
        self.account.refresh_from_db()
        self.assertEqual(self.account.updated_by_id, self.admin.pk)
        self.assertEqual(self.account.get_group_permissions(), {'users.view_user'})

    def test_staff_cannot_assign_groups_with_profile_permission_alone(self):
        """后台工作人员只有业务账户修改权限时不能更改角色归属。"""
        staff = get_user_model().objects.create_user(username='operator', email='operator@example.org', is_staff=True)
        staff.user_permissions.add(Permission.objects.get(content_type__app_label='users', codename='change_user'))
        self.client.force_login(staff)
        response = self.client.post(self.change_url, {'groups': [Group.objects.get(name='ADMIN').pk]})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.account.groups.get().name, 'USER')

    def test_orm_creation_does_not_grant_default_group(self):
        """直接通过 ORM 导入账户时不应触发注册流程中的默认授权。"""
        user = User.objects.create(username='imported', email='imported@example.org', password=make_password(None))
        self.assertFalse(user.groups.exists())
        self.assertFalse(user.has_perm('users.view_user'))
