"""各应用共用的 OpenAPI 认证方案和标准响应。"""

from drf_spectacular.authentication import TokenScheme
from drf_spectacular.utils import OpenApiParameter
from drf_spectacular.utils import extend_schema_serializer
from rest_framework import serializers

from core.serializers import MAX_PAGE_SIZE
from core.stat_code import StatCode

# 分页值来自路由，避免以查询参数的形式重复出现在接口文档中。
PAGE_PARAMETERS = [
    OpenApiParameter(
        'current_page',
        {'type': 'integer', 'minimum': 0},
        location=OpenApiParameter.PATH,
        description='从 1 开始，传 0 或超过总页数时返回末页。',
    ),
    OpenApiParameter(
        'page_size',
        {'type': 'integer', 'minimum': 1, 'maximum': MAX_PAGE_SIZE},
        location=OpenApiParameter.PATH,
        description='每页记录数。',
    ),
]


class JWTAuthenticationScheme(TokenScheme):
    """从认证类读取 Authorization 前缀，保留文档中 JWT 的方案名称。"""

    target_class = 'core.authentication.JWTTokenAuthentication'
    name = 'JWT'
    # 优先于 DRF TokenAuthentication 的通用扩展。
    priority = 1


@extend_schema_serializer(many=False)
class StandardResponseSerializer(serializers.Serializer):
    """标准成功响应。业务应用按需声明 data，列表也放在 data 内。"""

    code = serializers.IntegerField(read_only=True, default=StatCode.SUCCESS)
    message = serializers.CharField(read_only=True, default='success')


class ActionResponse(StandardResponseSerializer):
    """标准操作返回布尔值。"""

    data = serializers.BooleanField()


class TextResponse(StandardResponseSerializer):
    """操作成功后返回字符串。"""

    data = serializers.CharField()


@extend_schema_serializer(many=False)
class ErrorResponse(serializers.Serializer):
    """业务异常和 HTTP 错误采用统一的错误码与提示信息。"""

    code = serializers.IntegerField()
    message = serializers.CharField()


# 布尔值和字符串响应可直接用于 @extend_schema 的 responses 参数。
ACTION_RESPONSES = {200: ActionResponse, 'default': ErrorResponse}
TEXT_RESPONSES = {200: TextResponse, 'default': ErrorResponse}
