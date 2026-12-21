"""加载项目任务应用，确保 shared_task 使用 TinyKB 的队列配置。"""

from .celery import app as celery_app

__all__ = ('celery_app',)
