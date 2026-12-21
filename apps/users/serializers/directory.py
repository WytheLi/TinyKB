"""团队邀请的用户查找。"""

from django.db.models import Q
from rest_framework import serializers

from apps.users.models import User


class DirectoryQuery(serializers.Serializer):
    """只支持按完整用户名或邮箱查找启用的用户。"""

    email_or_username = serializers.CharField(max_length=254)

    def matches(self):
        """限制查询条件和结果数量，不开放用户目录遍历。"""
        term = self.validated_data['email_or_username']
        return User.objects.filter(Q(username=term) | Q(email__iexact=term), is_active=True).order_by('pk')[:10]
