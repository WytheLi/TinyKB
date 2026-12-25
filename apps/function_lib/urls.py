"""函数库接口。"""

from django.urls import path

from . import tool_views
from . import views

app_name = 'function_lib'
urlpatterns = [
    path('workspace/internal/tool', tool_views.Templates.as_view(), name='tool_templates'),
    path('function_lib/import', tool_views.ImportTool.as_view(), name='import_tool'),
    path('function_lib/<uuid:function_lib_id>/export', tool_views.ExportTool.as_view(), name='export_tool'),
    path('function_lib/<uuid:function_lib_id>/edit_icon', tool_views.ToolIcon.as_view(), name='tool_icon'),
    path(
        'function_lib/<uuid:function_lib_id>/add_internal_tool', tool_views.InstallTool.as_view(), name='install_tool'
    ),
    path('application/<uuid:application_id>/mcp_tools', tool_views.MCPTools.as_view(), name='mcp_tools'),
    path('function_lib', views.Functions.as_view(), name='list'),
    path('function_lib/debug', views.TestFunction.as_view(), name='debug'),
    path('function_lib/pylint', views.CheckCode.as_view(), name='pylint'),
    path('function_lib/<uuid:function_lib_id>', views.Detail.as_view(), name='detail'),
    path('function_lib/<int:current_page>/<int:page_size>', views.FunctionPage.as_view(), name='page'),
]
