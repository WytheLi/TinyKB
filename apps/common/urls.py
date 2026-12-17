from django.urls import re_path

from .views import ApiNotFound
from .views import webui

urlpatterns = [
    re_path(r'^api(?:/.*)?$', ApiNotFound.as_view()),
    # 后台、接口文档和静态资源下的无效路径不应落入 Vue 路由。
    re_path(r'^(?!(?:admin|api|static|docs?|redoc|schema)(?:/|$)).*$', webui, name='webui'),
]
