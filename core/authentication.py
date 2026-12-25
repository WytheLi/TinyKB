from dataclasses import dataclass

import jwt
from django.apps import apps
from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser
from django.core.cache import caches
from django.utils.crypto import constant_time_compare
from rest_framework.authentication import BaseAuthentication
from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import PermissionDenied

from core.exceptions import AppAuthenticationFailed
from core.jwt_handler import jwt_decode_handler
from core.jwt_handler import jwt_encode_handler
from core.jwt_handler import jwt_payload_handler


@dataclass(frozen=True)
class SessionAuth:
    """仅保留 Redis 会话编号，角色权限由 Django 在当前请求中读取。"""

    jti: str

    def revoke(self):
        """退出登录或修改密码后仅删除当前设备的会话记录。"""
        caches['token_cache'].delete(self.jti)


def issue_token(user: AbstractBaseUser) -> str:
    """缓存会话摘要，Redis 不存储明文 JWT 或完整用户对象。"""
    payload = jwt_payload_handler(user)
    token = jwt_encode_handler(payload)
    caches['token_cache'].set(payload['jti'], user.get_session_auth_hash(), timeout=settings.JWT_EXPIRATION_DELTA)
    return token


class AnonymousAuthentication(BaseAuthentication):
    """登录、注册等公开接口允许客户端携带过期令牌重新认证。"""

    def authenticate(self, request):
        """跳过认证，由公开视图显式声明 AllowAny。"""
        return None


class JWTTokenAuthentication(TokenAuthentication):
    """沿用 DRF 的 Authorization 头解析及认证挑战机制。"""

    keyword = settings.JWT_AUTH_HEADER_PREFIX

    def authenticate(self, request):
        """临时密码会话只能读本人资料、更新密码或退出，不能绕过首登页访问业务接口。"""
        session = super().authenticate(request)
        if session and session[0].must_change_password:
            # 只开放首登改密必需的操作，两个入口按完整命名空间匹配。
            allowed = {
                f'{namespace}:{action}'
                for namespace in ('user', 'management')
                for action in ('profile', 'profile_alias', 'initial_password', 'logout')
            }
            if getattr(request.resolver_match, 'view_name', None) not in allowed:
                raise PermissionDenied('请先修改初始密码')
        return session

    def authenticate_credentials(self, key):
        """核验 JWT、Redis 登录状态、当前密码摘要及账户启用状态。"""
        try:
            payload = jwt_decode_handler(key)
        except jwt.InvalidTokenError as exc:
            raise AppAuthenticationFailed() from exc

        jti = payload['jti']
        cached_hash = caches['token_cache'].get(jti)
        if not cached_hash:
            raise AppAuthenticationFailed()
        # API 按 JWT 配置加载账户，管理站点使用 Django 会话认证。
        user_model = apps.get_model(settings.JWT_USER_MODEL)
        user = user_model.objects.filter(pk=payload['user_id'], is_active=True).first()
        # 改密会改变 Django 会话摘要，无需遍历 Redis 即可令所有旧登录失效。
        if user is None or not constant_time_compare(cached_hash, user.get_session_auth_hash()):
            raise AppAuthenticationFailed()
        return user, SessionAuth(jti)
