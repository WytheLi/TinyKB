"""PostgreSQL 向量扩展字段。"""

from django.db import models


class VectorField(models.Field):
    """映射到不限制维度的 pgvector 字段。启用该字段的数据库需安装 vector 扩展。"""

    def db_type(self, connection):
        """保留扩展的原生类型名，供 Django 生成建表语句使用。"""
        return 'vector'
