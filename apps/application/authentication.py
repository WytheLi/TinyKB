"""只在应用调用端接受 API 密钥和公开会话令牌，管理端仍只接受用户 JWT。"""

from dataclasses import dataclass
from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID
from uuid import uuid4

from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.core.cache import cache
from django.core.cache import caches
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.utils.crypto import constant_time_compare
from rest_framework.authentication import get_authorization_header
from rest_framework.exceptions import NotFound
from rest_framework.exceptions import PermissionDenied
from rest_framework.exceptions import Throttled

from apps.setting.access import require_access
from apps.users.serializers.account import validate_captcha
from core.authentication import JWTTokenAuthentication
from core.exceptions import AppAuthenticationFailed
from core.permissions import WorkspacePermission

from .models import Application
from .models import ApplicationAccessToken
from .models import ApplicationApiKey
from .models import ApplicationPublicAccessClient


@dataclass(frozen=True)
class ApplicationAuth:
    """仅在本次请求内复用已鉴权的应用，不作为所有者的个人凭证。"""

    application: Application
    participant: str
    public: bool
    link: ApplicationAccessToken | None = None
    key: ApplicationApiKey | None = None

    @property
    def application_id(self) -> UUID:
        """凭证范围以本次查询到的关联应用为准。"""
        return self.application.pk


def fingerprint(value):
    """公开链接与访问会话均仅在 Redis 中保留摘要。"""
    return sha256(value.encode()).hexdigest()


