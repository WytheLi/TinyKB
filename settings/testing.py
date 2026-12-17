"""隔离测试数据。只使用内存数据库、测试邮件箱和独立的 Redis 键空间。"""

from uuid import uuid4

from . import base
from .base import *  # noqa: F403, F401

DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}
EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
# 测试不要求预先收集生产静态文件。
WHITENOISE_AUTOREFRESH = True
WHITENOISE_USE_FINDERS = True
TEST_NAMESPACE = uuid4().hex
CACHES = {
    alias: {
        **config,
        'LOCATION': base.env('TEST_REDIS_URL', default='redis://127.0.0.1:6379/15'),
        'KEY_PREFIX': f'tinykb:test:{TEST_NAMESPACE}:{alias}',
    }
    for alias, config in base.CACHES.items()
}
