"""TinyKB 管理站点、接口文档和各应用的主路由。"""

from django.contrib import admin
from django.urls import include
from django.urls import path
from django.urls import re_path
from drf_spectacular.views import SpectacularAPIView
from drf_spectacular.views import SpectacularRedocView
from drf_spectacular.views import SpectacularSwaggerView

from apps.common.views import ApiNotFound
from apps.dataset.operations import ReadFile
from tinykb.workspace_urls import admin_api
from tinykb.workspace_urls import workspace_api

urlpatterns = [
    # 兼容入口排在 Django 站点的兜底路由前，保留站点自身登录和管理功能。
    path('admin/api/', include((admin_api, 'management'))),
    path('admin/oss/file/<uuid:file_id>', ReadFile.as_view(schema=None)),
    path('admin/', admin.site.urls),
    path('api/', include(workspace_api)),
    path('chat/api/', include('apps.application.public_urls')),
    re_path(r'^chat/api(?:/.*)?$', ApiNotFound.as_view()),
    # 文档页面共用 schema，保留原有下载地址和两条 Swagger UI 入口。
    path('schema/', SpectacularAPIView.as_view(), name='schema'),
    re_path(r'^doc\.(?P<format>json|yaml)$', SpectacularAPIView.as_view(), name='schema-json'),
    path('doc/', SpectacularSwaggerView.as_view(url_name='schema'), name='schema-swagger-ui'),
    path('docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    path('redoc/', SpectacularRedocView.as_view(template_name='common/redoc.html'), name='schema-redoc'),
    path('api/', include('apps.users.urls')),
    path('api/', include('apps.setting.urls')),
    path('api/', include('apps.dataset.urls')),
    path('api/', include('apps.application.urls')),
    path('api/', include('apps.function_lib.urls')),
    # 公共路由包含未知接口和前端深链接的兜底规则，必须放在所有业务应用之后。
    path('', include('apps.common.urls')),
]
