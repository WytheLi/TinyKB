"""管理员开户、维护用户资料与修改密码。"""

from django.db import IntegrityError
from django.db import transaction
from django.utils.crypto import constant_time_compare
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from apps.users.fields import normalize_email
from apps.users.models import User
from core.permissions import is_administrator

from .password import PasswordPair
from .register import RegisterSerializer
from .register import RegistrationUsernameField


def protect_administrator(user):
    """业务管理员不能接管其他管理员或拥有 Django 管理站点权限的账户。"""
    if is_administrator(user) or user.is_staff:
        raise PermissionDenied('请通过 Django 管理站点维护管理员账户')


class UserFilter(serializers.Serializer):
    """在用户名、姓名与邮箱中搜索。"""

    email_or_username = serializers.CharField(max_length=254, required=False, allow_blank=True)


class UserDetails(serializers.Serializer):
    """资料修改不接受用户名、密码、角色和后台授权字段。"""

    email = serializers.EmailField(max_length=254)
    nick_name = serializers.CharField(required=False, max_length=64, allow_blank=True)
    phone = serializers.CharField(required=False, max_length=32, allow_blank=True)
    is_active = serializers.BooleanField(required=False)

    def validate_email(self, value):
        """统一账号邮箱的大小写，禁止同一邮箱关联多个账户。"""
        address = normalize_email(value)
        existing = User.objects.filter(email__iexact=address)
        if self.instance:
            existing = existing.exclude(pk=self.instance.pk)
        if existing.exists():
            raise serializers.ValidationError('该邮箱已被使用')
        return address

    def update(self, instance, validated_data):
        """仅更新本次提交的字段，保留账户和业务资源的主键。"""
        if not self.validated_data:
            raise serializers.ValidationError('请提交需要修改的资料')
        for name, value in validated_data.items():
            setattr(instance, name, value)
        try:
            with transaction.atomic():
                instance.save(update_fields=[*validated_data, 'updated_at'])
        except IntegrityError as exc:
            raise serializers.ValidationError('该邮箱已被使用') from exc
        return instance


class NewAccount(UserDetails):
    """管理员只可创建普通业务账户，临时密码必须由用户首次登录时更换。"""

    username = RegistrationUsernameField(min_length=1, max_length=150)
    password = serializers.CharField(write_only=True, min_length=6, max_length=30, trim_whitespace=False)
    re_password = serializers.CharField(write_only=True, required=False, trim_whitespace=False, max_length=30)

    def create(self, validated_data):
        """复用注册序列化器中的原子开户、分组及建团队操作。"""
        if validated_data.pop('re_password', validated_data['password']) != validated_data['password']:
            raise serializers.ValidationError('密码与确认密码不一致')
        return RegisterSerializer.create_account(**validated_data, must_change_password=True)


class ManagedPassword(PasswordPair):
    """管理员下发临时密码，用户首次登录后自行设置正式密码。"""

    def update(self, instance, validated_data):
        """锁定期间校验原会话，防止并发重置后旧会话改写密码。"""
        actor = self.context['request'].user
        initial = self.context.get('initial', False)
        password = validated_data['password']
        if initial:
            if not instance.must_change_password or not constant_time_compare(actor.password, instance.password):
                raise PermissionDenied('请重新登录')
            if instance.check_password(password):
                raise serializers.ValidationError('新密码不能与初始密码相同')
        instance.set_password(password)
        instance.must_change_password = not initial
        instance.updated_by = actor
        instance.save(update_fields=['password', 'must_change_password', 'updated_by', 'updated_at'])
        return instance
