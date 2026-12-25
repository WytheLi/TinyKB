"""管理接口的操作审计，所有工作区别名按同一规则记录。"""

import logging
from ipaddress import ip_address
from uuid import UUID

from django.db import transaction

from core.authentication import SessionAuth

from .models import AuditLog

logger = logging.getLogger(__name__)


def audit_operations(get_response):
    """只记录管理端操作，跳过访客会话和普通查询。"""

    def middleware(request):
        """使用路由模板和类型明确的资源编号，绝不存储请求体、原始网址或令牌。"""
        response = get_response(request)
        if not request.path_info.startswith(('/api/', '/admin/api/')):
            return response
        # 旧对话入口兼容访客凭证，不能把访客行为记到应用所有者名下。
        auth = getattr(request, 'auth', None)
        if auth is not None and not isinstance(auth, SessionAuth):
            return response
        match = request.resolver_match
        view = getattr(getattr(match, 'func', None), 'cls', None)
        if not view or not view.__module__.startswith('apps.') or view.__name__ == 'ApiNotFound':
            return response
        write = request.method in ('POST', 'PUT', 'PATCH', 'DELETE')
        if not write and not (
            request.method == 'GET'
            and (
                'export' in match.route
                or view.__name__ in ('Functions', 'FunctionPage', 'Detail')
                and view.__module__ == 'apps.function_lib.views'
            )
        ):
            return response
        user = getattr(request, 'user', None)
        if not getattr(user, 'is_authenticated', False):
            # 未认证请求没有可信操作人，也不能让无效登录或异常响应额外依赖数据库。
            if view.__module__ == 'apps.users.views':
                logger.info('匿名账户操作 %s %s，状态码 %s', request.method, view.__name__, response.status_code)
            return response
        try:
            address = str(ip_address(request.META.get('REMOTE_ADDR')))
        except ValueError:
            address = None
        entry = AuditLog(
            actor={'id': str(user.pk), 'username': user.get_username()},
            menu=view.__module__.split('.')[1],
            operation=f'{request.method} {view.__name__}',
            targets={
                key: str(value)
                for key, value in match.kwargs.items()
                if key.endswith('_id') and isinstance(value, (int, UUID))
            },
            ip_address=address,
            route=match.route,
            status=response.status_code,
        )
        # 事务回滚时跳过成功记录，审计写入故障由 Django 记录且不重复执行用户操作。
        transaction.on_commit(entry.save, robust=True)
        return response

    return middleware
