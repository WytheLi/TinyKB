from rest_framework.exceptions import APIException
from rest_framework.exceptions import AuthenticationFailed

from core.stat_code import StatCode


class AppApiException(APIException):
    """可以安全呈现给用户的业务错误。"""

    def __init__(self, code: int, message: str, status_code: int = 400):
        """将业务码与 HTTP 错误类型分开，沿用 DRF 的异常处理流程。"""
        self.code = code
        self.status_code = status_code
        super().__init__(detail=message)


class AppAuthenticationFailed(AuthenticationFailed):
    """JWT 失效时由 DRF 补充 WWW-Authenticate 响应头。"""

    code = StatCode.NOT_AUTHENTICATED
    default_detail = '登录已失效，请重新登录'
