"""公共应用的入口和路由边界。"""

from pathlib import Path
from tempfile import TemporaryDirectory

import yaml
from django.apps import apps
from django.conf import settings
from django.test import Client
from django.test import TestCase
from django.urls import URLPattern
from django.urls import get_resolver
from django.urls import resolve
from django.urls import reverse

from apps.common.views import ApiNotFound
from apps.common.views import webui


class CommonViewsTests(TestCase):
    """验证公共视图迁移后仍保持原有路径和路由名。"""

    def test_app_routes(self):
        """业务应用先匹配，未知接口及前端路由由公共应用处理。"""
        self.assertEqual(apps.get_app_config('common').name, 'apps.common')
        self.assertEqual(apps.get_app_config('users').name, 'apps.users')
        self.assertEqual(reverse('user:profile'), '/api/user')
        self.assertIs(resolve('/dataset').func, webui)
        self.assertIs(resolve('/api/missing').func.view_class, ApiNotFound)

    def test_documentation_routes(self):
        """文档入口直接注册在主路由，保留既有路由名和访问地址。"""
        root_names = {pattern.name for pattern in get_resolver().url_patterns if isinstance(pattern, URLPattern)}
        for name, url, kwargs in (
            ('schema', '/schema/', {}),
            ('schema-json', '/doc.json', {'format': 'json'}),
            ('schema-json', '/doc.yaml', {'format': 'yaml'}),
            ('schema-swagger-ui', '/doc/', {}),
            ('swagger-ui', '/docs/', {}),
            ('schema-redoc', '/redoc/', {}),
        ):
            with self.subTest(url=url):
                self.assertIn(name, root_names)
                self.assertEqual(reverse(name, kwargs=kwargs), url)

    def test_swagger_and_redoc(self):
        """原有和新增的文档入口均可匿名访问，UI 脚本来自本地静态资源。"""
        for url in ('/doc/', '/docs/', '/redoc/'):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, '/static/drf_spectacular_sidecar/')
                self.assertContains(response, '/schema/')
                self.assertNotContains(response, 'fonts.googleapis.com')
                if url == '/redoc/':
                    self.assertContains(response, 'img-src \'self\' data:')

    def test_schema_formats_and_security(self):
        """各格式文档一致，并按用户接口的访问要求声明 JWT。"""
        schema = self.client.get('/doc.json').json()
        self.assertTrue(schema['openapi'].startswith('3.'))
        self.assertEqual(yaml.safe_load(self.client.get('/doc.yaml').content), schema)
        self.assertEqual(self.client.get('/schema/', HTTP_ACCEPT='application/json').json(), schema)
        jwt = schema['components']['securitySchemes']['JWT']
        if settings.JWT_AUTH_HEADER_PREFIX == 'Bearer':
            self.assertEqual(jwt['scheme'], 'bearer')
        else:
            self.assertEqual(jwt['name'], 'Authorization')
            self.assertEqual(jwt['in'], 'header')
            self.assertIn(settings.JWT_AUTH_HEADER_PREFIX, jwt['description'])

        # 未声明全局认证时，公开操作可省略 security 字段。
        self.assertFalse(schema.get('security'))
        public = {'login', 'register', 'check_code', 'send_email', 're_password'}
        for name in public | {'profile', 'logout', 'send_email_current', 'reset_password_current'}:
            with self.subTest(name=name):
                method = 'get' if name == 'profile' else 'post'
                operation = schema['paths'][reverse(f'user:{name}')][method]
                self.assertEqual(operation['tags'], ['用户'])
                self.assertIn('default', operation['responses'])
                self.assertEqual(operation.get('security', []), [] if name in public else [{'JWT': []}])
                if name in {'logout', 'send_email_current', 'profile'}:
                    self.assertNotIn('requestBody', operation)

    def test_schema_request_and_response_fields(self):
        """核对标准响应、资料字段及注册凭据的只写属性。"""
        schema = self.client.get('/doc.json').json()

        def component(ref):
            """按文档引用读取真实组件，避免测试依赖组件的自动命名规则。"""
            return schema['components']['schemas'][ref['$ref'].rsplit('/', 1)[-1]]

        paths = schema['paths']
        profile = paths['/api/user']['get']['responses']['200']
        response = component(profile['content']['application/json']['schema'])
        self.assertEqual(set(response['properties']), {'code', 'message', 'data'})
        user = component(response['properties']['data'])
        self.assertEqual(
            set(user['properties']),
            {
                'id',
                'username',
                'email',
                'role',
                'is_active',
                'phone',
                'nick_name',
                'language',
                'date_joined',
                'must_change_password',
            },
        )
        register = paths['/api/user/register']['post']['requestBody']
        fields = component(register['content']['application/json']['schema'])['properties']
        for name in ('code', 'password', 're_password'):
            self.assertTrue(fields[name]['writeOnly'])
        login = paths['/api/user/login']['post']['responses']['200']
        token = component(login['content']['application/json']['schema'])
        self.assertEqual(token['properties']['data']['type'], 'string')

    def test_pagination_parameters(self):
        """分页参数仅出现在路径中，文档与请求序列化器使用相同的边界。"""
        paths = self.client.get('/doc.json').json()['paths']
        pages = [path for path in paths if path.endswith('/{current_page}/{page_size}')]
        self.assertTrue(pages)
        for path in pages:
            with self.subTest(path=path):
                params = [p for p in paths[path]['get']['parameters'] if p['name'] in ('current_page', 'page_size')]
                self.assertEqual(len(params), 2)
                self.assertTrue(all(p['in'] == 'path' and p['required'] for p in params))
                fields = {p['name']: p['schema'] for p in params}
                self.assertEqual(fields['current_page']['minimum'], 0)
                self.assertEqual(fields['page_size']['minimum'], 1)
                self.assertEqual(fields['page_size']['maximum'], 100)

    def test_route_boundaries(self):
        """Vue 深链接不截获 Django 管理站点、API 错误和缺失静态资源。"""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'index.html').write_text('<title>TinyKB</title>', encoding='utf-8')
            with self.settings(STATIC_ROOT=root, WEBUI_DIST=root):
                for path in ('/', '/dataset', '/reset_password', '/missing'):
                    with self.subTest(path=path):
                        self.assertContains(self.client.get(path), 'TinyKB')
                self.assertEqual(self.client.get('/admin/').status_code, 302)
                self.assertNotIn('X-Frame-Options', self.client.get('/chat/public-token'))
                self.assertEqual(self.client.get('/setting')['X-Frame-Options'], 'DENY')
                self.assertEqual(self.client.get('/static/missing.js').status_code, 404)
                missing = self.client.get('/api/unknown')
                self.assertEqual(missing.status_code, 404)
                self.assertEqual(missing.json()['code'], 404)
                post = Client(enforce_csrf_checks=True).post('/api/unknown')
                self.assertEqual(post.status_code, 404)
                self.assertEqual(post.json()['code'], 404)
