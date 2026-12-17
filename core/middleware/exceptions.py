import logging

from django.utils.deprecation import MiddlewareMixin
from redis.exceptions import LockError
from redis.exceptions import RedisError
from rest_framework.views import exception_handler

from core.response import StandardResponse

logger = logging.getLogger(__name__)


def first_message(detail):
    """取出 DRF 字段、列表及嵌套对象的首条校验提示。"""
    while isinstance(detail, (dict, list, tuple)):
        if not detail:
            return '请求参数错误'
        detail = next(iter(detail.values())) if isinstance(detail, dict) else detail[0]
    return str(detail)


def handle_exception(exc, context):
    """统一 DRF 已知错误，保留事务回滚、认证挑战和限流等待时间。"""
    response = exception_handler(exc, context)
    if response is None:
        # 未处理异常交给 Django 中间件，避免重复记录。
        return None
    status = response.status_code
    headers = {name: response[name] for name in ('WWW-Authenticate', 'Retry-After') if name in response}
    return StandardResponse(
        code=getattr(exc, 'code', status), msg=first_message(response.data), status=status, headers=headers
    )


class AppExceptionMiddleware(MiddlewareMixin):
    """只处理 API 未捕获异常，不影响管理站点及静态资源。"""

    def process_exception(self, request, exception):
        """记录堆栈，不将内部路径、连接参数等细节返回给客户端。"""
        if not request.path_info.startswith('/api/'):
            return None
        if isinstance(exception, LockError):
            return StandardResponse(429, '请求正在处理中，请稍后重试', status=429)
        logger.error('Exception occurred: %s %s', request.method, request.path_info, exc_info=exception)
        if isinstance(exception, RedisError):
            return StandardResponse(503, '缓存服务暂不可用，请稍后重试', status=503)
        return StandardResponse(500, '服务器内部错误', status=500)
