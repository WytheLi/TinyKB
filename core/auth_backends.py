"""TinyKB 的用户名和邮箱密码认证。"""

from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q
from django.views.decorators.debug import sensitive_variables


class InactiveAccountError(Exception):
    """凭据正确，但账户已停用。仅供需要区分失败原因的调用方处理。"""


class AuthenticationBackend(ModelBackend):
    """统一处理用户名和邮箱登录，沿用 Django 的会话恢复及权限查询。"""

    @sensitive_variables('password')
    def authenticate(self, request, username=None, password=None, *, email=None, raise_on_inactive=False):
        """username 接受用户名或邮箱，显式传入 email 时只按邮箱查询。"""
        if password is None or (username is not None and email is not None):
            return None
        account = username if username is not None else email
        if not isinstance(account, str) or not account.strip():
            return None

        account = account.strip()
        user_model = get_user_model()
        lookup = Q(email__iexact=account)
        if username is not None:
            # 同时兼容历史用户名和 Django 管理器规范化后保存的用户名。
            lookup |= Q(username__in={account, user_model.normalize_username(account)})

        candidates = user_model._default_manager.filter(lookup)
        if not candidates:
            # 与 Django 默认后端一致，账号不存在时仍执行一次密码哈希。
            user_model().set_password(password)
            return None

        # 只有凭据唯一匹配时才能登录
        matches = [candidate for candidate in candidates if candidate.check_password(password)]
        if len(matches) != 1:
            return None
        user = matches[0]
        if self.user_can_authenticate(user):
            return user
        # 默认遵循 Django 的认证失败约定，业务登录接口保留独立的禁用提示。
        if raise_on_inactive:
            raise InactiveAccountError
        return None

    async def aauthenticate(self, request, **credentials):
        """异步入口复用同一套匹配规则，避免父类只按用户名查询。"""
        return await sync_to_async(self.authenticate)(request, **credentials)
