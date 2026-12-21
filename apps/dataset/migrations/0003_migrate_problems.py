"""将段落独占的问题回填为知识库共享问题，并保持已生成的向量可用。"""

from itertools import groupby
from operator import attrgetter

from django.db import migrations
from django.db.migrations.exceptions import IrreversibleError


def migrate_problems(apps, schema_editor):
    """保留最早问题编号，合计重复项计数，每个段落只保留一份关联及索引。"""
    db = schema_editor.connection.alias
    problems = apps.get_model('dataset', 'Problem').objects.using(db)
    vectors = apps.get_model('embedding', 'Embedding').objects.using(db)
    Link = apps.get_model('dataset', 'ProblemParagraphMapping')
    links = []
    rows = problems.order_by('dataset_id', 'content', 'created_at', 'pk').iterator()
    for _, group in groupby(rows, key=attrgetter('dataset_id', 'content')):
        first = next(group)
        paragraphs = {first.paragraph_id}
        duplicates = []
        for item in group:
            first.hit_num += item.hit_num
            first.star_num += item.star_num
            first.trample_num += item.trample_num
            duplicates.append(item.pk)
            paragraphs.add(item.paragraph_id)
        if duplicates:
            # 旧版允许同一段落重复添加问题。优先保留首条的向量，缺失时从重复项中补回。
            indexed = set(vectors.filter(problem_id=first.pk).values_list('paragraph_id', flat=True))
            keep = []
            for pk, paragraph_id in vectors.filter(problem_id__in=duplicates).values_list('pk', 'paragraph_id'):
                if paragraph_id not in indexed:
                    indexed.add(paragraph_id)
                    keep.append(pk)
            vectors.filter(pk__in=keep).update(problem_id=first.pk, source_id=first.pk)
            first.save(using=db, update_fields=['hit_num', 'star_num', 'trample_num'])
            problems.filter(pk__in=duplicates).delete()
        links.extend(Link(problem_id=first.pk, paragraph_id=pk) for pk in paragraphs)
        if len(links) >= 500:
            Link.objects.using(db).bulk_create(links, batch_size=500)
            links.clear()
    Link.objects.using(db).bulk_create(links, batch_size=500)


def restore_problems(apps, schema_editor):
    """回退时拆分共享问题，阻止旧结构无法容纳的独立问题被静默丢弃。"""
    db = schema_editor.connection.alias
    problems = apps.get_model('dataset', 'Problem').objects.using(db)
    vectors = apps.get_model('embedding', 'Embedding').objects.using(db)
    if problems.filter(paragraphs=None).exists():
        raise IrreversibleError('旧结构不支持未关联段落的问题，请先关联这些问题')
    for item in list(problems.prefetch_related('paragraphs')):
        paragraphs = list(item.paragraphs.all())
        problems.filter(pk=item.pk).update(paragraph=paragraphs[0], document_id=paragraphs[0].document_id)
        for paragraph in paragraphs[1:]:
            copy = problems.create(
                paragraph=paragraph,
                document_id=paragraph.document_id,
                dataset_id=item.dataset_id,
                content=item.content,
                created_by_id=item.created_by_id,
                updated_by_id=item.updated_by_id,
            )
            vectors.filter(problem_id=item.pk, paragraph=paragraph).update(problem_id=copy.pk, source_id=copy.pk)
    apps.get_model('dataset', 'ProblemParagraphMapping').objects.using(db).all().delete()


class Migration(migrations.Migration):
    """单独提交数据迁移，使外键检查先于后续表结构调整完成。"""

    dependencies = [('dataset', '0002_problem_library')]
    operations = [migrations.RunPython(migrate_problems, restore_problems)]
