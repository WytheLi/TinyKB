"""与既有客户端兼容的知识库路由。"""

from django.urls import path

from . import operations
from . import views

app_name = 'dataset'
DATASET = 'dataset/<uuid:dataset_id>'
DOCUMENTS = DATASET + '/document'
DOCUMENT = DOCUMENTS + '/<uuid:document_id>'
PARAGRAPHS = DOCUMENT + '/paragraph'
PARAGRAPH = PARAGRAPHS + '/<uuid:paragraph_id>'
PROBLEMS = PARAGRAPH + '/problem'
QUESTIONS = DATASET + '/problem'
QUESTION = QUESTIONS + '/<uuid:problem_id>'
PAGE = '/<int:current_page>/<int:page_size>'

urlpatterns = [
    path('file', operations.UploadFile.as_view(), name='upload_file'),
    path('file/<uuid:file_id>', operations.ReadFile.as_view(), name='file'),
    # 新版工作区和历史客户端共享同一套业务视图，兼容路径不重复生成文档。
    path('dataset/base', views.Datasets.as_view(schema=None, http_method_names=['post']), name='base'),
    path('dataset/model', operations.Models.as_view(), name='models'),
    path('dataset/embedding_model', operations.Models.as_view(model_type='EMBEDDING'), name='embedding_model'),
    path(DATASET + '/sync', views.SyncWeb.as_view(schema=None), name='sync'),
    path(DATASET + '/embedding', operations.Rebuild.as_view(schema=None), name='embedding'),
    path(DATASET + '/generate_related', operations.GenerateDataset.as_view(), name='generate_related'),
    path(DATASET + '/export_zip', operations.ExportZip.as_view(), name='export_zip'),
    path(DOCUMENTS + '/split', views.SplitDocuments.as_view(schema=None), name='knowledge_split'),
    path(DOCUMENTS + '/split_pattern', views.SplitPatterns.as_view(schema=None), name='knowledge_split_patterns'),
    path(DOCUMENTS + '/batch_create', operations.CreateDocuments.as_view(schema=None), name='batch_create'),
    path(
        DOCUMENTS + '/batch_sync',
        views.BatchDocuments.as_view(schema=None, http_method_names=['put']),
        name='batch_sync',
    ),
    path(DOCUMENTS + '/batch_delete', operations.DeleteDocuments.as_view(schema=None), name='batch_delete'),
    path(DOCUMENTS + '/batch_cancel_task', operations.BatchCancel.as_view(), name='batch_cancel_task'),
    path(DOCUMENT + '/cancel_task', operations.CancelTask.as_view(), name='cancel_task'),
    path(DOCUMENT + '/export_zip', operations.ExportZip.as_view(), name='document_zip'),
    path(DOCUMENT + '/download_source_file', operations.DownloadSource.as_view(), name='download_source'),
    path(PARAGRAPHS + '/adjust_position', operations.AdjustPosition.as_view(), name='adjust_position'),
    path(PARAGRAPHS + '/association', operations.LinkProblem.as_view(), name='link_problem'),
    path(PARAGRAPHS + '/unassociation', operations.LinkProblem.as_view(remove=True), name='unlink_problem'),
    path(PARAGRAPHS + '/batch_delete', operations.DeleteParagraphs.as_view(schema=None), name='delete_paragraphs'),
    path(
        PARAGRAPHS + '/migrate/knowledge/<uuid:target_dataset_id>/document/<uuid:target_document_id>',
        views.MoveParagraphs.as_view(schema=None),
        name='migrate_paragraphs',
    ),
    path(
        QUESTIONS + '/batch_association',
        operations.AssociateQuestions.as_view(schema=None),
        name='associate_questions',
    ),
    path(QUESTIONS + '/batch_delete', operations.DeleteQuestions.as_view(schema=None), name='delete_questions'),
    path('dataset/qa', operations.QADataset.as_view(), name='qa_dataset'),
    path('dataset/document/template/export', operations.Template.as_view(), name='qa_template'),
    path('dataset/document/table_template/export', operations.Template.as_view(qa=False), name='table_template'),
    path(DATASET + '/model', operations.GenerationModels.as_view(), name='dataset_model'),
    path(DATASET + '/re_embedding', operations.Rebuild.as_view(), name='re_embedding'),
    path(DATASET + '/export', operations.Export.as_view(), name='export'),
    path(DOCUMENTS + '/qa', operations.SpreadsheetDocuments.as_view(), name='qa_documents'),
    path(DOCUMENTS + '/table', operations.SpreadsheetDocuments.as_view(qa=False), name='table_documents'),
    path(DOCUMENTS + '/batch_refresh', operations.RebuildDocuments.as_view(), name='batch_refresh'),
    path(DOCUMENTS + '/batch_generate_related', operations.GenerateDocuments.as_view(), name='generate_documents'),
    path(DOCUMENT + '/export', operations.Export.as_view(), name='document_export'),
    path(DOCUMENT + '/sync', operations.SyncDocument.as_view(), name='sync_document'),
    path(PARAGRAPHS + '/batch_generate_related', operations.GenerateParagraphs.as_view(), name='generate_paragraphs'),
    path('dataset/tasks/<uuid:task_id>', views.WebJob.as_view(), name='web_job'),
    path('image', views.UploadImage.as_view(), name='upload_image'),
    path('image/<uuid:image_id>', views.ReadImage.as_view(), name='image'),
    path(QUESTIONS, views.QuestionLibrary.as_view(), name='questions'),
    path(QUESTIONS + PAGE, views.QuestionPage.as_view(), name='question_page'),
    path(QUESTIONS + '/_batch', views.BatchQuestions.as_view(), name='question_batch'),
    path(QUESTION, views.QuestionDetail.as_view(), name='question'),
    path(QUESTION + '/paragraph', views.QuestionParagraphs.as_view(), name='question_paragraphs'),
    path(DOCUMENTS + '/web', views.WebDocuments.as_view(), name='web_documents'),
    path(DOCUMENTS + '/batch_hit_handling', views.BatchHitHandling.as_view(), name='document_hits'),
    path(DOCUMENTS + '/migrate/<uuid:target_dataset_id>', views.MoveDocuments.as_view(), name='move_documents'),
    path(PARAGRAPHS + '/_batch', views.BatchParagraphs.as_view(), name='paragraph_batch'),
    path(
        PARAGRAPHS + '/migrate/dataset/<uuid:target_dataset_id>/document/<uuid:target_document_id>',
        views.MoveParagraphs.as_view(),
        name='move_paragraphs',
    ),
    path(PROBLEMS + '/<uuid:problem_id>/association', views.Associate.as_view(), name='associate'),
    path(PROBLEMS + '/<uuid:problem_id>/un_association', views.Disassociate.as_view(), name='disassociate'),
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
