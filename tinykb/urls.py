"""TinyKB 管理站点、接口文档和各应用的主路由。"""

from django.contrib import admin
from django.urls import include
from django.urls import path
from django.urls import re_path
from drf_spectacular.views import SpectacularAPIView
from drf_spectacular.views import SpectacularRedocView
from drf_spectacular.views import SpectacularSwaggerView

urlpatterns = [
    path('admin/', admin.site.urls),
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
