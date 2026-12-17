from typing import Any

from django.http import JsonResponse

from core.stat_code import StatCode


class StandardResponse(JsonResponse):
    """所有业务 API 统一使用 code、message 和可选的 data。"""

    def __init__(self, code: int = StatCode.SUCCESS, msg: str = 'success', data: Any = None, **kwargs):
        """区分无数据和 False、0 等合法业务值。"""
        content = {'code': code, 'message': msg}
        if data is not None:
            content['data'] = data
        super().__init__(content, **kwargs)
        self['Cache-Control'] = 'no-store'
