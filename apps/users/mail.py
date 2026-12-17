"""账户邮件模板与投递异常处理。"""

from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string

from core.exceptions import AppApiException
from core.stat_code import StatCode


def send_verification_email(email, action, code):
    """同时生成纯文本和 HTML 邮件，向调用方返回统一的投递错误。"""
    minutes = settings.VERIFICATION_CODE_EXPIRE_TIME // 60
    html = render_to_string('users/verification.html', {'action': action, 'code': code, 'minutes': minutes})
    try:
        sent = send_mail(
            subject=f'【TinyKB】{action}验证码',
            message=f'您正在{action}，验证码为 {code}，{minutes} 分钟内有效。如非本人操作，请忽略此邮件。',
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[email],
            html_message=html,
        )
        if not sent:
            raise OSError('邮件未发送')
    except (OSError, ValueError) as exc:
        raise AppApiException(StatCode.EMAIL_SEND_ERROR, '邮件发送失败，请稍后重试', 503) from exc
