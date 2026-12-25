"""团队与个人模型管理端点。"""

from django.urls import path

from . import apply_views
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
    path('model/<uuid:model_id>/model_params_form', views.ModelParamsForm.as_view(), name='model_params_form'),
    path('model/<uuid:model_id>/pause_download', views.PauseDownload.as_view(), name='pause_download'),
    path('model/<uuid:model_id>/embed_documents', apply_views.EmbedDocuments.as_view(), name='embed_documents'),
    path('model/<uuid:model_id>/embed_query', apply_views.EmbedQuery.as_view(), name='embed_query'),
    path(
        'model/<uuid:model_id>/compress_documents', apply_views.CompressDocuments.as_view(), name='compress_documents'
    ),
    path('valid/<str:valid_type>/<int:valid_count>', apply_views.Capacity.as_view(), name='valid'),
]
