"""团队与个人模型管理端点。"""

from django.urls import path

from . import views

app_name = 'setting'
urlpatterns = [
    path('team/member', views.Members.as_view(), name='members'),
    path('team/member/_batch', views.BatchMembers.as_view(), name='batch'),
    path('team/member/<str:member_id>', views.Member.as_view(), name='member'),
    path('provider', views.Providers.as_view(), name='providers'),
    path('provider/<str:provider>/<str:method>', views.ProviderAction.as_view(), name='provider_action'),
    *[
        path(f'provider/{method}', views.Catalog.as_view(), {'method': method}, name=method)
        for method in ('model_type_list', 'model_list', 'model_form')
    ],
    path('model', views.Models.as_view(), name='models'),
    path('model/<uuid:model_id>', views.ModelDetail.as_view(), name='model'),
    path('model/<uuid:model_id>/meta', views.ModelMeta.as_view(), name='model_meta'),
]
