"""应用概览按自然日统计，导出与日志页共用同一组会话筛选条件。"""

from datetime import timedelta
from tempfile import SpooledTemporaryFile

from django.db.models import Count
from django.db.models import F
from django.db.models import Q
from django.db.models import Sum
from django.db.models.functions import TruncDate
from django.http import FileResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

from .models import ApplicationPublicAccessClient
from .models import ChatRecord
from .models import VoteChoices
from .services import chat_list


def statistics(app, dates, *, trend=False, customers_only=False):
    """同一时区、同一时间范围内聚合新增访客及实际提问，空日期补零。"""
    start, end = dates['start_time'], dates['end_time']
    interval = {'created_at__date__range': (start, end)}
    customers = ApplicationPublicAccessClient.objects.filter(application=app, **interval)
    records = ChatRecord.objects.filter(chat__application=app, **interval)
    metrics = {
        'star_num': Count('pk', filter=Q(vote_status=VoteChoices.STAR)),
        'trample_num': Count('pk', filter=Q(vote_status=VoteChoices.TRAMPLE)),
        'tokens_num': Sum(F('message_tokens') + F('answer_tokens'), default=0),
        'chat_record_count': Count('pk'),
        'customer_num': Count('chat__client_id', distinct=True),
    }
    if not trend:
        totals = customers.aggregate(
            customer_added_count=Count('pk'),
            customer_today_added_count=Count('pk', filter=Q(created_at__date=timezone.localdate())),
        )
        return totals if customers_only else {**totals, **records.aggregate(**metrics)}

    counts = customers.values(day=TruncDate('created_at')).annotate(customer_added_count=Count('pk')).order_by('day')
    if customers_only:
        return list(counts)
    additions = {row['day']: row['customer_added_count'] for row in counts}
    usage = {
        row['day']: row for row in records.values(day=TruncDate('created_at')).annotate(**metrics).order_by('day')
    }
    days = (start + timedelta(days=offset) for offset in range((end - start).days + 1))
    return [
        {'day': day, **usage.get(day, dict.fromkeys(metrics, 0)), 'customer_added_count': additions.get(day, 0)}
        for day in days
    ]


def text_cell(sheet, value):
    """访客输入按纯文本写入，避免以等号开头的内容被电子表格执行。"""
    if not isinstance(value, str):
        return value
    cell = WriteOnlyCell(sheet, value=ILLEGAL_CHARACTERS_RE.sub('', value))
    cell.data_type = 's'
    return cell


def export_logs(app, filters):
    """按会话和轮次导出问题、来源与反馈，分批读取避免一次加载全部日志。"""
    book = Workbook(write_only=True)
    sheet = book.create_sheet('对话日志')
    sheet.append(
        [
            '会话ID',
            '摘要',
            '用户问题',
            '优化后问题',
            '回答',
            '用户反馈',
            '引用分段数',
            '分段标题和内容',
            '标注',
            '消耗 tokens',
            '耗时（秒）',
            '提问时间',
        ]
    )
    chats = chat_list(app, filters).values('pk')
    records = ChatRecord.objects.filter(chat_id__in=chats).select_related('chat').prefetch_related('improvements')
    for row in records.order_by('-chat__created_at', 'chat_id', 'index').iterator(chunk_size=200):
        hits = row.details.get('search_step', {}).get('paragraph_list', [])
        data = [
            str(row.chat_id),
            row.chat.abstract,
            row.problem_text,
            row.details.get('problem_padding', {}).get('padding_problem_text', ''),
            row.answer_text,
            row.get_vote_status_display(),
            len(hits),
            '\n'.join(hit.get('title', '') + '\n' + hit['content'] for hit in hits),
            '\n'.join(f'{p.title}\n{p.content}' for p in row.improvements.all()),
            row.message_tokens + row.answer_tokens,
            row.run_time,
            timezone.localtime(row.created_at).strftime('%Y-%m-%d %H:%M:%S'),
        ]
        sheet.append([text_cell(sheet, value) for value in data])
    output = SpooledTemporaryFile(max_size=1024 * 1024)
    book.save(output)
    output.seek(0)
    return FileResponse(output, as_attachment=True, filename='对话日志.xlsx')
