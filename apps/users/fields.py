"""业务账户的邮箱字段约束。"""

from django.db import models


def normalize_email(value):
    """注册、验证码与新建账户使用同一套邮箱大小写规则。"""
    return (value or '').strip().lower()


class AccountEmailField(models.EmailField):
    """Django 用户管理器允许缺省邮箱，TinyKB 新账户必须有邮箱。"""

    def pre_save(self, model_instance, add):
        """仅在新建时规范化并校验，避免更新密码或登录时间时改写历史邮箱。"""
        value = super().pre_save(model_instance, add)
        if not add:
            return value
        email = normalize_email(value)
        if not email:
            raise ValueError('邮箱不能为空')
        setattr(model_instance, self.attname, email)
        return email
