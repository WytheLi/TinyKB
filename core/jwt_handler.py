"""JWT 编解码，令牌内不保存邮箱、密码或角色。"""

from datetime import timedelta
from uuid import uuid4

import jwt
from django.conf import settings
from django.utils import timezone


def jwt_payload_handler(user):
    """每次登录分配独立 jti，支持同账号多端登录和单独退出。"""
    now = timezone.now()
    return {
        'user_id': user.pk,
        'jti': uuid4().hex,
        'iat': now,
        'exp': now + timedelta(seconds=settings.JWT_EXPIRATION_DELTA),
    }


def jwt_encode_handler(payload):
    """用服务端指定的固定算法签发 JWT。"""
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def jwt_decode_handler(token):
    """强制校验签名、有效期和业务必需的声明。"""
    payload = jwt.decode(
        token,
        settings.SECRET_KEY,
        algorithms=[settings.JWT_ALGORITHM],
        leeway=settings.JWT_LEEWAY,
        options={'require': ['user_id', 'jti', 'iat', 'exp']},
    )
    if type(payload['user_id']) is not int or not isinstance(payload['jti'], str):
        raise jwt.InvalidTokenError('无效的会话标识')
    return payload
