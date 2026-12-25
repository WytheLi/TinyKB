"""隔离测试数据。只使用内存数据库、测试邮件箱和独立的 Redis 键空间。"""

from uuid import uuid4

from . import base
from .base import *  # noqa: F403, F401

DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}
EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
ALLOW_REGISTRATION = True
LOGIN_CAPTCHA = False
MCP_SERVERS = {}
# 回归测试不加载生产权重，不调用真实供应商。
EMBEDDING_MODEL_NAME = ''
MODEL_VERIFY_ON_SAVE = False
# 回归测试显式注入模拟的供应商配置，不使用开发或生产队列。
QIANFAN_CATALOG_API_KEY = ''
AZURE_OPENAI_CATALOG_ENDPOINT = ''
AZURE_OPENAI_CATALOG_API_KEY = ''
MODEL_PROVIDER_ENDPOINTS = {}
MODEL_CATALOG_API_KEYS = {}
MODEL_CATALOG_MODELS = {}
MODEL_LOCAL_PATHS = {}
FUNCTION_SANDBOX_URL = ''
FUNCTION_SANDBOX_TOKEN = ''
CELERY_BROKER_URL = 'memory://'
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
VECTOR_STORE_NAME = 'local'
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
