"""TinyKB 的 Celery 入口，Worker 和 Beat 使用同一份 Django 配置。"""

import os

from celery import Celery
from celery.signals import beat_init

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'settings.production')

app = Celery('tinykb')
app.config_from_object('django.conf:settings', namespace='CELERY')
app.autodiscover_tasks()


@beat_init.connect
def refresh_models_on_start(sender, **kwargs):
    """由唯一的 Beat 在发布启动时立即派发一次目录同步，Web 和 Worker 不重复派发。"""
    scheduler = sender.scheduler
    entry = scheduler.schedule.get('refresh-provider-models')
    if entry is not None:
        # 复用周期任务的队列与过期时间，同时推进上次运行时间，避免首轮 tick 重发。
        scheduler.apply_async(entry)
