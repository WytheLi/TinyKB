"""仅用于构造已有业务账户的测试数据。"""

from django.contrib.auth.models import Group

from apps.users.models import User


def make_existing_user(username, email, password):
    """准备已加入普通用户组的账户，注册行为由独立的接口和序列化器测试覆盖。"""
    user = User(username=username, email=email)
    user.set_password(password)
    user.save()
    user.groups.add(Group.objects.get(name='USER'))
    return user
