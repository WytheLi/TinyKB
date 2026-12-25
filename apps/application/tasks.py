"""应用对话的定期维护。"""

from datetime import timedelta

from celery import shared_task
from django.core.cache import cache
from django.utils import timezone

from .models import Application
from .models import Chat


@shared_task(ignore_result=True)
def clean_application_history():
    """按保留天数分组批量清理，0 表示永久保留。"""
    from .chat import chat_key

    now = timezone.now()
    periods = Application.objects.filter(clean_time__gt=0).order_by().values_list('clean_time', flat=True).distinct()
    for days in periods:
        rows = Chat.objects.filter(application__clean_time=days, created_at__lt=now - timedelta(days=days)).order_by(
            'pk'
        )
        while ids := list(rows.values_list('pk', flat=True)[:500]):
            rows.filter(pk__in=ids).delete()
            cache.delete_many([chat_key(pk) for pk in ids])
