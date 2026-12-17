"""使用测试配置中的真实 Redis，逐个验证互斥、所有权和释放行为。"""

from uuid import uuid4

from django.core.cache import cache
from django.test import SimpleTestCase
from redis.exceptions import LockError

from core.locks import lock
from core.locks import redis_lock
from core.locks import try_lock
from core.locks import un_lock


class RedisLockTests(SimpleTestCase):
    """每个测试只操作自己生成的锁名。"""

    def setUp(self):
        """避免不同进程间共享测试键。"""
        self.key = uuid4().hex

    def test_contention_does_not_release_owner(self):
        """抢锁失败的调用不得释放已有的锁，也不能执行任务。"""

        @lock(lambda key: key)
        def task(key):
            """返回入参方便确认任务是否执行。"""
            return key

        with redis_lock(self.key) as owner:
            self.assertIsNone(task(self.key))
            self.assertTrue(owner.owned())
            self.assertEqual(task(self.key + '-other'), self.key + '-other')
            with self.assertRaises(LockError):
                with redis_lock(self.key, blocking_timeout=0):
                    self.fail('不应同时进入同一个临界区')
        self.assertEqual(task(self.key), self.key)

    def test_expired_lock_cannot_release_next_owner(self):
        """模拟持有期间锁到期，验证旧令牌无法删除新持有者的锁。"""
        self.assertTrue(try_lock(self.key, timeout=10))
        self.assertGreater(cache.ttl(f'lock:{self.key}'), 0)
        cache.delete(f'lock:{self.key}')
        with redis_lock(self.key) as owner:
            self.assertFalse(un_lock(self.key))
            self.assertTrue(owner.owned())

    def test_release_after_exception(self):
        """任务失败也能及时释放锁，后续请求可以继续执行。"""

        @lock(self.key)
        def task():
            """模拟业务异常。"""
            raise ValueError

        with self.assertRaises(ValueError):
            task()
        self.assertTrue(try_lock(self.key))
        self.assertFalse(try_lock(self.key))
        self.assertTrue(un_lock(self.key))
        self.assertFalse(un_lock(self.key))
