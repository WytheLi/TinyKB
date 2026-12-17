from django.test import SimpleTestCase

from core.fields import VectorField


class VectorFieldTests(SimpleTestCase):
    """检查 Django 字段与数据库类型之间的映射。"""

    def test_vector_db_type(self):
        """保留原向量字段的 PostgreSQL 数据类型。"""
        self.assertEqual(VectorField().db_type(None), 'vector')
