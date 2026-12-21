from .base import *  # noqa: F403, F401

DEBUG = False
ALLOW_REGISTRATION = env.bool('ALLOW_REGISTRATION', default=False)  # noqa: F405

ALLOWED_HOSTS = env.list('ALLOWED_HOSTS')  # noqa: F405
