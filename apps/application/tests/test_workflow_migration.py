"""验证从既有简易应用升级后，启动定时任务不会删除历史记录。"""

from datetime import timedelta

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

from apps.application.models import Application
from apps.application.models import Chat
from apps.application.tasks import clean_application_history


class ApplicationUpgradeTests(TransactionTestCase):
    """使用测试库的历史模型模拟升级前已存在的应用和会话。"""

    def migrate(self, targets):
        """按真实迁移图还原或升级数据库。"""
        return MigrationExecutor(connection).migrate(targets).apps

    def test_legacy_chat_retention(self):
        """原应用继续永久保留，只有新增应用默认启用清理。"""
        latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
        self.addCleanup(self.migrate, latest)
        old = self.migrate([('application', '0002_application_configuration')])
        owner = old.get_model('users', 'User').objects.create(
            username='before', email='before@example.org', password='!'
        )
        app = old.get_model('application', 'Application').objects.create(name='已有应用', user=owner)
        chats = old.get_model('application', 'Chat').objects
        chat = chats.create(application=app, participant='visitor', abstract='已有历史')
        chats.filter(pk=chat.pk).update(created_at=timezone.now() - timedelta(days=365))
        self.migrate(latest)
        existing = Application.objects.get(pk=app.pk)
        self.assertEqual((existing.type, existing.clean_time), ('SIMPLE', 0))
        new = Application.objects.create(user_id=owner.pk, name='新建应用')
        self.assertEqual(new.clean_time, 180)
        clean_application_history()
        self.assertTrue(Chat.objects.filter(pk=chat.pk, is_deleted=False).exists())
