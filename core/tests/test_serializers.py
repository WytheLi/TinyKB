"""共享请求参数的类型转换与边界。"""

from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError

from core.pagination import page
from core.serializers import SimilarityField


class RequestParameterTests(SimpleTestCase):
    """列表和命中测试在各应用中使用相同的校验规则。"""

    def test_pagination(self):
        """分页使用校验后的整数，页码 0 保留 Django 的末页行为。"""
        result = page(range(101), '0', '100', str)
        self.assertEqual(result, {'total': 101, 'records': ['100'], 'current': 2, 'size': 100})
        for number, size in ((-1, 10), ('bad', 10), (1, 0), (1, 101)):
            with self.subTest(number=number, size=size), self.assertRaises(ValidationError):
                page([], number, size, str)

    def test_similarity(self):
        """接受两个边界及中间值，拒绝超出范围和非有限的数值。"""
        field = SimilarityField()
        for value in ('0', '0.55', '1'):
            self.assertEqual(field.run_validation(value), float(value))
        for value in ('-0.1', '1.1', 'NaN', 'inf', '-inf'):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                field.run_validation(value)
