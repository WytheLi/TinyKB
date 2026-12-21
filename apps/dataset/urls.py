"""与既有客户端兼容的知识库路由。"""

from django.urls import path

from . import views

app_name = 'dataset'
DATASET = 'dataset/<uuid:dataset_id>'
DOCUMENTS = DATASET + '/document'
DOCUMENT = DOCUMENTS + '/<uuid:document_id>'
PARAGRAPHS = DOCUMENT + '/paragraph'
PARAGRAPH = PARAGRAPHS + '/<uuid:paragraph_id>'
PROBLEMS = PARAGRAPH + '/problem'
PAGE = '/<int:current_page>/<int:page_size>'

urlpatterns = [
    path('dataset', views.Datasets.as_view(), name='dataset'),
    path('dataset/web', views.WebDataset.as_view(), name='web'),
    path('dataset' + PAGE, views.DatasetPage.as_view(), name='dataset_page'),
    path('dataset/document/split', views.SplitDocuments.as_view(), name='document_split'),
    path('dataset/document/split_pattern', views.SplitPatterns.as_view(), name='split_pattern'),
    path(DATASET, views.DatasetDetail.as_view(), name='dataset_key'),
    path(DATASET + '/application', views.DatasetApplications.as_view(), name='application'),
    path(DATASET + '/sync_web', views.SyncWeb.as_view(), name='sync_web'),
    path(DATASET + '/hit_test', views.DatasetHitTest.as_view(), name='hit_test'),
    path(DOCUMENTS, views.Documents.as_view(), name='document'),
    # 保持历史客户端的 _bach 拼写。
    path(DOCUMENTS + '/_bach', views.BatchDocuments.as_view(), name='batch'),
    path(DOCUMENTS + PAGE, views.DocumentPage.as_view(), name='document_page'),
    path(DOCUMENT, views.DocumentDetail.as_view(), name='document_operate'),
    path(DOCUMENT + '/refresh', views.DocumentRefresh.as_view(), name='refresh'),
    path(PARAGRAPHS, views.Paragraphs.as_view(), name='paragraph'),
    path(PARAGRAPHS + PAGE, views.ParagraphPage.as_view(), name='paragraph_page'),
    path(PARAGRAPH, views.ParagraphDetail.as_view(), name='paragraph_operate'),
    path(PROBLEMS, views.Problems.as_view(), name='problem'),
    path(PROBLEMS + '/<uuid:problem_id>', views.ProblemDetail.as_view(), name='problem_operate'),
]
