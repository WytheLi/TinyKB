"""函数库接口。"""

from django.urls import path

from . import views

app_name = 'function_lib'
urlpatterns = [
    path('function_lib', views.Functions.as_view(), name='list'),
    path('function_lib/debug', views.TestFunction.as_view(), name='debug'),
    path('function_lib/pylint', views.CheckCode.as_view(), name='pylint'),
    path('function_lib/<uuid:function_lib_id>', views.Detail.as_view(), name='detail'),
    path('function_lib/<int:current_page>/<int:page_size>', views.FunctionPage.as_view(), name='page'),
]
