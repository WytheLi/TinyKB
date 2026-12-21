"""应用、访问设置、会话及日志路由。"""

from django.urls import path

from . import chat_views
from . import views

app_name = 'application'
APP = 'application/<uuid:application_id>'
CHAT = APP + '/chat/<uuid:chat_id>'
RECORDS = CHAT + '/chat_record'
RECORD = RECORDS + '/<uuid:chat_record_id>'
PAGE = '/<int:current_page>/<int:page_size>'

urlpatterns = [
    path('application', views.Applications.as_view(), name='application'),
    path('application/profile', views.Profile.as_view(), name='profile'),
    path('application/authentication', views.Exchange.as_view(), name='authentication'),
    path('application' + PAGE, views.ApplicationPage.as_view(), name='application_page'),
    path(APP, views.Detail.as_view(), name='application/operate'),
    path(APP + '/list_dataset', views.AvailableDatasets.as_view(), name='application/dataset'),
    path(APP + '/hit_test', views.HitTest.as_view(), name='hit_test'),
    path(APP + '/api_key', views.Keys.as_view(), name='keys'),
    path(APP + '/api_key/<uuid:api_key_id>', views.KeyDetail.as_view(), name='key_detail'),
    path(APP + '/access_token', views.AccessLink.as_view(), name='application/access_token'),
    path(APP + '/chat/open', chat_views.ChatOpen.as_view(), name='chat_open'),
    path('application/chat/open', chat_views.PreviewOpen.as_view(), name='preview'),
    path('application/chat_message/<uuid:chat_id>', chat_views.Message.as_view(), name='message'),
    path(APP + '/chat', chat_views.Logs.as_view(), name='chats'),
    path(APP + '/chat' + PAGE, chat_views.LogPage.as_view(), name='chat_page'),
    path(CHAT, chat_views.LogDetail.as_view(), name='chat_detail'),
    path(RECORDS + '/', chat_views.Records.as_view(), name='chat_records'),
    path(RECORDS + PAGE, chat_views.RecordPage.as_view(), name='record_page'),
    path(RECORD + '/vote', chat_views.Vote.as_view(), name='vote'),
    path(RECORD + '/improve', chat_views.Improvements.as_view(), name='improvements'),
    path(
        RECORD + '/dataset/<uuid:dataset_id>/document_id/<uuid:document_id>/improve',
        chat_views.Improve.as_view(),
        name='improve',
    ),
]