def exchange_access_token(access_token, previous='', password='', client='', *, captcha=None):
    """公开链接换取独立、限时的访客会话。"""
    link = ApplicationAccessToken.objects.filter(
        access_token=access_token, is_active=True, application__user__is_active=True
    ).first()
    if link is None:
        raise NotFound('无效的访问链接')
    # 仅复用本应用之前签发的有效客户端标识，客户端不能自行声明访客身份。
    store = caches['token_cache']
    session = store.get('visitor:' + fingerprint(previous)) if previous.startswith('chat-') else None
    client_id = str(uuid4())
    verifier = fingerprint(link.password_hash if link.authentication else '')
    trusted = bool(session and session['link'] == fingerprint(access_token) and session.get('verifier') == verifier)
    if link.authentication and not trusted:
        # 限制每个来源重复尝试。只记录摘要和次数，绝不缓存原始口令。
        key = 'share-login:' + fingerprint(access_token + ':' + client)
        if not password:
            raise PermissionDenied('请输入访问密码和图形验证码' if settings.LOGIN_CAPTCHA else '请输入访问密码')
        validate_captcha(captcha or {})
        cache.add(key, 0, 300)
        if cache.incr(key) > 10:
            raise Throttled(detail='尝试过于频繁，请稍后再试')
        if not check_password(password, link.password_hash):
            raise PermissionDenied('访问密码错误')
        cache.delete(key)
    if trusted:
        client_id = session.get('client_id', client_id)
    token = 'chat-' + token_urlsafe(32)
    # 访客标识跨过当日额度窗口，复用标识仍须提供公开链接，不能延长旧聊天凭证的调用权限。
    store.set(
        'visitor:' + fingerprint(token),
        {'client_id': client_id, 'link': fingerprint(access_token), 'verifier': verifier},
        86400,
    )
    store.set(
        'guest:' + fingerprint(token),
        {
            'application_id': str(link.application_id),
            'link': fingerprint(access_token),
            'client_id': client_id,
            'verifier': verifier,
        },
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
                return self._api_key(token, request)
            return self._guest(token)
        return super().authenticate(request)

    def _api_key(self, token, request):
        """每次调用复核密钥状态和签发人的应用管理权限。"""
        key = (
            ApplicationApiKey.objects.select_related('application__user', 'user')
            .filter(secret_key=token, is_active=True, user__is_active=True, application__user__is_active=True)
            .first()
        )
        if key is None:
            raise AppAuthenticationFailed()
        require_access(key.application, key.user, 'APPLICATION', 'MANAGE')
        origin = request.headers.get('Origin')
        if origin and origin != f'{request.scheme}://{request.get_host()}':
            if not key.allow_cross_domain or (key.cross_domain_list and origin not in key.cross_domain_list):
                raise PermissionDenied('当前密钥不允许此来源跨域调用')
        return key.user, ApplicationAuth(key.application, f'key:{key.pk}', False, key=key)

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
        if link.authentication and session.get('verifier') != fingerprint(link.password_hash):
            raise AppAuthenticationFailed()
        visitor = session.get('client_id') or str(UUID(digest[:32]))
        return link.application.user, ApplicationAuth(link.application, 'guest:' + visitor, True, link=link)


def apply_embedding_policy(request, response):
    """仅在独立聊天入口声明允许嵌入的来源，未启用白名单的链接保持原行为。"""
    token = request.path.rstrip('/').rsplit('/', 1)[-1]
    origins = (
        ApplicationAccessToken.objects.filter(access_token=token, is_active=True, white_active=True)
        .values_list('white_list', flat=True)
        .first()
    )
    if origins is not None:
        response['Content-Security-Policy'] = 'frame-ancestors ' + (' '.join(origins) or '\'none\'')
    return response


def apply_cross_origin(request, response):
    """预检不携带密钥，实际请求须在认证阶段通过该密钥的独立来源校验。"""
    origin = request.headers.get('Origin')
    patch_vary_headers(response, ('Origin',))
    if not origin or not origin.startswith(('https://', 'http://')):
        return response
    if request.method == 'OPTIONS':
        response['Access-Control-Allow-Methods'] = 'GET, POST, PUT, OPTIONS'
        response['Access-Control-Allow-Headers'] = 'Authorization, Content-Type, Accept'
    elif (
        not isinstance(request.auth, ApplicationAuth)
        or not request.auth.key
        or not request.auth.key.allow_cross_domain
    ):
        return response
    response['Access-Control-Allow-Origin'] = origin
    return response


@transaction.atomic
def reserve_question(auth):
    """按访客锁定每日提问额度，跨日首次访问时重置，避免并发超额。"""
    if not isinstance(auth, ApplicationAuth) or not auth.public:
        return None
    today = timezone.localdate()
    client, _ = ApplicationPublicAccessClient.objects.select_for_update().get_or_create(
        pk=auth.participant.split(':')[1], application=auth.application
    )
    if client.access_day != today:
        client.access_day = today
        client.intraday_access_num = 0
    if client.intraday_access_num >= auth.link.access_num:
        raise Throttled(detail='今日提问次数已达上限')
    client.intraday_access_num += 1
    client.access_num += 1
    client.save(update_fields=['access_day', 'intraday_access_num', 'access_num', 'updated_at'])
    return client


@transaction.atomic
def refund_question(reservation):
    """流中断或上游失败时仅退回本次额度，不扣减次日的计数。"""
    if reservation is None:
        return
    client = ApplicationPublicAccessClient.objects.select_for_update().filter(pk=reservation.pk).first()
    if client:
        client.access_num = max(0, client.access_num - 1)
        if client.access_day == reservation.access_day:
            client.intraday_access_num = max(0, client.intraday_access_num - 1)
        client.save(update_fields=['intraday_access_num', 'access_num', 'updated_at'])


class ChatPermission(WorkspacePermission):
    """应用端点可由工作区成员或受限凭证访问。"""

    def has_permission(self, request, view):
        """凭证的资源范围在加载目标应用时检查。"""
        return (
            request.method == 'OPTIONS'
            or isinstance(request.auth, ApplicationAuth)
            or super().has_permission(request, view)
        )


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
    # 仅有调用权的共享成员不能读取、导出或批量标注其他人的对话日志。
    return require_access(application, request.user, 'APPLICATION', 'MANAGE' if logs else permission)
