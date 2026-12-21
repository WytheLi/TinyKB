"""业务接口共用的请求校验和字段约束。"""

from math import isfinite

from rest_framework import serializers

MAX_PAGE_SIZE = 100


def validated(serializer, data, **options):
    """只返回通过校验的参数，校验错误由 DRF 异常处理器统一包装。"""
    instance = serializer(data=data, **options)
    instance.is_valid(raise_exception=True)
    return instance.validated_data


class PaginationSerializer(serializers.Serializer):
    """保留 get_page 对页码 0 的末页处理，并限制每次查询的记录数。"""

    current_page = serializers.IntegerField(min_value=0)
    page_size = serializers.IntegerField(min_value=1, max_value=MAX_PAGE_SIZE)


class SimilarityField(serializers.FloatField):
    """只接受有限的相似度，混合检索可显式指定上限为 2。"""

    def __init__(self, **kwargs):
        """统一相似度范围，各接口可自行指定默认值。"""
        super().__init__(min_value=0, max_value=kwargs.pop('max_value', 1), **kwargs)

    def to_internal_value(self, data):
        """NaN 与上下界比较均为假，需在范围校验前显式排除。"""
        value = super().to_internal_value(data)
        if not isfinite(value):
            self.fail('invalid')
        return value
