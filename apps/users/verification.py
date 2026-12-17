"""邮箱验证码的发送、校验和一次性消费。"""

import secrets
from contextlib import contextmanager

from django.conf import settings
from django.core.cache import caches
from django.utils.crypto import constant_time_compare
from django.utils.crypto import salted_hmac
from rest_framework.exceptions import Throttled

from apps.users.fields import normalize_email
from apps.users.mail import send_verification_email
from core.exceptions import AppApiException
from core.locks import redis_lock
from core.stat_code import StatCode

REGISTER = 'register'
RESET_PASSWORD = 'reset_password'
PURPOSES = {REGISTER: '注册账号', RESET_PASSWORD: '重置密码'}


class EmailVerification:
    """以邮箱和用途为单位隔离验证码、发送冷却时间及并发操作。"""

    def __init__(self, email, purpose):
        """仅在 Redis 键中使用邮箱摘要，统一处理邮箱大小写。"""
        self.email = normalize_email(email)
        self.purpose = purpose
        address = salted_hmac('tinykb.email', self.email, algorithm='sha256').hexdigest()
        self.key = f'verify:{purpose}:{address}'
        self.cache = caches['user_cache']

    def _digest(self, code):
        """验证码仅以带有服务端密钥的摘要形式缓存。"""
        return salted_hmac(self.key, code, algorithm='sha256').hexdigest()

    def send(self):
        """为已获准的请求签发验证码，投递失败时允许立即重试。"""
        cooldown = f'{self.key}:cooldown'
        # Redis SET NX 保证并发请求中只有一个能实际发送邮件。
        if not self.cache.add(cooldown, True, timeout=settings.VERIFICATION_CODE_COOLDOWN):
            wait = max(1, self.cache.ttl(cooldown) or 0)
            raise Throttled(wait=wait, detail=f'{wait} 秒内请勿重复发送邮件')

        code = f'{secrets.randbelow(1_000_000):06d}'
        try:
            send_verification_email(self.email, PURPOSES[self.purpose], code)
        except Exception:
            # 包括模板渲染异常在内，投递未完成时不能留下冷却记录。
            self.cache.delete(cooldown)
            raise

        # 仅在发信成功后替换旧码。与消费使用同一把锁，避免误删刚签发的新码。
        with redis_lock(self.key, timeout=30):
            record = {'digest': self._digest(code), 'remaining': 5}
            self.cache.set(self.key, record, timeout=settings.VERIFICATION_CODE_EXPIRE_TIME)

    def _check(self, code):
        """验证失败只扣减剩余次数，不延长有效期。"""
        record = self.cache.get(self.key)
        if record and constant_time_compare(record['digest'], self._digest(code)):
            return
        if record:
            record['remaining'] -= 1
            ttl = self.cache.ttl(self.key)
            if record['remaining'] > 0 and ttl:
                self.cache.set(self.key, record, timeout=ttl)
            else:
                self.cache.delete(self.key)
        raise AppApiException(StatCode.CODE_ERROR, '验证码不正确或已过期')

    def check(self, code):
        """预校验也需互斥扣减错误次数，成功时保留验证码。"""
        with redis_lock(self.key, timeout=30):
            self._check(code)

    @contextmanager
    def verified(self, code):
        """注册或改密写库成功后才一次性消费验证码。"""
        with redis_lock(self.key, timeout=30):
            self._check(code)
            yield
            self.cache.delete(self.key)
