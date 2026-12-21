"""为启用团队功能前注册的用户补建个人团队。"""

from django.db import migrations


def initialize_teams(apps, schema_editor):
    """分批迁移历史用户，已存在的团队及其成员保留原样。"""
    db = schema_editor.connection.alias
    User = apps.get_model('users', 'User')
    Team = apps.get_model('setting', 'Team')
    teams = Team.objects.using(db)
    accounts = User.objects.using(db).exclude(pk__in=teams.values('user_id')).values_list('pk', 'username')
    batch = []
    for pk, name in accounts.iterator(chunk_size=500):
        batch.append(Team(user_id=pk, name=f'{name}的团队', created_by_id=pk, updated_by_id=pk))
        if len(batch) == 500:
            teams.bulk_create(batch, ignore_conflicts=True)
            batch.clear()
    if batch:
        teams.bulk_create(batch, ignore_conflicts=True)


class Migration(migrations.Migration):
    """回退数据迁移时保留现有授权和成员。"""

    dependencies = [('setting', '0001_initial')]
    operations = [migrations.RunPython(initialize_teams, reverse_code=migrations.RunPython.noop)]
