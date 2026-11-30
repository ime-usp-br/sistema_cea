from django.urls import path

from .views import (
    ApplicationAnonymizeView,
    ApplicationCancelView,
    ApplicationContactUpdateView,
    ApplicationDeletedListView,
    ApplicationDeleteView,
    ApplicationDetailView,
    ApplicationListView,
    ApplicationModalityChangeView,
    ApplicationRestoreView,
    CandidateDashboardView,
    CreateApplicationView,
    DataAccessLogListView,
    DataSubjectRequestCreateView,
    DataSubjectRequestMediateView,
    EventListView,
    FinalDecisionListView,
    FinalDecisionView,
    RetainedDataView,
    TransferSemesterView,
)

app_name = "applications"

urlpatterns = [
    path("painel/", CandidateDashboardView.as_view(), name="dashboard"),
    path("inscricoes/nova/", CreateApplicationView.as_view(), name="create"),
    path("inscricoes/", ApplicationListView.as_view(), name="list"),
    path("inscricoes/excluidas/", ApplicationDeletedListView.as_view(), name="deleted_list"),
    path(
        "inscricoes/<str:protocol>/restaurar/",
        ApplicationRestoreView.as_view(),
        name="restore",
    ),
    path("inscricoes/historico/", EventListView.as_view(), name="event_list"),
    path(
        "inscricoes/logs-leitura/",
        DataAccessLogListView.as_view(),
        name="read_log_list",
    ),
    path(
        "parecer/",
        FinalDecisionListView.as_view(),
        name="final_decision_list",
    ),
    path(
        "parecer/<str:protocol>/",
        FinalDecisionView.as_view(),
        name="final_decision",
    ),
    path(
        "inscricoes/<str:protocol>/editar-cadastro/",
        ApplicationContactUpdateView.as_view(),
        name="contact_update",
    ),
    path(
        "inscricoes/<str:protocol>/anonimizar/",
        ApplicationAnonymizeView.as_view(),
        name="anonymize",
    ),
    path(
        "inscricoes/<str:protocol>/dsar/",
        DataSubjectRequestCreateView.as_view(),
        name="dsar_create",
    ),
    path(
        "inscricoes/<str:protocol>/dsar/<int:pk>/mediar/",
        DataSubjectRequestMediateView.as_view(),
        name="dsar_mediate",
    ),
    path(
        "inscricoes/<str:protocol>/dados-retidos/",
        RetainedDataView.as_view(),
        name="retained_data",
    ),
    path(
        "inscricoes/<str:protocol>/cancelar/",
        ApplicationCancelView.as_view(),
        name="cancel",
    ),
    path(
        "inscricoes/<str:protocol>/modalidade/",
        ApplicationModalityChangeView.as_view(),
        name="modality_change",
    ),
    path(
        "inscricoes/<str:protocol>/excluir/",
        ApplicationDeleteView.as_view(),
        name="delete",
    ),
    path(
        "inscricoes/<str:protocol>/transferir-semestre/",
        TransferSemesterView.as_view(),
        name="transfer_semester",
    ),
    path("inscricoes/<str:protocol>/", ApplicationDetailView.as_view(), name="detail"),
]
