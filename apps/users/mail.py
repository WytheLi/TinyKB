"""账户邮件模板与投递异常处理。"""

import logging

from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string

from apps.common.email_settings import smtp_connection
from apps.common.models import MailConfiguration
from core.exceptions import AppApiException
from core.stat_code import StatCode

logger = logging.getLogger(__name__)


def send_verification_email(email, action, code):
    """同时生成纯文本和 HTML 邮件，向调用方返回统一的投递错误。"""
    minutes = settings.VERIFICATION_CODE_EXPIRE_TIME // 60
    html = render_to_string('users/verification.html', {'action': action, 'code': code, 'minutes': minutes})
    try:
        config = MailConfiguration.objects.filter(pk=1).first()
        sent = send_mail(
            subject=f'【TinyKB】{action}验证码',
            message=f'您正在{action}，验证码为 {code}，{minutes} 分钟内有效。如非本人操作，请忽略此邮件。',
            from_email=config.from_email if config else settings.DEFAULT_FROM_EMAIL,
            connection=smtp_connection(config) if config else None,
            recipient_list=[email],
            html_message=html,
        )
        if not sent:
            raise OSError('邮件未发送')
    except (OSError, ValueError) as exc:
        # 仅记录错误分类和 SMTP 状态，不记录邮箱、验证码或服务商响应正文。
        code = getattr(exc, 'smtp_code', None)
        logger.error('验证码投递失败 %s smtp_code=%s', type(exc).__name__, code if isinstance(code, int) else '-')
        raise AppApiException(StatCode.EMAIL_SEND_ERROR, '邮件发送失败，请稍后重试', 503) from exc
