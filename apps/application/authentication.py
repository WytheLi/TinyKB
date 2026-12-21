"""只在应用调用端接受 API 密钥和公开会话令牌，管理端仍只接受用户 JWT。"""

from dataclasses import dataclass
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID

from django.conf import settings
from django.core.cache import caches
from django.shortcuts import get_object_or_404
from django.utils.crypto import constant_time_compare
from rest_framework.authentication import get_authorization_header
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import PermissionDenied

from apps.setting.access import require_access
from core.authentication import JWTTokenAuthentication
from core.exceptions import AppAuthenticationFailed
from core.permissions import WorkspacePermission

from .models import Application
from .models import ApplicationAccessToken
from .models import ApplicationApiKey


@dataclass(frozen=True)
class ApplicationAuth:
    """仅在本次请求内复用已鉴权的应用，不作为所有者的个人凭证。"""

    application: Application
    participant: str
    public: bool

    @property
    def application_id(self) -> UUID:
        """凭证范围以本次查询到的关联应用为准。"""
        return self.application.pk


def fingerprint(value):
    """公开链接与访问会话均仅在 Redis 中保留摘要。"""
    return sha256(value.encode()).hexdigest()


def exchange_access_token(access_token):
    """公开链接换取独立、限时的访客会话。"""
    link = ApplicationAccessToken.objects.filter(
        access_token=access_token, is_active=True, application__user__is_active=True
    ).first()
    if link is None:
        raise NotFound('无效的访问链接')
    token = 'chat-' + token_urlsafe(32)
    caches['token_cache'].set(
        'guest:' + fingerprint(token),
        {'application_id': str(link.application_id), 'link': fingerprint(access_token)},
        timeout=settings.JWT_EXPIRATION_DELTA,
    )
    return token


class ApplicationAuthentication(JWTTokenAuthentication):
    """对话端点兼容用户 JWT、Bearer 应用密钥以及原始应用凭证。"""

    def authenticate(self, request):
        """识别应用专用前缀，其余凭证按项目统一的 JWT 规则校验。"""
        parts = get_authorization_header(request).split()
        if len(parts) == 2 and parts[0].lower() in {b'bearer', self.keyword.lower().encode()}:
            parts = parts[1:]
        if len(parts) == 1 and parts[0].startswith((b'application-', b'chat-')):
            try:
                token = parts[0].decode('ascii')
            except UnicodeError as exc:
                raise AppAuthenticationFailed() from exc
            if token.startswith('application-'):
                return self._api_key(token)
            return self._guest(token)
        return super().authenticate(request)

    def _api_key(self, token):
        """每次调用复核密钥状态和签发人的应用管理权限。"""
        key = (
            ApplicationApiKey.objects.select_related('application__user', 'user')
            .filter(secret_key=token, is_active=True, user__is_active=True, application__user__is_active=True)
            .first()
        )
        if key is None:
            raise AppAuthenticationFailed()
        require_access(key.application, key.user, 'APPLICATION', 'MANAGE')
        return key.user, ApplicationAuth(key.application, f'key:{key.pk}', False)

    def _guest(self, token):
        """每次核对公开链接的当前摘要，关闭或重置后旧凭证立即失效。"""
        digest = fingerprint(token)
        session = caches['token_cache'].get('guest:' + digest)
        if not session:
            raise AppAuthenticationFailed()
        link = (
            ApplicationAccessToken.objects.select_related('application__user')
            .filter(application_id=session['application_id'], is_active=True, application__user__is_active=True)
            .first()
        )
        if not link or not constant_time_compare(fingerprint(link.access_token), session['link']):
            raise AppAuthenticationFailed()
        return link.application.user, ApplicationAuth(link.application, 'guest:' + digest, True)


class ChatPermission(WorkspacePermission):
    """应用端点可由工作区成员或受限凭证访问。"""

    def has_permission(self, request, view):
        """凭证的资源范围在加载目标应用时检查。"""
        return isinstance(request.auth, ApplicationAuth) or super().has_permission(request, view)


def participant(request):
    """不同访客、密钥和工作区账户的会话上下文相互独立。"""
    if isinstance(request.auth, ApplicationAuth):
        return request.auth.participant
    return f'user:{request.user.pk}'


def application_for(request, application_id, permission='USE', *, logs=False):
    """先核对凭证范围，再加载应用。公开访客无权浏览应用对话日志。"""
    auth = request.auth
    if isinstance(auth, ApplicationAuth):
        if str(auth.application_id) != str(application_id) or permission != 'USE' or (logs and auth.public):
            raise PermissionDenied()
        return auth.application
    # 工作区请求只需要所有者和模型编号，具体模型在发起对话时才按权限加载。
    application = get_object_or_404(Application.objects.select_related('user'), pk=application_id)
    return require_access(application, request.user, 'APPLICATION', permission)
