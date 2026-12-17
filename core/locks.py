"""基于 django-redis 的同步任务互斥锁。"""

from functools import wraps
from threading import local

from django.core.cache import cache
from redis.exceptions import LockNotOwnedError
from redis.lock import Lock

# 仅用于配对旧接口 try_lock / un_lock。锁状态和过期时间由 Redis 管理。
_owned = local()


def redis_lock(key: str, timeout: float = 3600, blocking_timeout: float = 5) -> Lock:
    """返回可用作上下文管理器的锁，等待超时抛出 redis.exceptions.LockError。"""
    # 锁使用独立前缀，避免与验证码、用户等业务缓存使用相同的物理键。
    return cache.lock(f'lock:{key}', timeout=timeout, blocking_timeout=blocking_timeout)


def try_lock(key: str, timeout: float = 3600) -> bool:
    """立即尝试获取互斥锁，成功后须在同一线程调用 un_lock。"""
    mutex = redis_lock(key, timeout=timeout)
    if not mutex.acquire(blocking=False):
        return False
    if not hasattr(_owned, 'locks'):
        _owned.locks = {}
    _owned.locks[key] = mutex
    return True


def un_lock(key: str) -> bool:
    """通过 redis-py 的原子令牌比对释放锁，不会误删其他持有者的锁。"""
    mutex = getattr(_owned, 'locks', {}).pop(key, None)
    if mutex is None:
        return False
    try:
        mutex.release()
    except LockNotOwnedError:
        # 任务执行超过租期，锁可能已经被其他进程获得。
        return False
    return True


def lock(lock_key):
    """按固定键或根据函数实参计算的键互斥执行，繁忙时直接返回 None。"""

    def decorate(func):
        """为同步函数添加非阻塞锁。"""

        @wraps(func)
        def run(*args, **kwargs):
            """仅在本次成功获取锁后执行任务，并在异常时释放锁。"""
            key = lock_key(*args, **kwargs) if callable(lock_key) else lock_key
            if not try_lock(key):
                return None
            try:
                return func(*args, **kwargs)
            finally:
                un_lock(key)

        return run

    return decorate
