from django.urls import path

from .views import (
    AuditSelectionActionView,
    AuditSelectionListView,
    CorrectiveReviewView,
    DatasetSubmitView,
    SubmissionFileDownloadView,
    SubmissionReviewView,
    TeacherReviewQueueView,
)

app_name = "audits"

urlpatterns = [
    path("auditoria/inscricao/<str:protocol>/enviar/", DatasetSubmitView.as_view(), name="submit"),
    path("auditoria/selecao/", AuditSelectionListView.as_view(), name="selection"),
    path(
        "auditoria/selecao/convocar/",
        AuditSelectionActionView.as_view(),
        name="selection_action",
    ),
    path("auditoria/fila/", TeacherReviewQueueView.as_view(), name="teacher_queue"),
    path(
        "auditoria/submissao/<int:submission_id>/revisar/",
        SubmissionReviewView.as_view(),
        name="review",
    ),
    path(
        "auditoria/<int:submission_id>/corrigir/",
        CorrectiveReviewView.as_view(),
        name="corrective_review",
    ),
    path(
        "auditoria/submissao/<int:submission_id>/arquivo/",
        SubmissionFileDownloadView.as_view(),
        name="download_file",
    ),
]
