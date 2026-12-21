from django.urls import path
from django.urls import re_path
from django.views.decorators.clickjacking import xframe_options_exempt

from .system_views import EmailSetting
from .system_views import SystemProfile
from .views import ApiNotFound
from .views import webui

urlpatterns = [
    path('api/profile', SystemProfile.as_view(), name='system_profile'),
    path('api/email_setting', EmailSetting.as_view(), name='email_setting'),
    # 只有独立的公开聊天入口可以嵌入外站，工作区仍使用 Django 默认保护。
    re_path(r'^(?:ui/)?chat/[^/]+/?$', xframe_options_exempt(webui), name='embedded_chat'),
    re_path(r'^api(?:/.*)?$', ApiNotFound.as_view()),
    # 后台、接口文档和静态资源下的无效路径不应落入 Vue 路由。
    re_path(r'^(?!(?:admin|api|static|docs?|redoc|schema)(?:/|$)).*$', webui, name='webui'),
]
