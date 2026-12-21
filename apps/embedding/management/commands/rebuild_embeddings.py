"""重建某个知识库或全部知识库的正文、问题向量。"""

from uuid import UUID

from django.core.management.base import BaseCommand

from apps.dataset.models import Paragraph
from apps.embedding.services import reindex


class Command(BaseCommand):
    """变更嵌入模型后以分批事务更新检索数据。"""

    help = '按当前模型配置重建索引'

    def add_arguments(self, parser):
        """允许仅重建一个数据集。"""
        parser.add_argument('--dataset', type=UUID)

    def handle(self, *args, **options):
        """以主键游标遍历段落，每次只加载一批关联问题。"""
        rows = Paragraph.objects.order_by('pk')
        if options['dataset']:
            rows = rows.filter(dataset_id=options['dataset'])
        total = 0
        remaining = rows
        while batch := list(remaining.values_list('pk', flat=True)[:100]):
            # 游标只保存主键，正文在 reindex 的事务内加锁读取，避免覆盖并发编辑后的索引。
            total += reindex(rows.filter(pk__in=batch).select_for_update())
            remaining = rows.filter(pk__gt=batch[-1])
        self.stdout.write(f'已重建 {total} 个段落的索引')
