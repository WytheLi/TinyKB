"""用户应用的资料响应。"""

from apps.users.serializers import UserSerializer
from core.swagger_schema import StandardResponseSerializer


class ProfileResponse(StandardResponseSerializer):
    """资料字段随实际输出更新，避免文档与接口各维护一份字段列表。"""

    data = UserSerializer()


class DirectoryResponse(StandardResponseSerializer):
    """成员邀请候选列表。"""

    data = UserSerializer(many=True)
