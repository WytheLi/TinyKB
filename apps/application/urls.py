"""应用、访问设置、会话及日志路由。"""

from django.urls import path

from . import attachments
from . import chat_views
from . import invocation
from . import portable
from . import views
from . import workflow_views as workflow

app_name = 'application'
APP = 'application/<uuid:application_id>'
CHAT = APP + '/chat/<uuid:chat_id>'
RECORDS = CHAT + '/chat_record'
RECORD = RECORDS + '/<uuid:chat_record_id>'
IMPROVE = RECORD + '/dataset/<uuid:dataset_id>/document_id/<uuid:document_id>/improve'
STATS = APP + '/statistics/'
PAGE = '/<int:current_page>/<int:page_size>'

urlpatterns = [
    path('application/import', portable.ApplicationImport.as_view(), name='import'),
    path(APP + '/export', portable.ApplicationExport.as_view(), name='export'),
    path('application/chat_file', attachments.ChatUpload.as_view(), name='chat_file_upload'),
    path('application/chat_file/<uuid:file_id>', attachments.ChatDownload.as_view(), name='chat_file_download'),
    path('chat_message/<uuid:chat_id>', chat_views.Message.as_view(schema=None)),
    path(APP + '/open', chat_views.ChatOpen.as_view(schema=None)),
    path(APP + '/add_knowledge', chat_views.AddKnowledge.as_view(), name='add_knowledge'),
    path(APP + '/application_stats', chat_views.Statistics.as_view(trend=True, schema=None)),
    path(
        RECORD + '/knowledge/<uuid:dataset_id>/document/<uuid:document_id>/improve',
        chat_views.Improve.as_view(schema=None),
    ),
    path(
        RECORD + '/knowledge/<uuid:dataset_id>/document/<uuid:document_id>/paragraph/<uuid:paragraph_id>/improve',
        chat_views.DeleteImprovement.as_view(schema=None),
    ),
    path(APP + '/application_key', views.Keys.as_view(schema=None)),
    path(APP + '/application_key/<uuid:api_key_id>', views.KeyDetail.as_view(schema=None)),
    path(APP + '/application_version', workflow.Versions.as_view(schema=None)),
    path(APP + '/application_version' + PAGE, workflow.VersionPage.as_view(schema=None)),
    path(APP + '/application_version/<uuid:work_flow_version_id>', workflow.Snapshot.as_view(schema=None)),
    path(RECORDS, chat_views.Records.as_view(schema=None)),
    path('application/chat_workflow/open', workflow.PreviewFlow.as_view(), name='preview_flow'),
    path(APP + '/publish', workflow.Publish.as_view(), name='publish'),
    path(APP + '/work_flow_version', workflow.Versions.as_view(), name='versions'),
    path(APP + '/work_flow_version' + PAGE, workflow.VersionPage.as_view(), name='version_page'),
    path(APP + '/work_flow_version/<uuid:work_flow_version_id>', workflow.Snapshot.as_view(), name='version'),
    path(APP + '/model_params_form/<uuid:model_id>', workflow.ModelParameters.as_view(), name='model_params'),
    path(APP + '/function_lib', workflow.Functions.as_view(), name='functions'),
    path(APP + '/function_lib/<uuid:function_lib_id>', workflow.FunctionDetail.as_view(), name='function_detail'),
    path(APP + '/speech_to_text', invocation.SpeechToText.as_view(), name='stt'),
    path(APP + '/text_to_speech', invocation.TextToSpeech.as_view(), name='tts'),
    path(APP + '/play_demo_text', invocation.DemoVoice.as_view(), name='demo_voice'),
    path(APP + '/chat/completions', invocation.Completions.as_view(), name='completions'),
    path(APP + '/chat/client' + PAGE, invocation.ClientHistory.as_view(), name='client_history'),
    path(APP + '/chat/client/<uuid:chat_id>', invocation.ClientDelete.as_view(), name='client_delete'),
    path('application', views.Applications.as_view(), name='application'),
    path('application/profile', views.Profile.as_view(), name='profile'),
    path('application/embed', views.Embed.as_view(), name='embed'),
    path('application/authentication', views.Exchange.as_view(), name='authentication'),
    path('application' + PAGE, views.ApplicationPage.as_view(), name='application_page'),
    path(APP, views.Detail.as_view(), name='application/operate'),
    path(APP + '/list_dataset', views.AvailableDatasets.as_view(), name='application/dataset'),
    path(APP + '/model', views.AvailableModels.as_view(), name='application_models'),
    path(APP + '/edit_icon', views.Icon.as_view(), name='edit_icon'),
    path(STATS + 'customer_count', chat_views.Statistics.as_view(customers_only=True), name='customer_count'),
    path(
        STATS + 'customer_count_trend',
        chat_views.Statistics.as_view(customers_only=True, trend=True),
        name='customer_count_trend',
    ),
    path(STATS + 'chat_record_aggregate', chat_views.Statistics.as_view(), name='chat_record_aggregate'),
    path(
        STATS + 'chat_record_aggregate_trend',
        chat_views.Statistics.as_view(trend=True),
        name='chat_record_aggregate_trend',
    ),
    path(APP + '/hit_test', views.HitTest.as_view(), name='hit_test'),
    path(APP + '/api_key', views.Keys.as_view(), name='keys'),
    path(APP + '/api_key/<uuid:api_key_id>', views.KeyDetail.as_view(), name='key_detail'),
    path(APP + '/access_token', views.AccessLink.as_view(), name='application/access_token'),
    path(APP + '/chat/open', chat_views.ChatOpen.as_view(), name='chat_open'),
    path('application/chat/open', chat_views.PreviewOpen.as_view(), name='preview'),
    path('application/chat_message/<uuid:chat_id>', chat_views.Message.as_view(), name='message'),
    path(APP + '/chat', chat_views.Logs.as_view(), name='chats'),
    path(APP + '/chat/export', chat_views.Export.as_view(), name='chat_export'),
    path(APP + '/chat' + PAGE, chat_views.LogPage.as_view(), name='chat_page'),
    path(CHAT, chat_views.LogDetail.as_view(), name='chat_detail'),
    path(RECORDS + '/', chat_views.Records.as_view(), name='chat_records'),
    path(RECORDS + PAGE, chat_views.RecordPage.as_view(), name='record_page'),
    path(RECORD, chat_views.RecordDetail.as_view(), name='record_detail'),
    path(RECORD + '/vote', chat_views.Vote.as_view(), name='vote'),
    path(RECORD + '/improve', chat_views.Improvements.as_view(), name='improvements'),
    path(IMPROVE, chat_views.Improve.as_view(), name='improve'),
    path(IMPROVE + '/<uuid:paragraph_id>', chat_views.DeleteImprovement.as_view(), name='delete_improve'),
]
