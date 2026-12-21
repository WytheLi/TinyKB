"""用独立的图书接口验证公共响应在 OpenAPI 文档中的结构。"""

from django.test import SimpleTestCase
from django.urls import path
from drf_spectacular.generators import SchemaGenerator
from drf_spectacular.utils import OpenApiParameter
from drf_spectacular.utils import OpenApiResponse
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.generics import ListAPIView

from core.swagger_schema import ErrorResponse
from core.swagger_schema import StandardResponseSerializer


class BookSerializer(serializers.Serializer):
    """图书的输入和输出字段。"""

    title = serializers.CharField()


class BookListResponse(StandardResponseSerializer):
    """仅 data 为列表，外层保留标准响应对象。"""

    data = BookSerializer(many=True)


class BookResponse(StandardResponseSerializer):
    """创建成功后返回单本图书。"""

    data = BookSerializer()


class BookView(ListAPIView):
    """仅为生成文档提供视图元数据。"""

    serializer_class = BookListResponse
    filter_backends = []

    @extend_schema(
        summary='图书列表',
        tags=['馆藏'],
        description='按书名查找',
        parameters=[OpenApiParameter('title', str)],
        responses={200: BookListResponse, 'default': ErrorResponse},
    )
    def get(self, request):
        """列表接口沿用默认认证。"""

    @extend_schema(
        summary='新增图书',
        tags=['录入'],
        request=BookSerializer,
        auth=[],
        responses={201: BookResponse, 409: ErrorResponse, 'default': OpenApiResponse(description='录入异常')},
    )
    def post(self, request):
        """录入接口显式声明公开访问和业务错误。"""


class SchemaResponseTests(SimpleTestCase):
    """检查最终生成的文档结构，避免依赖装饰器内部属性。"""

    def test_non_user_operations(self):
        """验证标准响应以及各视图方法声明的查询参数、认证和状态码。"""
        schema = SchemaGenerator(patterns=[path('books/', BookView.as_view())]).get_schema(public=True)
        operations = schema['paths']['/books/']

        def fields(body):
            """解析请求或响应的组件引用，兼容独立命名的请求组件。"""
            ref = body['content']['application/json']['schema']['$ref']
            return schema['components']['schemas'][ref.rsplit('/', 1)[-1]]['properties']

        listing = operations['get']
        self.assertEqual(listing['summary'], '图书列表')
        self.assertEqual(listing['tags'], ['馆藏'])
        self.assertEqual(listing['description'], '按书名查找')
        self.assertEqual(listing['parameters'][0]['name'], 'title')
        self.assertEqual(listing['security'], [{'JWT': []}])
        result = fields(listing['responses']['200'])
        self.assertEqual(set(result), {'code', 'message', 'data'})
        self.assertEqual(result['data']['type'], 'array')
        self.assertEqual(set(fields(listing['responses']['default'])), {'code', 'message'})

        create = operations['post']
        self.assertEqual(create['summary'], '新增图书')
        self.assertEqual(create['tags'], ['录入'])
        self.assertEqual(create.get('security', []), [])
        self.assertEqual(set(fields(create['requestBody'])), {'title'})
        responses = create['responses']
        self.assertEqual(set(responses), {'201', '409', 'default'})
        self.assertEqual(fields(responses['201'])['data']['$ref'], result['data']['items']['$ref'])
        self.assertEqual(set(fields(responses['409'])), {'code', 'message'})
        self.assertEqual(responses['default']['description'], '录入异常')
