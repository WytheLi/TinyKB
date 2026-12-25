"""默认工作区与管理端的兼容路径。别名复用业务视图及权限，文档只列出主入口。"""

from django.urls import path
from django.urls import re_path

from apps.application import urls as application
from apps.common.system_views import EmailSetting
from apps.common.system_views import SystemProfile
from apps.common.views import ApiNotFound
from apps.dataset import urls as dataset
from apps.function_lib import urls as tools
from apps.setting import urls as setting
from apps.users import urls as users

# 仅暴露开源版实际存在的 default 工作区，未知标识不得回退到默认账户资源。
SOURCES = {'application': 'application', 'dataset': 'knowledge', 'model': 'model', 'function_lib': 'tool'}


def aliases():
    """以原路由为准注册别名，保留各接口的方法限制和默认参数。"""
    workspace, management = [], []
    for module in (users, setting, dataset, tools, application):
        for item in module.urlpatterns:
            route = str(item.pattern)
            prefix, _, suffix = route.partition('/')
            callback = item.callback
            view = callback.cls.as_view(**{**callback.initkwargs, 'schema': None})
            if prefix in SOURCES:
                alias = 'workspace/default/' + SOURCES[prefix]
                if suffix:
                    alias += '/' + suffix
                workspace.append(path(alias, view, item.default_args))
                # 模型推理接口接受应用调用者，目标版本在管理 API 根路径挂载这三个方法。
                if prefix == 'model' and route.endswith(('/embed_documents', '/embed_query', '/compress_documents')):
                    management.append(path(route, view, item.default_args))
                if prefix == 'dataset' and suffix in ('document/template/export', 'document/table_template/export'):
                    workspace.append(path('workspace/knowledge/' + suffix, view, item.default_args))
            elif prefix == 'file':
                workspace.append(path('oss/' + route, view, item.default_args))
            else:
                management.append(path(route, view, item.default_args, name=item.name))
    management.extend(
        [
            path('profile', SystemProfile.as_view(schema=None)),
            path('email_setting', EmailSetting.as_view(schema=None)),
            *workspace,
            re_path(r'^.*$', ApiNotFound.as_view()),
        ]
    )
    return workspace, management


workspace_api, admin_api = aliases()
