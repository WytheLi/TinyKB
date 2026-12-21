"""回填完成后再收紧唯一性约束，避免 PostgreSQL 在同一事务内修改有待处理触发器的表。"""

from django.db import migrations
from django.db import models


class Migration(migrations.Migration):
    """去掉已由多对多关系替代的旧外键。"""

    dependencies = [('dataset', '0003_migrate_problems')]
    operations = [
        migrations.RemoveField(
            model_name='problem',
            name='document',
        ),
        migrations.RemoveField(
            model_name='problem',
            name='paragraph',
        ),
        migrations.AddConstraint(
            model_name='problem',
            constraint=models.UniqueConstraint(fields=('dataset', 'content'), name='dataset_problem_unique'),
        ),
    ]
